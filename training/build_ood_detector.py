"""
build_ood_detector.py
═══════════════════════════════════════════════════════════════════════
Run this ONCE per trained model, after training.

It builds an Out-of-Distribution (OOD) detector that tells whether an
uploaded image looks like a rice leaf or something completely different
(a selfie, a screenshot, a different crop, a random object, etc.).

HOW IT WORKS
────────────
(Lu et al., 2025 — feature-space density estimation;
 Carvalho, Vellasco and Amaral, 2023, 2024 — Gaussian-based OOD detection)

  1. Runs rice images through the trained model and reads a feature vector
     from one of its layers (see FEATURE SOURCE below)
  2. Fits a PCA to compress those vectors to 64 dimensions
  3. Fits a GaussianMixture model on the compressed vectors
  4. Sets a threshold: a new image whose log-likelihood under the GMM falls
     below it is flagged as out-of-distribution

No non-rice images are needed to build it.

FEATURE SOURCE  (--feature_source)
──────────────────────────────────
  backbone  The pooled output of the pretrained backbone (the
            GlobalAveragePooling2D layer straight after it): 512-d for
            VGG16, 1280-d for MobileNetV2, 2048-d for ResNet50. These are
            general-purpose ImageNet features — they encode what KIND of
            image something is, so a screenshot and a leaf land far apart.
            Recommended for any pretrained model.

  head      The 256-d Dense layer just before the softmax. This is what the
            original detector used. It is trained ONLY to separate the ten
            rice classes, so it carries little information about whether an
            image is a rice leaf at all. The more accurate the classifier,
            the more specialised these features become: on ResNet50 (98%
            accurate) a head-feature detector separated real-world rice from
            non-rice no better than chance.

CALIBRATION  (fit on train, threshold on validation)
───────────────────────────────────────────────────
The GMM is fitted on the training subset, but the threshold is set on the
held-out validation subset (the same 80/20 split the trainers use). Setting
it on the images the GMM was fitted to makes it optimistic: those images
score higher than unseen ones, so the real false-rejection rate ends up well
above the nominal percentile.

Images are resized with LANCZOS — the same resampling the app uses at
inference (phytoscan.ml.classifier.preprocess_image) — so the threshold is
calibrated on exactly the inputs it will see in production.

THRESHOLD PERCENTILE  (--threshold_percentile)
──────────────────────────────────────────────
The threshold is the Nth percentile of held-out rice log-likelihoods, so
roughly N% of genuine rice images will be wrongly rejected.

  LOWER  percentile → more LENIENT: fewer real rice images rejected, but
                      more non-rice images slip through
  HIGHER percentile → more STRICT:  catches more non-rice, but rejects more
                      real rice photos

Usage:
    python -m training.build_ood_detector --data_dir ./rice_dataset
    python -m training.build_ood_detector --data_dir ./rice_dataset \\
        --model_path ./models/weights/rice_resnet50.keras --prefix rice_resnet50

Outputs (saved to --output_dir, default ./models/weights/):
    <prefix>_ood_detector.pkl      ← loaded automatically by phytoscan/ml/classifier.py
    <prefix>_ood_distribution.png  ← visualisation of the threshold
    <prefix>_ood_config.json       ← human-readable summary
"""

import os
import sys
import json
import argparse
import pickle
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import tensorflow as tf
from tensorflow.keras.preprocessing.image import ImageDataGenerator
from sklearn.decomposition import PCA
from sklearn.mixture import GaussianMixture

# Imported for its side effect: registers BackbonePreprocess with Keras.
# MobileNetV2 and ResNet50 models embed that layer, and load_model() fails
# with "Unknown layer: phytoscan>BackbonePreprocess" unless it is registered.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the project root
import phytoscan.ml.layers  # noqa: F401,E402  (registers BackbonePreprocess)


IMG_SIZE         = (224, 224)
BATCH_SIZE       = 32
SEED             = 42
VALIDATION_SPLIT = 0.20        # must match training.common.build_generators()
INTERPOLATION    = 'lanczos'   # must match phytoscan.ml.classifier.preprocess_image()
N_PCA            = 64


# ══════════════════════════════════════════════════════════════════════
# FEATURES
# ══════════════════════════════════════════════════════════════════════

def resolve_feature_layer(model: tf.keras.Model, source: str) -> str:
    """Name of the layer whose output feeds the detector."""
    if source == 'head':
        try:
            return model.get_layer('features').name
        except ValueError:
            return model.layers[-2].name
    if source == 'backbone':
        for layer in model.layers:
            if isinstance(layer, tf.keras.layers.GlobalAveragePooling2D):
                return layer.name
        raise ValueError("No GlobalAveragePooling2D layer found — this model has no "
                         "pooled backbone output. Use --feature_source head.")
    raise ValueError(f"unknown feature source: {source!r}")


def make_extractor(model: tf.keras.Model, layer_names: list) -> tf.keras.Model:
    """One model, several feature outputs — a single pass serves them all."""
    return tf.keras.Model(inputs=model.input,
                          outputs=[model.get_layer(n).output for n in layer_names])


def extract_features(extractor: tf.keras.Model, data_dir: str, subset: str) -> list:
    """
    Feature vectors for one subset ('training' or 'validation') of train/.
    Returns a list with one (N, d) array per extractor output.
    """
    gen = ImageDataGenerator(
        rescale=1./255, validation_split=VALIDATION_SPLIT
    ).flow_from_directory(
        os.path.join(data_dir, 'train'),
        target_size=IMG_SIZE,
        batch_size=BATCH_SIZE,
        class_mode=None,          # only need images, not labels
        subset=subset,
        shuffle=False,
        interpolation=INTERPOLATION,
    )
    print(f"  Extracting features from {gen.samples} {subset} images...")
    out = extractor.predict(gen, verbose=1)
    out = out if isinstance(out, list) else [out]
    return [np.asarray(o, dtype=np.float32) for o in out]


# ══════════════════════════════════════════════════════════════════════
# DETECTOR
# ══════════════════════════════════════════════════════════════════════

def fit_detector(train_feats: np.ndarray,
                 calib_feats: np.ndarray,
                 n_components: int,
                 threshold_percentile: float,
                 meta: dict) -> tuple:
    """
    Fit PCA + GMM on `train_feats`; set the threshold on `calib_feats`.
    Returns (detector dict, calibration log-likelihoods).
    """
    n_pca = min(N_PCA, train_feats.shape[1])
    print(f"\n  Fitting PCA ({train_feats.shape[1]}d → {n_pca}d)...")
    pca = PCA(n_components=n_pca, random_state=SEED)
    train_pca = pca.fit_transform(train_feats)
    print(f"  Variance retained: {pca.explained_variance_ratio_.sum() * 100:.1f}%")

    # One component per disease class captures the separate clusters of
    # healthy and diseased appearances.
    print(f"\n  Fitting GaussianMixture ({n_components} components)...")
    gmm = GaussianMixture(n_components=n_components, covariance_type='full',
                          max_iter=200, random_state=SEED, verbose=0)
    gmm.fit(train_pca)
    print(f"  GMM converged: {gmm.converged_}")

    calib_ll = gmm.score_samples(pca.transform(calib_feats))
    train_ll = gmm.score_samples(train_pca)
    threshold = float(np.percentile(calib_ll, threshold_percentile))

    print(f"\n  Log-likelihood (held-out): mean {calib_ll.mean():.2f}  std {calib_ll.std():.2f}")
    print(f"  Log-likelihood (fit set) : mean {train_ll.mean():.2f}  "
          f"(the gap is why the threshold is set on held-out data)")
    print(f"\n  OOD threshold (p{threshold_percentile} of held-out): {threshold:.2f}")
    print(f"  → {(calib_ll < threshold).mean() * 100:.1f}% of held-out rice images fall "
          f"below it (expected ~{threshold_percentile}%)")

    detector = {
        "pca":            pca,
        "gmm":            gmm,
        "threshold":      threshold,
        "percentile":     threshold_percentile,
        "n_pca":          n_pca,
        "n_gmm":          n_components,
        "feature_dim":    int(train_feats.shape[1]),
        "n_train":        int(len(train_feats)),
        "n_calibration":  int(len(calib_feats)),
        # The rice-similarity score shown in the UI is scaled against
        # held-out statistics, so 50/100 means "a typical unseen rice image".
        "ll_mean":        float(calib_ll.mean()),
        "ll_std":         float(calib_ll.std()),
        "calibrated_on":  "validation",
        "interpolation":  INTERPOLATION,
        **meta,   # feature_layer, feature_source — read by phytoscan/ml/classifier.py
    }
    return detector, calib_ll


def save_detector(detector: dict, calib_ll: np.ndarray, output_dir: str, prefix: str):
    """Write <prefix>_ood_detector.pkl, _ood_config.json and _ood_distribution.png."""
    os.makedirs(output_dir, exist_ok=True)
    threshold, pct = detector["threshold"], detector["percentile"]

    fig, ax = plt.subplots(figsize=(9, 4))
    ax.hist(calib_ll, bins=60, color='#4a8c35', edgecolor='black', linewidth=0.4,
            alpha=0.85, label='Held-out rice images')
    ax.axvline(threshold, color='#e74c3c', linewidth=2, linestyle='--',
               label=f'OOD threshold (p{pct}) = {threshold:.1f}')
    ylim_top = ax.get_ylim()[1] if ax.get_ylim()[1] > 0 else 100
    ax.fill_betweenx([0, ylim_top], calib_ll.min(), threshold,
                     alpha=0.12, color='#e74c3c', label='Rejected zone')
    ax.set(xlabel='Log-likelihood score', ylabel='Count',
           title=f'OOD detector ({detector.get("feature_source", "?")} features) — '
                 f'held-out log-likelihoods')
    ax.legend()
    plt.tight_layout()
    plot_path = os.path.join(output_dir, f"{prefix}_ood_distribution.png")
    plt.savefig(plot_path, dpi=120)
    plt.close()

    pkl_path = os.path.join(output_dir, f"{prefix}_ood_detector.pkl")
    with open(pkl_path, 'wb') as f:
        pickle.dump(detector, f)

    config = {k: v for k, v in detector.items() if k not in ('pca', 'gmm')}
    with open(os.path.join(output_dir, f"{prefix}_ood_config.json"), 'w') as f:
        json.dump(config, f, indent=2)

    print(f"\n  ✅ OOD detector saved → {pkl_path}")
    print(f"     Distribution plot → {plot_path}")
    return pkl_path


# ══════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Build the OOD detector for a trained rice model',
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument('--prefix', default='rice',
                        help="Artifact name prefix. Use 'rice' for the VGG16 model "
                             "(which keeps its original filenames) and 'rice_<arch>' "
                             "for a baseline, e.g. --prefix rice_simple_cnn. A detector "
                             "is bound to the feature space of the model it was built "
                             "from and cannot be shared between models.")
    parser.add_argument('--data_dir', default='./rice_dataset',
                        help='Dataset root with train/ and test/')
    parser.add_argument('--model_path', default='./models/weights/rice_vgg16.keras',
                        help='Path to the trained model')
    parser.add_argument('--output_dir', default='./models/weights',
                        help='Where to save the OOD detector')
    parser.add_argument('--feature_source', default='backbone',
                        choices=('backbone', 'head'),
                        help="Which layer's features to model. 'backbone' (pooled "
                             "ImageNet features) separates non-rice images far better "
                             "for pretrained models; 'head' is the original 256-d layer. "
                             "A model with no pooled backbone falls back to 'head'.")
    parser.add_argument('--n_components', type=int, default=10,
                        help='Gaussian components in the GMM — one per disease class.')
    parser.add_argument('--threshold_percentile', type=float, default=5,
                        help='Percentile of HELD-OUT rice log-likelihoods used as the '
                             'threshold, i.e. roughly the share of real rice images '
                             'that will be wrongly rejected. HIGHER = STRICTER '
                             '(rejects more non-rice, but also more real rice); '
                             'LOWER = more lenient.')
    args = parser.parse_args()

    if not os.path.exists(args.model_path):
        sys.exit(f"❌  Model not found: {args.model_path}\n"
                 f"    Train the model first.")

    print(f"\n{'='*60}")
    print(f"  Building OOD detector")
    print(f"  Model     : {args.model_path}")
    print(f"  Dataset   : {args.data_dir}")
    print(f"{'='*60}\n")

    print(f"  Loading model: {args.model_path}")
    model = tf.keras.models.load_model(args.model_path)

    source = args.feature_source
    try:
        layer = resolve_feature_layer(model, source)
    except ValueError as exc:
        print(f"  ⚠️  {exc}  Falling back to head features.")
        source, layer = 'head', resolve_feature_layer(model, 'head')
    print(f"  Feature source : {source}  (layer '{layer}', "
          f"dim {model.get_layer(layer).output.shape[-1]})")

    extractor = make_extractor(model, [layer])
    [train_feats] = extract_features(extractor, args.data_dir, 'training')
    [calib_feats] = extract_features(extractor, args.data_dir, 'validation')

    detector, calib_ll = fit_detector(
        train_feats, calib_feats,
        n_components=args.n_components,
        threshold_percentile=args.threshold_percentile,
        meta={"feature_layer": layer, "feature_source": source},
    )
    save_detector(detector, calib_ll, args.output_dir, args.prefix)

    print(f"\n{'='*60}")
    print(f"  OOD detector ready — threshold {detector['threshold']:.2f}")
    print(f"{'='*60}\n")
