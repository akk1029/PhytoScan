"""
phytoscan/api/push.py — turning push notifications on and off for a device.
"""

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import select

from phytoscan.database.models import PushSubscription, db
from phytoscan.extensions import limiter
from phytoscan.services.webpush import allowed_endpoint, public_key, send_to_user, unb64u


bp = Blueprint("push", __name__)


@bp.route("/push/key")
@login_required
def push_key():
    key = public_key()
    count = db.session.query(PushSubscription).filter_by(user_id=current_user.id).count()
    return jsonify({"enabled": key is not None, "public_key": key, "devices": count})


@bp.route("/push/subscribe", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def subscribe():
    d = request.get_json(silent=True) or {}
    endpoint = str(d.get("endpoint", ""))
    keys = d.get("keys") or {}
    p256dh, auth = str(keys.get("p256dh", "")), str(keys.get("auth", ""))
    if not allowed_endpoint(endpoint) or len(endpoint) > 1024:
        return jsonify({"error": "invalid_endpoint", "message": "That is not a known push service."}), 400
    try:
        if len(unb64u(p256dh)) != 65 or len(unb64u(auth)) != 16:
            raise ValueError
    except (ValueError, TypeError):
        return jsonify({"error": "invalid_keys", "message": "The browser sent unusable keys."}), 400
    sub = db.session.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint))
    if sub is None:
        sub = PushSubscription(endpoint=endpoint)
        db.session.add(sub)
    sub.user_id, sub.p256dh, sub.auth = current_user.id, p256dh, auth
    db.session.commit()
    return jsonify({"ok": True}), 201


@bp.route("/push/subscribe", methods=["DELETE"])
@login_required
def unsubscribe():
    endpoint = str((request.get_json(silent=True) or {}).get("endpoint", ""))
    q = select(PushSubscription).where(PushSubscription.user_id == current_user.id)
    if endpoint:
        q = q.where(PushSubscription.endpoint == endpoint)
    for sub in db.session.scalars(q):
        db.session.delete(sub)
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/push/test", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def push_test():
    n = send_to_user(current_user.id, {"title": "PhytoScan", "body": "Notifications work on this device.",
                                       "url": "/#alerts", "tag": "test"})
    return jsonify({"delivered": n})
