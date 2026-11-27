"""
config.py — every runtime setting, read from environment variables.

Defaults are safe for local development. A production deployment sets
APP_ENV=production, which turns off debug mode and demo diagnoses, and
refuses to start without a real SECRET_KEY.

A `.env` file in the project root is loaded if python-dotenv is installed;
see `.env.example` for every variable.
"""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

try:  # optional: local convenience only, never required in production
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, ".env"))
except ImportError:
    pass


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    try:
        return int(raw) if raw not in (None, "") else default
    except ValueError:
        raise RuntimeError(f"{name} must be an integer, got {raw!r}")


def _models(raw):
    """ENABLED_MODELS: 'all' (default), 'none', or a comma list like 'vgg16,mobilenetv2'."""
    if raw is None or raw.strip().lower() in {"", "all"}:
        return None                      # None = every model whose files exist
    if raw.strip().lower() == "none":
        return set()
    return {m.strip() for m in raw.split(",") if m.strip()}


def _database_url(raw):
    if not raw:
        return "sqlite:///" + os.path.join(BASE_DIR, "database", "app.db")
    # Heroku/Render-style URLs say postgres://; SQLAlchemy 2 wants a driver name.
    if raw.startswith("postgres://"):
        raw = "postgresql+psycopg://" + raw[len("postgres://"):]
    elif raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    return raw


class Config:
    APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
    IS_PRODUCTION = APP_ENV == "production"

    DEBUG = _bool("FLASK_DEBUG", not IS_PRODUCTION) and not IS_PRODUCTION
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-insecure-key")

    # ── Database ──
    SQLALCHEMY_DATABASE_URI = _database_url(os.environ.get("DATABASE_URL"))
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    # Run pending migrations at startup. Convenient locally; in containers
    # the entrypoint runs `flask db upgrade` before the server starts.
    AUTO_MIGRATE = _bool("AUTO_MIGRATE", not IS_PRODUCTION)

    # ── Uploads ──
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(BASE_DIR, "static", "uploads"))
    MAX_UPLOAD_MB = _int("MAX_UPLOAD_MB", 16)
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024

    # ── Models ──
    ENABLED_MODELS = _models(os.environ.get("ENABLED_MODELS"))
    # A demo classifier that returns RANDOM diagnoses when no model is loaded.
    # Never acceptable on a public site, so it is off in production.
    ALLOW_MOCK = _bool("ALLOW_MOCK", not IS_PRODUCTION)

    # ── Privacy ──
    # Decimal places kept on coordinates leaving the server (2 ~ 1.1 km).
    COORD_PRECISION = _int("COORD_PRECISION", 2)

    # ── Abuse protection ──
    RATELIMIT_ENABLED = _bool("RATELIMIT_ENABLED", True)
    RATELIMIT_ANALYZE = os.environ.get("RATELIMIT_ANALYZE", "10 per minute;100 per day")
    RATELIMIT_DEFAULT = os.environ.get("RATELIMIT_DEFAULT", "300 per minute")
    # memory:// is per process. Use redis://… when running more than one instance.
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True
    # Number of reverse proxies in front of the app (most hosts: 1), so
    # rate limits see the visitor's IP rather than the proxy's.
    TRUSTED_PROXIES = _int("TRUSTED_PROXIES", 1 if IS_PRODUCTION else 0)

    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

    @classmethod
    def validate(cls) -> None:
        """Refuse to start a production instance with unsafe settings."""
        if cls.IS_PRODUCTION and cls.SECRET_KEY in ("", "dev-only-insecure-key"):
            raise RuntimeError("SECRET_KEY must be set when APP_ENV=production")
