"""
phytoscan/api/blocks.py — blocking and unblocking people.
"""

from flask import Blueprint, jsonify
from flask_login import current_user, login_required
from sqlalchemy import select

from phytoscan.database.models import Block, Note, db
from phytoscan.formatting import timestamp
from phytoscan.http import json_error
from phytoscan.services.access import author_json, viewable_scan


bp = Blueprint("blocks", __name__)


def _block(target_id, label):
    if target_id is None or target_id == current_user.id:
        return json_error("cannot_block", "You can't block yourself.")
    exists = db.session.scalar(select(Block).where(Block.blocker_id == current_user.id,
                                                   Block.blocked_id == target_id))
    if exists is None:
        db.session.add(Block(blocker_id=current_user.id, blocked_id=target_id))
        db.session.commit()
    return jsonify({"ok": True, "message": f"You won't see {label}'s scans, notes or alerts any more."})


@bp.route("/scans/<int:scan_id>/block-author", methods=["POST"])
@login_required
def block_scan_author(scan_id: int):
    s, owner = viewable_scan(scan_id, current_user)
    if s is None or owner:
        return json_error("not_found", "That scan does not exist.", 404)
    return _block(s.user_id, author_json(s.user)["display_name"])


@bp.route("/notes/<int:note_id>/block-author", methods=["POST"])
@login_required
def block_note_author(note_id: int):
    n = db.session.get(Note, note_id)
    if n is None or viewable_scan(n.scan_id, current_user)[0] is None:
        return json_error("not_found", "That note does not exist.", 404)
    return _block(n.author_id, author_json(n.author)["display_name"])


@bp.route("/account/blocks")
@login_required
def list_blocks():
    rows = db.session.scalars(select(Block).where(Block.blocker_id == current_user.id)
                              .order_by(Block.created_at.desc()))
    return jsonify({"blocks": [{"id": b.id, "display_name": author_json(b.blocked)["display_name"],
                                "since": timestamp(b.created_at)} for b in rows]})


@bp.route("/account/blocks/<int:block_id>", methods=["DELETE"])
@login_required
def unblock(block_id: int):
    b = db.session.get(Block, block_id)
    if b is None or b.blocker_id != current_user.id:
        return json_error("not_found", "Not found.", 404)
    db.session.delete(b)
    db.session.commit()
    return jsonify({"ok": True})
