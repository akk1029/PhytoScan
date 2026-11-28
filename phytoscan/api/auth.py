"""
phytoscan/api/auth.py — signing up, in and out; confirming email; resetting a password.
"""

import time

from flask import Blueprint, jsonify, redirect, request, session
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf.csrf import generate_csrf
from itsdangerous import BadSignature, SignatureExpired
from sqlalchemy import select
from werkzeug.security import check_password_hash, generate_password_hash

from phytoscan.database.models import COMMUNITY_ROLES, PROFESSIONAL_ROLES, User, db, utcnow
from phytoscan.extensions import limiter
from phytoscan.http import auth_rate_limit, json_body, json_error
from phytoscan.services.accounts import (DUMMY_PASSWORD_HASH, EMAIL_CHANGE_MAX_AGE, EMAIL_RE,
    INVITE_ONLY_MESSAGE, MFA_PENDING_MAX_AGE, RESET_MAX_AGE, VERIFY_MAX_AGE, may_sign_up, password_problem,
    send_reset_email, send_verification_email, token_serializer, use_recovery_code, user_json, verify_totp)
from phytoscan.services.national import LANGUAGES


bp = Blueprint("auth", __name__)


def _complete_login(u: User, remember: bool):
    session.pop("mfa_pending", None)
    login_user(u, remember=remember)
    u.last_login_at = utcnow()
    db.session.commit()
    return jsonify({"user": user_json(u)})


@bp.route("/auth/csrf")
def csrf_token():
    """A fresh CSRF token, e.g. after sign-out cleared the session."""
    return jsonify({"csrf_token": generate_csrf()})


@bp.route("/auth/me")
def me():
    if not current_user.is_authenticated:
        return json_error("not_signed_in", "Not signed in.", 401)
    return jsonify({"user": user_json(current_user)})


@bp.route("/auth/signup", methods=["POST"])
@limiter.limit(auth_rate_limit)
def signup():
    d = json_body()
    email = str(d.get("email", "")).strip().lower()
    name = str(d.get("display_name", "")).strip()
    password = d.get("password", "")
    role = str(d.get("role", "farmer")).strip()
    evidence = str(d.get("role_evidence", "")).strip()[:2000]

    if not EMAIL_RE.match(email) or len(email) > 255:
        return json_error("invalid_email", "Enter a valid email address.")
    if not (1 <= len(name) <= 80):
        return json_error("invalid_name", "Enter a name between 1 and 80 characters.")
    problem = password_problem(password)
    if problem:
        return json_error("weak_password", problem)
    if role not in COMMUNITY_ROLES:
        return json_error("invalid_role", "Choose one of the listed roles.")
    if db.session.scalar(select(User).where(User.email == email)):
        return json_error("email_taken", "An account with that email already exists. Sign in instead.", 409)
    if not may_sign_up(email):
        return json_error("invite_only", INVITE_ONLY_MESSAGE, 403)

    u = User(email=email, display_name=name, password_hash=generate_password_hash(password))
    if d.get("language") in LANGUAGES:
        u.language = d["language"]               # the language chosen on the sign-up screen
    if role in PROFESSIONAL_ROLES:
        # Everyone starts as a farmer; the professional badge waits for an admin.
        u.requested_role, u.role_status, u.role_evidence = role, "pending", evidence or None
    db.session.add(u)
    db.session.commit()
    send_verification_email(u)
    return _complete_login(u, remember=bool(d.get("remember", True)))


@bp.route("/auth/login", methods=["POST"])
@limiter.limit(auth_rate_limit)
def login():
    d = json_body()
    email = str(d.get("email", "")).strip().lower()
    password = str(d.get("password", ""))
    u = db.session.scalar(select(User).where(User.email == email)) if email else None
    if not check_password_hash(u.password_hash if u else DUMMY_PASSWORD_HASH, password) or u is None:
        return json_error("invalid_credentials", "That email and password don't match.", 401)
    if u.mfa_enabled:
        session["mfa_pending"] = {"uid": u.id, "at": int(time.time()),
                                  "remember": bool(d.get("remember", True))}
        return jsonify({"mfa_required": True})
    return _complete_login(u, remember=bool(d.get("remember", True)))


@bp.route("/auth/login/mfa", methods=["POST"])
@limiter.limit(auth_rate_limit)
def login_mfa():
    pending = session.get("mfa_pending")
    if not pending or time.time() - pending.get("at", 0) > MFA_PENDING_MAX_AGE:
        session.pop("mfa_pending", None)
        return json_error("mfa_expired", "Sign in again; the code step timed out.", 401)
    u = db.session.get(User, pending["uid"])
    code = str(json_body().get("code", ""))
    if u is None or not u.mfa_enabled:
        session.pop("mfa_pending", None)
        return json_error("mfa_expired", "Sign in again.", 401)
    if verify_totp(u, code) or use_recovery_code(u, code):
        return _complete_login(u, remember=pending.get("remember", True))
    db.session.commit()
    return json_error("invalid_code", "That code didn't work. Try the newest one from your app.", 401)


@bp.route("/auth/logout", methods=["POST"])
def logout():
    # Clear first: logout_user() then leaves its "forget the remember-me
    # cookie" marker in the fresh session. The other order wipes that marker,
    # and the cookie silently signs the person back in.
    session.clear()
    logout_user()
    return jsonify({"ok": True})


@bp.route("/auth/verify-email")
def verify_email():
    token = request.args.get("token", "")
    try:
        data = token_serializer("verify-email").loads(token, max_age=VERIFY_MAX_AGE)
    except SignatureExpired:
        return redirect("/?notice=verify-expired#profile")
    except BadSignature:
        return redirect("/?notice=verify-invalid#profile")
    u = db.session.get(User, data.get("uid"))
    if u is None or u.email != data.get("email"):
        return redirect("/?notice=verify-invalid#profile")
    if u.email_verified_at is None:
        u.email_verified_at = utcnow()
        db.session.commit()
    return redirect("/?notice=verified#profile")


@bp.route("/auth/resend-verification", methods=["POST"])
@login_required
@limiter.limit("3 per hour")
def resend_verification():
    if current_user.email_verified_at:
        return jsonify({"ok": True, "already_verified": True})
    send_verification_email(current_user)
    return jsonify({"ok": True})


@bp.route("/auth/forgot-password", methods=["POST"])
@limiter.limit(auth_rate_limit)
def forgot_password():
    email = str(json_body().get("email", "")).strip().lower()
    u = db.session.scalar(select(User).where(User.email == email)) if email else None
    if u:
        send_reset_email(u)
    # Same answer either way, so this cannot be used to find accounts.
    return jsonify({"ok": True, "message": "If that email has an account, a reset link is on its way."})


@bp.route("/auth/reset-password", methods=["POST"])
@limiter.limit(auth_rate_limit)
def reset_password():
    d = json_body()
    try:
        data = token_serializer("reset-password").loads(str(d.get("token", "")), max_age=RESET_MAX_AGE)
    except SignatureExpired:
        return json_error("link_expired", "That reset link has expired. Ask for a new one.")
    except BadSignature:
        return json_error("link_invalid", "That reset link is not valid.")
    u = db.session.get(User, data.get("uid"))
    if u is None or u.password_hash[-16:] != data.get("ph"):
        return json_error("link_used", "That reset link was already used. Ask for a new one.")
    problem = password_problem(d.get("password", ""))
    if problem:
        return json_error("weak_password", problem)
    u.password_hash = generate_password_hash(d["password"])
    # Following a link from the inbox also proves the address.
    u.email_verified_at = u.email_verified_at or utcnow()
    u.session_version = (u.session_version or 0) + 1      # whoever had the old password is out
    db.session.commit()
    return jsonify({"ok": True, "mfa_required": u.mfa_enabled})


@bp.route("/auth/confirm-email-change")
def confirm_email_change():
    try:
        data = token_serializer("change-email").loads(request.args.get("token", ""), max_age=EMAIL_CHANGE_MAX_AGE)
    except SignatureExpired:
        return redirect("/?notice=email-change-expired#profile")
    except BadSignature:
        return redirect("/?notice=email-change-invalid#profile")
    u = db.session.get(User, data.get("uid"))
    if u is None or u.email != data.get("old"):
        return redirect("/?notice=email-change-invalid#profile")
    if db.session.scalar(select(User.id).where(User.email == data["new"])):
        return redirect("/?notice=email-change-taken#profile")
    u.email = data["new"]
    u.email_verified_at = utcnow()          # the link proves the new address
    db.session.commit()
    return redirect("/?notice=email-changed#profile")
