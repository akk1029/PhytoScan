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
    python train_rice_vgg16.py --data_dir ./rice_dataset
    python train_rice_vgg16.py --data_dir ./rice_dataset --gpu_id 0
    python train_rice_vgg16.py --data_dir ./rice_dataset --multi_gpu
    python train_rice_vgg16.py --data_dir ./rice_dataset --epochs_frozen 15 --epochs_finetune 25 --batch_size 64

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
from tensorflow.keras.preprocessing.image import ImageDataGenerator

# ── Optional: live GPU memory monitor (pip install gputil) ────────────
try:
    import GPUtil
    GPUTIL_AVAILABLE = True
except ImportError:
    GPUTIL_AVAILABLE = False

# ── Optional: per-class report (pip install scikit-learn) ──────────────
try:
    from sklearn.metrics import classification_report, confusion_matrix
    import seaborn as sns
    SKLEARN_AVAILABLE = True
except ImportError:
    SKLEARN_AVAILABLE = False

# ── Reproducibility ────────────────────────────────────────────────────
SEED = 42
tf.random.set_seed(SEED)
np.random.seed(SEED)

# ── Dataset class mapping ────────────────────────────────────────────────
# Actual dataset folder name  →  disease_id used in app.py RICE_DISEASE_MAP
# (10 classes — includes "healthy" and a pest-infestation class "rice_hispa")
FOLDER_TO_ID = {
    "bacterial_leaf_blight": "bacterial_leaf_blight",
    "brown_spot":            "brown_spot",
    "healthy":               "healthy",
    "leaf_blast":            "leaf_blast",
    "leaf_scald":            "leaf_scald",
    "narrow_brown_spot":     "narrow_brown_spot",
    "neck_blast":            "neck_blast",
    "rice_hispa":            "rice_hispa",
    "sheath_blight":         "sheath_blight",
    "tungro":                "tungro",
}

IMG_SIZE = (224, 224)


# ══════════════════════════════════════════════════════════════════════
# GPU SETUP
# ══════════════════════════════════════════════════════════════════════

def setup_gpu(gpu_id: int = 0, memory_limit_mb: int = None, multi_gpu: bool = False):
    """
    Configure TensorFlow GPU usage.

    Parameters
    ----------
    gpu_id          : which GPU to use (0-indexed). Ignored if multi_gpu=True.
    memory_limit_mb : cap GPU memory (MB). None = use all available VRAM.
    multi_gpu       : if True, use MirroredStrategy across all visible GPUs.

    Returns
    -------
    strategy : tf.distribute.Strategy  — wrap model.fit() calls inside this.
    """
    gpus = tf.config.list_physical_devices('GPU')

    if not gpus:
        print("\n⚠️  No GPU detected — training on CPU.")
        print("   To use your GPU, see the GPU SUPPORT notes at the top of this file.\n")
        return tf.distribute.get_strategy()   # default = no-op CPU strategy

    print(f"\n{'='*60}")
    print(f"  GPU(s) detected: {len(gpus)}")
    for i, g in enumerate(gpus):
        print(f"    [{i}] {g.name}")

    if multi_gpu and len(gpus) > 1:
        # ── MirroredStrategy: splits each batch across all GPUs ───────
        # Effective batch size = batch_size × num_gpus
        # Gradients are averaged automatically.
        strategy = tf.distribute.MirroredStrategy()
        print(f"\n  Strategy : MirroredStrategy ({len(gpus)} GPUs)")
        print(f"  Devices  : {strategy.extended.worker_devices}")

        for gpu in gpus:
            tf.config.experimental.set_memory_growth(gpu, True)

    else:
        # ── Single GPU ────────────────────────────────────────────────
        try:
            tf.config.set_visible_devices(gpus[gpu_id], 'GPU')
            visible = tf.config.get_visible_devices('GPU')
        except IndexError:
            print(f"  ⚠️  GPU {gpu_id} not found, defaulting to GPU 0")
            tf.config.set_visible_devices(gpus[0], 'GPU')
            visible = tf.config.get_visible_devices('GPU')

        # Memory growth: allocate VRAM on demand instead of grabbing it all
        for gpu in visible:
            tf.config.experimental.set_memory_growth(gpu, True)

        # Optional hard VRAM cap (useful when sharing the GPU with other apps)
        if memory_limit_mb:
            tf.config.set_logical_device_configuration(
                visible[0],
                [tf.config.LogicalDeviceConfiguration(memory_limit=memory_limit_mb)]
            )
            print(f"\n  GPU VRAM cap : {memory_limit_mb} MB")

        strategy = tf.distribute.get_strategy()
        print(f"\n  Strategy : Single GPU → {visible[0].name}")

    # ── Mixed precision (float16 compute, float32 weights) ─────────────
    # Roughly 2x faster on Tensor Core GPUs (RTX 20xx/30xx/40xx, A100, etc.)
    tf.keras.mixed_precision.set_global_policy('mixed_float16')
    print(f"  Precision: mixed_float16 (faster on Tensor Core GPUs)")
    print(f"{'='*60}\n")

    return strategy


def print_gpu_memory():
    """Print current GPU memory usage if GPUtil is available."""
    if not GPUTIL_AVAILABLE:
        return
    try:
        for gpu in GPUtil.getGPUs():
            print(f"  GPU {gpu.id} — Used: {gpu.memoryUsed:.0f} MB / "
                  f"{gpu.memoryTotal:.0f} MB  ({gpu.memoryUtil*100:.1f}%)")
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════
# DATA
# ══════════════════════════════════════════════════════════════════════

def validate_dataset(data_dir: str):
    print("[1/5] Validating dataset...")
    for split in ["train", "test"]:
        path = os.path.join(data_dir, split)
        if not os.path.isdir(path):
            sys.exit(f"❌  Missing folder: {path}")
        found = {d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))}
        missing = set(FOLDER_TO_ID) - found
        if missing:
            sys.exit(f"❌  {split}/ missing class folders: {missing}\n"
                     f"    Found: {found}\n"
                     f"    Expected: {set(FOLDER_TO_ID)}")
        for cls in FOLDER_TO_ID:
            n = len([f for f in os.listdir(os.path.join(path, cls))
                     if f.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))])
            print(f"  {split:5s}/{cls:22s} → {n} images")
    print("  ✅ Dataset OK\n")


def build_generators(data_dir: str, batch_size: int):
    """
    Real-world augmentation pipeline (Lu, Chen, Olaniyi and Huang, 2022;
    Zeng, 2024; Lee and Lee, 2025).

    Each augmentation simulates a specific real-world condition:
      rotation_range=40        → phones held at any angle in the field
      width/height_shift=0.2   → subject not always centred in frame
      shear_range=0.15         → perspective distortion when shooting at an angle
      zoom_range=0.25          → close-up macro shots vs distant full-plant shots
      horizontal_flip=True     → leaves appear mirrored depending on which side
      vertical_flip=True       → upside-down images from some camera orientations
      brightness_range=[0.5,1.5] → harsh noon sun vs overcast / indoor lighting
      channel_shift_range=30   → colour casts from different light temperatures
      fill_mode='reflect'      → more natural border fill than 'nearest' for crops
    """
    print("[2/5] Building data generators (real-world augmentation enabled)...")

    train_aug = ImageDataGenerator(
        rescale=1./255,
        validation_split=0.20,
        rotation_range=40,
        width_shift_range=0.2,
        height_shift_range=0.2,
        shear_range=0.15,
        zoom_range=0.25,
        horizontal_flip=True,
        vertical_flip=True,
        brightness_range=[0.5, 1.5],
        channel_shift_range=30.0,
        fill_mode='reflect'
    )
    val_aug  = ImageDataGenerator(rescale=1./255, validation_split=0.20)
    test_aug = ImageDataGenerator(rescale=1./255)

    common = dict(target_size=IMG_SIZE, batch_size=batch_size,
                   class_mode='categorical')

    train_gen = train_aug.flow_from_directory(
        os.path.join(data_dir, 'train'), subset='training',
        shuffle=True, seed=SEED, **common)

    val_gen = val_aug.flow_from_directory(
        os.path.join(data_dir, 'train'), subset='validation',
        shuffle=False, seed=SEED, **common)

    test_gen = test_aug.flow_from_directory(
        os.path.join(data_dir, 'test'), shuffle=False, **common)

    print(f"  Train : {train_gen.samples} images")
    print(f"  Val   : {val_gen.samples} images")
    print(f"  Test  : {test_gen.samples} images")
    print(f"  Classes (alphabetical order Keras assigned):")
    for folder, idx in sorted(train_gen.class_indices.items(), key=lambda x: x[1]):
        print(f"    [{idx}] {folder:22s} → {FOLDER_TO_ID[folder]}")

    for folder in FOLDER_TO_ID:
        if folder not in train_gen.class_indices:
            sys.exit(f"❌  Class '{folder}' not found in train/. "
                     f"Found: {list(train_gen.class_indices.keys())}")
    print()
    return train_gen, val_gen, test_gen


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
                                              used by model_loader.py for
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

def save_class_indices(train_gen, output_dir: str) -> dict:
    """
    Saves  {"0": "bacterial_blight", "1": "rice_blast", ...}
    Keys are string integers; values are disease_ids used by app.py
    and model_loader.py.
    """
    keras_indices = train_gen.class_indices          # {"Bacterial Blight": 0, ...}
    index_to_id   = {
        str(idx): FOLDER_TO_ID[folder]
        for folder, idx in keras_indices.items()
    }
    path = os.path.join(output_dir, "rice_class_indices.json")
    with open(path, 'w') as f:
        json.dump(index_to_id, f, indent=2)
    print(f"  Class index map saved → {path}")
    print(f"  Content: {index_to_id}\n")
    return index_to_id


# ══════════════════════════════════════════════════════════════════════
# TRAINING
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
    index_to_id = save_class_indices(train_gen, output_dir)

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
    print(f"  python build_ood_detector.py --data_dir {data_dir} --output_dir {output_dir}\n")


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
