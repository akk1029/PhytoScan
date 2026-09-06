"""
app.py — PhytoScan Flask backend (Rice / Paddy Only)
══════════════════════════════════════════════════════════════════════
Merged version:
  - Database + security layer (SQLite, SHA-256 dedup, parameterized
    queries, auto-delete-after-analysis) — originally from the
    database-focused build.
  - Full ML pipeline (VGG16 classifier, PCA+GMM OOD detection,
    Grad-CAM explainability overlay, top-3 confidence) — originally
    from the ML-focused build.
"""

import hashlib
import json
import logging
import os
import random
import time
import uuid

from flask import Flask, jsonify, render_template, request
from werkzeug.utils import secure_filename

from database.db import DBHelper, init_db
from models.model_loader import (
    get_classifier, load_all_models, available_models,
    loaded_model_keys, DEFAULT_MODEL, OODRejection,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["UPLOAD_FOLDER"]      = "static/uploads"
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
VALID_CROPS        = {"rice"}  # paddy only

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

init_db()
load_all_models()


# ── Security helpers ────────────────────────────────────────────────────

def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def sha256_of_file(filepath: str) -> str:
    """Read in 64KB blocks to avoid memory spikes on large uploads."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_coords(form) -> tuple:
    """
    Read the optional latitude/longitude the client may attach to a scan.

    Location is strictly opt-in: the browser only sends coordinates if the
    user granted permission in the Map view. Anything missing, malformed, or
    out of WGS84 range is discarded rather than stored.
    """
    try:
        lat = float(form["latitude"])
        lng = float(form["longitude"])
    except (KeyError, TypeError, ValueError):
        return None, None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        logger.warning("Discarding out-of-range coordinates: %s, %s", lat, lng)
        return None, None
    return lat, lng


def delete_upload_file(filepath: str) -> None:
    """
    Zero-footprint storage: remove the uploaded image from disk.

    Called on every exit path out of /analyze — success, OOD rejection,
    and error — so a failed request never leaves the photo behind.
    """
    try:
        if filepath and os.path.exists(filepath):
            os.remove(filepath)
            logger.info("Auto-deleted upload: %s", filepath)
    except Exception as exc:
        logger.warning("Could not delete upload file %s: %s", filepath, exc)


def handle_upload(file) -> tuple[int, str]:
    """
    Save an uploaded file safely and register it in the uploads table.

    - Random UUID4 temp name prevents path-traversal / filename collisions.
    - SHA-256 hash gives the file a stable identity and lets duplicate
      uploads reuse the existing DB record instead of storing twice.
    - secure_filename() sanitizes the original name before it's persisted.
    """
    original_name = file.filename
    ext           = original_name.rsplit(".", 1)[1].lower()
    tmp_name      = f"tmp_{uuid.uuid4().hex}.{ext}"
    tmp_path      = os.path.join(app.config["UPLOAD_FOLDER"], tmp_name)
    file.save(tmp_path)

    digest  = sha256_of_file(tmp_path)
    size_kb = os.path.getsize(tmp_path) / 1024

    final_name = f"{digest[:16]}_{secure_filename(original_name)}"
    final_path = os.path.join(app.config["UPLOAD_FOLDER"], final_name)

    existing = DBHelper.find_upload_by_hash(digest)
    if existing:
        # Known file — reuse the DB record, just materialise this scan's copy
        if os.path.exists(final_path):
            os.remove(final_path)
        os.rename(tmp_path, final_path)
        logger.info("Known hash, fresh file saved: %s", digest[:12])
        return existing["id"], final_path

    if os.path.exists(final_path):
        os.remove(final_path)
    os.rename(tmp_path, final_path)

    mime_map = {"jpg": "image/jpeg", "jpeg": "image/jpeg",
                "png": "image/png",  "webp": "image/webp"}

    upload_id = DBHelper.save_upload(
        sha256=digest,
        filename=final_name,
        original_name=original_name,
        filepath=final_path,
        size_kb=round(size_kb, 2),
        mime_type=mime_map.get(ext, "image/jpeg"),
    )
    return upload_id, final_path


# ── Classification ──────────────────────────────────────────────────────

def mock_classify(disease_list: list) -> dict:
    """Fallback when no trained model is present — used for local dev."""
    time.sleep(1.0)
    disease    = random.choice(disease_list)
    confidence = random.uniform(60, 92)
    affected   = 0.0 if disease["disease_id"] == "healthy" else random.uniform(10, 75)
    return {
        "disease_id":        disease["disease_id"],
        "confidence":        round(confidence, 1),
        "affected_area_pct": round(affected, 1),
        "top3":              [{"disease_id": disease["disease_id"], "confidence": round(confidence, 1)}],
        "ood":               None,
        "gradcam_overlay":   None,
        "source":            "mock",
        "model_key":         "mock",
        "model_label":       "Demo classifier (no trained model)",
    }


def classify(image_path: str, disease_list: list, model_key: str = None) -> dict:
    """
    Run the full pipeline (OOD gate, classification, Grad-CAM) using the
    requested model, falling back to mock_classify() when no trained model
    is loaded at all. May raise OODRejection — the caller (/analyze) is
    responsible for catching it.

    An unknown or unavailable `model_key` resolves to the default model
    rather than failing; the response always reports which model actually
    ran, so the client can tell when it did not get what it asked for.
    """
    classifier = get_classifier(model_key)
    if classifier is not None:
        result = classifier.predict(image_path)
        result["source"] = result.get("model_key", "unknown")
        return result
    return mock_classify(disease_list)


def _read_json_artifact(name: str):
    """Read a small JSON artifact from models/weights/, or None if absent."""
    path = os.path.join(os.path.dirname(__file__), "models", "weights", name)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ── Routes ───────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/analyze", methods=["POST"])
def analyze():
    if "image" not in request.files:
        return jsonify({"error": "No image uploaded"}), 400

    file = request.files["image"]
    crop = request.form.get("crop", "rice").lower().strip()

    if not file or file.filename == "":
        return jsonify({"error": "No file selected"}), 400
    if crop not in VALID_CROPS:
        return jsonify({"error": "Only rice/paddy is supported"}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": "Invalid file type. Use JPG, PNG, or WEBP."}), 400

    try:
        upload_id, filepath = handle_upload(file)
    except Exception as exc:
        logger.exception("Upload failed")
        return jsonify({"error": f"Upload error: {exc}"}), 500

    disease_list = DBHelper.get_all_diseases_for_crop("rice")
    if not disease_list:
        return jsonify({"error": "No disease data found in database"}), 500

    simple_list = [{"disease_id": d["disease_id"]} for d in disease_list]

    # ── Run classification — OOD rejection is caught here, before any
    #    scan record is written, so rejected images never pollute history.
    requested_model = (request.form.get("model") or "").strip() or None
    try:
        result = classify(filepath, simple_list, model_key=requested_model)
    except OODRejection as ood:
        # Still clean up the rejected upload's file from disk.
        delete_upload_file(filepath)
        return jsonify({
            "error": "ood_rejected",
            "message": (
                "This image doesn't look like a rice leaf. "
                "Please upload a clear, close-up photo of a rice plant."
            ),
            "rice_score": ood.rice_score,
            "detail": f"Image similarity score: {ood.rice_score:.0f}/100",
        }), 422
    except Exception as exc:
        logger.exception("Classification failed")
        delete_upload_file(filepath)
        return jsonify({"error": f"Classification error: {exc}"}), 500

    disease_info = DBHelper.get_disease_info("rice", result["disease_id"])
    if not disease_info:
        # The model predicted a class the reference table does not contain,
        # which means the model's class map and data/disease_db.json are out
        # of sync. Do NOT fall back to an arbitrary row: serving one disease's
        # name, symptoms and treatment for another is far worse than failing.
        logger.error(
            "No disease record for predicted id %r — "
            "models/weights/rice_class_indices.json and data/disease_db.json "
            "disagree. Refusing to guess.",
            result["disease_id"],
        )
        delete_upload_file(filepath)
        return jsonify({
            "error":   "unknown_disease_id",
            "message": ("The model predicted a class that is missing from the "
                        "disease reference database. This is a server "
                        "configuration error, not a problem with your image."),
            "disease_id": result["disease_id"],
        }), 500

    latitude, longitude = parse_coords(request.form)
    scan_id = DBHelper.save_scan(
        upload_id, "rice", result, disease_info,
        latitude=latitude, longitude=longitude,
    )

    # ── Zero-footprint storage: delete the image from disk the moment
    #    inference is done. Nothing about the photo is kept beyond the
    #    scan record (hash + metadata) already in the database.
    delete_upload_file(filepath)

    food_sec = DBHelper.get_food_security("rice") or {}

    # Detection counts from this instance's own scan history. These are
    # COUNTS, not epidemiological prevalence: "Brown Spot: 2" means this
    # server has diagnosed brown spot twice, not that 2% of fields have it.
    # An empty history stays empty — the UI shows an empty state rather than
    # the randomly generated numbers this previously served as statistics.
    detections = DBHelper.get_detection_counts("rice")

    annual_loss = food_sec.get("annual_loss_pct", 30)
    avg_yield   = food_sec.get("average_yield_t_ha", 4.5)
    yield_data  = {
        "labels": ["Potential Yield", "Average Actual", "With Disease Loss"],
        "values": [
            food_sec.get("yield_potential_t_ha", 10),
            avg_yield,
            round(avg_yield * (1 - annual_loss / 100), 1),
        ],
    }

    return jsonify({
        "scan_id": scan_id,
        "crop":    "rice",
        "disease": {
            "name":              disease_info["name"],
            "id":                disease_info["disease_id"],
            "pathogen":          disease_info["pathogen"],
            "severity":          disease_info["severity"],
            "confidence":        result["confidence"],
            "affected_area_pct": result["affected_area_pct"],
            "symptoms":          disease_info["symptoms"],
            "treatment":         disease_info["treatment"],
            "prevention":        disease_info["prevention"],
            "color":             disease_info["color"],
            "top3":              result.get("top3", []),
        },
        "model_source":    result.get("source", "mock"),
        "model_label":      result.get("model_label", "Demo classifier"),
        "model_requested":  requested_model,
        "ood":             result.get("ood"),
        "gradcam_overlay": result.get("gradcam_overlay"),
        "food_security":   food_sec,
        "stats": {
            # Renamed from "prevalence": the value is a per-disease scan count
            # scoped to this instance, and the old name invited reading it as a
            # regional prevalence rate.
            "detections":          detections,
            "yield_data":          yield_data,
            "annual_loss_billion": food_sec.get("annual_loss_billion_usd", 75),
            "loss_pct":            annual_loss,
        },
    })


@app.route("/history", methods=["GET"])
def history():
    """Scan history — reads from the audit trail (scans + uploads join)."""
    limit = min(int(request.args.get("limit", 50)), 200)
    scans = DBHelper.get_scan_history(limit=limit, crop="rice")
    return jsonify({"scans": scans, "count": len(scans)})


@app.route("/models", methods=["GET"])
def models():
    """
    Every trained model currently loaded, for the UI's model selector.

    Returns an empty list when only the mock classifier is available, so
    the selector can hide itself rather than offer a choice that does not
    exist.
    """
    return jsonify({
        "models":  available_models(),
        "default": DEFAULT_MODEL if DEFAULT_MODEL in loaded_model_keys()
                   else (loaded_model_keys() or [None])[0],
    })


@app.route("/model-comparison", methods=["GET"])
def model_comparison():
    """
    Head-to-head benchmark results written by benchmark_models.py.

    Deliberately served from a file rather than computed here: a fair
    comparison runs every model over the whole held-out test set, which is
    far too slow for a request, and it must be reproducible rather than
    varying with whatever the user happened to upload.
    """
    data = _read_json_artifact("model_comparison.json")
    if data is None:
        return jsonify({
            "available": False,
            "message": ("No benchmark has been run yet. Train a second model "
                        "with train_rice_baseline.py, then run "
                        "benchmark_models.py to generate the comparison."),
        })
    return jsonify({"available": True, **data})


@app.route("/model-info", methods=["GET"])
def model_info():
    """
    What is actually running: real model vs mock, training metadata, and
    OOD gate configuration. Backs the Profile view so the numbers shown to
    the user come from the artifacts on disk rather than hardcoded copy.
    """
    classifier = get_classifier()
    return jsonify({
        "loaded":      classifier is not None,
        "source":      classifier.key if classifier is not None else "mock",
        "ood_enabled": bool(classifier is not None and getattr(classifier, "ood", None)),
        "metadata":    _read_json_artifact("rice_metadata.json"),
        "ood_config":  _read_json_artifact("rice_ood_config.json"),
        "models":      available_models(),
    })


@app.route("/stats", methods=["GET"])
def stats():
    return jsonify(DBHelper.get_summary_stats())


if __name__ == "__main__":
    print("🌾 PhytoScan (Paddy) starting on http://localhost:5000")
    app.run(debug=True, port=5000)
