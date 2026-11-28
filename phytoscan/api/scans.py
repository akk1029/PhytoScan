"""
phytoscan/api/scans.py — scanning a leaf, your history, one scan, its images, your totals.
"""

import json

from flask import Blueprint, current_app, jsonify, request, send_file
from flask_login import current_user, login_required
from sqlalchemy import func, select

from phytoscan.database import queries
from phytoscan.database.models import Scan, db
from phytoscan.extensions import limiter
from phytoscan.http import json_body, json_error
from phytoscan.services import search
from phytoscan.services.access import author_json, set_visibility, viewable_scan
from phytoscan.services.diagnosis import disease_block, model_label, run_scan
from phytoscan.services.fields import own_field
from phytoscan.services.notifications import scan_shared
from phytoscan.services.storage import get_storage


bp = Blueprint("scans", __name__)


@bp.route("/analyze", methods=["POST"])
@login_required
@limiter.limit(lambda: current_app.config["RATELIMIT_ANALYZE"])
def analyze():
    """Diagnose an uploaded leaf photo and save the result (see services.diagnosis.run_scan)."""
    return jsonify(run_scan(request.files.get("image"), request.form, current_user))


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
    try:
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        return json_error("bad_request", "offset must be a whole number.")
    f = search.parse_filters(request.args)
    q = search.apply_filters(select(Scan).where(Scan.user_id == current_user.id, Scan.crop == "rice"),
                             f, viewer_id=current_user.id, own=True)
    total = db.session.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.session.scalars(q.order_by(Scan.scanned_at.desc(), Scan.id.desc()).offset(offset).limit(limit))
    # Your own scans keep full coordinate precision; public views round them.
    scans = [queries.history_dict(s, None) for s in rows]
    return jsonify({"scans": scans, "count": len(scans), "total": total,
                    "has_more": offset + len(scans) < total})


@bp.route("/scan-filters")
@login_required
def scan_filters():
    """What the search filters can offer."""
    return jsonify({"diseases": search.diseases_for_filter(), "days": list(search.DAY_CHOICES)})


@bp.route("/scans/<int:scan_id>", methods=["GET"])
@login_required
def scan_detail(scan_id: int):
    """Replay a stored result: diagnosis, advice, photo and heatmap."""
    s, owner = viewable_scan(scan_id, current_user)
    if s is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    info = queries.get_disease_info(s.crop, s.disease_id) or {
        "name": s.disease_name, "disease_id": s.disease_id, "pathogen": "", "severity": s.severity,
        "symptoms": "", "color": "#95a5a6"}
    has_photo = bool(s.upload and s.upload.photo_key and get_storage().exists(s.upload.photo_key))
    has_heatmap = bool(s.heatmap_key and get_storage().exists(s.heatmap_key))
    places = current_app.config["COORD_PRECISION"]
    return jsonify({
        "scan_id": s.id,
        "crop": s.crop,
        "scanned_at": s.scanned_at.strftime("%Y-%m-%d %H:%M:%S"),
        "is_mine": owner,
        "visibility": s.visibility,
        "hidden": s.hidden_at is not None,
        "hidden_reason": s.hidden_reason if owner or not s.is_public else None,
        "author": author_json(s.user),
        # Someone else's scan only ever shows the rounded location.
        "latitude": s.latitude if owner or s.latitude is None else round(s.latitude, places),
        "longitude": s.longitude if owner or s.longitude is None else round(s.longitude, places),
        "disease": disease_block(info, s.confidence, s.affected_area,
                                  json.loads(s.top3_json or "[]")),
        "model_source": s.model_source,
        "model_label": model_label(s.model_source),
        "ood": {"rice_score": s.rice_score} if s.rice_score is not None else None,
        "photo_url": f"/scans/{s.id}/photo" if has_photo else None,
        "heatmap_url": f"/scans/{s.id}/heatmap" if has_heatmap else None,
        # The owner's private context: their field and alert follow-up.
        **({"field": {"id": s.field.id, "name": s.field.name} if s.field else None,
            "alert": {"status": s.alert_status or "open",
                      "status_at": s.alert_status_at.strftime("%Y-%m-%d %H:%M:%S") if s.alert_status_at else None,
                      "note": s.alert_note}} if owner else {}),
    })


@bp.route("/scans/<int:scan_id>", methods=["DELETE"])
@login_required
def scan_delete(scan_id: int):
    s = queries.get_owned_scan(scan_id, current_user.id)
    if s is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    queries.delete_scan(s, get_storage())
    return jsonify({"ok": True})


def send_stored_image(key, mimetype):
    stream = get_storage().open(key) if key else None
    if stream is None:
        return jsonify({"error": "not_found", "message": "That image is no longer stored."}), 404
    resp = send_file(stream, mimetype=mimetype, max_age=0)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/scans/<int:scan_id>/photo")
@login_required
def scan_photo(scan_id: int):
    s, _ = viewable_scan(scan_id, current_user)
    if s is None or s.upload is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    return send_stored_image(s.upload.photo_key, s.upload.mime_type)


@bp.route("/scans/<int:scan_id>/heatmap")
@login_required
def scan_heatmap(scan_id: int):
    s, _ = viewable_scan(scan_id, current_user)
    if s is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    return send_stored_image(s.heatmap_key, "image/png")


@bp.route("/stats", methods=["GET"])
@login_required
def stats():
    return jsonify(queries.get_summary_stats(current_user.id))


@bp.route("/scans/<int:scan_id>", methods=["PATCH"])
@login_required
def update_scan(scan_id: int):
    s = db.session.get(Scan, scan_id)
    if s is None or s.user_id != current_user.id:
        return json_error("not_found", "That scan does not exist.", 404)
    was_public = s.is_public
    if "visibility" in json_body():
        set_visibility(s, str(json_body()["visibility"]), current_user)
    if "field_id" in json_body():
        fid = json_body()["field_id"]
        f = own_field(fid, current_user.id) if fid not in (None, "") else None
        if fid not in (None, "") and f is None:
            return json_error("not_found", "That field does not exist.", 404)
        s.field_id = f.id if f else None
    db.session.commit()
    if s.is_public and not was_public:
        scan_shared(s)
        db.session.commit()
    return jsonify({"scan_id": s.id, "visibility": s.visibility,
                    "hidden": s.hidden_at is not None,
                    "field": {"id": s.field.id, "name": s.field.name} if s.field else None})
