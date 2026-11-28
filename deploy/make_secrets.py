"""
deploy/make_secrets.py — create the secrets file for hosting.

    python deploy/make_secrets.py phytoscan-yourname   # Fly.io  -> deploy/secrets.local.env
    python deploy/make_secrets.py --tunnel             # own PC  -> deploy/tunnel.local.env

Writes a git-ignored file with fresh keys for sessions, MFA encryption and
push notifications, the site address, and blanks for the parts only you know:
the email account and the invite list. Fill those in, then use the file as
docs/HOSTING.md describes (Fly: `flyctl secrets import`; own PC: `docker run
--env-file`).

Run it once per host. Running it again would replace the keys, which signs
everyone out and makes stored two-step sign-in secrets unreadable, so an
existing file is never overwritten.
"""

import base64
import os
import secrets
import sys

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec

HERE = os.path.dirname(os.path.abspath(__file__))
TUNNEL_FLAG = "--tunnel"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _vapid_private_key() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    return _b64url(key.private_numbers().private_value.to_bytes(32, "big"))


def _target_and_site(arg: str) -> tuple[str, str]:
    """Where to write, and the public address ("" when it is not known in advance)."""
    if arg == TUNNEL_FLAG:
        return os.path.join(HERE, "tunnel.local.env"), ""
    return os.path.join(HERE, "secrets.local.env"), f"https://{arg}.fly.dev"


def _site_lines(site: str) -> list[str]:
    if site:
        return [f"VAPID_SUBJECT={site}", "",
                "# The site's address, used in emailed links",
                f"PUBLIC_BASE_URL={site}"]
    return ["# A contact for push services: your email address",
            "VAPID_SUBJECT=mailto:you@example.com", "",
            "# Left empty: a quick tunnel's address changes on every start, and emails then",
            "# use the address the visitor came in on. Set it if you give the tunnel a domain.",
            "PUBLIC_BASE_URL="]


def _secrets_file(site: str) -> str:
    lines = [
        "# PhytoScan secrets for hosting. Never commit or share this file.",
        "# How to use it: docs/HOSTING.md",
        "",
        "# Generated keys: keep them; changing them signs everyone out and breaks two-step sign-in.",
        f"SECRET_KEY={secrets.token_hex(32)}",
        f"MFA_ENCRYPTION_KEY={Fernet.generate_key().decode()}",
        f"VAPID_PRIVATE_KEY={_vapid_private_key()}",
        *_site_lines(site),
        "",
        "# Invite-only: comma-separated email addresses and/or @domains allowed to sign up",
        "SIGNUP_ALLOWLIST=",
        "",
        "# Email. Gmail: your address and an app password; Brevo: SMTP login + key.",
        "MAIL_BACKEND=smtp",
        "MAIL_FROM=PhytoScan <you@gmail.com>",
        "SMTP_HOST=smtp.gmail.com",
        "SMTP_PORT=587",
        "SMTP_USER=",
        "SMTP_PASSWORD=",
        "SMTP_STARTTLS=true",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    target, site = _target_and_site(sys.argv[1].strip())
    if os.path.exists(target):
        print(f"{target} already exists; not replacing its keys.")
        return 1
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(_secrets_file(site))
    print(f"Wrote {target}. Fill in SIGNUP_ALLOWLIST and the email lines (see docs/HOSTING.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
