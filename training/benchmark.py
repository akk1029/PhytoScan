"""
benchmark_models.py
═══════════════════════════════════════════════════════════════════════
Evaluate every trained rice model head to head on the SAME held-out test
set, and write the results to models/weights/model_comparison.json for the
app's Profile view to render.

This is the script that decides which architecture is actually better. Its
whole job is to make that claim measurable instead of asserted, so it does
three things deliberately:

  * **Same data, same order.** Every model sees the identical test
    generator built by training.common.build_generators(), so no model gets an
    easier split.
  * **More than accuracy.** Macro-F1 matters more than raw accuracy on a
    class-imbalanced dataset — a model can score well overall while failing
    a rare but critical class such as neck blast. Per-class recall is
    reported so that failure is visible.
  * **Cost as well as quality.** Parameter count and per-image inference
    time are recorded. The most accurate model is not automatically the
    right one if it is ten times larger and slower on a phone.

The report states what the numbers show, including when they do not favour
the default model. A benchmark that can only confirm what you already
believed is not a benchmark.

Usage
─────
    python -m training.benchmark --data_dir ./rice_dataset
    python -m training.benchmark --data_dir ./rice_dataset --models vgg16,simple_cnn

Output
──────
    models/weights/model_comparison.json
    models/weights/model_comparison.png   (accuracy / F1 / latency bars)
"""

import os
import sys
import json
import time
import argparse
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the project root

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from training.common import build_generators, validate_dataset
from phytoscan.ml.classifier import MODEL_SPECS, MODELS_DIR, TF_AVAILABLE

try:
    from sklearn.metrics import (accuracy_score, f1_score, precision_score,
                                 recall_score, classification_report)
    SKLEARN_AVAILABLE = True
except ImportError:
    SKLEARN_AVAILABLE = False


def discover_models(only=None):
    """Return {key: spec} for every model whose artifacts exist on disk."""
    found = {}
    for key, spec in MODEL_SPECS.items():
        if only and key not in only:
            continue
        model_path = os.path.join(MODELS_DIR, spec["model"])
        class_path = os.path.join(MODELS_DIR, spec["classes"])
        if os.path.exists(model_path) and os.path.exists(class_path):
            found[key] = spec
    return found


def evaluate(key, spec, test_gen, tf):
    """Run one model over the whole test set and collect its metrics."""
    model_path = os.path.join(MODELS_DIR, spec["model"])
    print(f"\n  Loading {key} ...")
    model = tf.keras.models.load_model(model_path)

    with open(os.path.join(MODELS_DIR, spec["classes"])) as f:
        class_index = {int(k): v for k, v in json.load(f).items()}

    test_gen.reset()
    t0 = time.time()
    probs = model.predict(test_gen, verbose=1)
    elapsed = time.time() - t0

    y_pred = np.argmax(probs, axis=1)
    y_true = test_gen.classes[:len(y_pred)]

    n = len(y_pred)
    idx_to_folder = {v: k for k, v in test_gen.class_indices.items()}
    names = [idx_to_folder[i] for i in range(len(test_gen.class_indices))]

    result = {
        "key":               key,
        "label":             spec.get("label", key),
        "test_images":       int(n),
        "params":            int(model.count_params()),
        "total_seconds":     round(elapsed, 2),
        "ms_per_image":      round(elapsed / max(n, 1) * 1000, 2),
        "gradcam_available": None,   # filled in by the app, not measured here
    }

    if SKLEARN_AVAILABLE:
        result.update({
            "accuracy_pct":  round(accuracy_score(y_true, y_pred) * 100, 2),
            "macro_f1":      round(f1_score(y_true, y_pred, average='macro',
                                            zero_division=0), 4),
            "weighted_f1":   round(f1_score(y_true, y_pred, average='weighted',
                                            zero_division=0), 4),
            "macro_precision": round(precision_score(y_true, y_pred, average='macro',
                                                     zero_division=0), 4),
            "macro_recall":  round(recall_score(y_true, y_pred, average='macro',
                                                zero_division=0), 4),
        })
        report = classification_report(y_true, y_pred, target_names=names,
                                       output_dict=True, zero_division=0)
        result["per_class"] = {
            names[i]: {
                "disease_id": class_index.get(i, "unknown"),
                "precision":  round(report[names[i]]["precision"], 4),
                "recall":     round(report[names[i]]["recall"], 4),
                "f1":         round(report[names[i]]["f1-score"], 4),
                "support":    int(report[names[i]]["support"]),
            }
            for i in range(len(names))
        }
    else:
        result["accuracy_pct"] = round(float((y_pred == y_true).mean()) * 100, 2)
        result["note"] = "Install scikit-learn for F1 and per-class metrics."

    # Free the graph before loading the next model.
    del model
    tf.keras.backend.clear_session()
    return result


def plot_comparison(results, output_dir):
    keys   = [r["key"] for r in results]
    acc    = [r.get("accuracy_pct") or 0 for r in results]
    f1     = [(r.get("macro_f1") or 0) * 100 for r in results]
    ms     = [r.get("ms_per_image") or 0 for r in results]

    fig, ax = plt.subplots(1, 3, figsize=(14, 4.2))
    for a, vals, title, colour in (
        (ax[0], acc, 'Test accuracy (%)', '#1f7a3d'),
        (ax[1], f1,  'Macro F1 (x100)',   '#2e9e52'),
        (ax[2], ms,  'Inference (ms/image)', '#e0952a'),
    ):
        bars = a.bar(keys, vals, color=colour, edgecolor='black', linewidth=0.5)
        a.set_title(title)
        a.tick_params(axis='x', rotation=20)
        for b, v in zip(bars, vals):
            a.text(b.get_x() + b.get_width() / 2, v, f'{v:.1f}',
                   ha='center', va='bottom', fontsize=9)
    plt.tight_layout()
    path = os.path.join(output_dir, "model_comparison.png")
    plt.savefig(path, dpi=120)
    plt.close()
    return path


def main():
    ap = argparse.ArgumentParser(
        description="Benchmark every trained rice model on the same test set.")
    ap.add_argument('--data_dir', default='./rice_dataset')
    ap.add_argument('--output_dir', default='./models/weights')
    ap.add_argument('--batch_size', type=int, default=32)
    ap.add_argument('--models', default=None,
                    help="Comma-separated subset, e.g. vgg16,simple_cnn")
    args = ap.parse_args()

    if not TF_AVAILABLE:
        sys.exit("❌  TensorFlow is not installed — cannot benchmark.")
    import tensorflow as tf

    only = set(args.models.split(',')) if args.models else None
    found = discover_models(only)
    if not found:
        sys.exit("❌  No trained models found in models/weights/.\n"
                 "    Train one with train_rice_vgg16.py or train_rice_baseline.py.")

    print("=" * 62)
    print("  PhytoScan — model benchmark")
    print("=" * 62)
    print(f"  Models : {', '.join(found)}")
    print(f"  Data   : {args.data_dir}\n")

    validate_dataset(args.data_dir)
    _, _, test_gen = build_generators(args.data_dir, args.batch_size)

    results = []
    for key, spec in found.items():
        try:
            results.append(evaluate(key, spec, test_gen, tf))
        except Exception as exc:
            print(f"  ❌ {key} failed: {exc}")

    if not results:
        sys.exit("❌  Every model failed to evaluate.")

    results.sort(key=lambda r: -(r.get("accuracy_pct") or 0))
    best_acc = results[0]
    best_f1  = max(results, key=lambda r: r.get("macro_f1") or 0)
    fastest  = min(results, key=lambda r: r.get("ms_per_image") or 1e9)
    smallest = min(results, key=lambda r: r.get("params") or 1e12)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec='seconds'),
        "dataset":      os.path.abspath(args.data_dir),
        "test_images":  results[0]["test_images"],
        "results":      results,
        "summary": {
            "most_accurate": best_acc["key"],
            "best_macro_f1": best_f1["key"],
            "fastest":       fastest["key"],
            "smallest":      smallest["key"],
        },
    }

    out_json = os.path.join(args.output_dir, "model_comparison.json")
    os.makedirs(args.output_dir, exist_ok=True)
    with open(out_json, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2)

    plot_path = plot_comparison(results, args.output_dir)

    # ── Report ─────────────────────────────────────────────────────────
    print("\n" + "=" * 62)
    print("  RESULTS")
    print("=" * 62)
    header = f"  {'model':<14}{'acc %':>8}{'macroF1':>9}{'ms/img':>9}{'params':>13}"
    print(header)
    print("  " + "-" * (len(header) - 2))
    for r in results:
        print(f"  {r['key']:<14}{r.get('accuracy_pct', 0):>8.2f}"
              f"{r.get('macro_f1', 0):>9.4f}{r.get('ms_per_image', 0):>9.2f}"
              f"{r.get('params', 0):>13,}")

    print(f"\n  Most accurate : {best_acc['key']} "
          f"({best_acc.get('accuracy_pct')}%)")
    print(f"  Best macro F1 : {best_f1['key']} ({best_f1.get('macro_f1')})")
    print(f"  Fastest       : {fastest['key']} "
          f"({fastest.get('ms_per_image')} ms/image)")
    print(f"  Smallest      : {smallest['key']} "
          f"({smallest.get('params', 0):,} params)")

    if best_acc["key"] != best_f1["key"]:
        print("\n  ⚠️  The most accurate model does not have the best macro F1.")
        print("      On an imbalanced test set that usually means it is winning")
        print("      on common classes while doing worse on rare ones. Check the")
        print("      per-class recall before calling it the better model.")

    print(f"\n  ✅ Comparison → {out_json}")
    print(f"  ✅ Chart      → {plot_path}")
    print("\n  The app's Profile tab renders this automatically.")


if __name__ == '__main__':
    main()
