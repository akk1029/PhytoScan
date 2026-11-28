"""
phytoscan/api/notes.py — notes on scans: writing, replying, editing, "helpful", reporting.

Owners write private or public notes on their scans; anyone with a confirmed
email writes public notes on shared scans. Replies are one level deep.
"""

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import func, select

from phytoscan.database.models import Block, Note, NoteHelpful, Report, REPORT_REASONS, db, utcnow
from phytoscan.extensions import limiter
from phytoscan.http import json_body, json_error
from phytoscan.services.access import blocked_ids, is_staff, viewable_scan
from phytoscan.services.notes import can_see_note, clean_note_body, note_json
from phytoscan.services.notifications import note_hidden, note_written


bp = Blueprint("notes", __name__)


@bp.route("/scans/<int:scan_id>/notes")
@login_required
def list_notes(scan_id: int):
    s, _owner = viewable_scan(scan_id, current_user)
    if s is None:
        return json_error("not_found", "That scan does not exist.", 404)
    blocked = blocked_ids(current_user.id)
    notes = [note_json(n, current_user) for n in s.notes
             if can_see_note(n, current_user) and n.author_id not in blocked]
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
        return json_error("not_found", "That scan does not exist.", 404)
    body = clean_note_body(json_body().get("body"))
    visibility = str(json_body().get("visibility", "public"))
    if visibility not in ("public", "private"):
        return json_error("invalid_visibility", "Visibility must be private or public.")
    parent = None
    if json_body().get("parent_id") not in (None, ""):
        try:
            parent = db.session.get(Note, int(json_body()["parent_id"]))
        except (TypeError, ValueError):
            parent = None
        if (parent is None or parent.scan_id != s.id or not can_see_note(parent, current_user)
                or parent.visibility != "public" or parent.hidden_at is not None or not s.is_public):
            return json_error("cannot_reply", "You can only reply to a public note on a shared scan.")
        parent = db.session.get(Note, parent.parent_id) if parent.parent_id else parent   # one level
        visibility = "public"
    if not owner and s.user_id is not None and db.session.scalar(select(Block.id).where(
            Block.blocker_id == s.user_id, Block.blocked_id == current_user.id)):
        return json_error("blocked", "You can't write notes on this scan.", 403)
    if not owner:
        if not s.is_public:
            return json_error("not_found", "That scan does not exist.", 404)
        if visibility == "private":
            return json_error("private_not_allowed", "Only the scan's owner can write private notes.", 403)
        if current_user.email_verified_at is None:
            return json_error("email_unverified", "Confirm your email before writing notes on others' scans.", 403)
    n = Note(scan_id=s.id, author_id=current_user.id, body=body, visibility=visibility,
             parent_id=parent.id if parent else None)
    db.session.add(n)
    db.session.flush()
    note_written(n)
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
        return json_error("not_found", "That note does not exist.", 404)
    if n.author_id != current_user.id:
        return json_error("forbidden", "Only the author can edit a note.", 403)
    d = json_body()
    if "body" in d:
        n.body = clean_note_body(d.get("body"))
    if "visibility" in d:
        v = str(d["visibility"])
        if v not in ("public", "private"):
            return json_error("invalid_visibility", "Visibility must be private or public.")
        if v == "private" and n.scan.user_id != current_user.id:
            return json_error("private_not_allowed", "Only the scan's owner can write private notes.", 403)
        n.visibility = v
    n.edited_at = utcnow()
    db.session.commit()
    return jsonify({"note": note_json(n, current_user)})


@bp.route("/notes/<int:note_id>", methods=["DELETE"])
@login_required
def delete_note(note_id: int):
    n = _note_for(note_id)
    if n is None:
        return json_error("not_found", "That note does not exist.", 404)
    if not (n.author_id == current_user.id or n.scan.user_id == current_user.id or is_staff(current_user)):
        return json_error("forbidden", "You can't delete this note.", 403)
    db.session.delete(n)
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/notes/<int:note_id>/report", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def report_note(note_id: int):
    n = _note_for(note_id)
    if n is None or n.author_id == current_user.id or n.visibility != "public" or n.hidden_at:
        return json_error("not_found", "That note does not exist.", 404)
    reason = str(json_body().get("reason", ""))
    if reason not in REPORT_REASONS:
        return json_error("invalid_reason", "Choose one of the listed reasons.")
    exists = db.session.scalar(select(Report).where(
        Report.note_id == n.id, Report.reporter_id == current_user.id))
    if exists:
        return jsonify({"ok": True, "already_reported": True})
    db.session.add(Report(scan_id=n.scan_id, note_id=n.id, reporter_id=current_user.id,
                          reason=reason, details=str(json_body().get("details", "")).strip()[:1000] or None))
    db.session.flush()
    open_reports = db.session.scalar(select(func.count()).select_from(Report).where(
        Report.note_id == n.id, Report.resolved_at.is_(None)))
    if open_reports >= current_app.config["AUTO_HIDE_REPORTS"] and n.hidden_at is None:
        n.hidden_at = utcnow()
        n.hidden_reason = "Hidden after several reports, waiting for a moderator."
        note_hidden(n, n.hidden_reason)
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/moderation/notes/<int:note_id>", methods=["POST"])
@login_required
def moderate_note(note_id: int):
    if not is_staff(current_user):
        return json_error("forbidden", "Moderators only.", 403)
    n = db.session.get(Note, note_id)
    if n is None:
        return json_error("not_found", "That note does not exist.", 404)
    action = str(json_body().get("action", ""))
    if action == "hide":
        newly = n.hidden_at is None
        n.hidden_at = n.hidden_at or utcnow()
        n.hidden_reason = str(json_body().get("note", "")).strip()[:255] or "Hidden by a moderator."
        resolution = "hidden"
        if newly:
            note_hidden(n, n.hidden_reason)
    elif action == "keep":
        n.hidden_at, n.hidden_reason = None, None
        resolution = "kept"
    else:
        return json_error("invalid_action", "Action must be hide or keep.")
    for r in n.reports:
        if r.resolved_at is None:
            r.resolved_at, r.resolution = utcnow(), resolution
    db.session.commit()
    return jsonify({"ok": True, "hidden": n.hidden_at is not None})


@bp.route("/notes/<int:note_id>/helpful", methods=["POST", "DELETE"])
@login_required
@limiter.limit("120 per hour")
def mark_helpful(note_id: int):
    """POST marks a public note as helpful; DELETE takes the mark back."""
    n = _note_for(note_id)
    if n is None or n.visibility != "public" or n.hidden_at is not None:
        return json_error("not_found", "That note does not exist.", 404)
    if n.author_id == current_user.id:
        return json_error("own_note", "You can't mark your own note as helpful.")
    mark = db.session.scalar(select(NoteHelpful).where(
        NoteHelpful.note_id == n.id, NoteHelpful.user_id == current_user.id))
    if request.method == "POST" and mark is None:
        db.session.add(NoteHelpful(note_id=n.id, user_id=current_user.id))
    elif request.method == "DELETE" and mark is not None:
        db.session.delete(mark)
    db.session.commit()
    db.session.refresh(n)
    return jsonify({"note": note_json(n, current_user)})
