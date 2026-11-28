"""
phytoscan/api/community.py — the shared feed and map, reports, and moderation.
"""

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import func, select

from phytoscan.database.models import Report, REPORT_REASONS, Scan, db, utcnow
from phytoscan.extensions import limiter
from phytoscan.formatting import timestamp
from phytoscan.http import json_body, json_error, staff_only
from phytoscan.services import search
from phytoscan.services.access import author_json, blocked_ids, card_json, public_scans
from phytoscan.services.geo import round_shared
from phytoscan.services.notes import note_json, public_note_counts
from phytoscan.services.notifications import scan_hidden


bp = Blueprint("community", __name__)


@bp.route("/feed")
@login_required
def feed():
    """Shared scans, newest first. Page with ?before=<scan_id of the last card>."""
    try:
        limit = max(1, min(int(request.args.get("limit", 20)), 50))
        before = int(request.args["before"]) if request.args.get("before") else None
    except ValueError:
        return json_error("bad_request", "limit and before must be whole numbers.")
    filters = search.parse_filters(request.args)
    q = search.apply_filters(public_scans(), filters, viewer_id=current_user.id, own=False)
    q = q.order_by(Scan.shared_at.desc(), Scan.id.desc())
    blocked = blocked_ids(current_user.id)
    if blocked:
        q = q.where(Scan.user_id.not_in(blocked))
    if before is not None:
        anchor = db.session.get(Scan, before)
        if anchor is not None and anchor.shared_at is not None:
            q = q.where((Scan.shared_at < anchor.shared_at) |
                        ((Scan.shared_at == anchor.shared_at) & (Scan.id < anchor.id)))
    rows = list(db.session.scalars(q.limit(limit + 1)))[:limit + 1]
    counts = public_note_counts([s.id for s in rows[:limit]])
    items = [card_json(s, current_user.id, counts.get(s.id, 0)) for s in rows[:limit]]
    return jsonify({"items": items, "has_more": len(rows) > limit})


@bp.route("/map/points")
@login_required
def map_points():
    """Your located scans (exact) and everyone's shared located scans (rounded)."""
    def point(s, exact):
        return {"scan_id": s.id, "disease_name": s.disease_name, "severity": s.severity,
                "confidence": s.confidence, "scanned_at": timestamp(s.scanned_at),
                "latitude": s.latitude if exact else round_shared(s.latitude),
                "longitude": s.longitude if exact else round_shared(s.longitude),
                "author": author_json(s.user)}
    located = (Scan.latitude.is_not(None), Scan.longitude.is_not(None))
    mine = db.session.scalars(select(Scan).where(Scan.user_id == current_user.id, *located)
                              .order_by(Scan.scanned_at.desc()).limit(500))
    blocked = blocked_ids(current_user.id) or {-1}
    others = db.session.scalars(public_scans().where(Scan.user_id != current_user.id,
                                                      Scan.user_id.not_in(blocked), *located)
                                .order_by(Scan.shared_at.desc()).limit(1000))
    fields = [{"id": f.id, "name": f.name, "latitude": f.latitude, "longitude": f.longitude,
               "alert_radius_km": f.alert_radius_km, "alerts_on": f.alerts_on}
              for f in current_user.fields if f.latitude is not None]
    return jsonify({"mine": [point(s, True) for s in mine],
                    "community": [point(s, False) for s in others],
                    "fields": fields})


@bp.route("/report-reasons")
def report_reasons():
    return jsonify({"reasons": REPORT_REASONS})


@bp.route("/scans/<int:scan_id>/report", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def report_scan(scan_id: int):
    s = db.session.get(Scan, scan_id)
    if s is None or not s.is_public or s.user_id == current_user.id:
        return json_error("not_found", "That shared scan does not exist.", 404)
    d = json_body()
    reason = str(d.get("reason", ""))
    if reason not in REPORT_REASONS:
        return json_error("invalid_reason", "Choose one of the listed reasons.")
    exists = db.session.scalar(select(Report).where(
        Report.scan_id == s.id, Report.note_id.is_(None), Report.reporter_id == current_user.id))
    if exists:
        return jsonify({"ok": True, "already_reported": True})
    db.session.add(Report(scan_id=s.id, reporter_id=current_user.id, reason=reason,
                          details=str(d.get("details", "")).strip()[:1000] or None))
    db.session.flush()
    open_reports = db.session.scalar(select(func.count()).select_from(Report).where(
        Report.scan_id == s.id, Report.note_id.is_(None), Report.resolved_at.is_(None)))
    if open_reports >= current_app.config["AUTO_HIDE_REPORTS"] and s.hidden_at is None:
        s.hidden_at = utcnow()
        s.hidden_reason = "Hidden after several reports, waiting for a moderator."
        scan_hidden(s, s.hidden_reason)
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/moderation/reports")
@login_required
def moderation_queue():
    denied = staff_only()
    if denied:
        return denied
    open_reports = db.session.scalars(
        select(Report).where(Report.resolved_at.is_(None)).order_by(Report.created_at))
    groups = {}                                   # (scan_id, note_id) -> [reports], oldest first
    for r in open_reports:
        groups.setdefault((r.scan_id, r.note_id), []).append(r)
    out = []
    for (scan_id, note_id), reports in groups.items():
        s = reports[0].scan
        item = {
            "type": "note" if note_id else "scan",
            "scan": card_json(s, current_user.id),
            "hidden": (reports[0].note.hidden_at if note_id else s.hidden_at) is not None,
            "reports": [{"reason": REPORT_REASONS.get(r.reason, r.reason),
                         "details": r.details, "created_at": timestamp(r.created_at)} for r in reports],
        }
        if note_id:
            item["note"] = note_json(reports[0].note, current_user)
        # Kept for clients that read the scan card fields at the top level.
        item.update({k: v for k, v in item["scan"].items() if k not in item})
        out.append(item)
    return jsonify({"items": out})


@bp.route("/moderation/scans/<int:scan_id>", methods=["POST"])
@login_required
def moderate_scan(scan_id: int):
    denied = staff_only()
    if denied:
        return denied
    s = db.session.get(Scan, scan_id)
    if s is None:
        return json_error("not_found", "That scan does not exist.", 404)
    action = str(json_body().get("action", ""))
    if action == "hide":
        newly = s.hidden_at is None
        s.hidden_at = s.hidden_at or utcnow()
        s.hidden_reason = str(json_body().get("note", "")).strip()[:255] or "Hidden by a moderator."
        resolution = "hidden"
        if newly:
            scan_hidden(s, s.hidden_reason)
    elif action == "keep":
        s.hidden_at, s.hidden_reason = None, None
        resolution = "kept"
    else:
        return json_error("invalid_action", "Action must be hide or keep.")
    for r in s.reports:
        if r.resolved_at is None and r.note_id is None:      # note reports are decided separately
            r.resolved_at, r.resolution = utcnow(), resolution
    db.session.commit()
    return jsonify({"ok": True, "hidden": s.hidden_at is not None})
