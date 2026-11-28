"""
phytoscan/http.py — small helpers every route module shares.
"""

from flask import current_app, jsonify, request
from flask_login import current_user


def json_error(code: str, message: str, status: int = 400):
    """The JSON error body every endpoint uses: {"error": code, "message": text}."""
    return jsonify({"error": code, "message": message}), status


def json_body() -> dict:
    """The request's JSON object, or {} for anything else."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def auth_rate_limit() -> str:
    """Rate limit for sign-in style endpoints (RATELIMIT_AUTH)."""
    return current_app.config["RATELIMIT_AUTH"]


def staff_only():
    """A 403 response unless the signed-in person is a moderator or admin."""
    if not (current_user.is_admin or current_user.is_moderator):
        return json_error("forbidden", "Moderators only.", 403)
    return None


def admins_only():
    """A 403 response unless the signed-in person is an admin."""
    if not (current_user.is_authenticated and current_user.is_admin):
        return json_error("forbidden", "Admins only.", 403)
    return None
