"""
auth.py — accounts: sign-up, sign-in (with optional authenticator-app MFA),
email verification, password reset, account settings, data export and
deletion, and admin verification of professional roles.

Every endpoint speaks JSON. Mutating requests need the CSRF token the page
embeds (X-CSRFToken header); sign-in endpoints are rate-limited.
"""

import hashlib
import hmac
import io
import json
import re
import secrets
import time
from datetime import datetime, timezone

import pyotp
import segno
from flask import (Blueprint, current_app, jsonify, redirect, request, send_file,
                   session, url_for)
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf.csrf import generate_csrf
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from werkzeug.security import check_password_hash, generate_password_hash

from database.models import (COMMUNITY_ROLES, PROFESSIONAL_ROLES, RecoveryCode, Scan,
                             User, db, utcnow)
from extensions import limiter
from mailer import send_email
from storage import get_storage

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VERIFY_MAX_AGE = 3 * 24 * 3600        # 3 days
RESET_MAX_AGE = 60 * 60               # 1 hour
MFA_PENDING_MAX_AGE = 5 * 60          # finish the code step within 5 minutes
RECOVERY_CODE_COUNT = 10
# Spent on unknown emails so a failed sign-in takes as long either way.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _limit():
    return current_app.config["RATELIMIT_AUTH"]


def _err(code: str, message: str, status: int = 400):
    return jsonify({"error": code, "message": message}), status


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=salt)


def _base_url() -> str:
    return current_app.config["PUBLIC_BASE_URL"] or request.host_url.rstrip("/")


def _password_problem(password: str):
    n = current_app.config["PASSWORD_MIN_LENGTH"]
    if not isinstance(password, str) or len(password) < n:
        return f"Use at least {n} characters."
    if len(password) > 256:
        return "Use at most 256 characters."
    return None


def user_json(u: User) -> dict:
    return {
        "id": u.id,
        "email": u.email,
        "display_name": u.display_name,
        "email_verified": u.email_verified_at is not None,
        "role": u.role,
        "role_label": u.role_label,
        "requested_role": u.requested_role,
        "requested_role_label": COMMUNITY_ROLES.get(u.requested_role) if u.requested_role else None,
        "role_status": u.role_status,
        "verified_professional": u.is_verified_professional,
        "is_admin": u.is_admin,
        "is_moderator": u.is_moderator,
        "mfa_enabled": u.mfa_enabled,
        "default_visibility": u.default_visibility,
        "created_at": u.created_at.strftime("%Y-%m-%d %H:%M:%S") if u.created_at else None,
    }


# ── Email links ───────────────────────────────────────────────────────

def send_verification_email(u: User) -> None:
    token = _serializer("verify-email").dumps({"uid": u.id, "email": u.email})
    link = f"{_base_url()}{url_for('auth.verify_email')}?token={token}"
    send_email(u.email, "Confirm your PhytoScan email",
               f"Hi {u.display_name},\n\nConfirm this is your email address:\n{link}\n\n"
               "The link works for 3 days. If you did not create a PhytoScan account, "
               "you can ignore this email.")


def _send_reset_email(u: User) -> None:
    # Tied to the current password hash, so the link stops working once used.
    token = _serializer("reset-password").dumps({"uid": u.id, "ph": u.password_hash[-16:]})
    link = f"{_base_url()}/#reset={token}"
    send_email(u.email, "Reset your PhytoScan password",
               f"Hi {u.display_name},\n\nChoose a new password here:\n{link}\n\n"
               "The link works for 1 hour. If you did not ask for this, ignore this email; "
               "your password stays the same.")


# ── MFA helpers ───────────────────────────────────────────────────────

def _verify_totp(u: User, code: str, secret: str = None) -> bool:
    """Accept the current 30-second code or its neighbours, each only once."""
    code = re.sub(r"\s+", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", code):
        return False
    totp = pyotp.TOTP(secret or u.mfa_secret)
    now = int(time.time())
    for offset in (-1, 0, 1):
        counter = now // 30 + offset
        if hmac.compare_digest(totp.at(counter * 30), code):
            if u.mfa_last_counter is not None and counter <= u.mfa_last_counter:
                return False          # this code was already used
            u.mfa_last_counter = counter
            return True
    return False


def _hash_recovery(code: str) -> str:
    norm = re.sub(r"[^0-9a-z]", "", str(code or "").lower())
    return hashlib.sha256(norm.encode()).hexdigest()


def _use_recovery_code(u: User, code: str) -> bool:
    digest = _hash_recovery(code)
    for rc in u.recovery_codes:
        if rc.used_at is None and hmac.compare_digest(rc.code_hash, digest):
            rc.used_at = utcnow()
            return True
    return False


def _new_recovery_codes(u: User) -> list:
    for rc in list(u.recovery_codes):
        db.session.delete(rc)
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = secrets.token_hex(5)                      # 10 hex characters
        codes.append(f"{raw[:5]}-{raw[5:]}")
        db.session.add(RecoveryCode(user=u, code_hash=_hash_recovery(raw)))
    return codes


def _complete_login(u: User, remember: bool):
    session.pop("mfa_pending", None)
    login_user(u, remember=remember)
    u.last_login_at = utcnow()
    db.session.commit()
    return jsonify({"user": user_json(u)})


# ── Session ───────────────────────────────────────────────────────────

@bp.route("/auth/csrf")
def csrf_token():
    """A fresh CSRF token, e.g. after sign-out cleared the session."""
    return jsonify({"csrf_token": generate_csrf()})


@bp.route("/auth/me")
def me():
    if not current_user.is_authenticated:
        return _err("not_signed_in", "Not signed in.", 401)
    return jsonify({"user": user_json(current_user)})


@bp.route("/auth/signup", methods=["POST"])
@limiter.limit(_limit)
def signup():
    d = _body()
    email = str(d.get("email", "")).strip().lower()
    name = str(d.get("display_name", "")).strip()
    password = d.get("password", "")
    role = str(d.get("role", "farmer")).strip()
    evidence = str(d.get("role_evidence", "")).strip()[:2000]

    if not EMAIL_RE.match(email) or len(email) > 255:
        return _err("invalid_email", "Enter a valid email address.")
    if not (1 <= len(name) <= 80):
        return _err("invalid_name", "Enter a name between 1 and 80 characters.")
    problem = _password_problem(password)
    if problem:
        return _err("weak_password", problem)
    if role not in COMMUNITY_ROLES:
        return _err("invalid_role", "Choose one of the listed roles.")
    if db.session.scalar(select(User).where(User.email == email)):
        return _err("email_taken", "An account with that email already exists. Sign in instead.", 409)

    u = User(email=email, display_name=name, password_hash=generate_password_hash(password))
    if role in PROFESSIONAL_ROLES:
        # Everyone starts as a farmer; the professional badge waits for an admin.
        u.requested_role, u.role_status, u.role_evidence = role, "pending", evidence or None
    db.session.add(u)
    db.session.commit()
    send_verification_email(u)
    return _complete_login(u, remember=bool(d.get("remember", True)))


@bp.route("/auth/login", methods=["POST"])
@limiter.limit(_limit)
def login():
    d = _body()
    email = str(d.get("email", "")).strip().lower()
    password = str(d.get("password", ""))
    u = db.session.scalar(select(User).where(User.email == email)) if email else None
    if not check_password_hash(u.password_hash if u else _DUMMY_HASH, password) or u is None:
        return _err("invalid_credentials", "That email and password don't match.", 401)
    if u.mfa_enabled:
        session["mfa_pending"] = {"uid": u.id, "at": int(time.time()),
                                  "remember": bool(d.get("remember", True))}
        return jsonify({"mfa_required": True})
    return _complete_login(u, remember=bool(d.get("remember", True)))


@bp.route("/auth/login/mfa", methods=["POST"])
@limiter.limit(_limit)
def login_mfa():
    pending = session.get("mfa_pending")
    if not pending or time.time() - pending.get("at", 0) > MFA_PENDING_MAX_AGE:
        session.pop("mfa_pending", None)
        return _err("mfa_expired", "Sign in again; the code step timed out.", 401)
    u = db.session.get(User, pending["uid"])
    code = str(_body().get("code", ""))
    if u is None or not u.mfa_enabled:
        session.pop("mfa_pending", None)
        return _err("mfa_expired", "Sign in again.", 401)
    if _verify_totp(u, code) or _use_recovery_code(u, code):
        return _complete_login(u, remember=pending.get("remember", True))
    db.session.commit()
    return _err("invalid_code", "That code didn't work. Try the newest one from your app.", 401)


@bp.route("/auth/logout", methods=["POST"])
def logout():
    # Clear first: logout_user() then leaves its "forget the remember-me
    # cookie" marker in the fresh session. The other order wipes that marker,
    # and the cookie silently signs the person back in.
    session.clear()
    logout_user()
    return jsonify({"ok": True})


# ── Email verification and password reset ─────────────────────────────

@bp.route("/auth/verify-email")
def verify_email():
    token = request.args.get("token", "")
    try:
        data = _serializer("verify-email").loads(token, max_age=VERIFY_MAX_AGE)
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
@limiter.limit(_limit)
def forgot_password():
    email = str(_body().get("email", "")).strip().lower()
    u = db.session.scalar(select(User).where(User.email == email)) if email else None
    if u:
        _send_reset_email(u)
    # Same answer either way, so this cannot be used to find accounts.
    return jsonify({"ok": True, "message": "If that email has an account, a reset link is on its way."})


@bp.route("/auth/reset-password", methods=["POST"])
@limiter.limit(_limit)
def reset_password():
    d = _body()
    try:
        data = _serializer("reset-password").loads(str(d.get("token", "")), max_age=RESET_MAX_AGE)
    except SignatureExpired:
        return _err("link_expired", "That reset link has expired. Ask for a new one.")
    except BadSignature:
        return _err("link_invalid", "That reset link is not valid.")
    u = db.session.get(User, data.get("uid"))
    if u is None or u.password_hash[-16:] != data.get("ph"):
        return _err("link_used", "That reset link was already used. Ask for a new one.")
    problem = _password_problem(d.get("password", ""))
    if problem:
        return _err("weak_password", problem)
    u.password_hash = generate_password_hash(d["password"])
    # Following a link from the inbox also proves the address.
    u.email_verified_at = u.email_verified_at or utcnow()
    db.session.commit()
    return jsonify({"ok": True, "mfa_required": u.mfa_enabled})


# ── Account settings ──────────────────────────────────────────────────

@bp.route("/account/profile", methods=["PATCH"])
@login_required
def update_profile():
    name = str(_body().get("display_name", "")).strip()
    if not (1 <= len(name) <= 80):
        return _err("invalid_name", "Enter a name between 1 and 80 characters.")
    current_user.display_name = name
    db.session.commit()
    return jsonify({"user": user_json(current_user)})


@bp.route("/account/password", methods=["POST"])
@login_required
@limiter.limit(_limit)
def change_password():
    d = _body()
    if not check_password_hash(current_user.password_hash, str(d.get("current_password", ""))):
        return _err("wrong_password", "Your current password is not right.", 403)
    problem = _password_problem(d.get("new_password", ""))
    if problem:
        return _err("weak_password", problem)
    current_user.password_hash = generate_password_hash(d["new_password"])
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/account/role", methods=["POST"])
@login_required
def request_role():
    d = _body()
    role = str(d.get("role", "")).strip()
    u = current_user
    if role == "farmer":
        u.role, u.requested_role, u.role_status, u.role_evidence = "farmer", None, "none", None
        db.session.commit()
        return jsonify({"user": user_json(u)})
    if role not in PROFESSIONAL_ROLES:
        return _err("invalid_role", "Choose one of the listed roles.")
    if u.email_verified_at is None:
        return _err("email_unverified", "Confirm your email before asking for a professional role.", 403)
    u.requested_role, u.role_status = role, "pending"
    u.role_evidence = str(d.get("evidence", "")).strip()[:2000] or None
    db.session.commit()
    return jsonify({"user": user_json(u)})


@bp.route("/account/mfa/setup", methods=["POST"])
@login_required
def mfa_setup():
    if current_user.mfa_enabled:
        return _err("mfa_already_on", "Two-step sign-in is already on.")
    secret = pyotp.random_base32()
    session["mfa_setup_secret"] = secret
    uri = pyotp.TOTP(secret).provisioning_uri(name=current_user.email, issuer_name="PhytoScan")
    qr = segno.make(uri, error="m").svg_data_uri(scale=5, border=2, dark="#1c2b22")
    return jsonify({"secret": secret, "otpauth_uri": uri, "qr_svg": qr})


@bp.route("/account/mfa/enable", methods=["POST"])
@login_required
def mfa_enable():
    secret = session.get("mfa_setup_secret")
    if not secret:
        return _err("mfa_setup_missing", "Start the setup again.")
    if not _verify_totp(current_user, _body().get("code", ""), secret=secret):
        return _err("invalid_code", "That code didn't match. Check your phone's clock and try the newest code.")
    current_user.mfa_secret = secret
    current_user.mfa_enabled = True
    codes = _new_recovery_codes(current_user)
    db.session.commit()
    session.pop("mfa_setup_secret", None)
    return jsonify({"user": user_json(current_user), "recovery_codes": codes})


@bp.route("/account/mfa/disable", methods=["POST"])
@login_required
@limiter.limit(_limit)
def mfa_disable():
    d = _body()
    if not check_password_hash(current_user.password_hash, str(d.get("password", ""))):
        return _err("wrong_password", "Your password is not right.", 403)
    u = current_user
    u.mfa_enabled, u.mfa_secret, u.mfa_last_counter = False, None, None
    for rc in list(u.recovery_codes):
        db.session.delete(rc)
    db.session.commit()
    return jsonify({"user": user_json(u)})


@bp.route("/account/mfa/recovery-codes", methods=["POST"])
@login_required
@limiter.limit(_limit)
def mfa_new_recovery_codes():
    if not current_user.mfa_enabled:
        return _err("mfa_off", "Turn on two-step sign-in first.")
    if not check_password_hash(current_user.password_hash, str(_body().get("password", ""))):
        return _err("wrong_password", "Your password is not right.", 403)
    codes = _new_recovery_codes(current_user)
    db.session.commit()
    return jsonify({"recovery_codes": codes})


@bp.route("/account/export")
@login_required
def export_data():
    """Everything stored about the person, as one JSON file (photos excluded)."""
    u = current_user
    scans = db.session.scalars(select(Scan).where(Scan.user_id == u.id).order_by(Scan.scanned_at))
    payload = {
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "account": user_json(u),
        "scans": [{
            "scan_id": s.id, "scanned_at": s.scanned_at.strftime("%Y-%m-%d %H:%M:%S"),
            "disease_id": s.disease_id, "disease_name": s.disease_name,
            "confidence": s.confidence, "affected_area": s.affected_area,
            "severity": s.severity, "model": s.model_source,
            "top3": json.loads(s.top3_json or "[]"),
            "latitude": s.latitude, "longitude": s.longitude,
            "original_filename": s.upload.original_name if s.upload else None,
            "visibility": s.visibility,
        } for s in scans],
        "notes": [{
            "note_id": n.id, "scan_id": n.scan_id, "body": n.body, "visibility": n.visibility,
            "created_at": n.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "edited_at": n.edited_at.strftime("%Y-%m-%d %H:%M:%S") if n.edited_at else None,
        } for n in u.notes],
    }
    buf = io.BytesIO(json.dumps(payload, indent=2).encode("utf-8"))
    return send_file(buf, mimetype="application/json", as_attachment=True,
                     download_name=f"phytoscan-export-{u.id}.json")


@bp.route("/account/delete", methods=["POST"])
@login_required
@limiter.limit(_limit)
def delete_account():
    if not check_password_hash(current_user.password_hash, str(_body().get("password", ""))):
        return _err("wrong_password", "Your password is not right.", 403)
    u = db.session.get(User, current_user.id)
    store = get_storage()
    for s in u.scans:
        store.delete(s.heatmap_key)
    for up in u.uploads:
        store.delete(up.photo_key)
    store.remove_owner(u.id)
    session.clear()
    logout_user()                 # after clear(), so the remember-me cookie is removed
    db.session.delete(u)          # cascades to scans, uploads, recovery codes
    db.session.commit()
    return jsonify({"ok": True})


# ── Admin: professional role verification ─────────────────────────────

def _admin_only():
    if not (current_user.is_authenticated and current_user.is_admin):
        return _err("forbidden", "Admins only.", 403)
    return None


@bp.route("/admin/role-requests")
@login_required
def role_requests():
    denied = _admin_only()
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
    denied = _admin_only()
    if denied:
        return denied
    decision = str(_body().get("decision", ""))
    u = db.session.get(User, user_id)
    if u is None or u.role_status != "pending":
        return _err("not_found", "No pending request for that person.", 404)
    if decision == "approve":
        u.role, u.role_status = u.requested_role, "verified"
    elif decision == "reject":
        u.role_status = "rejected"
    else:
        return _err("invalid_decision", "Decision must be approve or reject.")
    u.role_reviewed_at = utcnow()
    db.session.commit()
    return jsonify({"ok": True, "user": user_json(u)})
