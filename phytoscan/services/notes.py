"""
phytoscan/services/notes.py — who may read a note, and how a note is shown.
"""

from sqlalchemy import func, select

from phytoscan.database.models import Note, db
from phytoscan.errors import ApiError
from phytoscan.formatting import timestamp
from phytoscan.services.access import author_json, is_staff


NOTE_MAX = 2000


def can_see_note(n: Note, user) -> bool:
    """Assumes the person can already see the scan."""
    if n.author_id == user.id:
        return True
    if n.hidden_at is not None:
        return is_staff(user)
    if n.visibility == "private":
        return n.scan.user_id == user.id
    return True


def note_json(n: Note, user) -> dict:
    mine = n.author_id == user.id
    scan_owner = n.scan.user_id == user.id
    public_live = n.visibility == "public" and n.hidden_at is None
    return {
        "parent_id": n.parent_id,
        "helpful_count": len(n.helpful_marks),
        "helped_by_me": any(h.user_id == user.id for h in n.helpful_marks),
        "can_mark_helpful": (not mine) and public_live,
        "can_reply": public_live and n.scan.is_public,
        "can_block": not mine,
        "id": n.id,
        "scan_id": n.scan_id,
        "body": n.body,
        "visibility": n.visibility,
        "created_at": timestamp(n.created_at),
        "edited_at": timestamp(n.edited_at),
        "author": author_json(n.author),
        "is_mine": mine,
        "by_scan_owner": n.author_id == n.scan.user_id,
        "hidden": n.hidden_at is not None,
        "can_edit": mine,
        "can_delete": mine or scan_owner or is_staff(user),
        "can_report": (not mine) and n.visibility == "public" and n.hidden_at is None,
    }


def public_note_counts(scan_ids) -> dict:
    """Visible public notes per scan, for feed cards."""
    if not scan_ids:
        return {}
    rows = db.session.execute(
        select(Note.scan_id, func.count())
        .where(Note.scan_id.in_(scan_ids), Note.visibility == "public", Note.hidden_at.is_(None))
        .group_by(Note.scan_id))
    return {sid: n for sid, n in rows}


def clean_note_body(raw) -> str:
    """A note's text, trimmed. Raises ApiError when empty or too long."""
    body = str(raw or "").strip()
    if not body:
        raise ApiError("empty_note", "Write something first.")
    if len(body) > NOTE_MAX:
        raise ApiError("note_too_long", f"Keep notes under {NOTE_MAX} characters.")
    return body
