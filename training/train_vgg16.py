"""
train_rice_vgg16.py
═══════════════════════════════════════════════════════════════════════
Train a VGG16 model on a rice leaf disease dataset with 10 classes:
bacterial_leaf_blight, brown_spot, healthy, leaf_blast, leaf_scald,
narrow_brown_spot, neck_blast, rice_hispa, sheath_blight, tungro.

ML techniques implemented (see literature_review.md):
  - VGG16 transfer learning, two-phase fine-tuning
    (Elakya and Manoranjitham, 2024; Ghosal and Sarkar, 2020;
     Gautam et al., 2022)
  - Aggressive data augmentation for lab-to-field generalisation
    (Lu, Chen, Olaniyi and Huang, 2022; Zeng, 2024; Lee and Lee, 2025)

GPU SUPPORT
───────────
  NVIDIA GPU : Install CUDA + cuDNN, then:
                   pip install tensorflow[and-cuda]        # TF 2.13+
               TF will auto-detect and use your GPU.

  AMD GPU    : Use ROCm build:
                   pip install tensorflow-rocm

  Apple M1/M2: Install tensorflow-metal:
                   pip install tensorflow-metal

  CPU only   : Works without any extra steps (slower).

Usage:
    python -m training.train_vgg16 --data_dir ./rice_dataset
    python -m training.train_vgg16 --data_dir ./rice_dataset --gpu_id 0
    python -m training.train_vgg16 --data_dir ./rice_dataset --multi_gpu
    python -m training.train_vgg16 --data_dir ./rice_dataset --epochs_frozen 15 --epochs_finetune 25 --batch_size 64

Expected dataset layout:
    rice_dataset/
    ├── train/
    │   ├── bacterial_leaf_blight/
    │   ├── brown_spot/
    │   ├── healthy/
    │   ├── leaf_blast/
    │   ├── leaf_scald/
    │   ├── narrow_brown_spot/
    │   ├── neck_blast/
    │   ├── rice_hispa/
    │   ├── sheath_blight/
    │   └── tungro/
    └── test/
        ├── bacterial_leaf_blight/
        ├── brown_spot/
        ├── healthy/
        ├── leaf_blast/
        ├── leaf_scald/
        ├── narrow_brown_spot/
        ├── neck_blast/
        ├── rice_hispa/
        ├── sheath_blight/
        └── tungro/
"""

import os
import sys
import json
import argparse
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import tensorflow as tf
from tensorflow.keras import layers, optimizers, callbacks
from tensorflow.keras.applications import VGG16

# ── Optional: per-class report (pip install scikit-learn) ──────────────
try:
    from sklearn.metrics import classification_report, confusion_matrix
    import seaborn as sns
    SKLEARN_AVAILABLE = True
except ImportError:
    SKLEARN_AVAILABLE = False

# ── Shared with train_rice_baseline.py so both models see identical data ──
# FOLDER_TO_ID lives in ONE place on purpose: a second copy is how the
# bacterial-leaf-blight class id drifted out of sync with the disease table.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the project root
from training.common import (
    IMG_SIZE,
    setup_gpu, print_gpu_memory,
    validate_dataset, build_generators, save_class_indices,
)


# ══════════════════════════════════════════════════════════════════════
# MODEL
# (Elakya and Manoranjitham, 2024; Ritharson et al., 2024;
#  Ghosal and Sarkar, 2020 — VGG16 transfer learning for rice leaf disease)
# ══════════════════════════════════════════════════════════════════════

def build_model(num_classes: int, strategy):
    """
    Build the VGG16 transfer learning model inside the distribution
    strategy scope (required for MirroredStrategy / multi-GPU).

    Architecture:
      VGG16 (ImageNet weights, frozen for Phase 1)
      → GlobalAveragePooling2D
      → Dense(512, relu) + Dropout(0.5)
      → Dense(256, relu) + Dropout(0.3)   <- penultimate layer:
                                              used by phytoscan/ml/classifier.py for
                                              OOD feature extraction AND
                                              as the Grad-CAM target input
      → Dense(num_classes, softmax)
    """
    with strategy.scope():
        base = VGG16(
            weights='imagenet',
            include_top=False,
            input_shape=(*IMG_SIZE, 3)
        )
        base.trainable = False   # freeze all VGG16 layers for Phase 1

        inputs  = tf.keras.Input(shape=(*IMG_SIZE, 3))
        x       = base(inputs, training=False)
        x       = layers.GlobalAveragePooling2D()(x)
        x       = layers.Dense(512, activation='relu')(x)
        x       = layers.Dropout(0.5)(x)
        x       = layers.Dense(256, activation='relu')(x)
        x       = layers.Dropout(0.3)(x)
        # Output dtype must be float32 even with mixed_float16 policy
        outputs = layers.Dense(num_classes, activation='softmax',
                                dtype='float32')(x)

        model = tf.keras.Model(inputs, outputs)

        model.compile(
            optimizer=optimizers.Adam(learning_rate=1e-3),
            loss='categorical_crossentropy',
            metrics=['accuracy']
        )

    print("[3/5] Model summary:")
    model.summary(line_length=80)
    print(f"\n  Total params    : {model.count_params():,}")
    print(f"  Trainable params: {sum(tf.size(w).numpy() for w in model.trainable_weights):,}")
    print()
    return model, base


# ══════════════════════════════════════════════════════════════════════
# SAVE CLASS INDICES
# ══════════════════════════════════════════════════════════════════════

def run_training(data_dir, output_dir, batch_size,
                  epochs_frozen, epochs_finetune,
                  gpu_id, memory_limit_mb, multi_gpu):

    os.makedirs(output_dir, exist_ok=True)

    # ── 1. GPU setup (must happen before any TF ops) ────────────────────
    strategy = setup_gpu(gpu_id, memory_limit_mb, multi_gpu)

    # ── 2. Data ──────────────────────────────────────────────────────────
    validate_dataset(data_dir)
    train_gen, val_gen, test_gen = build_generators(data_dir, batch_size)
    num_classes = len(train_gen.class_indices)

    # ── 3. Build model inside strategy scope ────────────────────────────
    model, base_model = build_model(num_classes, strategy)

    # Save class indices now — safe even if training crashes later
    index_to_id = save_class_indices(train_gen, output_dir, prefix='rice')

    # ── 4. Phase 1: train head, VGG16 frozen ─────────────────────────────
    # (Gautam et al., 2022 — freeze base for initial training)
    print(f"[4/5] Phase 1 — Head training ({epochs_frozen} epochs, VGG16 frozen)")
    print_gpu_memory()

    p1_ckpt = os.path.join(output_dir, "rice_phase1_best.keras")
    cb1 = [
        callbacks.EarlyStopping(patience=5, restore_best_weights=True,
                                 monitor='val_accuracy', verbose=1),
        callbacks.ReduceLROnPlateau(patience=3, factor=0.5,
                                     monitor='val_loss', verbose=1),
        callbacks.ModelCheckpoint(p1_ckpt, save_best_only=True,
                                   monitor='val_accuracy', verbose=1),
    ]

    h1 = model.fit(train_gen, epochs=epochs_frozen,
                    validation_data=val_gen, callbacks=cb1)

    print_gpu_memory()

    # ── 5. Phase 2: fine-tune top VGG16 block ────────────────────────────
    # (Gautam et al., 2022 — unfreeze top conv block at reduced LR)
    print(f"\n[4/5] Phase 2 — Fine-tuning ({epochs_finetune} epochs, top 4 VGG16 layers)")

    with strategy.scope():
        base_model.trainable = True
        for layer in base_model.layers[:-4]:   # freeze all except block5
            layer.trainable = False

        unfrozen = [l.name for l in base_model.layers if l.trainable]
        print(f"  Unfrozen VGG16 layers: {unfrozen}")

        # Recompile with much lower LR to avoid destroying ImageNet features
        model.compile(
            optimizer=optimizers.Adam(learning_rate=1e-5),
            loss='categorical_crossentropy',
            metrics=['accuracy']
        )

    p2_ckpt = os.path.join(output_dir, "rice_phase2_best.keras")
    cb2 = [
        callbacks.EarlyStopping(patience=7, restore_best_weights=True,
                                 monitor='val_accuracy', verbose=1),
        callbacks.ReduceLROnPlateau(patience=3, factor=0.3,
                                     monitor='val_loss', verbose=1),
        callbacks.ModelCheckpoint(p2_ckpt, save_best_only=True,
                                   monitor='val_accuracy', verbose=1),
    ]

    h2 = model.fit(train_gen, epochs=epochs_finetune,
                    validation_data=val_gen, callbacks=cb2)

    print_gpu_memory()

    # ── 6. Evaluate on test set ──────────────────────────────────────────
    print("\n[5/5] Evaluating on test set...")
    test_loss, test_acc = model.evaluate(test_gen, verbose=1)
    print(f"\n  Test Accuracy : {test_acc*100:.2f}%")
    print(f"  Test Loss     : {test_loss:.4f}")

    if SKLEARN_AVAILABLE:
        test_gen.reset()
        y_pred = np.argmax(model.predict(test_gen, verbose=1), axis=1)
        y_true = test_gen.classes
        id_to_folder = {v: k for k, v in train_gen.class_indices.items()}
        names = [id_to_folder[i] for i in range(num_classes)]
        print("\n  Per-class report:")
        print(classification_report(y_true, y_pred, target_names=names))

        cm = confusion_matrix(y_true, y_pred)
        fig, ax = plt.subplots(figsize=(7, 6))
        sns.heatmap(cm, annot=True, fmt='d', cmap='Greens',
                    xticklabels=names, yticklabels=names, ax=ax)
        ax.set_xlabel('Predicted'); ax.set_ylabel('Actual')
        ax.set_title(f'Rice VGG16 — Test Accuracy: {test_acc*100:.1f}%')
        plt.tight_layout()
        cm_path = os.path.join(output_dir, "rice_confusion_matrix.png")
        plt.savefig(cm_path, dpi=120); plt.close()
        print(f"  Confusion matrix → {cm_path}")

    # ── 7. Training history plot ──────────────────────────────────────
    all_acc   = h1.history['accuracy']     + h2.history['accuracy']
    all_val   = h1.history['val_accuracy'] + h2.history['val_accuracy']
    all_loss  = h1.history['loss']         + h2.history['loss']
    all_vloss = h1.history['val_loss']     + h2.history['val_loss']
    split_ep  = len(h1.history['accuracy'])

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))
    ax1.plot(all_acc,  label='Train'); ax1.plot(all_val,  label='Val')
    ax1.axvline(split_ep - 1, color='gray', linestyle='--', label='Fine-tune ▶')
    ax1.set(title='Accuracy', xlabel='Epoch', ylabel='Accuracy'); ax1.legend()

    ax2.plot(all_loss, label='Train'); ax2.plot(all_vloss, label='Val')
    ax2.axvline(split_ep - 1, color='gray', linestyle='--', label='Fine-tune ▶')
    ax2.set(title='Loss', xlabel='Epoch', ylabel='Loss'); ax2.legend()

    plt.suptitle('Rice VGG16 — Training History', fontsize=13)
    plt.tight_layout()
    hist_path = os.path.join(output_dir, "rice_training_history.png")
    plt.savefig(hist_path, dpi=120); plt.close()
    print(f"  Training history  → {hist_path}")

    # ── 8. Export model ──────────────────────────────────────────────────
    # Single canonical artifact. A second model.save() to a ".h5" path was
    # removed: Keras 3 writes the .keras zip format regardless of extension,
    # so it produced a byte-identical 115 MB duplicate under a misleading name.
    keras_path = os.path.join(output_dir, "rice_vgg16.keras")
    model.save(keras_path)
    print()
    print(f"  ✅ Model saved (.keras) → {keras_path}")

    # ── 9. Save metadata ──────────────────────────────────────────────────
    devices = [g.name for g in tf.config.list_physical_devices('GPU')]
    metadata = {
        "crop": "rice",
        "dataset": "loki4514/rice-leaf-diseases-detection",
        "num_classes": num_classes,
        "class_index_to_disease_id": index_to_id,
        "img_size": list(IMG_SIZE),
        "batch_size": batch_size,
        "epochs_phase1": len(h1.history['accuracy']),
        "epochs_phase2": len(h2.history['accuracy']),
        "test_accuracy_pct": round(test_acc * 100, 2),
        "test_loss": round(float(test_loss), 4),
        "gpu_devices_used": devices,
        "mixed_precision": "float16",
        "model_files": {"keras": keras_path}
    }
    meta_path = os.path.join(output_dir, "rice_metadata.json")
    with open(meta_path, 'w') as f:
        json.dump(metadata, f, indent=2)
    print(f"  ✅ Metadata saved       → {meta_path}")

    print(f"\n{'='*60}")
    print(f"  DONE  |  Rice VGG16  |  Test Accuracy: {test_acc*100:.2f}%")
    print(f"{'='*60}\n")
    print("Next step: build the OOD detector with:")
    print(f"  python -m training.build_ood_detector --data_dir {data_dir} --output_dir {output_dir}\n")


# ══════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════════════

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Train VGG16 on Rice Leaf Diseases Detection dataset (GPU-accelerated)',
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )

    # ── Data ──────────────────────────────────────────────────────────
    parser.add_argument('--data_dir',    default='./rice_dataset',
                        help='Root folder containing train/ and test/')
    parser.add_argument('--output_dir',  default='./models/weights',
                        help='Where to save trained model and outputs')

    # ── Training ──────────────────────────────────────────────────────
    parser.add_argument('--batch_size',       type=int, default=32,
                        help='Images per batch. Increase to 64 or 128 if you have >=8 GB VRAM')
    parser.add_argument('--epochs_frozen',    type=int, default=10,
                        help='Phase 1 epochs (VGG16 frozen, head only)')
    parser.add_argument('--epochs_finetune',  type=int, default=20,
                        help='Phase 2 epochs (fine-tune top VGG16 block)')

    # ── GPU ───────────────────────────────────────────────────────────
    parser.add_argument('--gpu_id',           type=int, default=0,
                        help='Which GPU to use (0-indexed). Ignored with --multi_gpu')
    parser.add_argument('--multi_gpu',        action='store_true',
                        help='Use all available GPUs via MirroredStrategy')
    parser.add_argument('--memory_limit_mb',  type=int, default=None,
                        help='Cap GPU VRAM usage (MB). Useful when sharing GPU. '
                             'E.g. --memory_limit_mb 4096 for 4 GB cap. '
                             'Leave unset to use all available VRAM.')

    args = parser.parse_args()

    # ── Quick GPU check before heavy work ──────────────────────────────
    gpus = tf.config.list_physical_devices('GPU')
    print(f"\nTensorFlow version : {tf.__version__}")
    print(f"GPU(s) available   : {len(gpus)}")
    if gpus:
        for i, g in enumerate(gpus):
            print(f"  [{i}] {g.name}")
    else:
        print("  None — will train on CPU (slow)")

    run_training(
        data_dir=args.data_dir,
        output_dir=args.output_dir,
        batch_size=args.batch_size,
        epochs_frozen=args.epochs_frozen,
        epochs_finetune=args.epochs_finetune,
        gpu_id=args.gpu_id,
        memory_limit_mb=args.memory_limit_mb,
        multi_gpu=args.multi_gpu,
    )
