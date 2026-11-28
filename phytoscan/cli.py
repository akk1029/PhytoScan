"""
phytoscan/cli.py — command-line tasks (flask --app manage <command>).

    make-admin / make-moderator EMAIL      staff rights
    import-legacy-db PATH                  copy data from the old SQLite file
    send-digests                           daily email summaries (schedule daily)
    encrypt-mfa-secrets                    encrypt MFA secrets stored in plain text
    check-sources                          advice sources older than a year
    vapid-keys                             a key pair for push notifications
"""

import click
from flask.cli import AppGroup

from phytoscan.database.models import User, db
from phytoscan.services.advice_sources import sources
from phytoscan.services.mailer import deliver
from phytoscan.services.national import national_sources
from phytoscan.services.notifications import send_digests
from phytoscan.services.secretbox import is_sealed, seal
from phytoscan.services.webpush import b64u, public_key_bytes


cli = AppGroup("phytoscan", help="PhytoScan maintenance commands.")


@cli.command("send-digests")
def send_digests_cmd():
    """Email each opted-in person a summary of new notifications. Schedule daily."""
    r = send_digests()
    click.echo(f"Sent {r['sent']} summaries; {r['nothing_new']} people had nothing new.")


@cli.command("encrypt-mfa-secrets")
def encrypt_mfa_secrets():
    """Encrypt MFA secrets stored before encryption existed. Safe to run twice."""
    from sqlalchemy import select
    done = 0
    for u in db.session.scalars(select(User).where(User.mfa_secret.is_not(None))):
        if not is_sealed(u.mfa_secret):
            u.mfa_secret = seal(u.mfa_secret)
            done += 1
    db.session.commit()
    click.echo(f"Encrypted {done} MFA secret{'s' if done != 1 else ''}.")


@cli.command("check-sources")
@click.option("--max-age-days", default=365, show_default=True)
def check_sources(max_age_days):
    """Show when each advice source was retrieved; exit 1 if any is too old.

    Re-read the pages, update the quotes and the "retrieved" date, then run
    the advice tests. Run this yearly (or in CI on a schedule).
    """
    from datetime import date
    found = [("IRRI (global)", sources()["_about"]["retrieved"])]
    found += [(f"{d['_about']['name']} (national)", d["_about"]["retrieved"])
              for d in national_sources().values()]
    stale = 0
    for name, when in found:
        age = (date.today() - date.fromisoformat(when)).days
        flag = "RE-CHECK" if age > max_age_days else "ok"
        stale += age > max_age_days
        click.echo(f"{flag:9} {name}: retrieved {when} ({age} days ago)")
    if stale:
        raise SystemExit(1)


@cli.command("vapid-keys")
def vapid_keys():
    """Print a new key pair for push notifications (set VAPID_PRIVATE_KEY)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    click.echo("VAPID_PRIVATE_KEY=" + b64u(key.private_numbers().private_value.to_bytes(32, "big")))
    click.echo("# public key (sent to browsers automatically): " + b64u(public_key_bytes(key)))
    click.echo("VAPID_SUBJECT=mailto:you@example.com")


def _set_staff(email, flag, revoke):
    from sqlalchemy import select
    u = db.session.scalar(select(User).where(User.email == email.strip().lower()))
    if u is None:
        raise click.ClickException(f"No account with email {email}. Sign up first.")
    setattr(u, flag, not revoke)
    db.session.commit()
    role = "an admin" if flag == "is_admin" else "a moderator"
    click.echo(f"{u.email} is {'no longer' if revoke else 'now'} {role}.")


@cli.command("make-admin")
@click.argument("email")
@click.option("--revoke", is_flag=True, help="Remove admin rights instead.")
def make_admin(email, revoke):
    """Admin rights: verify professional roles and moderate shared scans."""
    _set_staff(email, "is_admin", revoke)


@cli.command("make-moderator")
@click.argument("email")
@click.option("--revoke", is_flag=True, help="Remove moderator rights instead.")
def make_moderator(email, revoke):
    """Moderator rights: review reported shared scans and hide or keep them."""
    _set_staff(email, "is_moderator", revoke)


@cli.command("import-legacy-db")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
def import_legacy_db(path):
    """Copy uploads and scans from a pre-SQLAlchemy phytoscan.db."""
    from scripts.import_legacy_db import run
    run(path)


@cli.command("send-test-email")
@click.argument("address")
def send_test_email(address):
    """Send one email to ADDRESS with the current settings, and show any error."""
    from flask import current_app
    cfg = current_app.config
    click.echo(f"MAIL_BACKEND={cfg['MAIL_BACKEND']}  SMTP_HOST={cfg['SMTP_HOST'] or '-'}:{cfg['SMTP_PORT']}  "
               f"SMTP_USER={cfg['SMTP_USER'] or '-'}  MAIL_FROM={cfg['MAIL_FROM']}")
    if cfg["MAIL_BACKEND"] == "console":
        click.echo("MAIL_BACKEND is console: emails are only printed to the log. Set MAIL_BACKEND=smtp in .env.")
    try:
        deliver(address, "PhytoScan test email",
                "This is a test from PhytoScan. If you can read it, sign-up and password emails will arrive too.")
    except Exception as exc:
        raise click.ClickException(f"Not sent: {type(exc).__name__}: {exc}")
    click.echo(f"Sent to {address}. Check the inbox (and the spam folder).")


def register_commands(app) -> None:
    for name, cmd in cli.commands.items():
        app.cli.add_command(cmd, name)
