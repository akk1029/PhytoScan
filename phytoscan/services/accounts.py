"""
phytoscan/services/accounts.py — accounts: tokens, emails, passwords, two-step sign-in.

Emailed links are signed, time-limited tokens. Two-step sign-in uses TOTP
(authenticator apps) with replay protection and hashed one-time recovery
codes; the TOTP secret is stored encrypted (secretbox).
"""

import hashlib
import hmac
import re
import secrets
import time

import pyotp
from flask import current_app, request, url_for
from flask_login import login_user
from itsdangerous import URLSafeTimedSerializer
from werkzeug.security import generate_password_hash

from phytoscan.database.models import COMMUNITY_ROLES, RecoveryCode, User, db, utcnow
from phytoscan.services.mailer import send_email
from phytoscan.services.secretbox import SecretUnreadable, is_sealed, seal, unseal


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


VERIFY_MAX_AGE = 3 * 24 * 3600        # 3 days


RESET_MAX_AGE = 60 * 60               # 1 hour


EMAIL_CHANGE_MAX_AGE = 24 * 3600      # 1 day


MFA_PENDING_MAX_AGE = 5 * 60          # finish the code step within 5 minutes


RECOVERY_CODE_COUNT = 10


# Spent on unknown emails so a failed sign-in takes as long either way.
DUMMY_PASSWORD_HASH = generate_password_hash("not-a-real-password")


def token_serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=salt)


def public_base_url() -> str:
    return current_app.config["PUBLIC_BASE_URL"] or request.host_url.rstrip("/")


def password_problem(password: str):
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
        "country": u.country,
        "language": u.language,
        "email_digest": u.email_digest,
        "avatar_url": f"/avatars/{u.avatar_id}" if u.avatar_id else None,
        "created_at": u.created_at.strftime("%Y-%m-%d %H:%M:%S") if u.created_at else None,
    }


def send_verification_email(u: User) -> None:
    token = token_serializer("verify-email").dumps({"uid": u.id, "email": u.email})
    link = f"{public_base_url()}{url_for('auth.verify_email')}?token={token}"
    send_email(u.email, "Confirm your PhytoScan email",
               f"Hi {u.display_name},\n\nConfirm this is your email address:\n{link}\n\n"
               "The link works for 3 days. If you did not create a PhytoScan account, "
               "you can ignore this email.")


def send_reset_email(u: User) -> None:
    # Tied to the current password hash, so the link stops working once used.
    token = token_serializer("reset-password").dumps({"uid": u.id, "ph": u.password_hash[-16:]})
    link = f"{public_base_url()}/#reset={token}"
    send_email(u.email, "Reset your PhytoScan password",
               f"Hi {u.display_name},\n\nChoose a new password here:\n{link}\n\n"
               "The link works for 1 hour. If you did not ask for this, ignore this email; "
               "your password stays the same.")


def verify_totp(u: User, code: str, secret: str = None) -> bool:
    """Accept the current 30-second code or its neighbours, each only once."""
    code = re.sub(r"\s+", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", code):
        return False
    if secret is None:
        try:
            secret = unseal(u.mfa_secret)
        except SecretUnreadable:
            current_app.logger.error("MFA secret for user %s cannot be decrypted; "
                                     "was MFA_ENCRYPTION_KEY or SECRET_KEY changed?", u.id)
            return False
        if secret is None:
            return False
    totp = pyotp.TOTP(secret)
    now = int(time.time())
    for offset in (-1, 0, 1):
        counter = now // 30 + offset
        if hmac.compare_digest(totp.at(counter * 30), code):
            if u.mfa_last_counter is not None and counter <= u.mfa_last_counter:
                return False          # this code was already used
            u.mfa_last_counter = counter
            if u.mfa_secret and not is_sealed(u.mfa_secret):
                u.mfa_secret = seal(secret)              # upgrade a legacy plain-text secret
            return True
    return False


def sign_out_everywhere(u: User, keep_this_device: bool) -> None:
    """Invalidate every session and remember-me cookie; optionally keep this one."""
    remembered = bool(request.cookies.get(current_app.config.get("REMEMBER_COOKIE_NAME", "remember_token")))
    u.session_version = (u.session_version or 0) + 1
    db.session.commit()
    if keep_this_device:
        login_user(u, remember=remembered)


def hash_recovery_code(code: str) -> str:
    norm = re.sub(r"[^0-9a-z]", "", str(code or "").lower())
    return hashlib.sha256(norm.encode()).hexdigest()


def use_recovery_code(u: User, code: str) -> bool:
    digest = hash_recovery_code(code)
    for rc in u.recovery_codes:
        if rc.used_at is None and hmac.compare_digest(rc.code_hash, digest):
            rc.used_at = utcnow()
            return True
    return False


def new_recovery_codes(u: User) -> list:
    for rc in list(u.recovery_codes):
        db.session.delete(rc)
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = secrets.token_hex(5)                      # 10 hex characters
        codes.append(f"{raw[:5]}-{raw[5:]}")
        db.session.add(RecoveryCode(user=u, code_hash=hash_recovery_code(raw)))
    return codes


def may_sign_up(email: str) -> bool:
    """Whether this address may create an account (SIGNUP_ALLOWLIST; empty allows everyone)."""
    allowed = [a.strip().lower() for a in current_app.config["SIGNUP_ALLOWLIST"].split(",") if a.strip()]
    if not allowed:
        return True
    email = email.strip().lower()
    return any(email == a or (a.startswith("@") and email.endswith(a)) for a in allowed)


INVITE_ONLY_MESSAGE = "PhytoScan is invite-only for now. Ask the person who runs it to add your email address."
