"""
phytoscan/api/alerts.py — the Alerts tab, following up your results, checking nearby outbreaks.
"""

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import func, select

from phytoscan.database.models import ALERT_STATUSES, OutbreakCheck, Scan, db, utcnow
from phytoscan.formatting import timestamp
from phytoscan.http import json_body, json_error
from phytoscan.services.fields import own_field
from phytoscan.services.outbreaks import (OUTBREAK_DAYS, URGENT, clean_alert_note, nearby_outbreaks,
    scan_alert_json)


bp = Blueprint("alerts", __name__)


@bp.route("/alerts")
@login_required
def alerts():
    urgent = db.session.scalars(select(Scan).where(
        Scan.user_id == current_user.id, func.lower(Scan.severity).in_(URGENT),
    ).order_by(Scan.scanned_at.desc()).limit(200)).all()
    yours_open = [scan_alert_json(s) for s in urgent if s.alert_status != "solved"]
    yours_done = [scan_alert_json(s) for s in urgent if s.alert_status == "solved"][:20]
    nearby = [g for f in current_user.fields for g in nearby_outbreaks(f)]
    return jsonify({
        "yours": yours_open,
        "nearby": [g for g in nearby if g["status"] == "new"],
        "done": {"yours": yours_done, "nearby": [g for g in nearby if g["status"] != "new"]},
        "open_count": sum(1 for a in yours_open if a["status"] == "open")
                      + sum(1 for g in nearby if g["status"] == "new"),
        "fields": {"total": len(current_user.fields),
                   "watching": sum(1 for f in current_user.fields
                                   if f.alerts_on and f.latitude is not None)},
        "outbreak_days": OUTBREAK_DAYS,
    })


@bp.route("/scans/<int:scan_id>/follow-up", methods=["POST"])
@login_required
def follow_up(scan_id: int):
    """Mark your own alert as watching or solved, or reopen it."""
    s = db.session.get(Scan, scan_id)
    if s is None or s.user_id != current_user.id:
        return json_error("not_found", "That scan does not exist.", 404)
    d = json_body()
    status = str(d.get("status") or "")
    if status not in ALERT_STATUSES + ("open",):
        return json_error("invalid_status", "Status must be open, watching or solved.")
    note = clean_alert_note(d)
    if status == "open":
        s.alert_status, s.alert_status_at = None, None
    else:
        s.alert_status, s.alert_status_at = status, utcnow()
        if note is not None or "note" in d:
            s.alert_note = note
    db.session.commit()
    return jsonify({"alert": scan_alert_json(s)})


@bp.route("/fields/<int:field_id>/outbreaks/<disease_id>/check", methods=["POST", "DELETE"])
@login_required
def check_outbreak(field_id: int, disease_id: str):
    """POST: I checked my field for this. DELETE: undo."""
    f = own_field(field_id, current_user.id)
    if f is None:
        return json_error("not_found", "That field does not exist.", 404)
    c = db.session.scalar(select(OutbreakCheck).where(
        OutbreakCheck.field_id == f.id, OutbreakCheck.disease_id == disease_id))
    if request.method == "DELETE":
        if c is not None:
            db.session.delete(c)
            db.session.commit()
        return jsonify({"ok": True})
    note = clean_alert_note(json_body())
    if c is None:
        c = OutbreakCheck(field_id=f.id, disease_id=disease_id[:64])
        db.session.add(c)
    c.checked_at, c.note = utcnow(), note
    db.session.commit()
    return jsonify({"ok": True, "checked_at": timestamp(c.checked_at)})
