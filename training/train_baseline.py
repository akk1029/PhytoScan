"""
train_rice_baseline.py
═══════════════════════════════════════════════════════════════════════
Train an ALTERNATIVE rice leaf disease model, to be compared against the
VGG16 transfer-learning model from train_rice_vgg16.py.

Why this exists
───────────────
A claim like "VGG16 transfer learning is the right choice for this task"
is only worth making if something was actually measured against it. This
script trains that something, on the *same data*, with the *same split*,
the *same seed*, and the *same augmentation pipeline* — all imported from
training/common.py so they cannot drift apart. The only thing that varies is
the architecture.

Available architectures (--arch)
────────────────────────────────
  simple_cnn   A 4-block convolutional network trained FROM SCRATCH. This
               is the honest scientific control: it isolates the value of
               ImageNet pre-training, because it is the same task, the same
               data and the same schedule with no transfer learning. On a
               dataset of this size it is expected to underperform VGG16 —
               that expected gap IS the result being demonstrated.

  mobilenetv2  Transfer learning from a lightweight, depthwise-separable
               architecture (~14x fewer parameters than VGG16). A genuinely
               competitive baseline: if the goal is deployment on a phone,
               it may well be the better engineering choice even if it
               scores slightly lower.

  resnet50     Transfer learning from a deeper residual network. The
               strongest competitor here, and the fairest test of whether
               VGG16 is actually the right backbone or merely the one that
               was tried first.

Run at least `simple_cnn` (isolates transfer learning) and one of the two
pretrained backbones (tests the choice of backbone). A comparison against
only a from-scratch CNN shows that pre-training helps, which is already
well established — it does not show that VGG16 specifically was a good pick.

Usage
─────
    python -m training.train_baseline --data_dir ./rice_dataset --arch simple_cnn
    python -m training.train_baseline --data_dir ./rice_dataset --arch mobilenetv2
    python -m training.train_baseline --data_dir ./rice_dataset --arch resnet50 --batch_size 64

Then benchmark every trained model head to head:

    python -m training.benchmark --data_dir ./rice_dataset

Outputs (to --output_dir, default ./models/weights)
──────────────────────────────────────────────────
    rice_<arch>.keras                  the trained model
    rice_<arch>_class_indices.json     class index -> disease_id map
    rice_<arch>_metadata.json          accuracy, loss, epochs, timings
    rice_<arch>_training_history.png   accuracy/loss curves
    rice_<arch>_confusion_matrix.png   per-class confusion matrix
"""

import os
import sys
import json
import time
import argparse

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import tensorflow as tf
from tensorflow.keras import layers, optimizers, callbacks

# Identical data pipeline and class map for every architecture — see the
# module docstring in training/common.py for why these are not duplicated.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the project root
from training.common import (
    IMG_SIZE,
    setup_gpu, print_gpu_memory,
    validate_dataset, build_generators, save_class_indices,
)
from phytoscan.ml.layers import BackbonePreprocess, PREPROCESS_MODE

try:
    from sklearn.metrics import classification_report, confusion_matrix
    import seaborn as sns
    SKLEARN_AVAILABLE = True
except ImportError:
    SKLEARN_AVAILABLE = False

ARCHITECTURES = ("simple_cnn", "mobilenetv2", "resnet50")


# ══════════════════════════════════════════════════════════════════════
# MODELS
# ══════════════════════════════════════════════════════════════════════

def build_simple_cnn(num_classes: int):
    """
    A conventional 4-block CNN trained from scratch.

    Deliberately a *reasonable* network rather than a strawman: batch
    normalisation, progressive widening, global average pooling and dropout
    are all standard practice. If this is handicapped on purpose, the
    comparison against VGG16 proves nothing.

    What it cannot have is ImageNet pre-training — that is precisely the
    variable under test.
    """
    model = tf.keras.Sequential([
        layers.Input(shape=(*IMG_SIZE, 3)),

        layers.Conv2D(32, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.Conv2D(32, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.MaxPooling2D(),

        layers.Conv2D(64, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.Conv2D(64, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.MaxPooling2D(),

        layers.Conv2D(128, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.Conv2D(128, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.MaxPooling2D(),

        layers.Conv2D(256, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.Conv2D(256, 3, padding='same', activation='relu'),
        layers.BatchNormalization(),
        layers.MaxPooling2D(),

        layers.GlobalAveragePooling2D(),
        layers.Dropout(0.5),
        # 256-d penultimate layer, matching the VGG16 model, so the same
        # PCA+GMM OOD detector construction works for either.
        layers.Dense(256, activation='relu', name='features'),
        layers.Dropout(0.3),
        layers.Dense(num_classes, activation='softmax', dtype='float32'),
    ], name='rice_simple_cnn')
    return model


def build_pretrained(arch: str, num_classes: int):
    """
    Transfer-learning model with a frozen ImageNet backbone and the same
    classification head as the VGG16 model, so the head is not a confound.
    """
    if arch == 'mobilenetv2':
        from tensorflow.keras.applications import MobileNetV2 as Backbone
    elif arch == 'resnet50':
        from tensorflow.keras.applications import ResNet50 as Backbone
    else:
        raise ValueError(arch)

    base = Backbone(weights='imagenet', include_top=False,
                    input_shape=(*IMG_SIZE, 3))
    base.trainable = False

    inputs = layers.Input(shape=(*IMG_SIZE, 3))
    # The shared data pipeline emits [0,1] for every model. Convert to the
    # range THIS backbone was pre-trained on, inside the model, so the
    # pipeline stays identical across architectures while no backbone is
    # fed a distribution its frozen filters have never seen. See
    # phytoscan.ml.layers.BackbonePreprocess for why this is a fairness issue.
    x = BackbonePreprocess(mode=PREPROCESS_MODE[arch], name='preprocess')(inputs)
    x = base(x, training=False)
    x = layers.GlobalAveragePooling2D()(x)
    x = layers.Dropout(0.5)(x)
    x = layers.Dense(256, activation='relu', name='features')(x)
    x = layers.Dropout(0.3)(x)
    outputs = layers.Dense(num_classes, activation='softmax', dtype='float32')(x)

    return tf.keras.Model(inputs, outputs, name=f'rice_{arch}'), base


def build_model(arch: str, num_classes: int, strategy):
    """Build inside the distribution strategy scope (needed for multi-GPU)."""
    with strategy.scope():
        if arch == 'simple_cnn':
            model = build_simple_cnn(num_classes)
            base = None
            model.compile(optimizer=optimizers.Adam(1e-3),
                          loss='categorical_crossentropy',
                          metrics=['accuracy'])
        else:
            model, base = build_pretrained(arch, num_classes)
            model.compile(optimizer=optimizers.Adam(1e-4),
                          loss='categorical_crossentropy',
                          metrics=['accuracy'])
    print(f"  Architecture   : {arch}")
    print(f"  Total params   : {model.count_params():,}")
    return model, base


# ══════════════════════════════════════════════════════════════════════
# TRAINING
# ══════════════════════════════════════════════════════════════════════

def run_training(arch, data_dir, output_dir, batch_size,
                 epochs_phase1, epochs_phase2,
                 gpu_id, memory_limit_mb, multi_gpu):

    os.makedirs(output_dir, exist_ok=True)
    prefix = f"rice_{arch}"

    strategy = setup_gpu(gpu_id, memory_limit_mb, multi_gpu)

    validate_dataset(data_dir)
    train_gen, val_gen, test_gen = build_generators(data_dir, batch_size)
    num_classes = len(train_gen.class_indices)

    print(f"[3/5] Building model ({arch})...")
    model, base = build_model(arch, num_classes, strategy)
    index_to_id = save_class_indices(train_gen, output_dir, prefix=prefix)
    print_gpu_memory()

    cb = lambda tag: [
        callbacks.EarlyStopping(monitor='val_accuracy', patience=6,
                                restore_best_weights=True, verbose=1),
        callbacks.ReduceLROnPlateau(monitor='val_loss', factor=0.3,
                                    patience=3, min_lr=1e-7, verbose=1),
        callbacks.ModelCheckpoint(
            os.path.join(output_dir, f"{prefix}_{tag}_best.keras"),
            monitor='val_accuracy', save_best_only=True, verbose=0),
    ]

    t0 = time.time()

    # ── Phase 1 ────────────────────────────────────────────────────────
    print(f"\n[4/5] Phase 1 — {epochs_phase1} epochs")
    h1 = model.fit(train_gen, validation_data=val_gen,
                   epochs=epochs_phase1, callbacks=cb('phase1'), verbose=1)
    print_gpu_memory()

    # ── Phase 2 ────────────────────────────────────────────────────────
    # For pretrained backbones this unfreezes the top of the base at a low
    # learning rate, mirroring the VGG16 script's two-phase schedule so the
    # comparison is like for like. The from-scratch CNN has nothing frozen,
    # so phase 2 simply continues training at a reduced learning rate — it
    # gets the same total epoch budget either way.
    if base is not None:
        n_unfreeze = 30 if arch == 'mobilenetv2' else 20
        base.trainable = True
        for layer in base.layers[:-n_unfreeze]:
            layer.trainable = False

        # BatchNormalization stays frozen even inside the unfrozen block.
        # Updating BN running statistics from small fine-tuning batches is a
        # well-known way to destabilise a pretrained ResNet/MobileNet, and it
        # would penalise exactly the architectures being compared against
        # VGG16 (which has no BN layers at all) for a reason unrelated to
        # the architecture itself.
        frozen_bn = 0
        for layer in base.layers:
            if isinstance(layer, layers.BatchNormalization):
                layer.trainable = False
                frozen_bn += 1

        trainable_layers = sum(1 for l in base.layers if l.trainable)
        print(f"\n  Unfroze the top {n_unfreeze} layers of the {arch} base")
        print(f"  Kept {frozen_bn} BatchNormalization layers frozen "
              f"({trainable_layers} base layers trainable)")
    else:
        print("\n  From-scratch CNN: continuing at a lower learning rate")

    with strategy.scope():
        model.compile(optimizer=optimizers.Adam(1e-5),
                      loss='categorical_crossentropy',
                      metrics=['accuracy'])

    print(f"\n      Phase 2 — {epochs_phase2} epochs")
    h2 = model.fit(train_gen, validation_data=val_gen,
                   epochs=epochs_phase2, callbacks=cb('phase2'), verbose=1)

    train_seconds = time.time() - t0
    print_gpu_memory()

    # ── Evaluate ───────────────────────────────────────────────────────
    print("\n[5/5] Evaluating on the held-out test set...")
    test_loss, test_acc = model.evaluate(test_gen, verbose=1)
    print(f"\n  Test accuracy : {test_acc*100:.2f}%")
    print(f"  Test loss     : {test_loss:.4f}")

    # ── Curves ─────────────────────────────────────────────────────────
    acc = h1.history['accuracy'] + h2.history['accuracy']
    val = h1.history['val_accuracy'] + h2.history['val_accuracy']
    lo  = h1.history['loss'] + h2.history['loss']
    vlo = h1.history['val_loss'] + h2.history['val_loss']

    fig, ax = plt.subplots(1, 2, figsize=(13, 4.5))
    ax[0].plot(acc, label='train'); ax[0].plot(val, label='val')
    ax[0].axvline(len(h1.history['accuracy']) - 0.5, ls='--', c='gray')
    ax[0].set_title(f'{arch} — accuracy'); ax[0].set_xlabel('epoch'); ax[0].legend()
    ax[1].plot(lo, label='train'); ax[1].plot(vlo, label='val')
    ax[1].axvline(len(h1.history['loss']) - 0.5, ls='--', c='gray')
    ax[1].set_title(f'{arch} — loss'); ax[1].set_xlabel('epoch'); ax[1].legend()
    hist_path = os.path.join(output_dir, f"{prefix}_training_history.png")
    plt.tight_layout(); plt.savefig(hist_path, dpi=120); plt.close()
    print(f"  Training history → {hist_path}")

    # ── Per-class report ───────────────────────────────────────────────
    per_class = None
    if SKLEARN_AVAILABLE:
        test_gen.reset()
        probs = model.predict(test_gen, verbose=1)
        y_pred = np.argmax(probs, axis=1)
        y_true = test_gen.classes[:len(y_pred)]
        idx_to_folder = {v: k for k, v in test_gen.class_indices.items()}
        names = [idx_to_folder[i] for i in range(num_classes)]

        print("\n" + classification_report(y_true, y_pred, target_names=names,
                                           digits=4, zero_division=0))
        per_class = classification_report(y_true, y_pred, target_names=names,
                                          output_dict=True, zero_division=0)

        cm = confusion_matrix(y_true, y_pred)
        plt.figure(figsize=(9, 7))
        sns.heatmap(cm, annot=True, fmt='d', cmap='Greens',
                    xticklabels=names, yticklabels=names)
        plt.title(f'{arch} — confusion matrix')
        plt.ylabel('True'); plt.xlabel('Predicted')
        cm_path = os.path.join(output_dir, f"{prefix}_confusion_matrix.png")
        plt.tight_layout(); plt.savefig(cm_path, dpi=120); plt.close()
        print(f"  Confusion matrix → {cm_path}")

    # ── Export ─────────────────────────────────────────────────────────
    keras_path = os.path.join(output_dir, f"{prefix}.keras")
    model.save(keras_path)
    print()
    print(f"  ✅ Model saved → {keras_path}")

    metadata = {
        "crop": "rice",
        "architecture": arch,
        "transfer_learning": base is not None,
        "dataset": "loki4514/rice-leaf-diseases-detection",
        "num_classes": num_classes,
        "class_index_to_disease_id": index_to_id,
        "img_size": list(IMG_SIZE),
        "batch_size": batch_size,
        "epochs_phase1": len(h1.history['accuracy']),
        "epochs_phase2": len(h2.history['accuracy']),
        "total_params": int(model.count_params()),
        "train_seconds": round(train_seconds, 1),
        "test_accuracy_pct": round(test_acc * 100, 2),
        "test_loss": round(float(test_loss), 4),
        "per_class": per_class,
        "gpu_devices_used": [g.name for g in tf.config.list_physical_devices('GPU')],
        "model_files": {"keras": keras_path},
    }
    meta_path = os.path.join(output_dir, f"{prefix}_metadata.json")
    with open(meta_path, 'w') as f:
        json.dump(metadata, f, indent=2)
    print(f"  ✅ Metadata saved → {meta_path}")

    print("\nNext: compare every trained model head to head with")
    print("      python -m training.benchmark --data_dir " + data_dir)


def main():
    ap = argparse.ArgumentParser(
        description="Train an alternative (non-VGG16) rice disease model.")
    ap.add_argument('--arch', default='simple_cnn', choices=ARCHITECTURES,
                    help='Architecture to train (default: simple_cnn)')
    ap.add_argument('--data_dir', default='./rice_dataset',
                    help='Root folder containing train/ and test/')
    ap.add_argument('--output_dir', default='./models/weights',
                    help='Where trained artifacts are written')
    ap.add_argument('--batch_size', type=int, default=32)
    ap.add_argument('--epochs_phase1', type=int, default=10,
                    help='Phase 1 epochs (backbone frozen, if pretrained)')
    ap.add_argument('--epochs_phase2', type=int, default=20,
                    help='Phase 2 epochs (fine-tune / low LR)')
    ap.add_argument('--gpu_id', type=int, default=0)
    ap.add_argument('--multi_gpu', action='store_true')
    ap.add_argument('--memory_limit_mb', type=int, default=None)
    args = ap.parse_args()

    print("=" * 60)
    print(f"  PhytoScan — baseline training: {args.arch}")
    print("=" * 60)

    run_training(args.arch, args.data_dir, args.output_dir, args.batch_size,
                 args.epochs_phase1, args.epochs_phase2,
                 args.gpu_id, args.memory_limit_mb, args.multi_gpu)


if __name__ == '__main__':
    main()
