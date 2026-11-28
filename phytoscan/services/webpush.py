"""
phytoscan/services/webpush.py — Web Push: RFC 8291 encryption and RFC 8292 VAPID.

Implemented with `cryptography` only. Messages queued during a request are
sent after the database commit, on a background thread.
"""

import base64
import json
import os
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from phytoscan.config import PROJECT_ROOT
from phytoscan.database.models import PushSubscription, db, utcnow


PUSH_HOSTS = ("fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com",
              "push.apple.com")


RECORD_SIZE = 4096


TTL = 24 * 3600


DEV_KEY_FILE = os.path.join(PROJECT_ROOT, "database", "vapid_dev.key")


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


def public_key_bytes(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962,
                                         serialization.PublicFormat.UncompressedPoint)


def private_key_from_b64(raw: str):
    return ec.derive_private_key(int.from_bytes(unb64u(raw), "big"), ec.SECP256R1())


def encrypt(plaintext: bytes, ua_public_b64: str, auth_b64: str,
            as_private=None, salt: bytes = None) -> bytes:
    """The aes128gcm body for one push message (single record)."""
    ua_public = unb64u(ua_public_b64)
    auth = unb64u(auth_b64)
    as_private = as_private or ec.generate_private_key(ec.SECP256R1())
    as_public = public_key_bytes(as_private)
    salt = salt or os.urandom(16)
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    ecdh = as_private.exchange(ec.ECDH(), peer)
    prk_key = _hmac(auth, ecdh)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    if len(plaintext) + 1 + 16 > RECORD_SIZE:
        raise ValueError("push message too long")
    cipher = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    header = salt + struct.pack(">I", RECORD_SIZE) + bytes([len(as_public)]) + as_public
    return header + cipher


def _vapid_private():
    raw = current_app.config.get("VAPID_PRIVATE_KEY")
    if raw:
        return private_key_from_b64(raw)
    if current_app.config.get("IS_PRODUCTION"):
        return None
    if not os.path.exists(DEV_KEY_FILE):              # development convenience
        key = ec.generate_private_key(ec.SECP256R1())
        with open(DEV_KEY_FILE, "w") as f:
            f.write(b64u(key.private_numbers().private_value.to_bytes(32, "big")))
    with open(DEV_KEY_FILE) as f:
        return private_key_from_b64(f.read().strip())


def public_key() -> str | None:
    key = _vapid_private()
    return b64u(public_key_bytes(key)) if key else None


def _vapid_header(endpoint: str, key) -> str:
    u = urlparse(endpoint)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600,
              "sub": current_app.config.get("VAPID_SUBJECT") or "mailto:admin@localhost"}
    signing_input = (b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode()) + "."
                     + b64u(json.dumps(claims, separators=(",", ":")).encode()))
    r, s = decode_dss_signature(key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    jwt = signing_input + "." + b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={jwt}, k={b64u(public_key_bytes(key))}"


def allowed_endpoint(endpoint: str) -> bool:
    u = urlparse(endpoint or "")
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


def _post(url: str, headers: dict, body: bytes) -> int:
    """POST to a push service; returns the status. Replaced in tests."""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def send_to_user(user_id: int, message: dict) -> int:
    """Push one message to every device of one person. Returns how many took it."""
    key = _vapid_private()
    if key is None:
        return 0
    body = json.dumps(message, separators=(",", ":")).encode()
    delivered = 0
    for sub in list(db.session.scalars(select(PushSubscription).where(PushSubscription.user_id == user_id))):
        if not allowed_endpoint(sub.endpoint):
            continue
        try:
            payload = encrypt(body, sub.p256dh, sub.auth)
            status = _post(sub.endpoint, {
                "Authorization": _vapid_header(sub.endpoint, key), "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream", "TTL": str(TTL), "Urgency": "normal",
            }, payload)
        except Exception as exc:                        # bad keys, network: skip this device
            current_app.logger.warning("Push to subscription %s failed: %s", sub.id, exc)
            continue
        if status in (404, 410):
            db.session.delete(sub)                      # the browser unsubscribed
        elif 200 <= status < 300:
            sub.last_sent_at = utcnow()
            delivered += 1
        else:
            current_app.logger.warning("Push service answered %s for subscription %s", status, sub.id)
    db.session.commit()
    return delivered


def queue(user_id: int, message: dict) -> None:
    """Push after the current transaction commits (called by notify())."""
    db.session.info.setdefault("pending_push", []).append((user_id, message))


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    pending = session.info.pop("pending_push", None)
    if not pending:
        return
    app = current_app._get_current_object()

    def run():
        with app.app_context():
            for user_id, message in pending:
                try:
                    send_to_user(user_id, message)
                except Exception:
                    app.logger.exception("Push sending failed")
            db.session.remove()

    if app.config.get("PUSH_ASYNC", True):
        threading.Thread(target=run, daemon=True).start()
    else:
        run()


@event.listens_for(Session, "after_rollback")
def _after_rollback(session):
    session.info.pop("pending_push", None)
