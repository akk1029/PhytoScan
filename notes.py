"""
notes.py — notes on scans.

Who may do what:
  * Read: anyone who can see the scan sees its public notes. Private notes
    are seen only by the scan's owner. A hidden note is seen only by its
    author and by moderators.
  * Write: the scan's owner writes private or public notes on their own
    scan. Anyone else writes public notes on a shared scan, once their email
    is confirmed (it is community content, like sharing).
  * Edit: the author. Delete: the author, the scan's owner, or a moderator.
  * Report: anyone who can see a public note, except its author. Reports go
    into the same moderation queue as scans and auto-hide the same way.
"""

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import func, select

from community import author_json, viewable_scan
from database.models import REPORT_REASONS, Note, Report, db, utcnow
from extensions import limiter

bp = Blueprint("notes", __name__)

NOTE_MAX = 2000


def _err(code, message, status=400):
    return jsonify({"error": code, "message": message}), status


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _ts(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None


def _staff(user) -> bool:
    return bool(user.is_admin or user.is_moderator)


def can_see_note(n: Note, user) -> bool:
    """Assumes the person can already see the scan."""
    if n.author_id == user.id:
        return True
    if n.hidden_at is not None:
        return _staff(user)
    if n.visibility == "private":
        return n.scan.user_id == user.id
    return True


def note_json(n: Note, user) -> dict:
    mine = n.author_id == user.id
    scan_owner = n.scan.user_id == user.id
    return {
        "id": n.id,
        "scan_id": n.scan_id,
        "body": n.body,
        "visibility": n.visibility,
        "created_at": _ts(n.created_at),
        "edited_at": _ts(n.edited_at),
        "author": author_json(n.author),
        "is_mine": mine,
        "by_scan_owner": n.author_id == n.scan.user_id,
        "hidden": n.hidden_at is not None,
        "can_edit": mine,
        "can_delete": mine or scan_owner or _staff(user),
        "can_report": (not mine) and n.visibility == "public" and n.hidden_at is None,
    }


def _clean_body(raw):
    body = str(raw or "").strip()
    if not body:
        return None, _err("empty_note", "Write something first.")
    if len(body) > NOTE_MAX:
        return None, _err("note_too_long", f"Keep notes under {NOTE_MAX} characters.")
    return body, None


def public_note_counts(scan_ids) -> dict:
    """Visible public notes per scan, for feed cards."""
    if not scan_ids:
        return {}
    rows = db.session.execute(
        select(Note.scan_id, func.count())
        .where(Note.scan_id.in_(scan_ids), Note.visibility == "public", Note.hidden_at.is_(None))
        .group_by(Note.scan_id))
    return {sid: n for sid, n in rows}


@bp.route("/scans/<int:scan_id>/notes")
@login_required
def list_notes(scan_id: int):
    s, _owner = viewable_scan(scan_id, current_user)
    if s is None:
        return _err("not_found", "That scan does not exist.", 404)
    notes = [note_json(n, current_user) for n in s.notes if can_see_note(n, current_user)]
    return jsonify({"notes": notes,
                    "can_write": _owner or (s.is_public and current_user.email_verified_at is not None),
                    "can_write_private": _owner,
                    "needs_confirmed_email": (not _owner) and s.is_public
                                             and current_user.email_verified_at is None})


@bp.route("/scans/<int:scan_id>/notes", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def add_note(scan_id: int):
    s, owner = viewable_scan(scan_id, current_user)
    if s is None:
        return _err("not_found", "That scan does not exist.", 404)
    body, problem = _clean_body(_body().get("body"))
    if problem:
        return problem
    visibility = str(_body().get("visibility", "public"))
    if visibility not in ("public", "private"):
        return _err("invalid_visibility", "Visibility must be private or public.")
    if not owner:
        if not s.is_public:
            return _err("not_found", "That scan does not exist.", 404)
        if visibility == "private":
            return _err("private_not_allowed", "Only the scan's owner can write private notes.", 403)
        if current_user.email_verified_at is None:
            return _err("email_unverified", "Confirm your email before writing notes on others' scans.", 403)
    n = Note(scan_id=s.id, author_id=current_user.id, body=body, visibility=visibility)
    db.session.add(n)
    db.session.commit()
    return jsonify({"note": note_json(n, current_user)}), 201


def _note_for(note_id: int):
    n = db.session.get(Note, note_id)
    if n is None:
        return None
    s, _ = viewable_scan(n.scan_id, current_user)
    if s is None or not can_see_note(n, current_user):
        return None
    return n


@bp.route("/notes/<int:note_id>", methods=["PATCH"])
@login_required
def edit_note(note_id: int):
    n = _note_for(note_id)
    if n is None:
        return _err("not_found", "That note does not exist.", 404)
    if n.author_id != current_user.id:
        return _err("forbidden", "Only the author can edit a note.", 403)
    d = _body()
    if "body" in d:
        body, problem = _clean_body(d.get("body"))
        if problem:
            return problem
        n.body = body
    if "visibility" in d:
        v = str(d["visibility"])
        if v not in ("public", "private"):
            return _err("invalid_visibility", "Visibility must be private or public.")
        if v == "private" and n.scan.user_id != current_user.id:
            return _err("private_not_allowed", "Only the scan's owner can write private notes.", 403)
        n.visibility = v
    n.edited_at = utcnow()
    db.session.commit()
    return jsonify({"note": note_json(n, current_user)})


@bp.route("/notes/<int:note_id>", methods=["DELETE"])
@login_required
def delete_note(note_id: int):
    n = _note_for(note_id)
    if n is None:
        return _err("not_found", "That note does not exist.", 404)
    if not (n.author_id == current_user.id or n.scan.user_id == current_user.id or _staff(current_user)):
        return _err("forbidden", "You can't delete this note.", 403)
    db.session.delete(n)
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/notes/<int:note_id>/report", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def report_note(note_id: int):
    n = _note_for(note_id)
    if n is None or n.author_id == current_user.id or n.visibility != "public" or n.hidden_at:
        return _err("not_found", "That note does not exist.", 404)
    reason = str(_body().get("reason", ""))
    if reason not in REPORT_REASONS:
        return _err("invalid_reason", "Choose one of the listed reasons.")
    exists = db.session.scalar(select(Report).where(
        Report.note_id == n.id, Report.reporter_id == current_user.id))
    if exists:
        return jsonify({"ok": True, "already_reported": True})
    db.session.add(Report(scan_id=n.scan_id, note_id=n.id, reporter_id=current_user.id,
                          reason=reason, details=str(_body().get("details", "")).strip()[:1000] or None))
    db.session.flush()
    open_reports = db.session.scalar(select(func.count()).select_from(Report).where(
        Report.note_id == n.id, Report.resolved_at.is_(None)))
    if open_reports >= current_app.config["AUTO_HIDE_REPORTS"]:
        n.hidden_at = utcnow()
        n.hidden_reason = "Hidden after several reports, waiting for a moderator."
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/moderation/notes/<int:note_id>", methods=["POST"])
@login_required
def moderate_note(note_id: int):
    if not _staff(current_user):
        return _err("forbidden", "Moderators only.", 403)
    n = db.session.get(Note, note_id)
    if n is None:
        return _err("not_found", "That note does not exist.", 404)
    action = str(_body().get("action", ""))
    if action == "hide":
        n.hidden_at = n.hidden_at or utcnow()
        n.hidden_reason = str(_body().get("note", "")).strip()[:255] or "Hidden by a moderator."
        resolution = "hidden"
    elif action == "keep":
        n.hidden_at, n.hidden_reason = None, None
        resolution = "kept"
    else:
        return _err("invalid_action", "Action must be hide or keep.")
    for r in n.reports:
        if r.resolved_at is None:
            r.resolved_at, r.resolution = utcnow(), resolution
    db.session.commit()
    return jsonify({"ok": True, "hidden": n.hidden_at is not None})
