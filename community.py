"""
community.py — sharing scans with everyone, the community feed, the shared
map, reporting, and moderation.

A scan is private until its owner shares it. Shared scans show their photo,
heatmap, diagnosis, the author's display name and role badge, and a location
rounded to COORD_PRECISION places (about 1 km at 2). Exact coordinates,
email addresses and filenames never leave the server for someone else's scan.

Sharing needs a confirmed email address. Anyone signed in can report a shared
scan once; AUTO_HIDE_REPORTS reports from different people hide it until a
moderator decides.
"""

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import func, select

from database.models import REPORT_REASONS, Report, Scan, User, db, utcnow
from extensions import limiter

bp = Blueprint("community", __name__)

VISIBILITIES = {"private", "public"}


def _err(code, message, status=400):
    return jsonify({"error": code, "message": message}), status


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _round(v):
    places = current_app.config["COORD_PRECISION"]
    return None if v is None else round(v, places)


def _ts(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None


def viewable_scan(scan_id: int, user):
    """
    (scan, is_owner) if `user` may see the scan, else (None, False).
    Owners see their own scans; everyone sees shared, unhidden ones; staff
    also see shared scans that were reported (including hidden ones), so they
    can moderate. Nobody else ever sees a private scan, staff included.
    """
    s = db.session.get(Scan, scan_id)
    if s is None:
        return None, False
    if s.user_id == user.id:
        return s, True
    if s.is_public:
        return s, False
    staff = user.is_admin or user.is_moderator
    if staff and s.visibility == "public" and s.reports:
        return s, False
    return None, False


def author_json(u: User) -> dict:
    if u is None:
        return {"display_name": "Former member", "role_label": None, "verified": False}
    return {"display_name": u.display_name,
            "role_label": u.role_label if u.is_verified_professional else None,
            "verified": u.is_verified_professional}


def card_json(s: Scan, viewer_id: int, notes_count: int = 0) -> dict:
    """One shared scan as anyone may see it."""
    mine = s.user_id == viewer_id
    return {
        "scan_id": s.id,
        "disease_id": s.disease_id,
        "disease_name": s.disease_name,
        "severity": s.severity,
        "confidence": s.confidence,
        "scanned_at": _ts(s.scanned_at),
        "shared_at": _ts(s.shared_at),
        "author": author_json(s.user),
        "is_mine": mine,
        "latitude": s.latitude if mine else _round(s.latitude),
        "longitude": s.longitude if mine else _round(s.longitude),
        "photo_url": f"/scans/{s.id}/photo" if s.upload and s.upload.photo_key else None,
        "notes_count": notes_count,
    }


def set_visibility(scan: Scan, visibility: str, user: User):
    """Apply a visibility change; returns an error response or None."""
    if visibility not in VISIBILITIES:
        return _err("invalid_visibility", "Visibility must be private or public.")
    if visibility == "public" and user.email_verified_at is None:
        return _err("email_unverified", "Confirm your email before sharing scans.", 403)
    if visibility == "public" and scan.visibility != "public":
        scan.shared_at = utcnow()
    scan.visibility = visibility
    return None


# ── Owner controls ────────────────────────────────────────────────────

@bp.route("/scans/<int:scan_id>", methods=["PATCH"])
@login_required
def update_scan(scan_id: int):
    s = db.session.get(Scan, scan_id)
    if s is None or s.user_id != current_user.id:
        return _err("not_found", "That scan does not exist.", 404)
    if "visibility" in _body():
        problem = set_visibility(s, str(_body()["visibility"]), current_user)
        if problem:
            return problem
    db.session.commit()
    return jsonify({"scan_id": s.id, "visibility": s.visibility,
                    "hidden": s.hidden_at is not None})


@bp.route("/account/preferences", methods=["PATCH"])
@login_required
def update_preferences():
    d = _body()
    if "default_visibility" in d:
        v = str(d["default_visibility"])
        if v not in VISIBILITIES:
            return _err("invalid_visibility", "Visibility must be private or public.")
        if v == "public" and current_user.email_verified_at is None:
            return _err("email_unverified", "Confirm your email before sharing scans.", 403)
        current_user.default_visibility = v
    db.session.commit()
    from auth import user_json
    return jsonify({"user": user_json(current_user)})


# ── Community feed and map ────────────────────────────────────────────

def _public_scans():
    return select(Scan).where(Scan.visibility == "public", Scan.hidden_at.is_(None))


@bp.route("/feed")
@login_required
def feed():
    """Shared scans, newest first. Page with ?before=<scan_id of the last card>."""
    try:
        limit = max(1, min(int(request.args.get("limit", 20)), 50))
        before = int(request.args["before"]) if request.args.get("before") else None
    except ValueError:
        return _err("bad_request", "limit and before must be whole numbers.")
    q = _public_scans().order_by(Scan.shared_at.desc(), Scan.id.desc())
    if before is not None:
        anchor = db.session.get(Scan, before)
        if anchor is not None and anchor.shared_at is not None:
            q = q.where((Scan.shared_at < anchor.shared_at) |
                        ((Scan.shared_at == anchor.shared_at) & (Scan.id < anchor.id)))
    rows = list(db.session.scalars(q.limit(limit + 1)))[:limit + 1]
    from notes import public_note_counts
    counts = public_note_counts([s.id for s in rows[:limit]])
    items = [card_json(s, current_user.id, counts.get(s.id, 0)) for s in rows[:limit]]
    return jsonify({"items": items, "has_more": len(rows) > limit})


@bp.route("/map/points")
@login_required
def map_points():
    """Your located scans (exact) and everyone's shared located scans (rounded)."""
    def point(s, exact):
        return {"scan_id": s.id, "disease_name": s.disease_name, "severity": s.severity,
                "confidence": s.confidence, "scanned_at": _ts(s.scanned_at),
                "latitude": s.latitude if exact else _round(s.latitude),
                "longitude": s.longitude if exact else _round(s.longitude),
                "author": author_json(s.user)}
    located = (Scan.latitude.is_not(None), Scan.longitude.is_not(None))
    mine = db.session.scalars(select(Scan).where(Scan.user_id == current_user.id, *located)
                              .order_by(Scan.scanned_at.desc()).limit(500))
    others = db.session.scalars(_public_scans().where(Scan.user_id != current_user.id, *located)
                                .order_by(Scan.shared_at.desc()).limit(1000))
    return jsonify({"mine": [point(s, True) for s in mine],
                    "community": [point(s, False) for s in others]})


# ── Reports and moderation ────────────────────────────────────────────

@bp.route("/report-reasons")
def report_reasons():
    return jsonify({"reasons": REPORT_REASONS})


@bp.route("/scans/<int:scan_id>/report", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def report_scan(scan_id: int):
    s = db.session.get(Scan, scan_id)
    if s is None or not s.is_public or s.user_id == current_user.id:
        return _err("not_found", "That shared scan does not exist.", 404)
    d = _body()
    reason = str(d.get("reason", ""))
    if reason not in REPORT_REASONS:
        return _err("invalid_reason", "Choose one of the listed reasons.")
    exists = db.session.scalar(select(Report).where(
        Report.scan_id == s.id, Report.note_id.is_(None), Report.reporter_id == current_user.id))
    if exists:
        return jsonify({"ok": True, "already_reported": True})
    db.session.add(Report(scan_id=s.id, reporter_id=current_user.id, reason=reason,
                          details=str(d.get("details", "")).strip()[:1000] or None))
    db.session.flush()
    open_reports = db.session.scalar(select(func.count()).select_from(Report).where(
        Report.scan_id == s.id, Report.note_id.is_(None), Report.resolved_at.is_(None)))
    if open_reports >= current_app.config["AUTO_HIDE_REPORTS"]:
        s.hidden_at = utcnow()
        s.hidden_reason = "Hidden after several reports, waiting for a moderator."
    db.session.commit()
    return jsonify({"ok": True})


def _staff_only():
    if not (current_user.is_admin or current_user.is_moderator):
        return _err("forbidden", "Moderators only.", 403)
    return None


@bp.route("/moderation/reports")
@login_required
def moderation_queue():
    denied = _staff_only()
    if denied:
        return denied
    from notes import note_json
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
                         "details": r.details, "created_at": _ts(r.created_at)} for r in reports],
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
    denied = _staff_only()
    if denied:
        return denied
    s = db.session.get(Scan, scan_id)
    if s is None:
        return _err("not_found", "That scan does not exist.", 404)
    action = str(_body().get("action", ""))
    if action == "hide":
        s.hidden_at = s.hidden_at or utcnow()
        s.hidden_reason = str(_body().get("note", "")).strip()[:255] or "Hidden by a moderator."
        resolution = "hidden"
    elif action == "keep":
        s.hidden_at, s.hidden_reason = None, None
        resolution = "kept"
    else:
        return _err("invalid_action", "Action must be hide or keep.")
    for r in s.reports:
        if r.resolved_at is None and r.note_id is None:      # note reports are decided separately
            r.resolved_at, r.resolution = utcnow(), resolution
    db.session.commit()
    return jsonify({"ok": True, "hidden": s.hidden_at is not None})
