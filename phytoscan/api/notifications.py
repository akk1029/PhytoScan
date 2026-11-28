"""
phytoscan/api/notifications.py — your updates, and marking them read.
"""

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import select

from phytoscan.database.models import Notification, db, utcnow
from phytoscan.services.notifications import notification_json, unread_count


bp = Blueprint("notifications", __name__)


@bp.route("/notifications")
@login_required
def list_notifications():
    rows = db.session.scalars(select(Notification).where(Notification.user_id == current_user.id)
                              .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(50))
    return jsonify({"items": [notification_json(n) for n in rows], "unread": unread_count(current_user.id)})


@bp.route("/notifications/read", methods=["POST"])
@login_required
def mark_read():
    d = request.get_json(silent=True) or {}
    q = select(Notification).where(Notification.user_id == current_user.id, Notification.read_at.is_(None))
    if not d.get("all"):
        ids = [int(i) for i in d.get("ids", []) if str(i).isdigit()]
        q = q.where(Notification.id.in_(ids or [-1]))
    now = utcnow()
    for n in db.session.scalars(q):
        n.read_at = now
    db.session.commit()
    return jsonify({"unread": unread_count(current_user.id)})
