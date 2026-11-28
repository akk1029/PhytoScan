"""Accounts: sign-up, sign-in, MFA, email links, roles, export, deletion, CSRF."""

import io
import json
import os
import re
import time

import pyotp
import pytest

from tests.conftest import PASSWORD, image_bytes, signup


def last_email(app):
    return app.extensions["sent_emails"][-1]


def link_token(email: dict) -> str:
    return re.search(r"token=([\w.\-]+)|#reset=([\w.\-]+)", email["body"]).group(1) or \
        re.search(r"#reset=([\w.\-]+)", email["body"]).group(1)


# ── Sign-up and sign-in ───────────────────────────────────────────────

def test_signup_signs_in_and_logout_signs_out(anon, app):
    user = signup(anon)
    assert user["email"] == "farmer@example.com" and user["role"] == "farmer"
    assert user["email_verified"] is False
    assert anon.get("/auth/me").status_code == 200
    assert anon.post("/auth/logout").status_code == 200
    assert anon.get("/auth/me").status_code == 401


def test_signup_validation(anon):
    bad = [
        ({"email": "nope", "display_name": "A", "password": PASSWORD}, "invalid_email"),
        ({"email": "a@b.co", "display_name": "", "password": PASSWORD}, "invalid_name"),
        ({"email": "a@b.co", "display_name": "A", "password": "short"}, "weak_password"),
        ({"email": "a@b.co", "display_name": "A", "password": PASSWORD, "role": "king"}, "invalid_role"),
    ]
    for body, code in bad:
        r = anon.post("/auth/signup", json=body)
        assert r.status_code == 400 and r.get_json()["error"] == code


def test_duplicate_email_is_rejected(anon):
    signup(anon)
    r = anon.post("/auth/signup", json={"email": "FARMER@example.com", "display_name": "B",
                                        "password": PASSWORD})
    assert r.status_code == 409


def test_login_wrong_password_gives_one_generic_error(anon, app):
    signup(anon)
    anon.post("/auth/logout")
    wrong = anon.post("/auth/login", json={"email": "farmer@example.com", "password": "x" * 12})
    unknown = anon.post("/auth/login", json={"email": "nobody@example.com", "password": "x" * 12})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.get_json() == unknown.get_json()          # no hint which part was wrong
    ok = anon.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD})
    assert ok.status_code == 200


def test_passwords_are_hashed(anon, app):
    signup(anon)
    from phytoscan.database.models import User, db
    with app.app_context():
        u = db.session.query(User).one()
        assert PASSWORD not in u.password_hash


# ── Email verification and password reset ─────────────────────────────

def test_email_verification_link(anon, app):
    signup(anon)
    token = re.search(r"token=([\w.\-]+)", last_email(app)["body"]).group(1)
    r = anon.get(f"/auth/verify-email?token={token}")
    assert r.status_code == 302 and "notice=verified" in r.headers["Location"]
    assert anon.get("/auth/me").get_json()["user"]["email_verified"] is True
    bad = anon.get("/auth/verify-email?token=tampered")
    assert "verify-invalid" in bad.headers["Location"]


def test_password_reset_flow_and_single_use_link(anon, app):
    signup(anon)
    anon.post("/auth/logout")
    r = anon.post("/auth/forgot-password", json={"email": "farmer@example.com"})
    unknown = anon.post("/auth/forgot-password", json={"email": "nobody@example.com"})
    assert r.get_json() == unknown.get_json()               # same answer either way
    token = re.search(r"#reset=([\w.\-]+)", last_email(app)["body"]).group(1)
    new_pw = "a brand new password"
    assert anon.post("/auth/reset-password", json={"token": token, "password": new_pw}).status_code == 200
    again = anon.post("/auth/reset-password", json={"token": token, "password": "yet another one!"})
    assert again.get_json()["error"] == "link_used"
    assert anon.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD}).status_code == 401
    assert anon.post("/auth/login", json={"email": "farmer@example.com", "password": new_pw}).status_code == 200


def test_change_password_needs_current_password(client):
    r = client.post("/account/password", json={"current_password": "wrong one!!", "new_password": "x" * 12})
    assert r.status_code == 403
    r = client.post("/account/password", json={"current_password": PASSWORD, "new_password": "x" * 12})
    assert r.status_code == 200


# ── Two-step sign-in (TOTP) ───────────────────────────────────────────

def enable_mfa(client):
    secret = client.post("/account/mfa/setup").get_json()["secret"]
    code = pyotp.TOTP(secret).now()
    r = client.post("/account/mfa/enable", json={"code": code})
    assert r.status_code == 200, r.get_json()
    return secret, r.get_json()["recovery_codes"]


def test_mfa_setup_shows_qr_and_rejects_wrong_code(client):
    setup = client.post("/account/mfa/setup").get_json()
    assert setup["qr_svg"].startswith("data:image/svg+xml")
    assert setup["otpauth_uri"].startswith("otpauth://totp/PhytoScan:")
    assert client.post("/account/mfa/enable", json={"code": "000000"}).status_code == 400


def test_mfa_login_requires_code_and_blocks_replay(client):
    secret, _ = enable_mfa(client)
    client.post("/auth/logout")
    r = client.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD})
    assert r.get_json() == {"mfa_required": True}
    assert client.get("/auth/me").status_code == 401        # password alone is not enough
    assert client.post("/auth/login/mfa", json={"code": "123456"}).status_code == 401
    next_code = pyotp.TOTP(secret).at(int(time.time()) + 30)  # the enable step used the current one
    assert client.post("/auth/login/mfa", json={"code": next_code}).status_code == 200
    # The same code cannot be used twice.
    client.post("/auth/logout")
    client.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD})
    assert client.post("/auth/login/mfa", json={"code": next_code}).status_code == 401


def test_recovery_code_works_once(client):
    _, codes = enable_mfa(client)
    assert len(codes) == 10
    for expected in (200, 401):
        client.post("/auth/logout")
        client.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD})
        assert client.post("/auth/login/mfa", json={"code": codes[0]}).status_code == expected


def test_turning_off_mfa_needs_password(client):
    enable_mfa(client)
    assert client.post("/account/mfa/disable", json={"password": "wrong one!!"}).status_code == 403
    r = client.post("/account/mfa/disable", json={"password": PASSWORD})
    assert r.get_json()["user"]["mfa_enabled"] is False


# ── Roles ─────────────────────────────────────────────────────────────

def test_professional_signup_waits_for_admin(anon):
    u = signup(anon, role="agronomist", role_evidence="Dept. of Agriculture, licence 123")
    assert u["role"] == "farmer" and u["requested_role"] == "agronomist"
    assert u["role_status"] == "pending" and u["verified_professional"] is False


def test_role_request_needs_confirmed_email(client):
    r = client.post("/account/role", json={"role": "researcher", "evidence": "University lab"})
    assert r.status_code == 403 and r.get_json()["error"] == "email_unverified"


def test_admin_approves_role(make_app):
    app = make_app()
    applicant, admin, outsider = app.test_client(), app.test_client(), app.test_client()
    uid = signup(applicant, email="pro@example.com", role="extension_officer", role_evidence="Extension office")["id"]
    signup(admin, email="admin@example.com")
    signup(outsider, email="nosy@example.com")
    from phytoscan.database.models import User, db
    with app.app_context():
        db.session.query(User).filter_by(email="admin@example.com").one().is_admin = True
        db.session.commit()
    assert outsider.get("/admin/role-requests").status_code == 403
    assert outsider.post(f"/admin/role-requests/{uid}", json={"decision": "approve"}).status_code == 403
    pending = admin.get("/admin/role-requests").get_json()["requests"]
    assert [p["user_id"] for p in pending] == [uid]
    r = admin.post(f"/admin/role-requests/{uid}", json={"decision": "approve"})
    assert r.get_json()["user"]["role"] == "extension_officer"
    assert applicant.get("/auth/me").get_json()["user"]["verified_professional"] is True


# ── Your data ─────────────────────────────────────────────────────────

def scan(client):
    data = {"image": (io.BytesIO(image_bytes()), "leaf.png"), "crop": "rice"}
    return client.post("/analyze", data=data, content_type="multipart/form-data").get_json()


def test_export_contains_your_scans(client):
    scan(client)
    r = client.get("/account/export")
    assert r.headers["Content-Disposition"].startswith("attachment")
    data = json.loads(r.data)
    assert data["account"]["email"] == "farmer@example.com"
    assert len(data["scans"]) == 1


def test_delete_account_removes_everything(client, app):
    scan(client)
    assert client.post("/account/delete", json={"password": "wrong one!!"}).status_code == 403
    assert client.post("/account/delete", json={"password": PASSWORD}).status_code == 200
    assert client.get("/auth/me").status_code == 401
    from phytoscan.database.models import Scan, Upload, User, db
    with app.app_context():
        assert db.session.query(User).count() == 0
        assert db.session.query(Scan).count() == 0
        assert db.session.query(Upload).count() == 0
    assert os.listdir(app.config["PHOTO_DIR"]) == []        # files and the person's folder


# ── CSRF ──────────────────────────────────────────────────────────────

def test_change_requests_need_csrf_token(make_app):
    c = make_app(WTF_CSRF_ENABLED=True).test_client()
    r = c.post("/auth/login", json={"email": "a@b.co", "password": PASSWORD})
    assert r.status_code == 400 and r.get_json()["error"] == "csrf_failed"
    token = c.get("/auth/csrf").get_json()["csrf_token"]
    r = c.post("/auth/login", json={"email": "a@b.co", "password": PASSWORD},
               headers={"X-CSRFToken": token})
    assert r.status_code == 401                               # got past CSRF; just no account


# ── Invite-only sign-up ───────────────────────────────────────────────

def test_invite_list_limits_sign_up(make_app):
    app = make_app(SIGNUP_ALLOWLIST="ana@example.com, @farm.my")
    c = app.test_client()
    ok = lambda email: c.post("/auth/signup", json={"email": email, "display_name": "X",
                                                    "password": PASSWORD}).status_code
    assert ok("Ana@Example.com") == 200
    c.post("/auth/logout")
    assert ok("siti@farm.my") == 200
    c.post("/auth/logout")
    r = c.post("/auth/signup", json={"email": "stranger@example.org", "display_name": "X", "password": PASSWORD})
    assert r.status_code == 403 and r.get_json()["error"] == "invite_only"


def test_existing_accounts_still_sign_in_when_invite_only(make_app):
    app = make_app()
    signup(app.test_client(), email="early@example.com")
    locked = make_app(SIGNUP_ALLOWLIST="someone-else@example.com")
    r = locked.test_client().post("/auth/login", json={"email": "early@example.com", "password": PASSWORD})
    assert r.status_code == 200
