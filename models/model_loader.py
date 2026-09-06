"""
models/model_loader.py
═══════════════════════════════════════════════════════════════════════
PhytoScan — Rice Leaf Disease Detection
Loads the trained VGG16 model and runs the full inference pipeline:

  1. Preprocessing           — resize + normalise to match training
  2. OOD detection            — PCA + Gaussian Mixture Model on the
                                 VGG16 penultimate-layer feature space
                                 (Lu et al., 2025; Carvalho, Vellasco
                                 and Amaral, 2023, 2024)
  3. VGG16 classification     — transfer learning, two-phase fine-tuned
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
    A 256-d feature vector from the VGG16 penultimate layer is reduced to
    64 dimensions via PCA (retaining ~95% variance), then scored against
    a fitted GMM. Inputs scoring below the threshold are rejected as
    out-of-distribution (e.g. a selfie, a different crop, an unrelated
    object), per the two-stage approach in Carvalho, Vellasco and
    Amaral (2023).
    """

    def __init__(self, pkl_path: str):
        with open(pkl_path, 'rb') as f:
            data = pickle.load(f)
        self.pca       = data['pca']
        self.gmm       = data['gmm']
        self.threshold = data['threshold']
        self.ll_mean   = data['ll_mean']
        self.ll_std    = data['ll_std']
        print(f"  OOD detector loaded  (threshold={self.threshold:.2f})")

    def score(self, feature_vector: np.ndarray) -> dict:
        """feature_vector : shape (256,) from the penultimate Dense layer."""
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
# VGG16 CLASSIFIER WITH GRAD-CAM
# (Elakya and Manoranjitham, 2024; Ritharson et al., 2024;
#  Ghosal and Sarkar, 2020 — VGG16 transfer learning for rice leaf disease;
#  Kaya and Gürsoy, 2025 — Grad-CAM for practitioner trust)
# ══════════════════════════════════════════════════════════════════════

class VGG16Classifier:
    """
    Wraps the trained rice VGG16 model.

    Pipeline per predict() call:
      1. OOD gate (feature-space GMM, see OODDetector)
      2. Softmax classification over the rice disease classes
      3. Grad-CAM heatmap over the LAST CONVOLUTIONAL layer of VGG16
         (block5_conv3), highlighting which regions of the leaf most
         influenced the prediction — addresses the explainability gap
         identified by Kaya and Gürsoy (2025)
      4. Top-3 confidence breakdown — surfaces model uncertainty to
         the UI rather than a single overconfident label, addressing
         the calibration concerns raised by Carvalho, Vellasco and
         Amaral (2024)

    Grad-CAM is OPTIONAL: if the model architecture doesn't expose the
    expected nested VGG16 sub-model and conv layer, Grad-CAM is silently
    disabled and the classifier still loads and works normally — a
    Grad-CAM construction failure must never prevent the model from
    loading.
    """

    # Name of VGG16's last convolutional layer — used for Grad-CAM.
    GRAD_CAM_LAYER = "block5_conv3"

    def __init__(self, model_path: str, class_index_path: str):
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Model not found: {model_path}")
        if not os.path.exists(class_index_path):
            raise FileNotFoundError(f"Class index not found: {class_index_path}")

        print(f"  Loading model : {model_path}")
        self.model = tf.keras.models.load_model(model_path)

        with open(class_index_path) as f:
            raw = json.load(f)
        self.class_index = {int(k): v for k, v in raw.items()}
        print(f"  Class map     : {self.class_index}")

        # ── Feature extractor (penultimate Dense layer, for OOD) ───────
        penultimate = self.model.layers[-2]
        self.feature_extractor = tf.keras.Model(
            inputs=self.model.input,
            outputs=penultimate.output
        )
        print(f"  Feature layer : '{penultimate.name}' "
              f"(dim={penultimate.output.shape[-1]})")

        # ── Grad-CAM model setup (NEVER fatal — wrapped in try/except) ──
        try:
            self.grad_model = self._build_grad_cam_model()
        except Exception as exc:
            print(f"  Grad-CAM      : disabled (setup failed: {exc})")
            self.grad_model = None

        # ── OOD detector (auto-discovered from model filename) ──────────
        ood_path = os.path.join(
            os.path.dirname(model_path),
            os.path.basename(model_path)
                .replace('_vgg16.keras', '_ood_detector.pkl')
                .replace('_vgg16.h5',    '_ood_detector.pkl')
        )
        if os.path.exists(ood_path):
            self.ood = OODDetector(ood_path)
        else:
            self.ood = None
            print(f"  OOD detector  : not found — run build_ood_detector.py to enable")

    def _build_grad_cam_model(self):
        """
        Build a model that outputs both the target conv layer's
        activations and the final predictions, for Grad-CAM.

        IMPORTANT — why this approach:
        The trained model is a Functional model built as:
            inputs -> VGG16(...) (a nested Functional sub-model)
                   -> GlobalAveragePooling2D -> Dense -> ... -> softmax

        Trying to build `tf.keras.Model(inputs=self.model.inputs,
        outputs=[vgg_base.get_layer(...).output, self.model.output])`
        fails with "Graph disconnected" in recent Keras versions, because
        the nested VGG16 sub-model's internal layers are not part of the
        same KerasTensor graph as the outer model's input — the nested
        model is called as a single opaque op from the outer graph's
        perspective.

        WORKAROUND: build a standalone model from the VGG16 sub-model's
        OWN input to the target conv layer's output. This sub-model has
        its own internally-consistent graph (vgg_base.input ->
        block5_conv3), so it can be used directly:

            conv_output = vgg_features_model(input_image)

        The full prediction is obtained separately via self.model(...).
        Gradients are computed by re-running both the conv-feature
        sub-model AND the head (GAP -> Dense -> ... -> softmax) inside
        a single GradientTape, connecting them manually.

        Returns None if the architecture doesn't expose a VGG16 sub-model
        with the expected layer name — Grad-CAM is then skipped
        gracefully in predict().
        """
        try:
            vgg_base = self.model.get_layer("vgg16")
        except ValueError:
            print(f"  Grad-CAM      : disabled (no nested 'vgg16' sub-model found)")
            return None

        try:
            conv_layer = vgg_base.get_layer(self.GRAD_CAM_LAYER)
        except ValueError:
            print(f"  Grad-CAM      : disabled "
                  f"('{self.GRAD_CAM_LAYER}' not found in VGG16 base)")
            return None

        # Standalone model: VGG16's own input -> target conv layer output
        # This graph is self-contained (vgg_base.input is the true source
        # tensor for vgg_base's layers), so it builds without error.
        conv_feature_model = tf.keras.Model(
            inputs=vgg_base.input,
            outputs=conv_layer.output
        )

        # The "head" is everything in self.model AFTER the vgg16 sub-model:
        # GlobalAveragePooling2D -> Dense -> Dropout -> ... -> softmax.
        # We rebuild it as a callable chain operating on conv feature maps,
        # so we can connect it manually inside the GradientTape in
        # _generate_gradcam().
        #
        # IMPORTANT: block5_conv3 (used for Grad-CAM) has a LARGER spatial
        # size (14x14) than the VGG16 base's final output after pooling
        # (7x7, from block5_pool). GlobalAveragePooling2D handles either
        # size fine numerically, but a fixed-shape Input layer would
        # reject the mismatched shape. We therefore build head_input with
        # only the channel dimension fixed and spatial dims left flexible.
        num_channels = vgg_base.output_shape[-1]   # e.g. 512
        head_input = tf.keras.Input(shape=(None, None, num_channels))
        x = head_input
        # Re-apply every layer that comes after the vgg16 layer in the
        # outer model, in order, by reusing their (already-trained) weights.
        found_vgg = False
        for layer in self.model.layers:
            if layer is vgg_base:
                found_vgg = True
                continue
            if not found_vgg:
                continue  # skip the Input layer before vgg16
            x = layer(x)
        head_model = tf.keras.Model(inputs=head_input, outputs=x)

        print(f"  Grad-CAM      : enabled (layer='{self.GRAD_CAM_LAYER}')")
        return {"conv_model": conv_feature_model, "head_model": head_model}

    def predict(self, image_path: str) -> dict:
        """
        Full inference pipeline. Raises OODRejection if the image is
        not a rice leaf.

        Returns
        -------
        {
          "disease_id"        : str,
          "confidence"        : float 0-100,
          "affected_area_pct" : float 0-90,
          "top3"              : list of {disease_id, confidence},
          "ood"               : {is_ood, rice_score, ll_score, threshold},
          "gradcam_overlay"   : base64 PNG string | None
        }
        """
        arr = preprocess_image(image_path)

        # Step 1: features for OOD check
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
        }

    # ── Grad-CAM ─────────────────────────────────────────────────────
    # (Kaya and Gürsoy, 2025 — Gradient-weighted Class Activation Mapping
    #  increases practitioner trust by highlighting which regions of the
    #  leaf image drove the classification decision)

    def _generate_gradcam(self, arr: np.ndarray, image_path: str, class_idx: int) -> str:
        """
        Compute a Grad-CAM heatmap for the predicted class over the
        last convolutional layer of VGG16, overlay it on the original
        image, and return the result as a base64-encoded PNG.

        Uses the two-model split built in _build_grad_cam_model():
          conv_model: input image -> block5_conv3 feature maps
          head_model: feature maps -> softmax predictions
        Both are run inside a single GradientTape so gradients of the
        predicted class score flow back through the head into the conv
        feature maps.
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


# ══════════════════════════════════════════════════════════════════════
# MODEL REGISTRY — rice only
# ══════════════════════════════════════════════════════════════════════

MODELS_DIR = os.path.join(os.path.dirname(__file__), 'weights')

RICE_MODEL_PATH = os.path.join(MODELS_DIR, "rice_vgg16.keras")
RICE_INDEX_PATH = os.path.join(MODELS_DIR, "rice_class_indices.json")

_classifier = None


def load_all_models():
    """Load the rice VGG16 model at Flask startup."""
    global _classifier
    print("\n[PhytoScan] Loading rice VGG16 model...")

    if not TF_AVAILABLE:
        print("  ⏭️  TensorFlow not installed — using mock classifier")
        print("[PhytoScan] Model ready: False\n")
        return

    if os.path.exists(RICE_MODEL_PATH) and os.path.exists(RICE_INDEX_PATH):
        try:
            _classifier = VGG16Classifier(RICE_MODEL_PATH, RICE_INDEX_PATH)
            print("  ✅ rice — loaded")
        except Exception as exc:
            print(f"  ❌ rice — failed: {exc}")
    else:
        missing = [os.path.basename(p) for p in (RICE_MODEL_PATH, RICE_INDEX_PATH)
                   if not os.path.exists(p)]
        print(f"  ⏭️  rice — mock fallback (missing: {', '.join(missing)})")
    print(f"[PhytoScan] Model ready: {_classifier is not None}\n")


def get_classifier(crop: str = "rice"):
    """Return the loaded rice VGG16Classifier, or None (→ mock fallback)."""
    return _classifier
