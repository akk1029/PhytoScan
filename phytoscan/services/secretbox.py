"""
secretbox.py — encryption at rest for small secrets (the MFA seeds).

Values are stored as "enc1:<Fernet token>". The key is MFA_ENCRYPTION_KEY
when set (a Fernet key: python -c "from cryptography.fernet import Fernet;
print(Fernet.generate_key().decode())"), otherwise one derived from
SECRET_KEY. With a derived key, changing SECRET_KEY makes existing secrets
unreadable, so production should set MFA_ENCRYPTION_KEY explicitly.

Values without the prefix are legacy plain text; they still work and are
re-encrypted the next time they are used (and by `manage.py encrypt-mfa-secrets`).
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app


PREFIX = "enc1:"


class SecretUnreadable(Exception):
    """The value was encrypted with a different key."""


def _fernet() -> Fernet:
    key = current_app.config.get("MFA_ENCRYPTION_KEY")
    if not key:
        material = ("phytoscan-mfa-v1:" + current_app.config["SECRET_KEY"]).encode()
        key = base64.urlsafe_b64encode(hashlib.sha256(material).digest())
    return Fernet(key)


def seal(plain: str | None) -> str | None:
    if plain is None:
        return None
    return PREFIX + _fernet().encrypt(plain.encode()).decode()


def unseal(stored: str | None) -> str | None:
    if stored is None or not stored.startswith(PREFIX):
        return stored                                   # legacy plain text
    try:
        return _fernet().decrypt(stored[len(PREFIX):].encode()).decode()
    except InvalidToken as exc:
        raise SecretUnreadable("encrypted with a different key") from exc


def is_sealed(stored: str | None) -> bool:
    return bool(stored) and stored.startswith(PREFIX)
