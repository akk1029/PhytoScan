"""
app.py — PhytoScan Flask backend (rice / paddy only)
══════════════════════════════════════════════════════════════════════
An application factory, so the same code serves local development, tests
and production:

    python app.py                      local development server
    gunicorn -c gunicorn.conf.py wsgi:app     production (see Dockerfile)
    flask --app manage db upgrade      apply database migrations

Every setting comes from config.py (environment variables).
"""

import hashlib
import json
import logging
import os
import random
import time
import uuid

from flask import Blueprint, Flask, current_app, jsonify, render_template, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate, upgrade as migrate_upgrade
from PIL import Image, UnidentifiedImageError
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, ProgrammingError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from config import BASE_DIR, Config
from database.db import DBHelper, seed_reference_tables
from database.models import db
from models.model_loader import (
    DEFAULT_MODEL, OODRejection, available_models, get_classifier,
    load_all_models, loaded_model_keys,
)

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
VALID_CROPS = {"rice"}  # paddy only
MIGRATIONS_DIR = os.path.join(BASE_DIR, "migrations")

migrate = Migrate()
limiter = Limiter(key_func=get_remote_address)
bp = Blueprint("main", __name__)


class ModelUnavailable(Exception):
    """No trained model is loaded and the demo classifier is switched off."""


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    """Foreign keys and WAL for SQLite; a no-op on PostgreSQL."""
    if type(dbapi_conn).__module__.startswith("sqlite3"):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA journal_mode = WAL")
        cur.close()


# ══════════════════════════════════════════════════════════════════════
# Application factory
# ══════════════════════════════════════════════════════════════════════

def create_app(overrides: dict = None, load_models: bool = True) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)

    logging.basicConfig(
        level=app.config["LOG_LEVEL"],
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    if app.config["APP_ENV"] == "production" and \
            app.config["SECRET_KEY"] in ("", "dev-only-insecure-key"):
        raise RuntimeError("SECRET_KEY must be set when APP_ENV=production")

    hops = app.config["TRUSTED_PROXIES"]
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    # Batch mode lets future ALTER TABLE migrations run on SQLite too.
    migrate.init_app(app, db, directory=MIGRATIONS_DIR, render_as_batch=True)
    limiter.init_app(app)
    app.register_blueprint(bp)
    _register_error_handlers(app)

    with app.app_context():
        if app.config["AUTO_MIGRATE"]:
            migrate_upgrade(directory=MIGRATIONS_DIR)
        try:
            seed_reference_tables()
        except (OperationalError, ProgrammingError):
            db.session.rollback()
            logger.error("Database tables are missing. Run: flask --app manage db upgrade")

    if load_models:
        load_all_models(app.config["ENABLED_MODELS"])
    return app


def _register_error_handlers(app: Flask) -> None:
    """Every error leaves the server as JSON, never as an HTML error page."""

    @app.errorhandler(413)
    def too_large(_e):
        mb = current_app.config["MAX_UPLOAD_MB"]
        return jsonify({"error": "file_too_large",
                        "message": f"That image is over {mb} MB. Use a smaller photo."}), 413

    @app.errorhandler(429)
    def rate_limited(e):
        return jsonify({"error": "rate_limited",
                        "message": "Too many scans in a short time. Wait a minute and try again.",
                        "limit": str(getattr(e, "description", ""))}), 429

    @app.errorhandler(HTTPException)
    def http_error(e):
        return jsonify({"error": (e.name or "error").lower().replace(" ", "_"),
                        "message": e.description}), e.code

    @app.errorhandler(Exception)
    def unhandled(e):
        logger.exception("Unhandled error")
        return jsonify({"error": "server_error",
                        "message": "Something went wrong on the server."}), 500


# ══════════════════════════════════════════════════════════════════════
# Upload helpers
# ══════════════════════════════════════════════════════════════════════

def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def sha256_of_file(filepath: str) -> str:
    """Read in 64KB blocks to avoid memory spikes on large uploads."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_real_image(filepath: str) -> bool:
    """The extension says image; check the bytes agree before going further."""
    try:
        with Image.open(filepath) as im:
            im.verify()
        return True
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        return False


def parse_coords(form) -> tuple:
    """
    Read the optional latitude/longitude the client may attach to a scan.
    Location is opt-in; anything missing, malformed, or out of WGS84 range
    is discarded rather than stored.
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
    """Remove the uploaded image from disk; called on every exit path."""
    try:
        if filepath and os.path.exists(filepath):
            os.remove(filepath)
            logger.info("Auto-deleted upload: %s", filepath)
    except Exception as exc:
        logger.warning("Could not delete upload file %s: %s", filepath, exc)


def save_temp_upload(file) -> str:
    """Save the upload under a random name; returns its path."""
    ext = file.filename.rsplit(".", 1)[1].lower()
    tmp_path = os.path.join(current_app.config["UPLOAD_FOLDER"], f"tmp_{uuid.uuid4().hex}.{ext}")
    file.save(tmp_path)
    return tmp_path


def register_upload(tmp_path: str, original_name: str) -> tuple:
    """
    Give a validated temp file its final name and its uploads row.
    A file seen before (same SHA-256) reuses the existing row.
    Returns (upload_id, final_path, created_new_row).
    """
    ext = original_name.rsplit(".", 1)[1].lower()
    digest = sha256_of_file(tmp_path)
    size_kb = os.path.getsize(tmp_path) / 1024

    final_name = f"{digest[:16]}_{secure_filename(original_name)}"
    final_path = os.path.join(current_app.config["UPLOAD_FOLDER"], final_name)
    if os.path.exists(final_path):
        os.remove(final_path)
    os.rename(tmp_path, final_path)

    existing = DBHelper.find_upload_by_hash(digest)
    if existing:
        logger.info("Known hash, reusing upload row: %s", digest[:12])
        return existing["id"], final_path, False

    mime_map = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
    upload_id = DBHelper.save_upload(
        sha256=digest, filename=final_name, original_name=original_name,
        filepath=final_path, size_kb=round(size_kb, 2),
        mime_type=mime_map.get(ext, "image/jpeg"),
    )
    return upload_id, final_path, True


def discard_upload(upload_id: int, filepath: str, created: bool) -> None:
    """
    Undo an upload whose scan never happened (rejected or failed), so the
    uploads table only holds files that produced a scan.
    """
    delete_upload_file(filepath)
    if created:
        DBHelper.delete_upload_if_unused(upload_id)


# ══════════════════════════════════════════════════════════════════════
# Classification
# ══════════════════════════════════════════════════════════════════════

def mock_classify(disease_list: list) -> dict:
    """
    RANDOM diagnosis for local development without weights. Only reachable
    when ALLOW_MOCK is on, which config.py forbids in production.
    """
    time.sleep(1.0)
    disease = random.choice(disease_list)
    confidence = random.uniform(60, 92)
    affected = 0.0 if disease["disease_id"] == "healthy" else random.uniform(10, 75)
    return {
        "disease_id": disease["disease_id"],
        "confidence": round(confidence, 1),
        "affected_area_pct": round(affected, 1),
        "top3": [{"disease_id": disease["disease_id"], "confidence": round(confidence, 1)}],
        "ood": None,
        "gradcam_overlay": None,
        "source": "mock",
        "model_key": "mock",
        "model_label": "Demo classifier (no trained model)",
    }


def classify(image_path: str, disease_list: list, model_key: str = None) -> dict:
    """
    Run the full pipeline (OOD gate, classification, Grad-CAM) with the
    requested model. May raise OODRejection or ModelUnavailable.
    """
    classifier = get_classifier(model_key)
    if classifier is not None:
        result = classifier.predict(image_path)
        result["source"] = result.get("model_key", "unknown")
        return result
    if current_app.config["ALLOW_MOCK"]:
        return mock_classify(disease_list)
    raise ModelUnavailable()


def _read_json_artifact(name: str):
    """Read a small JSON artifact from models/weights/, or None if absent."""
    path = os.path.join(BASE_DIR, "models", "weights", name)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ══════════════════════════════════════════════════════════════════════
# Routes
# ══════════════════════════════════════════════════════════════════════

@bp.route("/")
def index():
    return render_template("index.html")


@bp.route("/healthz")
@limiter.exempt
def healthz():
    """Readiness for hosting platforms: database reachable and a model to serve."""
    try:
        db.session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    models_loaded = loaded_model_keys()
    can_diagnose = bool(models_loaded) or current_app.config["ALLOW_MOCK"]
    ok = db_ok and can_diagnose
    return jsonify({
        "status": "ok" if ok else "unavailable",
        "database": db_ok,
        "models": models_loaded,
        "demo_classifier": current_app.config["ALLOW_MOCK"] and not models_loaded,
    }), (200 if ok else 503)


@bp.route("/analyze", methods=["POST"])
@limiter.limit(lambda: current_app.config["RATELIMIT_ANALYZE"])
def analyze():
    if "image" not in request.files:
        return jsonify({"error": "no_image", "message": "No image uploaded."}), 400

    file = request.files["image"]
    crop = request.form.get("crop", "rice").lower().strip()

    if not file or file.filename == "":
        return jsonify({"error": "no_image", "message": "No file selected."}), 400
    if crop not in VALID_CROPS:
        return jsonify({"error": "unsupported_crop", "message": "Only rice is supported."}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": "invalid_file_type",
                        "message": "Use a JPG, PNG or WEBP image."}), 400

    filepath = save_temp_upload(file)
    if not is_real_image(filepath):
        delete_upload_file(filepath)
        return jsonify({"error": "invalid_image",
                        "message": "That file is not a readable image."}), 400

    try:
        upload_id, filepath, created = register_upload(filepath, file.filename)
    except Exception:
        logger.exception("Upload failed")
        delete_upload_file(filepath)
        return jsonify({"error": "upload_failed", "message": "The upload could not be saved."}), 500

    disease_list = DBHelper.get_all_diseases_for_crop("rice")
    if not disease_list:
        discard_upload(upload_id, filepath, created)
        return jsonify({"error": "no_reference_data",
                        "message": "No disease data found in the database."}), 500
    simple_list = [{"disease_id": d["disease_id"]} for d in disease_list]

    # OOD rejection is caught before any scan record is written.
    requested_model = (request.form.get("model") or "").strip() or None
    try:
        result = classify(filepath, simple_list, model_key=requested_model)
    except OODRejection as ood:
        discard_upload(upload_id, filepath, created)
        return jsonify({
            "error": "ood_rejected",
            "message": ("This image doesn't look like a rice leaf. "
                        "Please upload a clear, close-up photo of a rice plant."),
            "rice_score": ood.rice_score,
            "detail": f"Image similarity score: {ood.rice_score:.0f}/100",
        }), 422
    except ModelUnavailable:
        discard_upload(upload_id, filepath, created)
        logger.error("Scan refused: no model loaded and ALLOW_MOCK is off")
        return jsonify({"error": "model_unavailable",
                        "message": "Diagnosis is unavailable right now. Please try again later."}), 503
    except Exception:
        logger.exception("Classification failed")
        discard_upload(upload_id, filepath, created)
        return jsonify({"error": "classification_failed",
                        "message": "The image could not be analyzed."}), 500

    disease_info = DBHelper.get_disease_info("rice", result["disease_id"])
    if not disease_info:
        # The model's class map and data/disease_db.json disagree. Serving
        # another disease's advice would be far worse than failing.
        logger.error("No disease record for predicted id %r; refusing to guess.",
                     result["disease_id"])
        discard_upload(upload_id, filepath, created)
        return jsonify({
            "error": "unknown_disease_id",
            "message": ("The model predicted a class that is missing from the "
                        "disease reference database. This is a server "
                        "configuration error, not a problem with your image."),
            "disease_id": result["disease_id"],
        }), 500

    latitude, longitude = parse_coords(request.form)
    scan_id = DBHelper.save_scan(upload_id, "rice", result, disease_info,
                                 latitude=latitude, longitude=longitude)

    # Zero-footprint storage, for now: the photo is deleted as soon as the
    # diagnosis exists. Keeping photos arrives with accounts (phase 1),
    # because a stored photo needs an owner and access control.
    delete_upload_file(filepath)

    food_sec = DBHelper.get_food_security("rice") or {}
    # Detection COUNTS from this instance's history, not regional prevalence.
    detections = DBHelper.get_detection_counts("rice")

    annual_loss = food_sec.get("annual_loss_pct") or 30
    avg_yield = food_sec.get("average_yield_t_ha") or 4.5
    yield_data = {
        "labels": ["Potential Yield", "Average Actual", "With Disease Loss"],
        "values": [
            food_sec.get("yield_potential_t_ha") or 10,
            avg_yield,
            round(avg_yield * (1 - annual_loss / 100), 1),
        ],
    }

    return jsonify({
        "scan_id": scan_id,
        "crop": "rice",
        "disease": {
            "name": disease_info["name"],
            "id": disease_info["disease_id"],
            "pathogen": disease_info["pathogen"],
            "severity": disease_info["severity"],
            "confidence": result["confidence"],
            "affected_area_pct": result["affected_area_pct"],
            "symptoms": disease_info["symptoms"],
            "treatment": disease_info["treatment"],
            "prevention": disease_info["prevention"],
            "color": disease_info["color"],
            "top3": result.get("top3", []),
        },
        "model_source": result.get("source", "mock"),
        "model_label": result.get("model_label", "Demo classifier"),
        "model_requested": requested_model,
        "ood": result.get("ood"),
        "gradcam_overlay": result.get("gradcam_overlay"),
        "food_security": food_sec,
        "stats": {
            "detections": detections,
            "yield_data": yield_data,
            "annual_loss_billion": food_sec.get("annual_loss_billion_usd") or 75,
            "loss_pct": annual_loss,
        },
    })


@bp.route("/history", methods=["GET"])
def history():
    """Recent scans, scrubbed of file identity, coordinates rounded."""
    raw = request.args.get("limit", "50")
    try:
        limit = int(raw)
    except ValueError:
        return jsonify({"error": "bad_request", "message": "limit must be a whole number."}), 400
    limit = max(1, min(limit, 200))
    scans = DBHelper.get_scan_history(
        limit=limit, crop="rice", coord_precision=current_app.config["COORD_PRECISION"])
    return jsonify({"scans": scans, "count": len(scans)})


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
    data = _read_json_artifact("model_comparison.json")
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
        "metadata": _read_json_artifact("rice_metadata.json"),
        "ood_config": _read_json_artifact("rice_ood_config.json"),
        "models": available_models(),
    })


@bp.route("/stats", methods=["GET"])
def stats():
    return jsonify(DBHelper.get_summary_stats())


if __name__ == "__main__":
    application = create_app()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    print(f"PhytoScan starting on http://{host}:{port}  (APP_ENV={application.config['APP_ENV']})")
    # No reloader: it would start a second process and load every model twice.
    application.run(debug=application.config["DEBUG"], host=host, port=port, use_reloader=False)
