"""
models/model_loader.py
═══════════════════════════════════════════════════════════════════════
PhytoScan — Rice Leaf Disease Detection

Loads every trained rice model that is present on disk and runs the full
inference pipeline for whichever one the caller selects:

  1. Preprocessing           — resize + normalise to match training
  2. OOD detection            — PCA + Gaussian Mixture Model on the
                                 network's penultimate feature space
                                 (Lu et al., 2025; Carvalho, Vellasco
                                 and Amaral, 2023, 2024)
  3. Classification           — softmax over the 10 rice classes
                                 (Elakya and Manoranjitham, 2024;
                                  Ghosal and Sarkar, 2020)
  4. Grad-CAM visualisation    — explainability overlay highlighting
                                 which regions of the leaf drove the
                                 classification decision
                                 (Kaya and Gürsoy, 2025)
  5. Confidence / calibration  — top-3 probabilities surfaced to the
                                 UI so users see model uncertainty
                                 rather than a single overconfident
                                 label (Carvalho, Vellasco and Amaral, 2024)

MULTI-MODEL SUPPORT
───────────────────
The registry below describes every architecture this app knows about.
Any model whose artifacts exist in models/weights/ is loaded at startup
and becomes selectable from the UI; the rest are simply skipped. This
makes an architecture comparison something the user can run for
themselves on their own image, rather than a claim in a report.

Nothing here assumes VGG16. Grad-CAM, the feature extractor and the OOD
gate are all resolved per model, and a model that cannot support one of
them still loads and classifies.
"""

import os
import json
import pickle
import base64
import io
import numpy as np
from PIL import Image

# TensorFlow and matplotlib are heavy, optional dependencies — only needed
# when a trained model is actually present. This keeps the app runnable
# in mock mode (no model files) without requiring a full TF install.
try:
    import tensorflow as tf
    TF_AVAILABLE = True
    # Imported for its side effect: registering BackbonePreprocess with Keras
    # so a saved baseline model that embeds it can be deserialized here.
    try:
        import sys as _sys
        _sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import rice_layers  # noqa: F401
    except Exception as _exc:
        print(f"[PhytoScan] note: rice_layers not importable ({_exc}); "
              f"models using BackbonePreprocess may fail to load")
except ImportError:
    tf = None
    TF_AVAILABLE = False

try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.cm as cm
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    matplotlib = None
    cm = None
    MATPLOTLIB_AVAILABLE = False

IMG_SIZE = (224, 224)
MODELS_DIR = os.path.join(os.path.dirname(__file__), 'weights')


# ══════════════════════════════════════════════════════════════════════
# MODEL REGISTRY
# ══════════════════════════════════════════════════════════════════════
# One entry per architecture the project can serve. `model` is the only
# required artifact; a model without an OOD detector still classifies,
# with the out-of-distribution gate disabled for that model only.
#
# vgg16 keeps its original un-prefixed artifact names for backward
# compatibility with weights trained before multi-model support existed.

MODEL_SPECS = {
    "vgg16": {
        "label":       "VGG16 (transfer learning)",
        "description": "16-layer ImageNet backbone, two-phase fine-tuned. The reference model.",
        "model":       "rice_vgg16.keras",
        "classes":     "rice_class_indices.json",
        "ood":         "rice_ood_detector.pkl",
        "metadata":    "rice_metadata.json",
    },
    "simple_cnn": {
        "label":       "Simple CNN (from scratch)",
        "description": "4-block convolutional network with no pre-training. The control for transfer learning.",
        "model":       "rice_simple_cnn.keras",
        "classes":     "rice_simple_cnn_class_indices.json",
        "ood":         "rice_simple_cnn_ood_detector.pkl",
        "metadata":    "rice_simple_cnn_metadata.json",
    },
    "mobilenetv2": {
        "label":       "MobileNetV2 (transfer learning)",
        "description": "Lightweight depthwise-separable backbone, built for on-device inference.",
        "model":       "rice_mobilenetv2.keras",
        "classes":     "rice_mobilenetv2_class_indices.json",
        "ood":         "rice_mobilenetv2_ood_detector.pkl",
        "metadata":    "rice_mobilenetv2_metadata.json",
    },
    "resnet50": {
        "label":       "ResNet50 (transfer learning)",
        "description": "50-layer residual backbone. The strongest competitor to VGG16 here.",
        "model":       "rice_resnet50.keras",
        "classes":     "rice_resnet50_class_indices.json",
        "ood":         "rice_resnet50_ood_detector.pkl",
        "metadata":    "rice_resnet50_metadata.json",
    },
}

# Which model answers a request that does not name one.
DEFAULT_MODEL = "vgg16"


def preprocess_image(image_path: str) -> np.ndarray:
    """Resize and normalise to [0,1] — must match training exactly."""
    img = Image.open(image_path).convert('RGB')
    img = img.resize(IMG_SIZE, Image.LANCZOS)
    arr = np.array(img, dtype=np.float32) / 255.0
    return np.expand_dims(arr, axis=0)   # (1, 224, 224, 3)


# ══════════════════════════════════════════════════════════════════════
# OOD DETECTOR
# (Lu et al., 2025 — feature-space density estimation;
#  Carvalho, Vellasco and Amaral, 2023, 2024 — Gaussian-based OOD)
# ══════════════════════════════════════════════════════════════════════

class OODDetector:
    """
    Wraps the PCA + GaussianMixture detector built by build_ood_detector.py.

    Per Lu et al. (2025), feature-space density estimation requires no
    modification to the trained model and no OOD samples during training.
    A 256-d feature vector from the penultimate layer is reduced to 64
    dimensions via PCA (retaining ~95% variance), then scored against a
    fitted GMM. Inputs scoring below the threshold are rejected as
    out-of-distribution (e.g. a selfie, a different crop, an unrelated
    object), per the two-stage approach in Carvalho, Vellasco and
    Amaral (2023).

    A detector is bound to the feature space of the model it was built
    from, so each model needs its own.
    """

    def __init__(self, pkl_path: str):
        with open(pkl_path, 'rb') as f:
            data = pickle.load(f)
        self.pca       = data['pca']
        self.gmm       = data['gmm']
        self.threshold = data['threshold']
        self.ll_mean   = data['ll_mean']
        self.ll_std    = data['ll_std']
        # Which layer the detector was fitted on. Detectors built before this
        # was recorded used the 256-d head layer, so None means "head".
        self.feature_layer  = data.get('feature_layer')
        self.feature_source = data.get('feature_source', 'head')
        print(f"    OOD detector loaded  (threshold={self.threshold:.2f}, "
              f"{self.feature_source} features)")

    def score(self, feature_vector: np.ndarray) -> dict:
        """feature_vector : 1-D, from the layer this detector was fitted on."""
        vec_pca = self.pca.transform(feature_vector.reshape(1, -1))
        ll      = float(self.gmm.score_samples(vec_pca)[0])
        is_ood  = ll < self.threshold

        normalised = np.clip(
            (ll - (self.ll_mean - 3 * self.ll_std)) /
            (6 * self.ll_std) * 100,
            0, 100
        )
        return {
            "is_ood":     bool(is_ood),
            "ll_score":   round(ll, 3),
            "rice_score": round(float(normalised), 1),
            "threshold":  round(self.threshold, 3),
        }


# ══════════════════════════════════════════════════════════════════════
# OOD REJECTION EXCEPTION
# ══════════════════════════════════════════════════════════════════════

class OODRejection(Exception):
    """
    Raised when the uploaded image does not resemble a rice leaf
    (e.g. a different crop, a non-plant object, a selfie).
    Caught in app.py and returned as HTTP 422.
    """
    def __init__(self, rice_score: float, ll_score: float, threshold: float):
        self.rice_score = rice_score
        self.ll_score   = ll_score
        self.threshold  = threshold
        super().__init__(
            f"Non-rice image rejected (rice_score={rice_score:.1f}/100)"
        )


# ══════════════════════════════════════════════════════════════════════
# CLASSIFIER
# (Elakya and Manoranjitham, 2024; Ritharson et al., 2024;
#  Ghosal and Sarkar, 2020 — transfer learning for rice leaf disease;
#  Kaya and Gürsoy, 2025 — Grad-CAM for practitioner trust)
# ══════════════════════════════════════════════════════════════════════

class RiceClassifier:
    """
    Wraps one trained rice model, whatever its architecture.

    Pipeline per predict() call:
      1. OOD gate (feature-space GMM, see OODDetector) — skipped if this
         model has no detector
      2. Softmax classification over the rice disease classes
      3. Grad-CAM heatmap over the model's last convolutional feature map,
         highlighting which regions of the leaf most influenced the
         prediction — addresses the explainability gap identified by
         Kaya and Gürsoy (2025)
      4. Top-3 confidence breakdown — surfaces model uncertainty to the
         UI rather than a single overconfident label, addressing the
         calibration concerns raised by Carvalho, Vellasco and
         Amaral (2024)

    Grad-CAM is OPTIONAL throughout: if the architecture does not expose a
    usable convolutional feature map, Grad-CAM is disabled for that model
    and everything else still works. A Grad-CAM construction failure must
    never prevent a model from loading.
    """

    # VGG16's last convolutional layer. Preferred when present because it
    # gives a 14x14 map (finer than the 7x7 after block5_pool), and because
    # it is the layer the original implementation was validated against.
    VGG16_GRAD_CAM_LAYER = "block5_conv3"

    def __init__(self, key: str, spec: dict, weights_dir: str = MODELS_DIR):
        self.key   = key
        self.spec  = spec
        self.label = spec.get("label", key)

        model_path = os.path.join(weights_dir, spec["model"])
        class_path = os.path.join(weights_dir, spec["classes"])
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Model not found: {model_path}")
        if not os.path.exists(class_path):
            raise FileNotFoundError(f"Class index not found: {class_path}")

        print(f"    Loading model : {os.path.basename(model_path)}")
        self.model = tf.keras.models.load_model(model_path)

        with open(class_path) as f:
            raw = json.load(f)
        self.class_index = {int(k): v for k, v in raw.items()}

        # ── Metadata (accuracy, params) for the UI comparison ──────────
        self.metadata = None
        meta_path = os.path.join(weights_dir, spec.get("metadata", ""))
        if spec.get("metadata") and os.path.exists(meta_path):
            try:
                with open(meta_path, encoding='utf-8') as f:
                    self.metadata = json.load(f)
            except (OSError, ValueError):
                self.metadata = None

        # ── OOD detector, per model ───────────────────────────────────
        # Loaded before the feature extractor, because the detector decides
        # which layer the extractor must read from.
        self.ood = None
        ood_name = spec.get("ood")
        if ood_name:
            ood_path = os.path.join(weights_dir, ood_name)
            if os.path.exists(ood_path):
                try:
                    self.ood = OODDetector(ood_path)
                except Exception as exc:
                    print(f"    OOD detector  : failed to load ({exc})")
            else:
                print(f"    OOD detector  : not found — "
                      f"run build_ood_detector.py --prefix rice_{self.key} to enable")

        # ── Feature extractor (for OOD scoring) ───────────────────────
        # Must read the same layer the detector was fitted on: scoring a
        # 2048-d backbone detector with 256-d head features would be
        # meaningless. Legacy detectors record no layer and used the head:
        # an explicitly named 'features' layer, else the second-to-last.
        feature_layer = None
        if self.ood is not None and self.ood.feature_layer:
            try:
                feature_layer = self.model.get_layer(self.ood.feature_layer)
            except ValueError:
                print(f"    OOD detector  : disabled — its layer "
                      f"'{self.ood.feature_layer}' is not in this model")
                self.ood = None
        if feature_layer is None:
            try:
                feature_layer = self.model.get_layer('features')
            except (ValueError, KeyError):
                feature_layer = self.model.layers[-2]
        self.feature_extractor = tf.keras.Model(
            inputs=self.model.input,
            outputs=feature_layer.output
        )
        print(f"    Feature layer : '{feature_layer.name}' "
              f"(dim={feature_layer.output.shape[-1]})")

        # ── Grad-CAM (NEVER fatal) ────────────────────────────────────
        try:
            self.grad_model = self._build_grad_cam_model()
        except Exception as exc:
            print(f"    Grad-CAM      : disabled (setup failed: {exc})")
            self.grad_model = None

    # ── Grad-CAM construction ─────────────────────────────────────────

    def _nested_backbone(self):
        """Return the nested Keras Model (pretrained backbone), if any."""
        for layer in self.model.layers:
            if isinstance(layer, tf.keras.Model):
                return layer
        return None

    def _build_grad_cam_model(self):
        """
        Build {conv_model, head_model} so gradients of the predicted class
        can flow back into a convolutional feature map.

        Three cases, in order of preference:

        1. **Nested VGG16** — target `block5_conv3` specifically. This is
           the original, validated path and gives the finest heatmap.

        2. **Any other nested backbone** (MobileNetV2, ResNet50) — target
           the backbone's OWN OUTPUT rather than a layer inside it.
           Reaching inside a residual network and replaying its layers
           sequentially does not work: skip connections mean the layers do
           not form a chain. The backbone output is still the last conv
           feature map, so Grad-CAM is valid, just at that resolution.

        3. **Flat model** (the from-scratch CNN) — target the last Conv2D
           and replay the layers after it, which genuinely are a chain.

        Why a two-model split at all: building
        `Model(inputs=self.model.inputs, outputs=[inner_layer.output, ...])`
        raises "Graph disconnected" in recent Keras, because a nested
        sub-model is an opaque single op from the outer graph's point of
        view. Splitting into conv_model + head_model and connecting them
        manually inside one GradientTape avoids that entirely.

        Returns None when no convolutional feature map can be resolved.
        """
        backbone = self._nested_backbone()

        if backbone is not None:
            conv_tensor_layer = None
            # Case 1: VGG16's known-good inner layer
            if backbone.name == 'vgg16':
                try:
                    conv_tensor_layer = backbone.get_layer(self.VGG16_GRAD_CAM_LAYER)
                except ValueError:
                    conv_tensor_layer = None

            if conv_tensor_layer is not None:
                conv_model = tf.keras.Model(inputs=backbone.input,
                                            outputs=conv_tensor_layer.output)
                # Everything after the backbone in the outer model. block5_pool
                # is skipped; GlobalAveragePooling2D is size-agnostic, so the
                # head is built with flexible spatial dims.
                channels = conv_tensor_layer.output.shape[-1]
                head_input = tf.keras.Input(shape=(None, None, channels))
                x = head_input
                for layer in self._layers_after(self.model, backbone):
                    x = layer(x)
                head_model = tf.keras.Model(head_input, x)
                print(f"    Grad-CAM      : enabled "
                      f"(layer='{self.VGG16_GRAD_CAM_LAYER}')")
                return {"conv_model": conv_model, "head_model": head_model}

            # Case 2: use the backbone's output as the feature map
            if len(backbone.output.shape) != 4:
                print("    Grad-CAM      : disabled (backbone output is not spatial)")
                return None
            conv_model = tf.keras.Model(inputs=backbone.input,
                                        outputs=backbone.output)
            head_input = tf.keras.Input(shape=backbone.output.shape[1:])
            x = head_input
            for layer in self._layers_after(self.model, backbone):
                x = layer(x)
            head_model = tf.keras.Model(head_input, x)
            print(f"    Grad-CAM      : enabled (layer='{backbone.name} output')")
            return {"conv_model": conv_model, "head_model": head_model}

        # Case 3: flat model — last Conv2D, then replay the chain after it
        conv_idx = None
        for i, layer in enumerate(self.model.layers):
            if isinstance(layer, tf.keras.layers.Conv2D):
                conv_idx = i
        if conv_idx is None:
            print("    Grad-CAM      : disabled (no convolutional layer found)")
            return None

        conv_layer = self.model.layers[conv_idx]
        conv_model = tf.keras.Model(inputs=self.model.input,
                                    outputs=conv_layer.output)
        head_input = tf.keras.Input(shape=conv_layer.output.shape[1:])
        x = head_input
        for layer in self.model.layers[conv_idx + 1:]:
            x = layer(x)
        head_model = tf.keras.Model(head_input, x)
        print(f"    Grad-CAM      : enabled (layer='{conv_layer.name}')")
        return {"conv_model": conv_model, "head_model": head_model}

    @staticmethod
    def _layers_after(model, target):
        """Layers of `model` that come strictly after `target`, in order."""
        out, seen = [], False
        for layer in model.layers:
            if layer is target:
                seen = True
                continue
            if seen:
                out.append(layer)
        return out

    # ── Inference ─────────────────────────────────────────────────────

    def predict(self, image_path: str) -> dict:
        """
        Full inference pipeline. Raises OODRejection if the image is
        not a rice leaf and this model has an OOD detector.

        Returns
        -------
        {
          "disease_id"        : str,
          "confidence"        : float 0-100,
          "affected_area_pct" : float 0-90,
          "top3"              : list of {disease_id, confidence},
          "ood"               : {is_ood, rice_score, ll_score, threshold} | None,
          "gradcam_overlay"   : base64 PNG string | None,
          "model_key"         : str,
          "model_label"       : str
        }
        """
        arr = preprocess_image(image_path)

        # Step 1: features for the OOD check
        features = self.feature_extractor.predict(arr, verbose=0)[0]

        ood_result = None
        if self.ood is not None:
            ood_result = self.ood.score(features)
            if ood_result["is_ood"]:
                raise OODRejection(
                    rice_score=ood_result["rice_score"],
                    ll_score=ood_result["ll_score"],
                    threshold=ood_result["threshold"]
                )

        # Step 2: classify
        probs      = self.model.predict(arr, verbose=0)[0]
        top_idx    = int(np.argmax(probs))
        confidence = float(probs[top_idx]) * 100
        disease_id = self.class_index.get(top_idx, "unknown")

        # Step 3: Grad-CAM overlay
        gradcam_b64 = None
        if self.grad_model is not None:
            try:
                gradcam_b64 = self._generate_gradcam(arr, image_path, top_idx)
            except Exception as exc:
                print(f"  Grad-CAM generation failed: {exc}")

        # Step 4: affected area
        affected_area = (
            self._estimate_affected_area(image_path)
            if disease_id not in ("healthy", "unknown") else 0.0
        )

        return {
            "disease_id":        disease_id,
            "confidence":        round(confidence, 1),
            "affected_area_pct": round(affected_area, 1),
            "top3":              self._top3(probs),
            "ood":               ood_result,
            "gradcam_overlay":   gradcam_b64,
            "model_key":         self.key,
            "model_label":       self.label,
        }

    # ── Grad-CAM ─────────────────────────────────────────────────────
    # (Kaya and Gürsoy, 2025 — Gradient-weighted Class Activation Mapping
    #  increases practitioner trust by highlighting which regions of the
    #  leaf image drove the classification decision)

    def _generate_gradcam(self, arr: np.ndarray, image_path: str, class_idx: int) -> str:
        """
        Compute a Grad-CAM heatmap for the predicted class over the model's
        last convolutional feature map, overlay it on the original image,
        and return the result as a base64-encoded PNG.

        conv_model and head_model are both run inside a single GradientTape
        so gradients of the predicted class score flow back through the head
        into the conv feature maps.
        """
        conv_model = self.grad_model["conv_model"]
        head_model = self.grad_model["head_model"]

        arr_tensor = tf.convert_to_tensor(arr)

        with tf.GradientTape() as tape:
            conv_output = conv_model(arr_tensor)
            tape.watch(conv_output)
            predictions = head_model(conv_output)
            loss = predictions[:, class_idx]

        grads = tape.gradient(loss, conv_output)

        pooled_grads = tf.reduce_mean(grads, axis=(0, 1, 2))

        conv_output = conv_output[0]                       # (h, w, channels)
        heatmap = conv_output @ pooled_grads[..., tf.newaxis]
        heatmap = tf.squeeze(heatmap)

        heatmap = tf.maximum(heatmap, 0) / (tf.reduce_max(heatmap) + 1e-8)
        heatmap = heatmap.numpy()

        # ── Resize heatmap to original image size and apply colormap ──
        original = Image.open(image_path).convert('RGB')
        orig_w, orig_h = original.size

        heatmap_img = Image.fromarray(np.uint8(255 * heatmap))
        heatmap_img = heatmap_img.resize((orig_w, orig_h), Image.BILINEAR)
        heatmap_resized = np.array(heatmap_img) / 255.0

        if MATPLOTLIB_AVAILABLE:
            jet = matplotlib.colormaps["jet"]
            heatmap_color = jet(heatmap_resized)[:, :, :3]      # drop alpha
            heatmap_color = np.uint8(heatmap_color * 255)
        else:
            # Fallback: simple red-channel heatmap if matplotlib unavailable
            heatmap_color = np.stack([
                np.uint8(255 * heatmap_resized),
                np.zeros_like(heatmap_resized, dtype=np.uint8),
                np.zeros_like(heatmap_resized, dtype=np.uint8)
            ], axis=-1)

        # Blend heatmap with original image (40% heatmap, 60% original)
        original_arr = np.array(original)
        overlay = np.uint8(0.4 * heatmap_color + 0.6 * original_arr)

        # ── Encode as base64 PNG ───────────────────────────────────────
        buf = io.BytesIO()
        Image.fromarray(overlay).save(buf, format='PNG')
        b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
        return f"data:image/png;base64,{b64}"

    # ── Helpers ──────────────────────────────────────────────────────

    def _top3(self, probs: np.ndarray) -> list:
        """
        Top-3 confidence breakdown — surfaces calibration information
        to the UI (Carvalho, Vellasco and Amaral, 2024) rather than a
        single overconfident softmax label.
        """
        indices = np.argsort(probs)[::-1][:3]
        return [
            {"disease_id": self.class_index.get(int(i), "unknown"),
             "confidence":  round(float(probs[i]) * 100, 1)}
            for i in indices
        ]

    def _estimate_affected_area(self, image_path: str) -> float:
        img = np.array(Image.open(image_path).convert('RGB'), dtype=np.float32)
        r, g, b = img[:, :, 0], img[:, :, 1], img[:, :, 2]
        brown  = (r > 120) & (g > 60)  & (b < 100) & (r > g * 1.15)
        yellow = (r > 160) & (g > 140) & (b < 80)
        dark   = (r < 75)  & (g < 75)  & (b < 75)
        pct    = float((brown | yellow | dark).sum()) / r.size * 100
        return min(round(pct, 1), 90.0)


# Backwards-compatible alias: this class was VGG16-specific before
# multi-model support was added.
VGG16Classifier = RiceClassifier


# ══════════════════════════════════════════════════════════════════════
# REGISTRY
# ══════════════════════════════════════════════════════════════════════

_classifiers: dict = {}


def load_all_models(enabled=None):
    """
    Load every model whose artifacts are present, at Flask startup.

    `enabled` limits which models load: None means all, an empty set means
    none (useful for tests and for small servers), otherwise a set of keys
    from MODEL_SPECS. Each loaded model costs memory in every server
    process, so a host with little RAM should enable one or two.
    """
    global _classifiers
    _classifiers = {}
    print("\n[PhytoScan] Loading rice models...")

    if enabled is not None:
        unknown = set(enabled) - set(MODEL_SPECS)
        if unknown:
            print(f"  ⚠️  Unknown model key(s) ignored: {', '.join(sorted(unknown))}")
        if not enabled:
            print("[PhytoScan] Models ready: 0 (ENABLED_MODELS=none)\n")
            return

    if not TF_AVAILABLE:
        print("  ⏭️  TensorFlow not installed — no models can load")
        print("[PhytoScan] Models ready: 0\n")
        return

    for key, spec in MODEL_SPECS.items():
        if enabled is not None and key not in enabled:
            continue
        model_path = os.path.join(MODELS_DIR, spec["model"])
        class_path = os.path.join(MODELS_DIR, spec["classes"])
        if not (os.path.exists(model_path) and os.path.exists(class_path)):
            continue
        print(f"  • {key}")
        try:
            _classifiers[key] = RiceClassifier(key, spec)
            print(f"    ✅ {key} — loaded")
        except Exception as exc:
            print(f"    ❌ {key} — failed: {exc}")

    if not _classifiers:
        print("  ⏭️  No trained models found (the app uses the demo classifier "
              "only if ALLOW_MOCK is on)")
        print("     Train one with train_rice_vgg16.py or train_rice_baseline.py")

    print(f"[PhytoScan] Models ready: {len(_classifiers)} "
          f"({', '.join(_classifiers) or 'none'})\n")


def get_classifier(model_key: str = None):
    """
    Return a loaded classifier.

    `model_key` selects an architecture; None or an unknown key falls back
    to DEFAULT_MODEL, then to any loaded model. Returns None when nothing
    is loaded, which sends the caller to the mock classifier.

    Note the legacy call `get_classifier("rice")` still works — "rice" is
    not a model key, so it resolves to the default.
    """
    if not _classifiers:
        return None
    if model_key in _classifiers:
        return _classifiers[model_key]
    if DEFAULT_MODEL in _classifiers:
        return _classifiers[DEFAULT_MODEL]
    return next(iter(_classifiers.values()))


def available_models() -> list:
    """
    Describe every loaded model for the UI's model selector.

    Ordered with the default first, then by test accuracy where known, so
    the selector does not imply a ranking the numbers do not support.
    """
    out = []
    for key, clf in _classifiers.items():
        meta = clf.metadata or {}
        out.append({
            "key":          key,
            "label":        clf.label,
            "description":  clf.spec.get("description", ""),
            "is_default":   key == DEFAULT_MODEL,
            "ood_enabled":  clf.ood is not None,
            "gradcam":      clf.grad_model is not None,
            "accuracy_pct": meta.get("test_accuracy_pct"),
            "params":       meta.get("total_params"),
            "architecture": meta.get("architecture", key),
            "transfer_learning": meta.get("transfer_learning"),
            "train_seconds": meta.get("train_seconds"),
        })
    out.sort(key=lambda m: (not m["is_default"],
                            -(m["accuracy_pct"] or 0)))
    return out


def loaded_model_keys() -> list:
    return list(_classifiers)
