"""
mailer.py — sends account emails (verification, password reset).

MAIL_BACKEND=console (default in development) prints the email to the log,
so links work locally without any email account. MAIL_BACKEND=smtp sends
through any SMTP server, which covers the free tiers suggested in the plan:

    Brevo       SMTP_HOST=smtp-relay.brevo.com  SMTP_PORT=587
    Resend      SMTP_HOST=smtp.resend.com       SMTP_PORT=587  (user "resend", password = API key)
    Gmail       SMTP_HOST=smtp.gmail.com        SMTP_PORT=587  (an app password, not your normal one)
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage

from flask import current_app


logger = logging.getLogger(__name__)


def send_email(to: str, subject: str, body: str) -> bool:
    """Send an email; True on success. Failures are logged, never raised, so a
    mail outage cannot break sign-up or password reset."""
    try:
        deliver(to, subject, body)
        return True
    except Exception:
        logger.exception("Could not send email to %s", to)
        return False


def deliver(to: str, subject: str, body: str) -> None:
    """Send an email, raising the provider's error if it fails."""
    cfg = current_app.config
    backend = cfg["MAIL_BACKEND"]

    if backend == "console":
        logger.info("EMAIL (console backend)\nTo: %s\nSubject: %s\n\n%s", to, subject, body)
        current_app.extensions.setdefault("sent_emails", []).append(
            {"to": to, "subject": subject, "body": body})
        return
    if backend != "smtp":
        raise ValueError(f"Unknown MAIL_BACKEND {backend!r}; use console or smtp")

    msg = EmailMessage()
    msg["From"] = cfg["MAIL_FROM"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=15) as smtp:
        if cfg["SMTP_STARTTLS"]:
            smtp.starttls(context=ssl.create_default_context())
        if cfg["SMTP_USER"]:
            smtp.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        smtp.send_message(msg)
