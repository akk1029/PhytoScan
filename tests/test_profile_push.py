"""Profile pictures, push notifications, and "nothing shared without signing in"."""

import io
import json

import pytest
from PIL import Image

from tests.conftest import image_bytes, signup
from tests.test_community import confirm_email, make_staff, post_scan, share


def upload_avatar(client, data=None, name="me.png"):
    return client.post("/account/avatar", data={"image": (io.BytesIO(data or image_bytes(size=(600, 400))), name)},
                       content_type="multipart/form-data")


# ── Signed in only ────────────────────────────────────────────────────

def test_nothing_shared_is_visible_without_signing_in(make_app):
    app = make_app()
    owner = app.test_client()
    signup(owner)
    confirm_email(app, "farmer@example.com")
    sid = post_scan(owner)["scan_id"]
    share(owner, sid)
    avatar = upload_avatar(owner).get_json()["avatar_url"]
    anon = app.test_client()
    for url in ("/feed", "/map/points", f"/scans/{sid}", f"/scans/{sid}/photo", f"/scans/{sid}/heatmap",
                f"/scans/{sid}/notes", f"/scans/{sid}/advice", avatar, "/alerts", "/notifications", "/fields"):
        r = anon.get(url)
        assert r.status_code == 401, url
        assert b"farmer@example.com" not in r.data


# ── Profile pictures ──────────────────────────────────────────────────

def test_avatar_is_square_small_and_without_metadata(client):
    from PIL import Image as I
    src = I.new("RGB", (800, 500), (200, 30, 30))
    exif = I.Exif()
    exif[0x8825] = {2: (1.0, 2.0, 3.0)}             # a GPS block
    buf = io.BytesIO()
    src.save(buf, format="JPEG", exif=exif)
    r = upload_avatar(client, buf.getvalue(), "me.jpg")
    assert r.status_code == 200
    url = r.get_json()["avatar_url"]
    assert url.startswith("/avatars/") and "farmer" not in url
    img = client.get(url)
    assert img.status_code == 200 and img.headers["Content-Type"] == "image/jpeg"
    pic = Image.open(io.BytesIO(img.data))
    assert pic.size == (256, 256)
    assert not pic.getexif()
    assert client.get("/auth/me").get_json()["user"]["avatar_url"] == url


def test_new_avatar_replaces_the_old_file(client, app):
    import os
    first = upload_avatar(client).get_json()["avatar_url"]
    second = upload_avatar(client).get_json()["avatar_url"]
    assert first != second
    assert client.get(first).status_code == 404
    files = [f for _, _, fs in os.walk(app.config["PHOTO_DIR"]) for f in fs if "_avatar" in f]
    assert len(files) == 1
    client.delete("/account/avatar")
    assert client.get(second).status_code == 404


def test_avatar_rejects_non_images(client):
    assert upload_avatar(client, b"not an image", "x.png").status_code == 400
    assert client.post("/account/avatar", data={}, content_type="multipart/form-data").status_code == 400


def test_avatar_appears_with_shared_posts(make_app):
    app = make_app()
    ana, ben = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com", name="Ana")
    signup(ben, email="ben@example.com", name="Ben")
    confirm_email(app, "ana@example.com")
    url = upload_avatar(ana).get_json()["avatar_url"]
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    assert ben.get("/feed").get_json()["items"][0]["author"]["avatar_url"] == url
    assert ben.get(url).status_code == 200                       # any signed-in person may see it


def test_moderators_can_remove_a_picture_and_the_owner_is_told(make_app):
    app = make_app()
    ana, mod = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com")
    signup(mod, email="mod@example.com")
    url = upload_avatar(ana).get_json()["avatar_url"]
    avatar_id = url.rsplit("/", 1)[1]
    assert ana.post(f"/moderation/avatars/{avatar_id}").status_code == 403
    make_staff(app, "mod@example.com")
    assert mod.post(f"/moderation/avatars/{avatar_id}").status_code == 200
    assert ana.get("/auth/me").get_json()["user"]["avatar_url"] is None
    assert "removed your profile picture" in ana.get("/notifications").get_json()["items"][0]["text"]


def test_account_delete_removes_the_picture(client, app):
    import os
    from tests.conftest import PASSWORD
    upload_avatar(client)
    client.post("/account/delete", json={"password": PASSWORD})
    assert not [f for _, _, fs in os.walk(app.config["PHOTO_DIR"]) for f in fs]


# ── Push: RFC 8291 encryption ─────────────────────────────────────────

def test_encryption_matches_rfc8291_appendix_a():
    """The worked example from RFC 8291, byte for byte."""
    from phytoscan.services.webpush import private_key_from_b64, b64u, encrypt
    body = encrypt(b"When I grow up, I want to be a watermelon",
                   "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                   "BTBZMqHH6r4Tts7J_aSIgg",
                   as_private=private_key_from_b64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"),
                   salt=__import__("phytoscan.services.webpush", fromlist=["x"]).unb64u("DGv6ra1nlYgDCS1FRnbzlw"))
    assert b64u(body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_a_browser_could_decrypt_it():
    """Round trip with the receiving side's keys, as a browser would do it."""
    import os
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from phytoscan.services.webpush import _hmac, public_key_bytes, b64u, encrypt
    ua = ec.generate_private_key(ec.SECP256R1())
    auth = os.urandom(16)
    body = encrypt(b'{"body":"hello"}', b64u(public_key_bytes(ua)), b64u(auth))
    salt, keyid = body[:16], body[21:86]
    ecdh = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), keyid))
    ikm = _hmac(_hmac(auth, ecdh), b"WebPush: info\x00" + public_key_bytes(ua) + keyid + b"\x01")
    prk = _hmac(salt, ikm)
    plain = AESGCM(_hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]).decrypt(
        _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12], body[86:], None)
    assert plain == b'{"body":"hello"}\x02'


# ── Push: subscriptions and sending ───────────────────────────────────

def _browser_keys():
    import os
    from cryptography.hazmat.primitives.asymmetric import ec
    from phytoscan.services.webpush import public_key_bytes, b64u
    return {"p256dh": b64u(public_key_bytes(ec.generate_private_key(ec.SECP256R1()))), "auth": b64u(os.urandom(16))}


@pytest.fixture
def pushed(monkeypatch):
    from phytoscan.services import webpush as push
    sent = []

    def fake(url, headers, body):
        sent.append({"url": url, "headers": headers, "body": body})
        return 201
    monkeypatch.setattr(push, "_post", fake)
    return sent


def test_subscribe_only_to_known_push_services(client):
    keys = _browser_keys()
    for bad in ("http://fcm.googleapis.com/x", "https://evil.example/fcm.googleapis.com", "https://127.0.0.1/x",
                "https://fcm.googleapis.com.evil.example/x"):
        assert client.post("/push/subscribe", json={"endpoint": bad, "keys": keys}).status_code == 400, bad
    assert client.post("/push/subscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/abc",
                                                "keys": {"p256dh": "short", "auth": "x"}}).status_code == 400
    r = client.post("/push/subscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": keys})
    assert r.status_code == 201
    assert client.get("/push/key").get_json()["devices"] == 1


def test_notifications_are_pushed_with_vapid(make_app, pushed):
    app = make_app()
    ana, ben = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com", name="Ana")
    signup(ben, email="ben@example.com", name="Ben")
    confirm_email(app, "ana@example.com")
    confirm_email(app, "ben@example.com")
    ana.post("/push/subscribe", json={"endpoint": "https://updates.push.services.mozilla.com/wpush/v2/x",
                                      "keys": _browser_keys()})
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    ben.post(f"/scans/{sid}/notes", json={"body": "Hello"})
    assert len(pushed) == 1
    h = pushed[0]["headers"]
    assert h["Content-Encoding"] == "aes128gcm" and h["Authorization"].startswith("vapid t=")
    jwt = h["Authorization"].split("t=")[1].split(",")[0]
    import base64
    claims = json.loads(base64.urlsafe_b64decode(jwt.split(".")[1] + "=="))
    assert claims["aud"] == "https://updates.push.services.mozilla.com"
    assert b"Hello" not in pushed[0]["body"] and b"Ben" not in pushed[0]["body"]      # encrypted


def test_gone_subscriptions_are_removed(make_app, monkeypatch):
    from phytoscan.services import webpush as push
    monkeypatch.setattr(push, "_post", lambda url, headers, body: 410)
    app = make_app()
    c = app.test_client()
    signup(c)
    c.post("/push/subscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/old", "keys": _browser_keys()})
    assert c.post("/push/test").get_json()["delivered"] == 0
    assert c.get("/push/key").get_json()["devices"] == 0


def test_service_worker_and_manifest_are_served(anon):
    sw = anon.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["Content-Type"] and b"showNotification" in sw.data
    m = anon.get("/static/manifest.webmanifest")
    assert m.status_code == 200 and json.loads(m.data)["display"] == "standalone"
