"""
phytoscan/api/model_info.py — which models are loaded, and how they compare.
"""

import json
import os

from flask import Blueprint, jsonify

from phytoscan.config import PROJECT_ROOT
from phytoscan.ml.classifier import DEFAULT_MODEL, available_models, get_classifier, loaded_model_keys


bp = Blueprint("model_info", __name__)


def read_model_artifact(name: str):
    """Read a small JSON artifact from models/weights/, or None if absent."""
    path = os.path.join(PROJECT_ROOT, "models", "weights", name)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


@bp.route("/models", methods=["GET"])
def models():
    """Every trained model currently loaded, for the UI's model selector."""
    return jsonify({
        "models": available_models(),
        "default": DEFAULT_MODEL if DEFAULT_MODEL in loaded_model_keys()
                   else (loaded_model_keys() or [None])[0],
    })


@bp.route("/model-comparison", methods=["GET"])
def model_comparison():
    """Head-to-head benchmark results written by benchmark_models.py."""
    data = read_model_artifact("model_comparison.json")
    if data is None:
        return jsonify({
            "available": False,
            "message": ("No benchmark has been run yet. Train a second model "
                        "with train_rice_baseline.py, then run "
                        "benchmark_models.py to generate the comparison."),
        })
    return jsonify({"available": True, **data})


@bp.route("/model-info", methods=["GET"])
def model_info():
    """Real model vs demo, training metadata, and OOD gate configuration."""
    classifier = get_classifier()
    return jsonify({
        "loaded": classifier is not None,
        "source": classifier.key if classifier is not None else "mock",
        "ood_enabled": bool(classifier is not None and getattr(classifier, "ood", None)),
        "metadata": read_model_artifact("rice_metadata.json"),
        "ood_config": read_model_artifact("rice_ood_config.json"),
        "models": available_models(),
    })
