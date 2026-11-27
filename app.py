"""
app.py — PhytoScan Flask backend (rice / paddy only)
══════════════════════════════════════════════════════════════════════
An application factory, so the same code serves local development, tests
and production:

    python app.py                      local development server
    gunicorn -c gunicorn.conf.py wsgi:app     production (see Dockerfile)
    flask --app manage db upgrade      apply database migrations

Every setting comes from config.py (environment variables). Accounts live in
auth.py; scanning and history require a signed-in account, and every scan,
photo and heatmap belongs to the person who made it.
"""

import base64
import hashlib
import json
import logging
import os
import random
import time
import uuid

from flask import (Blueprint, Flask, current_app, jsonify, render_template, request,
                   send_file)
from flask_login import current_user, login_required
from flask_migrate import upgrade as migrate_upgrade
from flask_wtf.csrf import CSRFError
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, ProgrammingError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

import auth
import community
from config import BASE_DIR, Config
from database.db import DBHelper, seed_reference_tables
from database.models import Scan, db
from extensions import csrf, limiter, login_manager, migrate
from models.model_loader import (
    DEFAULT_MODEL, MODEL_SPECS, OODRejection, available_models, get_classifier,
    load_all_models, loaded_model_keys,
)
from storage import get_storage

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
VALID_CROPS = {"rice"}  # paddy only
MIGRATIONS_DIR = os.path.join(BASE_DIR, "migrations")
MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}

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
    if app.config["APP_ENV"] == "production" and app.config["MAIL_BACKEND"] == "console":
        logger.warning("MAIL_BACKEND=console in production: verification and reset "
                       "emails are only written to the log. Configure SMTP.")

    hops = app.config["TRUSTED_PROXIES"]
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["PHOTO_DIR"], exist_ok=True)

    db.init_app(app)
    # Batch mode lets ALTER TABLE migrations run on SQLite too.
    migrate.init_app(app, db, directory=MIGRATIONS_DIR, render_as_batch=True)
    limiter.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    app.register_blueprint(bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(community.bp)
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

    @app.errorhandler(CSRFError)
    def csrf_failed(_e):
        return jsonify({"error": "csrf_failed",
                        "message": "Your session expired. Reload the page and try again."}), 400

    @app.errorhandler(413)
    def too_large(_e):
        mb = current_app.config["MAX_UPLOAD_MB"]
        return jsonify({"error": "file_too_large",
                        "message": f"That image is over {mb} MB. Use a smaller photo."}), 413

    @app.errorhandler(429)
    def rate_limited(e):
        return jsonify({"error": "rate_limited",
                        "message": "Too many attempts in a short time. Wait a minute and try again.",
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
    """Optional opt-in latitude/longitude; anything invalid is discarded."""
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
    """Remove a temporary upload from disk; called on every exit path."""
    try:
        if filepath and os.path.exists(filepath):
            os.remove(filepath)
    except Exception as exc:
        logger.warning("Could not delete upload file %s: %s", filepath, exc)


def save_temp_upload(file) -> str:
    """Save the upload under a random name for analysis; returns its path."""
    ext = file.filename.rsplit(".", 1)[1].lower()
    tmp_path = os.path.join(current_app.config["UPLOAD_FOLDER"], f"tmp_{uuid.uuid4().hex}.{ext}")
    file.save(tmp_path)
    return tmp_path


def strip_metadata(path: str) -> None:
    """
    Re-save the image without its metadata. Phone photos often carry the
    exact GPS position they were taken at in their EXIF data, which would
    leak through a shared scan even though shared locations are rounded.
    The EXIF orientation is applied first, so the picture still shows upright.
    """
    with Image.open(path) as im:
        fmt = im.format
        im.load()
        clean = ImageOps.exif_transpose(im)
    if fmt == "JPEG":
        clean = clean.convert("RGB")
        clean.save(path, format="JPEG", quality=92, optimize=True)
    elif fmt == "WEBP":
        clean.save(path, format="WEBP", quality=92)
    else:
        clean.save(path, format=fmt or "PNG")


def keep_photo(tmp_path: str, original_name: str, user_id: int) -> int:
    """
    Move an analysed photo into storage under its owner and return the
    upload id. The same person uploading the same file again reuses the
    stored copy.
    """
    ext = original_name.rsplit(".", 1)[1].lower()
    digest = sha256_of_file(tmp_path)
    store = get_storage()

    existing = DBHelper.find_upload_by_hash(digest, user_id)
    if existing is not None and existing.photo_key and store.path_for(existing.photo_key):
        delete_upload_file(tmp_path)
        return existing.id

    strip_metadata(tmp_path)
    size_kb = round(os.path.getsize(tmp_path) / 1024, 2)
    key = store.new_key(user_id, ext)
    store.put_file(key, tmp_path)
    if existing is not None:                     # row survived, file did not
        existing.photo_key, existing.filepath = key, key
        db.session.commit()
        return existing.id
    return DBHelper.save_upload(
        sha256=digest, filename=key.rsplit("/", 1)[-1],
        original_name=secure_filename(original_name) or f"photo.{ext}",
        filepath=key, size_kb=size_kb, mime_type=MIME.get(ext, "image/jpeg"),
        user_id=user_id, photo_key=key,
    )


def keep_heatmap(data_uri: str, user_id: int):
    """Store the Grad-CAM overlay (a base64 PNG data URI); returns its key."""
    if not data_uri or not data_uri.startswith("data:image/png;base64,"):
        return None
    try:
        png = base64.b64decode(data_uri.split(",", 1)[1], validate=True)
    except (ValueError, base64.binascii.Error):
        return None
    store = get_storage()
    key = store.new_key(user_id, "png", suffix="_heatmap")
    store.put_bytes(key, png)
    return key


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


def _model_label(key: str) -> str:
    if key == "mock":
        return "Demo classifier (no trained model)"
    return MODEL_SPECS.get(key, {}).get("label", key)


def _context(user_id: int) -> dict:
    """Food-security figures and this person's detection counts."""
    food_sec = DBHelper.get_food_security("rice") or {}
    annual_loss = food_sec.get("annual_loss_pct") or 30
    avg_yield = food_sec.get("average_yield_t_ha") or 4.5
    return {
        "food_security": food_sec,
        "stats": {
            # Counts of this person's own diagnoses, not regional prevalence.
            "detections": DBHelper.get_detection_counts("rice", user_id),
            "yield_data": {
                "labels": ["Potential Yield", "Average Actual", "With Disease Loss"],
                "values": [food_sec.get("yield_potential_t_ha") or 10, avg_yield,
                           round(avg_yield * (1 - annual_loss / 100), 1)],
            },
            "annual_loss_billion": food_sec.get("annual_loss_billion_usd") or 75,
            "loss_pct": annual_loss,
        },
    }


def _disease_block(info: dict, confidence: float, affected: float, top3: list) -> dict:
    return {
        "name": info["name"], "id": info["disease_id"], "pathogen": info["pathogen"],
        "severity": info["severity"], "confidence": confidence,
        "affected_area_pct": affected, "symptoms": info["symptoms"],
        "treatment": info["treatment"], "prevention": info["prevention"],
        "color": info["color"], "top3": top3,
    }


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
    ok = db_ok and (bool(models_loaded) or current_app.config["ALLOW_MOCK"])
    return jsonify({
        "status": "ok" if ok else "unavailable",
        "database": db_ok,
        "models": models_loaded,
        "demo_classifier": current_app.config["ALLOW_MOCK"] and not models_loaded,
    }), (200 if ok else 503)


@bp.route("/analyze", methods=["POST"])
@login_required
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

    tmp = save_temp_upload(file)
    if not is_real_image(tmp):
        delete_upload_file(tmp)
        return jsonify({"error": "invalid_image",
                        "message": "That file is not a readable image."}), 400

    disease_list = DBHelper.get_all_diseases_for_crop("rice")
    if not disease_list:
        delete_upload_file(tmp)
        return jsonify({"error": "no_reference_data",
                        "message": "No disease data found in the database."}), 500

    # Classify first. Only a successful diagnosis keeps the photo and
    # writes rows, so a rejected image leaves nothing behind.
    requested_model = (request.form.get("model") or "").strip() or None
    try:
        result = classify(tmp, [{"disease_id": d["disease_id"]} for d in disease_list],
                          model_key=requested_model)
    except OODRejection as ood:
        delete_upload_file(tmp)
        return jsonify({
            "error": "ood_rejected",
            "message": ("This image doesn't look like a rice leaf. "
                        "Please upload a clear, close-up photo of a rice plant."),
            "rice_score": ood.rice_score,
            "detail": f"Image similarity score: {ood.rice_score:.0f}/100",
        }), 422
    except ModelUnavailable:
        delete_upload_file(tmp)
        logger.error("Scan refused: no model loaded and ALLOW_MOCK is off")
        return jsonify({"error": "model_unavailable",
                        "message": "Diagnosis is unavailable right now. Please try again later."}), 503
    except Exception:
        logger.exception("Classification failed")
        delete_upload_file(tmp)
        return jsonify({"error": "classification_failed",
                        "message": "The image could not be analyzed."}), 500

    disease_info = DBHelper.get_disease_info("rice", result["disease_id"])
    if not disease_info:
        # The model's class map and data/disease_db.json disagree. Serving
        # another disease's advice would be far worse than failing.
        logger.error("No disease record for predicted id %r; refusing to guess.",
                     result["disease_id"])
        delete_upload_file(tmp)
        return jsonify({
            "error": "unknown_disease_id",
            "message": ("The model predicted a class that is missing from the "
                        "disease reference database. This is a server "
                        "configuration error, not a problem with your image."),
            "disease_id": result["disease_id"],
        }), 500

    try:
        upload_id = keep_photo(tmp, file.filename, current_user.id)
        heatmap_key = keep_heatmap(result.get("gradcam_overlay"), current_user.id)
    except Exception:
        logger.exception("Could not store the photo")
        delete_upload_file(tmp)
        return jsonify({"error": "storage_failed", "message": "The photo could not be saved."}), 500

    latitude, longitude = parse_coords(request.form)
    # Shared if the person asked (or set that as their default) and has a
    # confirmed email; otherwise private, with a note saying why.
    wanted = (request.form.get("visibility") or current_user.default_visibility or "private").strip()
    visibility, share_note = "private", None
    if wanted == "public":
        if current_user.email_verified_at is not None:
            visibility = "public"
        else:
            share_note = "Saved as private: confirm your email to share scans."
    scan_id = DBHelper.save_scan(upload_id, "rice", result, disease_info,
                                 latitude=latitude, longitude=longitude,
                                 user_id=current_user.id, heatmap_key=heatmap_key,
                                 visibility=visibility)

    return jsonify({
        "scan_id": scan_id,
        "crop": "rice",
        "disease": _disease_block(disease_info, result["confidence"],
                                  result["affected_area_pct"], result.get("top3", [])),
        "model_source": result.get("source", "mock"),
        "model_label": result.get("model_label", "Demo classifier"),
        "model_requested": requested_model,
        "ood": result.get("ood"),
        "gradcam_overlay": result.get("gradcam_overlay"),
        "photo_url": f"/scans/{scan_id}/photo",
        "heatmap_url": f"/scans/{scan_id}/heatmap" if heatmap_key else None,
        "visibility": visibility,
        "share_note": share_note,
        **_context(current_user.id),
    })


@bp.route("/history", methods=["GET"])
@login_required
def history():
    """The signed-in person's own scans, newest first."""
    raw = request.args.get("limit", "50")
    try:
        limit = int(raw)
    except ValueError:
        return jsonify({"error": "bad_request", "message": "limit must be a whole number."}), 400
    limit = max(1, min(limit, 200))
    # Your own scans keep full coordinate precision; public views (phase 2) round them.
    scans = DBHelper.get_scan_history(limit=limit, crop="rice", coord_precision=None,
                                      user_id=current_user.id)
    return jsonify({"scans": scans, "count": len(scans)})


def _viewable_scan(scan_id: int):
    """
    (scan, is_owner) if the signed-in person may see it, else (None, False).
    Owners see their own scans; everyone sees shared, unhidden ones; staff
    also see shared scans that were reported (including hidden ones), so they
    can moderate. Nobody else ever sees a private scan, staff included.
    """
    s = db.session.get(Scan, scan_id)
    if s is None:
        return None, False
    if s.user_id == current_user.id:
        return s, True
    if s.is_public:
        return s, False
    staff = current_user.is_admin or current_user.is_moderator
    if staff and s.visibility == "public" and s.reports:
        return s, False
    return None, False


@bp.route("/scans/<int:scan_id>", methods=["GET"])
@login_required
def scan_detail(scan_id: int):
    """Replay a stored result: diagnosis, advice, photo and heatmap."""
    s, owner = _viewable_scan(scan_id)
    if s is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    info = DBHelper.get_disease_info(s.crop, s.disease_id) or {
        "name": s.disease_name, "disease_id": s.disease_id, "pathogen": "", "severity": s.severity,
        "symptoms": "", "treatment": [], "prevention": [], "color": "#95a5a6"}
    has_photo = bool(s.upload and s.upload.photo_key and get_storage().path_for(s.upload.photo_key))
    has_heatmap = bool(s.heatmap_key and get_storage().path_for(s.heatmap_key))
    places = current_app.config["COORD_PRECISION"]
    return jsonify({
        "scan_id": s.id,
        "crop": s.crop,
        "scanned_at": s.scanned_at.strftime("%Y-%m-%d %H:%M:%S"),
        "is_mine": owner,
        "visibility": s.visibility,
        "hidden": s.hidden_at is not None,
        "hidden_reason": s.hidden_reason if owner or not s.is_public else None,
        "author": community.author_json(s.user),
        # Someone else's scan only ever shows the rounded location.
        "latitude": s.latitude if owner or s.latitude is None else round(s.latitude, places),
        "longitude": s.longitude if owner or s.longitude is None else round(s.longitude, places),
        "disease": _disease_block(info, s.confidence, s.affected_area,
                                  json.loads(s.top3_json or "[]")),
        "model_source": s.model_source,
        "model_label": _model_label(s.model_source),
        "ood": {"rice_score": s.rice_score} if s.rice_score is not None else None,
        "photo_url": f"/scans/{s.id}/photo" if has_photo else None,
        "heatmap_url": f"/scans/{s.id}/heatmap" if has_heatmap else None,
    })


@bp.route("/scans/<int:scan_id>", methods=["DELETE"])
@login_required
def scan_delete(scan_id: int):
    s = DBHelper.get_owned_scan(scan_id, current_user.id)
    if s is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    DBHelper.delete_scan(s, get_storage())
    return jsonify({"ok": True})


def _send_stored(key, mimetype):
    path = get_storage().path_for(key) if key else None
    if path is None:
        return jsonify({"error": "not_found", "message": "That image is no longer stored."}), 404
    resp = send_file(path, mimetype=mimetype, max_age=0)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/scans/<int:scan_id>/photo")
@login_required
def scan_photo(scan_id: int):
    s, _ = _viewable_scan(scan_id)
    if s is None or s.upload is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    return _send_stored(s.upload.photo_key, s.upload.mime_type)


@bp.route("/scans/<int:scan_id>/heatmap")
@login_required
def scan_heatmap(scan_id: int):
    s, _ = _viewable_scan(scan_id)
    if s is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    return _send_stored(s.heatmap_key, "image/png")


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
@login_required
def stats():
    return jsonify(DBHelper.get_summary_stats(current_user.id))


if __name__ == "__main__":
    application = create_app()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    print(f"PhytoScan starting on http://{host}:{port}  (APP_ENV={application.config['APP_ENV']})")
    # No reloader: it would start a second process and load every model twice.
    application.run(debug=application.config["DEBUG"], host=host, port=port, use_reloader=False)
