"""
build_ood_detector.py
═══════════════════════════════════════════════════════════════════════
Run this ONCE after training your rice VGG16 model.

It builds an Out-of-Distribution (OOD) detector that tells whether an
uploaded image looks like a rice leaf or something completely different
(a selfie, a different crop, a random object, etc.).

HOW IT WORKS
────────────
(Lu et al., 2025 — feature-space density estimation;
 Carvalho, Vellasco and Amaral, 2023, 2024 — Gaussian-based OOD detection)

The trained VGG16 model's penultimate layer (the 256-unit Dense layer)
produces a 256-dimensional feature vector for any image. Rice leaves
cluster tightly in this space; unrelated images land far away.

This script:
  1. Extracts those 256-d feature vectors for every training image
  2. Fits a PCA to compress them to 64 dimensions (keeps ~95% variance)
  3. Fits a GaussianMixture model on the compressed vectors
  4. Saves a threshold: if a new image's log-likelihood under this GMM
     is below the threshold, it is flagged as out-of-distribution

This approach works without needing any non-rice images during training.

Usage:
    python build_ood_detector.py --data_dir ./rice_dataset
    python build_ood_detector.py --data_dir ./rice_dataset --threshold_percentile 5

Outputs (saved to ./models/weights/):
    rice_ood_detector.pkl      ← loaded automatically by model_loader.py
    rice_ood_distribution.png  ← visualisation of the threshold
    rice_ood_config.json       ← human-readable summary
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rice_layers  # noqa: F401,E402


IMG_SIZE   = (224, 224)
BATCH_SIZE = 32
SEED       = 42


def load_feature_extractor(model_path: str) -> tf.keras.Model:
    """
    Load the trained rice VGG16 model and strip its final softmax layer,
    exposing the 256-d Dense layer as the output.
    These 256-d vectors are the "fingerprint" of each image, and are the
    same vectors model_loader.py uses for OOD scoring at inference time.
    """
    print(f"  Loading model: {model_path}")
    full_model = tf.keras.models.load_model(model_path)

    feature_layer_name = full_model.layers[-2].name
    print(f"  Feature layer  : '{feature_layer_name}'  "
          f"(shape: {full_model.layers[-2].output.shape})")

    extractor = tf.keras.Model(
        inputs=full_model.input,
        outputs=full_model.get_layer(feature_layer_name).output
    )
    return extractor


def extract_features(extractor: tf.keras.Model, data_dir: str) -> np.ndarray:
    """
    Run all training images through the feature extractor.
    Returns a (N, 256) array of feature vectors.
    """
    gen = ImageDataGenerator(rescale=1./255).flow_from_directory(
        os.path.join(data_dir, 'train'),
        target_size=IMG_SIZE,
        batch_size=BATCH_SIZE,
        class_mode=None,        # only need images, not labels
        shuffle=False
    )

    print(f"  Extracting features from {gen.samples} training images...")
    features = extractor.predict(gen, verbose=1)
    print(f"  Feature matrix shape: {features.shape}")
    return features


def build_detector(features: np.ndarray,
                    n_components: int,
                    threshold_percentile: int,
                    output_dir: str,
                   prefix: str = 'rice'):
    """
    Fit PCA + GaussianMixture on the extracted features.
    Save the fitted objects and threshold to a .pkl file.
    """

    # ── Step 1: PCA — reduce 256-d to 64-d ──────────────────────────────
    print(f"\n  Fitting PCA (256d → 64d)...")
    pca = PCA(n_components=64, random_state=SEED)
    features_pca = pca.fit_transform(features)
    explained = pca.explained_variance_ratio_.sum() * 100
    print(f"  Variance retained: {explained:.1f}%")

    # ── Step 2: GaussianMixture — model the distribution ────────────────
    # One component per disease class (4 for rice) captures the different
    # "clusters" of healthy vs. different disease appearances.
    print(f"\n  Fitting GaussianMixture ({n_components} components)...")
    gmm = GaussianMixture(
        n_components=n_components,
        covariance_type='full',
        max_iter=200,
        random_state=SEED,
        verbose=1
    )
    gmm.fit(features_pca)
    print(f"  GMM converged: {gmm.converged_}")

    # ── Step 3: Compute log-likelihoods for all training images ─────────
    log_likelihoods = gmm.score_samples(features_pca)
    print(f"\n  Log-likelihood stats on training set:")
    print(f"    Min  : {log_likelihoods.min():.2f}")
    print(f"    Max  : {log_likelihoods.max():.2f}")
    print(f"    Mean : {log_likelihoods.mean():.2f}")
    print(f"    Std  : {log_likelihoods.std():.2f}")

    # ── Step 4: Set threshold at the Nth percentile ──────────────────────
    # Images scoring below this are flagged as OOD.
    # threshold_percentile=5 → 5% of real training images will be
    # false-positively flagged, which is acceptable.
    # Lower percentile  = stricter (fewer false rejections, more OOD slips through)
    # Higher percentile = looser  (catches more OOD, rejects more real rice images)
    threshold = float(np.percentile(log_likelihoods, threshold_percentile))
    print(f"\n  OOD threshold (p{threshold_percentile}): {threshold:.2f}")
    print(f"  → Images scoring below {threshold:.2f} will be rejected as non-rice")
    pct_rejected = (log_likelihoods < threshold).mean() * 100
    print(f"  → {pct_rejected:.1f}% of training images fall below threshold "
          f"(expected ~{threshold_percentile}%)")

    # ── Step 5: Plot log-likelihood distribution ─────────────────────────
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.hist(log_likelihoods, bins=60, color='#4a8c35', edgecolor='black',
            linewidth=0.4, alpha=0.85, label='Training images (rice leaves)')
    ax.axvline(threshold, color='#e74c3c', linewidth=2, linestyle='--',
               label=f'OOD threshold (p{threshold_percentile}) = {threshold:.1f}')
    ylim_top = ax.get_ylim()[1] if ax.get_ylim()[1] > 0 else 100
    ax.fill_betweenx([0, ylim_top], log_likelihoods.min(), threshold,
                      alpha=0.12, color='#e74c3c', label='Rejected zone')
    ax.set(xlabel='Log-likelihood score', ylabel='Count',
           title='OOD Detector — Log-likelihood Distribution of Training Images')
    ax.legend()
    plt.tight_layout()
    plot_path = os.path.join(output_dir, f"{prefix}_ood_distribution.png")
    plt.savefig(plot_path, dpi=120)
    plt.close()
    print(f"  Distribution plot → {plot_path}")

    # ── Step 6: Save everything to a single .pkl ─────────────────────────
    detector = {
        "pca":         pca,
        "gmm":         gmm,
        "threshold":   threshold,
        "percentile":  threshold_percentile,
        "n_pca":       64,
        "n_gmm":       n_components,
        "feature_dim": features.shape[1],
        "n_train":     len(features),
        "ll_mean":     float(log_likelihoods.mean()),
        "ll_std":      float(log_likelihoods.std()),
    }

    pkl_path = os.path.join(output_dir, f"{prefix}_ood_detector.pkl")
    with open(pkl_path, 'wb') as f:
        pickle.dump(detector, f)
    print(f"\n  ✅ OOD detector saved → {pkl_path}")

    # ── Step 7: Save human-readable config ───────────────────────────────
    config = {k: v for k, v in detector.items()
              if k not in ('pca', 'gmm')}  # skip sklearn objects (not JSON serialisable)
    with open(os.path.join(output_dir, f"{prefix}_ood_config.json"), 'w') as f:
        json.dump(config, f, indent=2)

    return detector, threshold


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Build OOD detector for the rice VGG16 model',
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument('--prefix',
                         default='rice',
                         help="Artifact name prefix. Use 'rice' for the VGG16 model "
                              "(which keeps its original filenames) and 'rice_<arch>' "
                              "for a baseline, e.g. --prefix rice_simple_cnn. An OOD "
                              "detector is bound to the feature space of the model it "
                              "was built from and cannot be shared between models.")
    parser.add_argument('--data_dir',
                         default='./rice_dataset',
                         help='Dataset root with train/ and test/')
    parser.add_argument('--model_path',
                         default='./models/weights/rice_vgg16.keras',
                         help='Path to the trained rice VGG16 model')
    parser.add_argument('--output_dir',
                         default='./models/weights',
                         help='Where to save the OOD detector')
    parser.add_argument('--n_components',
                         type=int, default=10,
                         help='Number of Gaussian components in the GMM. '
                              'Use 1 per disease class — so 10 for this dataset.')
    parser.add_argument('--threshold_percentile',
                         type=int, default=5,
                         help='Percentile of training log-likelihoods to use as '
                              'the rejection threshold. '
                              '5 = ~5%% of real rice images get false-rejected. '
                              'Lower = stricter OOD rejection.')
    args = parser.parse_args()

    if not os.path.exists(args.model_path):
        sys.exit(f"❌  Model not found: {args.model_path}\n"
                 f"    Train the model first: python train_rice_vgg16.py --data_dir {args.data_dir}")

    os.makedirs(args.output_dir, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"  Building OOD Detector for Rice VGG16")
    print(f"  Model     : {args.model_path}")
    print(f"  Dataset   : {args.data_dir}")
    print(f"{'='*60}\n")

    extractor = load_feature_extractor(args.model_path)
    features  = extract_features(extractor, args.data_dir)
    detector, threshold = build_detector(
        features,
        n_components=args.n_components,
        threshold_percentile=args.threshold_percentile,
        output_dir=args.output_dir,
        prefix=args.prefix
    )

    print(f"\n{'='*60}")
    print(f"  OOD Detector ready!")
    print(f"  Threshold: {threshold:.2f}")
    print(f"  The app will now reject non-rice images automatically.")
    print(f"{'='*60}\n")
