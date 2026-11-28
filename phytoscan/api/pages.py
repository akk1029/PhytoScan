"""
phytoscan/api/pages.py — the app page, the privacy page, the service worker and the health check.
"""

import os

from flask import Blueprint, current_app, jsonify, render_template, send_file
from sqlalchemy import text

from phytoscan.api.google import google_sign_in_enabled
from phytoscan.config import PROJECT_ROOT
from phytoscan.database.models import db
from phytoscan.extensions import limiter
from phytoscan.ml.classifier import loaded_model_keys


bp = Blueprint("pages", __name__)


@bp.route("/")
def index():
    c = current_app.config
    client = {"tileUrl": c["MAP_TILE_URL"], "tileAttribution": c["MAP_TILE_ATTRIBUTION"],
              "google": google_sign_in_enabled()}
    return render_template("index.html", client_config=client, **privacy_context())


@bp.route("/sw.js")
def service_worker():
    """The push service worker, served from the root so it covers the whole site."""
    resp = send_file(os.path.join(PROJECT_ROOT, "static", "sw.js"), mimetype="application/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def privacy_context() -> dict:
    """What the privacy text (templates/_privacy_sections.html) needs."""
    c = current_app.config
    url = c["MAP_TILE_URL"]
    provider = "OpenStreetMap" if "openstreetmap" in url else url.split("/")[2].split("{")[-1].lstrip("}.")
    return {"tile_provider": provider, "google_enabled": google_sign_in_enabled(),
            "contact_email": c.get("CONTACT_EMAIL")}


@bp.route("/privacy")
def privacy():
    return render_template("privacy.html", **privacy_context())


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


def asset_url(path: str) -> str:
    """A static file's URL with its modification time, so browsers fetch new code after an update."""
    full = os.path.join(PROJECT_ROOT, "static", path)
    version = int(os.path.getmtime(full)) if os.path.exists(full) else 0
    return f"/static/{path}?v={version}"
