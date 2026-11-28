"""
phytoscan/api/admin.py — admins verify professional roles.
"""

from flask import Blueprint, jsonify
from flask_login import login_required
from sqlalchemy import select

from phytoscan.database.models import COMMUNITY_ROLES, User, db, utcnow
from phytoscan.http import admins_only, json_body, json_error
from phytoscan.services.accounts import user_json


bp = Blueprint("admin", __name__)


@bp.route("/admin/role-requests")
@login_required
def role_requests():
    denied = admins_only()
    if denied:
        return denied
    rows = db.session.scalars(select(User).where(User.role_status == "pending").order_by(User.created_at))
    return jsonify({"requests": [{
        "user_id": u.id, "display_name": u.display_name, "email": u.email,
        "requested_role": u.requested_role,
        "requested_role_label": COMMUNITY_ROLES.get(u.requested_role),
        "evidence": u.role_evidence, "email_verified": u.email_verified_at is not None,
    } for u in rows]})


@bp.route("/admin/role-requests/<int:user_id>", methods=["POST"])
@login_required
def decide_role_request(user_id: int):
    denied = admins_only()
    if denied:
        return denied
    decision = str(json_body().get("decision", ""))
    u = db.session.get(User, user_id)
    if u is None or u.role_status != "pending":
        return json_error("not_found", "No pending request for that person.", 404)
    if decision == "approve":
        u.role, u.role_status = u.requested_role, "verified"
    elif decision == "reject":
        u.role_status = "rejected"
    else:
        return json_error("invalid_decision", "Decision must be approve or reject.")
    u.role_reviewed_at = utcnow()
    db.session.commit()
    return jsonify({"ok": True, "user": user_json(u)})
