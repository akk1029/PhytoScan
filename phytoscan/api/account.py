"""
phytoscan/api/account.py — your account settings, two-step sign-in, data export and deletion.
"""

import io
import json
from datetime import datetime, timezone

import pyotp
import segno
from flask import Blueprint, jsonify, send_file, session, url_for
from flask_login import current_user, login_required, logout_user
from sqlalchemy import select
from werkzeug.security import check_password_hash, generate_password_hash

from phytoscan.database.models import PROFESSIONAL_ROLES, Scan, User, db
from phytoscan.extensions import limiter
from phytoscan.http import auth_rate_limit, json_body, json_error
from phytoscan.services.access import VISIBILITIES
from phytoscan.services.accounts import (EMAIL_RE, new_recovery_codes, password_problem, public_base_url,
    sign_out_everywhere, token_serializer, user_json, verify_totp)
from phytoscan.services.mailer import send_email
from phytoscan.services.national import COUNTRY_NAMES, LANGUAGES
from phytoscan.services.secretbox import seal
from phytoscan.services.storage import get_storage


bp = Blueprint("account", __name__)


@bp.route("/account/profile", methods=["PATCH"])
@login_required
def update_profile():
    name = str(json_body().get("display_name", "")).strip()
    if not (1 <= len(name) <= 80):
        return json_error("invalid_name", "Enter a name between 1 and 80 characters.")
    current_user.display_name = name
    db.session.commit()
    return jsonify({"user": user_json(current_user)})


@bp.route("/account/password", methods=["POST"])
@login_required
@limiter.limit(auth_rate_limit)
def change_password():
    d = json_body()
    if not check_password_hash(current_user.password_hash, str(d.get("current_password", ""))):
        return json_error("wrong_password", "Your current password is not right.", 403)
    problem = password_problem(d.get("new_password", ""))
    if problem:
        return json_error("weak_password", problem)
    current_user.password_hash = generate_password_hash(d["new_password"])
    sign_out_everywhere(current_user, keep_this_device=True)
    return jsonify({"ok": True})


@bp.route("/account/role", methods=["POST"])
@login_required
def request_role():
    d = json_body()
    role = str(d.get("role", "")).strip()
    u = current_user
    if role == "farmer":
        u.role, u.requested_role, u.role_status, u.role_evidence = "farmer", None, "none", None
        db.session.commit()
        return jsonify({"user": user_json(u)})
    if role not in PROFESSIONAL_ROLES:
        return json_error("invalid_role", "Choose one of the listed roles.")
    if u.email_verified_at is None:
        return json_error("email_unverified", "Confirm your email before asking for a professional role.", 403)
    u.requested_role, u.role_status = role, "pending"
    u.role_evidence = str(d.get("evidence", "")).strip()[:2000] or None
    db.session.commit()
    return jsonify({"user": user_json(u)})


@bp.route("/account/mfa/setup", methods=["POST"])
@login_required
def mfa_setup():
    if current_user.mfa_enabled:
        return json_error("mfa_already_on", "Two-step sign-in is already on.")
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
        return json_error("mfa_setup_missing", "Start the setup again.")
    if not verify_totp(current_user, json_body().get("code", ""), secret=secret):
        return json_error("invalid_code", "That code didn't match. Check your phone's clock and try the newest code.")
    current_user.mfa_secret = seal(secret)
    current_user.mfa_enabled = True
    codes = new_recovery_codes(current_user)
    db.session.commit()
    session.pop("mfa_setup_secret", None)
    return jsonify({"user": user_json(current_user), "recovery_codes": codes})


@bp.route("/account/mfa/disable", methods=["POST"])
@login_required
@limiter.limit(auth_rate_limit)
def mfa_disable():
    d = json_body()
    if not check_password_hash(current_user.password_hash, str(d.get("password", ""))):
        return json_error("wrong_password", "Your password is not right.", 403)
    u = current_user
    u.mfa_enabled, u.mfa_secret, u.mfa_last_counter = False, None, None
    for rc in list(u.recovery_codes):
        db.session.delete(rc)
    db.session.commit()
    return jsonify({"user": user_json(u)})


@bp.route("/account/mfa/recovery-codes", methods=["POST"])
@login_required
@limiter.limit(auth_rate_limit)
def mfa_new_recovery_codes():
    if not current_user.mfa_enabled:
        return json_error("mfa_off", "Turn on two-step sign-in first.")
    if not check_password_hash(current_user.password_hash, str(json_body().get("password", ""))):
        return json_error("wrong_password", "Your password is not right.", 403)
    codes = new_recovery_codes(current_user)
    db.session.commit()
    return jsonify({"recovery_codes": codes})


@bp.route("/account/sessions/revoke", methods=["POST"])
@login_required
@limiter.limit(auth_rate_limit)
def revoke_sessions():
    """Sign out every other device. This one stays signed in."""
    if not check_password_hash(current_user.password_hash, str(json_body().get("password", ""))):
        return json_error("wrong_password", "Your password is not right.", 403)
    sign_out_everywhere(current_user, keep_this_device=True)
    return jsonify({"ok": True})


@bp.route("/account/email", methods=["POST"])
@login_required
@limiter.limit(auth_rate_limit)
def change_email():
    """Send a confirmation link to the new address; nothing changes until it is used."""
    d = json_body()
    if not check_password_hash(current_user.password_hash, str(d.get("password", ""))):
        return json_error("wrong_password", "Your password is not right.", 403)
    new = str(d.get("email", "")).strip().lower()
    if not EMAIL_RE.match(new) or len(new) > 255:
        return json_error("invalid_email", "Enter a valid email address.")
    if new == current_user.email:
        return json_error("same_email", "That is already your email address.")
    if db.session.scalar(select(User.id).where(User.email == new)):
        return json_error("email_taken", "Another account uses that email address.")
    u = current_user
    token = token_serializer("change-email").dumps({"uid": u.id, "old": u.email, "new": new})
    link = f"{public_base_url()}{url_for('auth.confirm_email_change')}?token={token}"
    send_email(new, "Confirm your new PhytoScan email",
               f"Hi {u.display_name},\n\nConfirm this address for your PhytoScan account:\n{link}\n\n"
               "The link works for 1 day. If you did not ask for this, ignore this email.")
    send_email(u.email, "Your PhytoScan email may change",
               f"Hi {u.display_name},\n\nSomeone signed in to your account asked to change its email "
               f"address to {new}. Nothing changes until that address confirms.\n\n"
               "If this was not you, change your password now.")
    return jsonify({"ok": True, "message": f"Check {new} for a confirmation link."})


@bp.route("/account/export")
@login_required
def export_data():
    """Everything stored about the person, as one JSON file (photos excluded)."""
    u = current_user
    scans = db.session.scalars(select(Scan).where(Scan.user_id == u.id).order_by(Scan.scanned_at))
    payload = {
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "account": user_json(u),
        "profile_picture": "kept (download it from your profile)" if u.avatar_key else None,
        "scans": [{
            "scan_id": s.id, "scanned_at": s.scanned_at.strftime("%Y-%m-%d %H:%M:%S"),
            "disease_id": s.disease_id, "disease_name": s.disease_name,
            "confidence": s.confidence, "affected_area": s.affected_area,
            "severity": s.severity, "model": s.model_source,
            "top3": json.loads(s.top3_json or "[]"),
            "latitude": s.latitude, "longitude": s.longitude,
            "original_filename": s.upload.original_name if s.upload else None,
            "visibility": s.visibility,
            "field_id": s.field_id,
            "alert_status": s.alert_status, "alert_note": s.alert_note,
        } for s in scans],
        "fields": [{
            "field_id": f.id, "name": f.name, "latitude": f.latitude, "longitude": f.longitude,
            "variety": f.variety,
            "sowing_date": f.sowing_date.isoformat() if f.sowing_date else None,
            "duration_days": f.duration_days, "alert_radius_km": f.alert_radius_km,
            "alerts_on": f.alerts_on,
            "outbreak_checks": [{"disease_id": c.disease_id, "note": c.note,
                                 "checked_at": c.checked_at.strftime("%Y-%m-%d %H:%M:%S")}
                                for c in f.checks],
        } for f in u.fields],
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
@limiter.limit(auth_rate_limit)
def delete_account():
    if not check_password_hash(current_user.password_hash, str(json_body().get("password", ""))):
        return json_error("wrong_password", "Your password is not right.", 403)
    u = db.session.get(User, current_user.id)
    store = get_storage()
    for s in u.scans:
        store.delete(s.heatmap_key)
    for up in u.uploads:
        store.delete(up.photo_key)
    store.delete(u.avatar_key)
    store.remove_owner(u.id)
    session.clear()
    logout_user()                 # after clear(), so the remember-me cookie is removed
    db.session.delete(u)          # cascades to scans, uploads, recovery codes
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/account/preferences", methods=["PATCH"])
@login_required
def update_preferences():
    d = json_body()
    if "default_visibility" in d:
        v = str(d["default_visibility"])
        if v not in VISIBILITIES:
            return json_error("invalid_visibility", "Visibility must be private or public.")
        if v == "public" and current_user.email_verified_at is None:
            return json_error("email_unverified", "Confirm your email before sharing scans.", 403)
        current_user.default_visibility = v
    if "country" in d:
        c = d["country"]
        if c in (None, ""):
            current_user.country = None
        elif str(c).upper() in COUNTRY_NAMES:
            current_user.country = str(c).upper()
        else:
            return json_error("invalid_country", "Choose a country from the list.")
    if "language" in d:
        if d["language"] not in LANGUAGES:
            return json_error("invalid_language", "Choose a language from the list.")
        current_user.language = d["language"]
    if "email_digest" in d:
        current_user.email_digest = bool(d["email_digest"])
    db.session.commit()
    return jsonify({"user": user_json(current_user)})
