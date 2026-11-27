"""
manage.py — the app for command-line tasks, without loading any models.

    flask --app manage db upgrade                  apply migrations
    flask --app manage db migrate -m "message"     write a new migration
    flask --app manage import-legacy-db PATH       copy data from the old SQLite file
"""

import click

from app import create_app

app = create_app(overrides={"AUTO_MIGRATE": False}, load_models=False)


@app.cli.command("import-legacy-db")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
def import_legacy_db(path):
    """Copy uploads and scans from a pre-SQLAlchemy phytoscan.db."""
    from scripts.import_legacy_db import run
    run(path)
