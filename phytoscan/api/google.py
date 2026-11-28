"""
phytoscan/api/google.py — "Sign in with Google" (OpenID Connect, authorization code flow).

Off unless GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are set. The code is
swapped for an ID token directly with Google over TLS (OpenID Connect Core
3.1.3.7); audience, issuer, expiry, nonce and verified email are checked.
Two-step sign-in still applies afterwards.
"""

import base64
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import Blueprint, current_app, jsonify, redirect, request, session
from flask_login import login_user
from sqlalchemy import select
from werkzeug.security import generate_password_hash

from phytoscan.database.models import User, db, utcnow
from phytoscan.extensions import limiter
from phytoscan.services.accounts import may_sign_up


bp = Blueprint("google_auth", __name__)


AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"


TOKEN_URL = "https://oauth2.googleapis.com/token"


ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


STATE_MAX_AGE = 10 * 60


def google_sign_in_enabled() -> bool:
    c = current_app.config
    return bool(c.get("GOOGLE_CLIENT_ID") and c.get("GOOGLE_CLIENT_SECRET"))


def _redirect_uri() -> str:
    base = (current_app.config.get("PUBLIC_BASE_URL") or request.host_url).rstrip("/")
    return base + "/auth/google/callback"


def _exchange_code(code: str) -> dict:
    """Swap the one-time code for tokens, server to server. Replaced in tests."""
    data = urllib.parse.urlencode({
        "code": code, "client_id": current_app.config["GOOGLE_CLIENT_ID"],
        "client_secret": current_app.config["GOOGLE_CLIENT_SECRET"],
        "redirect_uri": _redirect_uri(), "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


def _claims(id_token: str) -> dict:
    payload = id_token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


def _fail(reason: str):
    current_app.logger.warning("Google sign-in failed: %s", reason)
    return redirect("/?notice=google-failed")


@bp.route("/auth/providers")
def providers():
    return jsonify({"google": google_sign_in_enabled()})


@bp.route("/auth/google/start")
@limiter.limit("20 per hour")
def start():
    if not google_sign_in_enabled():
        return jsonify({"error": "not_found", "message": "Google sign-in is not set up."}), 404
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    session["google_oauth"] = {"state": state, "nonce": nonce, "at": int(time.time()),
                               "remember": request.args.get("remember", "1") != "0"}
    params = {"client_id": current_app.config["GOOGLE_CLIENT_ID"], "redirect_uri": _redirect_uri(),
              "response_type": "code", "scope": "openid email profile", "state": state,
              "nonce": nonce, "prompt": "select_account"}
    return redirect(AUTH_URL + "?" + urllib.parse.urlencode(params))


@bp.route("/auth/google/callback")
@limiter.limit("20 per hour")
def callback():
    pending = session.pop("google_oauth", None)
    if not google_sign_in_enabled() or not pending:
        return _fail("no pending sign-in")
    if time.time() - pending["at"] > STATE_MAX_AGE:
        return _fail("took too long")
    if not secrets.compare_digest(str(request.args.get("state", "")), pending["state"]):
        return _fail("state mismatch")
    if request.args.get("error") or not request.args.get("code"):
        return redirect("/?notice=google-cancelled")
    try:
        tokens = _exchange_code(request.args["code"])
        claims = _claims(tokens["id_token"])
    except Exception as exc:                       # network, bad JSON, missing token
        return _fail(f"token exchange: {exc}")
    if claims.get("aud") != current_app.config["GOOGLE_CLIENT_ID"]:
        return _fail("wrong audience")
    if claims.get("iss") not in ISSUERS or int(claims.get("exp", 0)) < time.time():
        return _fail("wrong issuer or expired")
    if not secrets.compare_digest(str(claims.get("nonce", "")), pending["nonce"]):
        return _fail("nonce mismatch")
    email = str(claims.get("email", "")).strip().lower()
    if not email or claims.get("email_verified") is not True:
        return _fail("email not verified by Google")

    sub = str(claims["sub"])
    u = db.session.scalar(select(User).where(User.google_sub == sub))
    if u is None:
        u = db.session.scalar(select(User).where(User.email == email))
        if u is None and not may_sign_up(email):
            return redirect("/?notice=invite-only")
        if u is None:
            name = str(claims.get("name") or email.split("@")[0])[:80]
            # A random password nobody knows; "forgot password" sets a real one.
            u = User(email=email, display_name=name, role="farmer",
                     password_hash=generate_password_hash(secrets.token_urlsafe(32)))
            db.session.add(u)
        u.google_sub = sub
    u.email_verified_at = u.email_verified_at or utcnow()   # Google verified the address
    db.session.commit()

    if u.mfa_enabled:
        session["mfa_pending"] = {"uid": u.id, "at": int(time.time()), "remember": pending["remember"]}
        return redirect("/?notice=mfa-needed")
    login_user(u, remember=pending["remember"])
    u.last_login_at = utcnow()
    db.session.commit()
    return redirect("/#home")
