"""The follow-ups: account security, national advice, notifications and digests,
blocking, replies and "helpful", seasons and flowering, "found it", S3
storage, Google sign-in, and hosting details."""

import io
import json
import re
from datetime import date, timedelta

import pytest

from tests.conftest import PASSWORD, signup
from tests.test_advice import set_disease
from tests.test_community import confirm_email, make_staff, post_scan, share
from tests.test_fields import HOME, add_field, ben_shares, pair  # noqa: F401 (fixture)


def last_link(app, path):
    body = app.extensions["sent_emails"][-1]["body"]
    return re.search(r"http://\S+" + re.escape(path) + r"\S*", body).group(0)


@pytest.fixture
def three(make_app):
    """Ana, Ben and Cai with confirmed emails, each on their own client."""
    app = make_app()
    out = [app]
    for email, name in (("ana@example.com", "Ana"), ("ben@example.com", "Ben"), ("cai@example.com", "Cai")):
        c = app.test_client()
        signup(c, email=email, name=name)
        confirm_email(app, email)
        out.append(c)
    return out


# ── MFA secrets at rest ───────────────────────────────────────────────

def _enable_mfa(client):
    import pyotp
    secret = client.post("/account/mfa/setup").get_json()["secret"]
    r = client.post("/account/mfa/enable", json={"code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200
    return secret


def test_mfa_secret_is_encrypted_at_rest(client, app):
    secret = _enable_mfa(client)
    from phytoscan.database.models import User, db
    with app.app_context():
        stored = db.session.query(User).one().mfa_secret
    assert stored.startswith("enc1:") and secret not in stored


def test_legacy_plain_secret_still_works_and_is_upgraded(client, app):
    import pyotp
    secret = _enable_mfa(client)
    from phytoscan.database.models import User, db
    with app.app_context():
        u = db.session.query(User).one()
        u.mfa_secret, u.mfa_last_counter = secret, None          # as stored before encryption
        db.session.commit()
    client.post("/auth/logout")
    assert client.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD}).get_json()["mfa_required"]
    assert client.post("/auth/login/mfa", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    with app.app_context():
        assert db.session.query(User).one().mfa_secret.startswith("enc1:")


def test_encrypt_mfa_secrets_command(client, app):
    secret = _enable_mfa(client)
    from phytoscan.database.models import User, db
    with app.app_context():
        db.session.query(User).one().mfa_secret = secret
        db.session.commit()
    result = app.test_cli_runner().invoke(args=["encrypt-mfa-secrets"])
    assert "Encrypted 1 MFA secret" in result.output
    with app.app_context():
        assert db.session.query(User).one().mfa_secret.startswith("enc1:")


# ── Sessions ──────────────────────────────────────────────────────────

def test_sign_out_other_devices(make_app):
    app = make_app()
    phone, laptop = app.test_client(), app.test_client()
    signup(phone)
    assert laptop.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD}).status_code == 200
    assert phone.post("/account/sessions/revoke", json={"password": "wrong"}).status_code == 403
    assert phone.post("/account/sessions/revoke", json={"password": PASSWORD}).status_code == 200
    assert phone.get("/auth/me").status_code == 200              # this device stays in
    assert laptop.get("/auth/me").status_code == 401             # the other is out


def test_password_change_signs_out_other_devices(make_app):
    app = make_app()
    a, b = app.test_client(), app.test_client()
    signup(a)
    b.post("/auth/login", json={"email": "farmer@example.com", "password": PASSWORD})
    r = a.post("/account/password", json={"current_password": PASSWORD, "new_password": "a whole new password"})
    assert r.status_code == 200
    assert a.get("/auth/me").status_code == 200 and b.get("/auth/me").status_code == 401


def test_sessions_from_before_versions_still_load(app):
    from phytoscan.database.models import User, db
    from phytoscan.extensions import _load_user
    with app.app_context():
        u = User(email="old@example.com", password_hash="x", display_name="Old")
        db.session.add(u)
        db.session.commit()
        assert _load_user(str(u.id)) is not None                 # "17", no version
        assert _load_user(f"{u.id}.0") is not None
        assert _load_user(f"{u.id}.1") is None


# ── Change email ──────────────────────────────────────────────────────

def test_change_email_needs_the_new_address_to_confirm(client, app):
    signup(app.test_client(), email="taken@example.com")
    assert client.post("/account/email", json={"email": "new@example.com", "password": "no"}).status_code == 403
    assert client.post("/account/email", json={"email": "taken@example.com", "password": PASSWORD}).status_code == 400
    r = client.post("/account/email", json={"email": "new@example.com", "password": PASSWORD})
    assert r.status_code == 200
    sent = app.extensions["sent_emails"]
    assert sent[-2]["to"] == "new@example.com" and sent[-1]["to"] == "farmer@example.com"   # old address warned
    link = re.search(r"http://\S+/auth/confirm-email-change\S*", sent[-2]["body"]).group(0)
    assert client.get("/auth/me").get_json()["user"]["email"] == "farmer@example.com"   # nothing yet
    r = client.get(link.replace("http://localhost", ""))
    assert r.status_code == 302 and "email-changed" in r.headers["Location"]
    me = client.get("/auth/me").get_json()["user"]
    assert me["email"] == "new@example.com" and me["email_verified"]
    assert "email-change-invalid" in client.get(link.replace("http://localhost", "")).headers["Location"]


# ── Country, language, national advice ────────────────────────────────

def test_country_and_language_preferences(client):
    r = client.patch("/account/preferences", json={"country": "my", "language": "ms"})
    assert r.get_json()["user"]["country"] == "MY" and r.get_json()["user"]["language"] == "ms"
    assert client.patch("/account/preferences", json={"country": "XX"}).status_code == 400
    assert client.patch("/account/preferences", json={"language": "fr"}).status_code == 400
    c = client.get("/countries").get_json()
    assert {"code": "MY", "name": "Malaysia", "has_sources": True} in c["countries"]


def test_malaysian_advice_lists_doa_active_ingredients(client, app):
    client.patch("/account/preferences", json={"country": "MY"})
    sid = post_scan(client)["scan_id"]
    set_disease(app, sid, "brown_spot")
    n = client.get(f"/scans/{sid}/advice").get_json()["national"]
    assert n["country"] == "MY" and n["local_name"] == "Bintik perang"
    assert "Propiconazole" in n["registered"][0]["active_ingredients"]
    assert "doa.gov.my" in n["source"]["url"]
    kinds = {g["id"] for g in n["general"]}
    assert "fungicide_rotation" in kinds and "blast_prevention" not in kinds


def test_tungro_uses_doas_lower_leafhopper_threshold_where_tungro_is(client, app):
    client.patch("/account/preferences", json={"country": "MY"})
    sid = post_scan(client)["scan_id"]
    set_disease(app, sid, "tungro")
    v = client.get(f"/scans/{sid}/advice").get_json()["national"]["vector"]
    assert v["applies"] == "tungro_area" and v["applied_threshold"]["adults"] == 1


def test_no_national_block_without_country_or_sources(client, app):
    sid = post_scan(client)["scan_id"]
    set_disease(app, sid, "brown_spot")
    assert client.get(f"/scans/{sid}/advice").get_json()["national"] is None
    client.patch("/account/preferences", json={"country": "VN"})     # no Vietnamese file yet
    assert client.get(f"/scans/{sid}/advice").get_json()["national"] is None


def test_national_file_has_no_banned_or_deregistered_products():
    from phytoscan.services.national import national_sources
    text = json.dumps(national_sources()["MY"]).lower()
    for banned in ("chlorpyrifos", "carbofuran", "streptomycin", "tetracycline"):
        assert banned not in text


def test_old_unsourced_lists_are_gone():
    import os
    from phytoscan.database.models import Disease
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = open(os.path.join(root, "data", "disease_db.json"), encoding="utf-8").read()
    assert "treatment" not in data and "prevention" not in data
    assert not hasattr(Disease, "treatment")


def test_check_sources_command(app):
    runner = app.test_cli_runner()
    ok = runner.invoke(args=["check-sources"])
    assert ok.exit_code == 0 and "IRRI" in ok.output and "Malaysia" in ok.output
    assert runner.invoke(args=["check-sources", "--max-age-days", "-1"]).exit_code == 1


# ── Notifications ─────────────────────────────────────────────────────

def _notes(client):
    return client.get("/notifications").get_json()


def test_notes_and_replies_notify_the_right_people(three):
    app, ana, ben, cai = three
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    nid = ben.post(f"/scans/{sid}/notes", json={"body": "Looks like blight"}).get_json()["note"]["id"]
    assert _notes(ana)["unread"] == 1 and "Ben wrote a note" in _notes(ana)["items"][0]["text"]
    cai.post(f"/scans/{sid}/notes", json={"body": "Agree", "parent_id": nid})
    assert "Cai replied" in _notes(ben)["items"][0]["text"]
    assert _notes(ana)["unread"] == 2                                   # the owner hears too
    ana.post(f"/scans/{sid}/notes", json={"body": "Thanks", "visibility": "public"})
    assert _notes(ana)["unread"] == 2                                   # never about yourself
    r = ana.post("/notifications/read", json={"all": True})
    assert r.get_json()["unread"] == 0


def test_moderation_hides_tell_the_author(three):
    app, ana, ben, cai = three
    make_staff(app, "cai@example.com")
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    ben.post(f"/scans/{sid}/report", json={"reason": "spam"})
    cai.post(f"/moderation/scans/{sid}", json={"action": "hide", "note": "Not a rice leaf"})
    assert "was hidden" in _notes(ana)["items"][0]["text"] and "Not a rice leaf" in _notes(ana)["items"][0]["text"]


def test_sharing_near_a_field_notifies_once_a_day(pair):
    app, ana, ben = pair
    add_field(ana)
    ben_shares(app, ben, "tungro", 14.15, 100.63)
    ben_shares(app, ben, "tungro", 14.16, 100.64)                      # same day, same disease
    ben_shares(app, ben, "brown_spot", 14.15, 100.62)
    items = _notes(ana)["items"]
    assert len(items) == 2 and all("km from North plot" in i["text"] for i in items)


def test_daily_digest_emails_new_updates_once(three):
    app, ana, ben, cai = three
    ana.patch("/account/preferences", json={"email_digest": True})
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    ben.post(f"/scans/{sid}/notes", json={"body": "Nice photo"})
    from phytoscan.services.notifications import send_digests
    with app.app_context():
        before = len(app.extensions.get("sent_emails", []))
        assert send_digests()["sent"] == 1
        mail = app.extensions["sent_emails"][-1]
        assert mail["to"] == "ana@example.com" and "Ben wrote a note" in mail["body"]
        assert send_digests()["sent"] == 0                               # nothing new the second time
        assert len(app.extensions["sent_emails"]) == before + 1


# ── Blocking ──────────────────────────────────────────────────────────

def test_blocking_hides_people_everywhere_and_stops_their_notes(three):
    app, ana, ben, cai = three
    add_field(ana)
    bens = ben_shares(app, ben, "tungro", 14.15, 100.63)
    anas = post_scan(ana)["scan_id"]
    share(ana, anas)
    ben.post(f"/scans/{anas}/notes", json={"body": "First"})
    assert ana.post(f"/scans/{bens}/block-author").status_code == 200
    assert all(c["scan_id"] != bens for c in ana.get("/feed").get_json()["items"])
    assert ana.get("/map/points").get_json()["community"] == []
    assert ana.get("/alerts").get_json()["nearby"] == []
    assert ana.get(f"/scans/{anas}/notes").get_json()["notes"] == []
    r = ben.post(f"/scans/{anas}/notes", json={"body": "Again"})
    assert r.status_code == 403 and r.get_json()["error"] == "blocked"
    unread = _notes(ana)["unread"]
    ben_shares(app, ben, "brown_spot", 14.15, 100.62)
    assert _notes(ana)["unread"] == unread                             # no alerts from Ben
    block_id = ana.get("/account/blocks").get_json()["blocks"][0]["id"]
    ana.delete(f"/account/blocks/{block_id}")
    assert len(ana.get("/alerts").get_json()["nearby"]) == 2


def test_cannot_block_yourself(client):
    sid = post_scan(client)["scan_id"]
    assert client.post(f"/scans/{sid}/block-author").status_code == 404


# ── Replies and "helpful" ─────────────────────────────────────────────

def test_replies_are_one_level_and_only_on_public_notes(three):
    app, ana, ben, cai = three
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    top = ben.post(f"/scans/{sid}/notes", json={"body": "Top"}).get_json()["note"]["id"]
    r1 = cai.post(f"/scans/{sid}/notes", json={"body": "Reply", "parent_id": top}).get_json()["note"]
    r2 = ana.post(f"/scans/{sid}/notes", json={"body": "Reply to reply", "parent_id": r1["id"]}).get_json()["note"]
    assert r1["parent_id"] == top and r2["parent_id"] == top and r2["visibility"] == "public"
    private = ana.post(f"/scans/{sid}/notes", json={"body": "Mine", "visibility": "private"}).get_json()["note"]["id"]
    assert ana.post(f"/scans/{sid}/notes", json={"body": "x", "parent_id": private}).status_code == 400
    ben.delete(f"/notes/{top}")
    assert ben.get(f"/scans/{sid}/notes").get_json()["notes"] == []      # replies went with it


def test_helpful_marks(three):
    app, ana, ben, cai = three
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    nid = ben.post(f"/scans/{sid}/notes", json={"body": "Drain the field"}).get_json()["note"]["id"]
    assert ben.post(f"/notes/{nid}/helpful").status_code == 400          # not your own
    ana.post(f"/notes/{nid}/helpful")
    n = cai.post(f"/notes/{nid}/helpful").get_json()["note"]
    assert n["helpful_count"] == 2 and n["helped_by_me"]
    cai.post(f"/notes/{nid}/helpful")                                    # twice is still once
    n = cai.delete(f"/notes/{nid}/helpful").get_json()["note"]
    assert n["helpful_count"] == 1 and not n["helped_by_me"]


# ── Fields: flowering, seasons, found it, map ─────────────────────────

def test_flowering_date_drives_the_stage():
    from phytoscan.services.growth import field_stage
    fl = date(2026, 10, 1)
    at = lambda d: field_stage(None, None, today=fl + timedelta(days=d), flowering=fl)
    assert at(-36)["key"] == "vegetative" and at(-35)["key"] == "reproductive"
    assert at(0)["key"] == "ripening" and at(30)["key"] == "ripening" and at(31)["key"] == "past_harvest"
    assert at(0)["basis"] == "flowering" and at(0)["day"] is None


def test_new_sowing_date_keeps_the_old_season(client):
    sown = (date.today() - timedelta(days=100)).isoformat()
    flower = (date.today() - timedelta(days=20)).isoformat()
    f = add_field(client, variety="IR64", sowing_date=sown, duration_days=110, flowering_date=flower)
    assert f["stage"]["basis"] == "flowering" and f["stage"]["key"] == "ripening"
    new = date.today().isoformat()
    f = client.patch(f"/fields/{f['id']}", json={"sowing_date": new, "variety": "MR297"}).get_json()["field"]
    assert f["flowering_date"] is None and f["stage"]["basis"] == "sowing"
    assert f["seasons"][0]["variety"] == "IR64" and f["seasons"][0]["flowering_date"] == flower
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert client.patch(f"/fields/{f['id']}", json={"flowering_date": tomorrow}).status_code == 400


def test_your_scan_finding_the_same_disease_marks_the_alert_found(pair):
    app, ana, ben = pair
    f = add_field(ana)
    ben_shares(app, ben, "tungro", 14.15, 100.63)
    from phytoscan.services import diagnosis
    real = diagnosis.classify

    def as_tungro(*a, **k):
        r = real(*a, **k)
        r["disease_id"] = "tungro"
        return r
    diagnosis.classify = as_tungro
    try:
        r = post_scan(ana, field_id=str(f["id"]))
    finally:
        diagnosis.classify = real
    assert r["found_nearby_outbreak"] is True
    a = ana.get("/alerts").get_json()
    g = a["done"]["nearby"][0]
    assert a["nearby"] == [] and g["status"] == "found" and g["found_scan_id"] == r["scan_id"]


def test_map_points_include_your_fields(client):
    add_field(client)
    add_field(client, name="No place", latitude=None, longitude=None)
    assert [f["name"] for f in client.get("/map/points").get_json()["fields"]] == ["North plot"]


# ── S3-compatible storage ─────────────────────────────────────────────

class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body):
        self.objects[(Bucket, Key)] = Body if isinstance(Body, bytes) else Body.read()

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise KeyError(Key)

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)


def test_photos_round_trip_through_s3(make_app, leaf_png):
    from phytoscan.services.storage import S3Storage
    app = make_app()
    fake = FakeS3()
    app.extensions["phytoscan_storage"] = S3Storage("photos", prefix="prod", client=fake)
    c = app.test_client()
    signup(c)
    sid = post_scan(c, leaf_png)["scan_id"]
    assert any(k.startswith("prod/") for _, k in fake.objects)
    photo = c.get(f"/scans/{sid}/photo")
    assert photo.status_code == 200 and photo.data[:4] == b"\x89PNG"
    assert c.get(f"/scans/{sid}").get_json()["photo_url"]
    c.delete(f"/scans/{sid}")
    assert not fake.objects


def test_s3_backend_needs_a_bucket():
    from phytoscan.services.storage import make_storage
    with pytest.raises(RuntimeError, match="S3_BUCKET"):
        make_storage({"STORAGE_BACKEND": "s3", "PHOTO_DIR": "x"})


# ── Google sign-in ────────────────────────────────────────────────────

def _jwt(claims):
    import base64
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.sig"


@pytest.fixture
def google(make_app, monkeypatch):
    from phytoscan.api import google as google_auth
    app = make_app(GOOGLE_CLIENT_ID="cid", GOOGLE_CLIENT_SECRET="secret")
    state = {"claims": {}}
    monkeypatch.setattr(google_auth, "_exchange_code", lambda code: {"id_token": _jwt(state["claims"])})

    def go(client, **overrides):
        r = client.get("/auth/google/start")
        q = dict(re.findall(r"[?&](\w+)=([^&]+)", r.headers["Location"]))
        import time
        state["claims"] = {"aud": "cid", "iss": "https://accounts.google.com", "exp": time.time() + 300,
                           "nonce": q["nonce"], "sub": "g-123", "email": "Gina@Example.com",
                           "email_verified": True, "name": "Gina", **overrides}
        return client.get(f"/auth/google/callback?state={q['state']}&code=abc")
    return app, go


def test_google_sign_in_creates_an_account(google):
    app, go = google
    c = app.test_client()
    r = go(c)
    assert r.status_code == 302 and r.headers["Location"].endswith("/#home")
    me = c.get("/auth/me").get_json()["user"]
    assert me["email"] == "gina@example.com" and me["email_verified"] and me["display_name"] == "Gina"


def test_google_links_an_existing_account_and_respects_mfa(google):
    app, go = google
    c = app.test_client()
    signup(c, email="gina@example.com")
    _enable_mfa(c)
    c.post("/auth/logout")
    r = go(c)
    assert "mfa-needed" in r.headers["Location"]
    assert c.get("/auth/me").status_code == 401                         # not in until the code
    from phytoscan.database.models import User, db
    with app.app_context():
        assert db.session.query(User).one().google_sub == "g-123"


@pytest.mark.parametrize("bad", [{"aud": "someone-else"}, {"nonce": "replayed"}, {"email_verified": False},
                                 {"iss": "https://evil.example"}, {"exp": 1}])
def test_google_rejects_bad_tokens(google, bad):
    app, go = google
    c = app.test_client()
    r = go(c, **bad)
    assert "google-failed" in r.headers["Location"] and c.get("/auth/me").status_code == 401


def test_google_is_off_without_credentials(client):
    assert client.get("/auth/google/start").status_code == 404
    assert client.get("/auth/providers").get_json() == {"google": False}


# ── Hosting details ───────────────────────────────────────────────────

def test_production_leaves_out_resnet50_unless_asked():
    from phytoscan.config import _models
    assert "resnet50" not in _models(None, production=True)
    assert _models(None) is None and _models("all", production=True) is None
    assert _models("resnet50,vgg16", production=True) == {"resnet50", "vgg16"}


def test_privacy_page_and_page_head(anon):
    page = anon.get("/privacy")
    assert page.status_code == 200 and b"not a professional diagnosis" in page.data
    index = anon.get("/").data.decode()
    assert 'rel="icon"' in index and "og:image" in index
    assert index.count('integrity="sha384-') == 6
    assert anon.get("/static/icons/favicon.svg").status_code == 200


# ── Thailand ──────────────────────────────────────────────────────────

def test_thai_advice_quotes_the_rice_department(client, app):
    client.patch("/account/preferences", json={"country": "TH", "language": "th"})
    sid = post_scan(client)["scan_id"]
    set_disease(app, sid, "leaf_blast")
    n = client.get(f"/scans/{sid}/advice").get_json()["national"]
    assert n["country"] == "TH" and n["language"] == "th" and n["local_name"] == "โรคไหม้"
    assert n["source_url"].startswith("https://rkb.ricethailand.go.th/")
    threshold = [p for p in n["practices"] if "5 เปอร์เซ็นต์" in p["th"]]
    assert threshold and "5% of the leaf area" in threshold[0]["en"]


def test_every_national_entry_is_complete():
    from phytoscan.services.national import national_sources
    for code, data in national_sources().items():
        lang = data["_about"]["language"]
        for key, entry in data["diseases"].items():
            for item in data["general"] + entry.get("practices", []):
                assert item.get(lang) and item.get("en"), (code, key)
            assert entry["registered"], (code, key)


def test_thai_antibiotic_listing_carries_a_note():
    """The Rice Department lists streptomycin + oxytetracycline for bacterial blight;
    it is shown as theirs, with a note that IRRI does not list antibiotics."""
    from phytoscan.services.national import national_sources
    reg = national_sources()["TH"]["diseases"]["bacterial_leaf_blight"]["registered"][0]
    assert any("Streptomycin" in a for a in reg["active_ingredients"])
    assert "IRRI" in reg["note_en"] and "antibiotics" in reg["note_en"]
