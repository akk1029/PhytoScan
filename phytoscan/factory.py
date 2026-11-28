"""
phytoscan/factory.py — the application factory.

One function builds the app for development, tests and production: settings,
extensions, routes, errors, commands, migrations and (optionally) the models.
"""

import logging
import os

from flask import Flask
from flask_migrate import upgrade as migrate_upgrade
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, ProgrammingError
from werkzeug.middleware.proxy_fix import ProxyFix

from phytoscan.api import (account, admin, advice, alerts, auth, avatars, blocks, community, fields,
    google, model_info, notes, notifications, pages, push, scans)
from phytoscan.cli import register_commands
from phytoscan.config import Config, PROJECT_ROOT
from phytoscan.database.models import db
from phytoscan.database.seed import seed_reference_tables
from phytoscan.errors import register_error_handlers
from phytoscan.extensions import csrf, limiter, login_manager, migrate
from phytoscan.ml.classifier import load_all_models


logger = logging.getLogger(__name__)
MIGRATIONS_DIR = os.path.join(PROJECT_ROOT, "migrations")


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    """Foreign keys and WAL for SQLite; a no-op on PostgreSQL."""
    if type(dbapi_conn).__module__.startswith("sqlite3"):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA journal_mode = WAL")
        cur.close()


BLUEPRINTS = (pages, scans, model_info, auth, google, account, admin, community, blocks, notes,
              fields, alerts, advice, notifications, push, avatars)


def create_app(overrides: dict = None, load_models: bool = True) -> Flask:
    """Build the app. Tests pass overrides and load_models=False; production uses the environment."""
    app = Flask(__name__, template_folder=os.path.join(PROJECT_ROOT, "templates"),
                static_folder=os.path.join(PROJECT_ROOT, "static"))
    app.config.from_object(Config)
    app.config.update(overrides or {})
    logging.basicConfig(level=app.config["LOG_LEVEL"],
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    _check_production_settings(app)
    _trust_proxies(app)
    _init_extensions(app)
    for module in BLUEPRINTS:
        app.register_blueprint(module.bp)
    register_error_handlers(app)
    register_commands(app)
    app.jinja_env.globals["asset"] = pages.asset_url
    _prepare_database(app)
    if load_models:
        load_all_models(app.config["ENABLED_MODELS"])
    return app


def _check_production_settings(app: Flask) -> None:
    if app.config["APP_ENV"] != "production":
        return
    if app.config["SECRET_KEY"] in ("", "dev-only-insecure-key"):
        raise RuntimeError("SECRET_KEY must be set when APP_ENV=production")
    if app.config["MAIL_BACKEND"] == "console":
        logger.warning("MAIL_BACKEND=console in production: verification and reset "
                       "emails are only written to the log. Configure SMTP.")


def _trust_proxies(app: Flask) -> None:
    """Behind TRUSTED_PROXIES reverse proxies, take the visitor's address from X-Forwarded-*."""
    hops = app.config["TRUSTED_PROXIES"]
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)


def _init_extensions(app: Flask) -> None:
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["PHOTO_DIR"], exist_ok=True)
    db.init_app(app)
    # Batch mode lets ALTER TABLE migrations run on SQLite too.
    migrate.init_app(app, db, directory=MIGRATIONS_DIR, render_as_batch=True)
    limiter.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)


def _prepare_database(app: Flask) -> None:
    """Apply migrations (when AUTO_MIGRATE) and load the reference rows."""
    with app.app_context():
        if app.config["AUTO_MIGRATE"]:
            migrate_upgrade(directory=MIGRATIONS_DIR)
        try:
            seed_reference_tables()
        except (OperationalError, ProgrammingError):
            db.session.rollback()
            if app.config["AUTO_MIGRATE"]:
                logger.error("Database tables are missing. Run: flask --app manage db upgrade")
            else:   # e.g. `flask --app manage db upgrade` on a new database, before it migrates
                logger.info("Reference data not loaded: the database has not been migrated yet.")
