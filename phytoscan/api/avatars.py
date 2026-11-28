"""
phytoscan/api/avatars.py — uploading, serving and moderating profile pictures.
"""

from flask import Blueprint, jsonify, request, send_file
from flask_login import current_user, login_required
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select

from phytoscan.database.models import User, db
from phytoscan.extensions import limiter
from phytoscan.http import json_error
from phytoscan.services.avatars import avatar_url, remove_avatar
from phytoscan.services.images import square_jpeg
from phytoscan.services.notifications import notify
from phytoscan.services.storage import get_storage


bp = Blueprint("avatars", __name__)


@bp.route("/account/avatar", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def upload_avatar():
    f = request.files.get("image")
    if f is None or not f.filename:
        return json_error("no_image", "Choose a picture first.")
    try:
        data = square_jpeg(f.read())
    except (UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError):
        return json_error("invalid_image", "Use a JPG, PNG or WEBP picture.")
    store = get_storage()
    key = store.new_key(current_user.id, "jpg", "_avatar")
    store.put_bytes(key, data)
    remove_avatar(current_user)
    current_user.avatar_key = key
    current_user.avatar_id = key.split("/")[1].split("_")[0]
    db.session.commit()
    return jsonify({"avatar_url": avatar_url(current_user)})


@bp.route("/account/avatar", methods=["DELETE"])
@login_required
def delete_avatar():
    remove_avatar(current_user)
    db.session.commit()
    return jsonify({"avatar_url": None})


@bp.route("/avatars/<avatar_id>")
@login_required
def serve_avatar(avatar_id: str):
    u = db.session.scalar(select(User).where(User.avatar_id == avatar_id)) if avatar_id.isalnum() else None
    stream = get_storage().open(u.avatar_key) if u is not None else None
    if stream is None:
        return json_error("not_found", "No such picture.", 404)
    resp = send_file(stream, mimetype="image/jpeg", max_age=0)
    # The address changes with every upload, so a day of private caching is safe.
    resp.headers["Cache-Control"] = "private, max-age=86400"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/moderation/avatars/<avatar_id>", methods=["POST"])
@login_required
def moderate_avatar(avatar_id: str):
    if not (current_user.is_admin or current_user.is_moderator):
        return json_error("forbidden", "Moderators only.", 403)
    u = db.session.scalar(select(User).where(User.avatar_id == avatar_id))
    if u is None:
        return json_error("not_found", "No such picture.", 404)
    remove_avatar(u)
    notify(u.id, "avatar_removed", "A moderator removed your profile picture. You can choose another in Profile.")
    db.session.commit()
    return jsonify({"ok": True})
