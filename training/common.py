"""
training/common.py
═══════════════════════════════════════════════════════════════════════
Shared training infrastructure for every PhytoScan rice model.

Both `train_rice_vgg16.py` and `train_rice_baseline.py` import from here,
for two reasons:

  1. **One class map.** `FOLDER_TO_ID` lives here and nowhere else. A second
     copy is exactly how the bacterial-leaf-blight mislabelling happened:
     the map said `bacterial_leaf_blight -> bacterial_blight` while the
     disease database said `bacterial_leaf_blight`, and every prediction of
     that class was served as Sheath Blight.

  2. **A fair comparison.** Any benchmark between architectures is only
     meaningful if the data pipeline is identical — same split, same seed,
     same augmentation. Sharing the code makes that structural rather than
     something to be maintained by hand in two files.
"""

import os
import sys

import numpy as np
import tensorflow as tf
from tensorflow.keras.preprocessing.image import ImageDataGenerator

# ── Optional: live GPU memory monitor (pip install gputil) ────────────
try:
    import GPUtil
    GPUTIL_AVAILABLE = True
except ImportError:
    GPUTIL_AVAILABLE = False


# ── Reproducibility ────────────────────────────────────────────────────
SEED = 42
tf.random.set_seed(SEED)
np.random.seed(SEED)

IMG_SIZE = (224, 224)

# ── Dataset class mapping ──────────────────────────────────────────────
# Dataset folder name -> disease_id used by the app and by
# data/disease_db.json. These MUST stay identical to the `disease_id`
# values in that file; the app refuses to serve a prediction whose id is
# missing from the disease table rather than guessing a substitute.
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

    Every model trained by this project uses this exact pipeline, with the
    same SEED and the same 80/20 split, so that benchmark comparisons
    reflect the architecture rather than differences in preprocessing.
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


def save_class_indices(train_gen, output_dir: str, prefix: str = "rice") -> dict:
    """
    Persist the Keras class-index -> disease_id map next to the model.

    Keys are string integers; values are the disease_ids the app looks up in
    the diseases table. Written per model prefix so each architecture carries
    its own map and they can never be crossed.
    """
    import json
    keras_indices = train_gen.class_indices          # {"bacterial_leaf_blight": 0, ...}
    index_to_id = {
        str(idx): FOLDER_TO_ID[folder]
        for folder, idx in keras_indices.items()
    }
    name = "rice_class_indices.json" if prefix == "rice" else f"{prefix}_class_indices.json"
    path = os.path.join(output_dir, name)
    with open(path, 'w') as f:
        json.dump(index_to_id, f, indent=2)
    print(f"  Class map saved → {path}")
    return index_to_id
