"""
manage.py — the app for command-line tasks, without loading any models.

    flask --app manage db upgrade                  apply migrations
    flask --app manage db migrate -m "message"     write a new migration
    flask --app manage make-admin EMAIL            give an account admin rights
    flask --app manage make-moderator EMAIL        give an account moderator rights
    flask --app manage import-legacy-db PATH       copy data from the old SQLite file
"""

import click

from app import create_app

app = create_app(overrides={"AUTO_MIGRATE": False}, load_models=False)


def _set_staff(email, flag, revoke):
    from sqlalchemy import select
    from database.models import User, db
    u = db.session.scalar(select(User).where(User.email == email.strip().lower()))
    if u is None:
        raise click.ClickException(f"No account with email {email}. Sign up first.")
    setattr(u, flag, not revoke)
    db.session.commit()
    role = "an admin" if flag == "is_admin" else "a moderator"
    click.echo(f"{u.email} is {'no longer' if revoke else 'now'} {role}.")


@app.cli.command("make-admin")
@click.argument("email")
@click.option("--revoke", is_flag=True, help="Remove admin rights instead.")
def make_admin(email, revoke):
    """Admin rights: verify professional roles and moderate shared scans."""
    _set_staff(email, "is_admin", revoke)


@app.cli.command("make-moderator")
@click.argument("email")
@click.option("--revoke", is_flag=True, help="Remove moderator rights instead.")
def make_moderator(email, revoke):
    """Moderator rights: review reported shared scans and hide or keep them."""
    _set_staff(email, "is_moderator", revoke)


@app.cli.command("import-legacy-db")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
def import_legacy_db(path):
    """Copy uploads and scans from a pre-SQLAlchemy phytoscan.db."""
    from scripts.import_legacy_db import run
    run(path)
