"""
phytoscan/services/diagnosis.py — from an uploaded leaf photo to a saved scan.

classify() asks the trained model (or, in development only, the demo
classifier). run_scan() is the whole journey: check the file, classify,
keep the photo and heatmap, save the scan, and tell neighbours if shared.
"""

import base64
import logging
import os
import random
import time

from flask import current_app
from werkzeug.utils import secure_filename

from phytoscan.database import queries
from phytoscan.database.models import Scan, db
from phytoscan.errors import ApiError
from phytoscan.ml.classifier import MODEL_SPECS, OODRejection, get_classifier
from phytoscan.services.fields import own_field
from phytoscan.services.images import (MIME, allowed_file, delete_upload_file, is_real_image,
    save_temp_upload, sha256_of_file, strip_metadata)
from phytoscan.services.notifications import scan_shared
from phytoscan.services.outbreaks import record_found
from phytoscan.services.storage import get_storage


logger = logging.getLogger(__name__)


VALID_CROPS = {"rice"}  # paddy only


class ModelUnavailable(Exception):
    """No trained model is loaded and the demo classifier is switched off."""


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


def keep_photo(tmp_path: str, original_name: str, user_id: int) -> int:
    """
    Move an analysed photo into storage under its owner and return the
    upload id. The same person uploading the same file again reuses the
    stored copy.
    """
    ext = original_name.rsplit(".", 1)[1].lower()
    digest = sha256_of_file(tmp_path)
    store = get_storage()

    existing = queries.find_upload_by_hash(digest, user_id)
    if existing is not None and existing.photo_key and store.exists(existing.photo_key):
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
    return queries.save_upload(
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


def model_label(key: str) -> str:
    if key == "mock":
        return "Demo classifier (no trained model)"
    return MODEL_SPECS.get(key, {}).get("label", key)


def food_context(user_id: int) -> dict:
    """Food-security figures and this person's detection counts."""
    food_sec = queries.get_food_security("rice") or {}
    annual_loss = food_sec.get("annual_loss_pct") or 30
    return {
        "food_security": food_sec,
        "stats": {
            # Counts of this person's own diagnoses, not regional prevalence.
            "detections": queries.get_detection_counts("rice", user_id),
            "annual_loss_billion": food_sec.get("annual_loss_billion_usd") or 75,
            "loss_pct": annual_loss,
        },
    }


def disease_block(info: dict, confidence: float, affected: float, top3: list) -> dict:
    # What to do comes from GET /scans/<id>/advice, which quotes its sources.
    return {
        "name": info["name"], "id": info["disease_id"], "pathogen": info["pathogen"],
        "severity": info["severity"], "confidence": confidence,
        "affected_area_pct": affected, "symptoms": info["symptoms"],
        "color": info["color"], "top3": top3,
    }


# ── The whole journey: photo in, saved scan out ──────────────────────

def run_scan(upload, form, user) -> dict:
    """Check the photo, classify it, keep it, save the scan; the /analyze response.

    Classification comes first, so a rejected photo leaves nothing behind.
    Any failure raises ApiError and removes the temporary file.
    """
    tmp = _accept_upload(upload, form)
    try:
        diseases = _reference_diseases()
        requested_model = (form.get("model") or "").strip() or None
        result = _classify_or_explain(tmp, diseases, requested_model)
        disease_info = _disease_record(result["disease_id"])
        upload_id, heatmap_key = _keep_images(tmp, upload.filename, user.id, result)
    except Exception:
        delete_upload_file(tmp)
        raise
    return _save_scan(form, user, result, disease_info, upload_id, heatmap_key, requested_model)


def _accept_upload(upload, form) -> str:
    """Save the upload to a temporary file once it looks like a usable image."""
    if upload is None:
        raise ApiError("no_image", "No image uploaded.")
    if not upload.filename:
        raise ApiError("no_image", "No file selected.")
    if form.get("crop", "rice").lower().strip() not in VALID_CROPS:
        raise ApiError("unsupported_crop", "Only rice is supported.")
    if not allowed_file(upload.filename):
        raise ApiError("invalid_file_type", "Use a JPG, PNG or WEBP image.")
    tmp = save_temp_upload(upload)
    if not is_real_image(tmp):
        delete_upload_file(tmp)
        raise ApiError("invalid_image", "That file is not a readable image.")
    return tmp


def _reference_diseases() -> list:
    diseases = queries.get_all_diseases_for_crop("rice")
    if not diseases:
        raise ApiError("no_reference_data", "No disease data found in the database.", 500)
    return diseases


def _classify_or_explain(tmp: str, diseases: list, requested_model) -> dict:
    """classify(), with each way it can fail turned into a message for the person."""
    try:
        return classify(tmp, [{"disease_id": d["disease_id"]} for d in diseases], model_key=requested_model)
    except OODRejection as ood:
        raise ApiError("ood_rejected", "This image doesn't look like a rice leaf. "
                                       "Please upload a clear, close-up photo of a rice plant.", 422,
                       rice_score=ood.rice_score, detail=f"Image similarity score: {ood.rice_score:.0f}/100")
    except ModelUnavailable:
        logger.error("Scan refused: no model loaded and ALLOW_MOCK is off")
        raise ApiError("model_unavailable", "Diagnosis is unavailable right now. Please try again later.", 503)
    except Exception:
        logger.exception("Classification failed")
        raise ApiError("classification_failed", "The image could not be analyzed.", 500)


def _disease_record(disease_id: str) -> dict:
    """The reference record for the predicted class. Guessing another disease's advice would be worse
    than failing, so a model/reference mismatch is a server error."""
    info = queries.get_disease_info("rice", disease_id)
    if not info:
        logger.error("No disease record for predicted id %r; refusing to guess.", disease_id)
        raise ApiError("unknown_disease_id", "The model predicted a class that is missing from the disease "
                       "reference database. This is a server configuration error, not a problem with your "
                       "image.", 500, disease_id=disease_id)
    return info


def _keep_images(tmp: str, original_name: str, user_id: int, result: dict):
    try:
        return keep_photo(tmp, original_name, user_id), keep_heatmap(result.get("gradcam_overlay"), user_id)
    except Exception:
        logger.exception("Could not store the photo")
        raise ApiError("storage_failed", "The photo could not be saved.", 500)


def _choose_visibility(form, user):
    """Shared if asked for (or the person's default) and their email is confirmed; else private, saying why."""
    wanted = (form.get("visibility") or user.default_visibility or "private").strip()
    if wanted != "public":
        return "private", None
    if user.email_verified_at is None:
        return "private", "Saved as private: confirm your email to share scans."
    return "public", None


def _save_scan(form, user, result, disease_info, upload_id, heatmap_key, requested_model) -> dict:
    latitude, longitude = parse_coords(form)
    field = own_field(form.get("field_id"), user.id) if form.get("field_id") else None
    visibility, share_note = _choose_visibility(form, user)
    scan_id = queries.save_scan(upload_id, "rice", result, disease_info, latitude=latitude, longitude=longitude,
                                user_id=user.id, heatmap_key=heatmap_key, visibility=visibility,
                                field_id=field.id if field else None)
    saved = db.session.get(Scan, scan_id)
    found = record_found(saved) if field else False
    if visibility == "public":
        scan_shared(saved)
    db.session.commit()
    return {
        "scan_id": scan_id,
        "crop": "rice",
        "disease": disease_block(disease_info, result["confidence"], result["affected_area_pct"],
                                 result.get("top3", [])),
        "model_source": result.get("source", "mock"),
        "model_label": result.get("model_label", "Demo classifier"),
        "model_requested": requested_model,
        "ood": result.get("ood"),
        "gradcam_overlay": result.get("gradcam_overlay"),
        "photo_url": f"/scans/{scan_id}/photo",
        "heatmap_url": f"/scans/{scan_id}/heatmap" if heatmap_key else None,
        "visibility": visibility,
        "share_note": share_note,
        "field": {"id": field.id, "name": field.name} if field else None,
        "found_nearby_outbreak": found,
        **food_context(user.id),
    }
