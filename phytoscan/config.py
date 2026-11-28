"""
config.py — every runtime setting, read from environment variables.

Defaults are safe for local development. A production deployment sets
APP_ENV=production, which turns off debug mode and demo diagnoses, and
refuses to start without a real SECRET_KEY.

A `.env` file in the project root is loaded if python-dotenv is installed;
see `.env.example` for every variable.
"""

import os


# The project root: phytoscan/ lives directly inside it.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:  # optional: local convenience only, never required in production
    from dotenv import load_dotenv
    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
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


# ResNet50's rice check lets about half of chart- and screenshot-style images
# through, so a public site leaves it out unless ENABLED_MODELS names it.
PRODUCTION_DEFAULT_MODELS = {"vgg16", "simple_cnn", "mobilenetv2"}


def _models(raw, production=False):
    """ENABLED_MODELS: 'all', 'none', or a comma list like 'vgg16,mobilenetv2'.
    Unset means every model in development and all but ResNet50 in production."""
    if raw is None or raw.strip() == "":
        return set(PRODUCTION_DEFAULT_MODELS) if production else None
    if raw.strip().lower() == "all":
        return None                      # None = every model whose files exist
    if raw.strip().lower() == "none":
        return set()
    return {m.strip() for m in raw.split(",") if m.strip()}


def _database_url(raw):
    if not raw:
        return "sqlite:///" + os.path.join(PROJECT_ROOT, "database", "app.db")
    # Heroku/Render-style URLs say postgres://; SQLAlchemy 2 wants a driver name.
    if raw.startswith("postgres://"):
        raw = "postgresql+psycopg://" + raw[len("postgres://"):]
    elif raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    return raw


class Config:
    APP_ENV = (os.environ.get("APP_ENV") or "development").strip().lower()
    IS_PRODUCTION = APP_ENV == "production"

    DEBUG = _bool("FLASK_DEBUG", not IS_PRODUCTION) and not IS_PRODUCTION
    SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-insecure-key"

    # ── Database ──
    SQLALCHEMY_DATABASE_URI = _database_url(os.environ.get("DATABASE_URL"))
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    # Run pending migrations at startup. Convenient locally; in containers
    # the entrypoint runs `flask db upgrade` before the server starts.
    AUTO_MIGRATE = _bool("AUTO_MIGRATE", not IS_PRODUCTION)

    # ── Uploads ──
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER") or os.path.join(PROJECT_ROOT, "static", "uploads")
    MAX_UPLOAD_MB = _int("MAX_UPLOAD_MB", 16)
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024

    # ── Models ──
    ENABLED_MODELS = _models(os.environ.get("ENABLED_MODELS"), production=IS_PRODUCTION)
    # A demo classifier that returns RANDOM diagnoses when no model is loaded.
    # Never acceptable on a public site, so it is off in production.
    ALLOW_MOCK = _bool("ALLOW_MOCK", not IS_PRODUCTION)

    # ── Privacy ──
    # Decimal places kept on coordinates leaving the server (2 ~ 1.1 km).
    COORD_PRECISION = _int("COORD_PRECISION", 2)

    # ── Abuse protection ──
    RATELIMIT_ENABLED = _bool("RATELIMIT_ENABLED", True)
    RATELIMIT_ANALYZE = os.environ.get("RATELIMIT_ANALYZE") or "10 per minute;100 per day"
    RATELIMIT_DEFAULT = os.environ.get("RATELIMIT_DEFAULT") or "300 per minute"
    # memory:// is per process. Use redis://… when running more than one instance.
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI") or "memory://"
    RATELIMIT_HEADERS_ENABLED = True
    # Number of reverse proxies in front of the app (most hosts: 1), so
    # rate limits see the visitor's IP rather than the proxy's.
    TRUSTED_PROXIES = _int("TRUSTED_PROXIES", 1 if IS_PRODUCTION else 0)

    RATELIMIT_AUTH = os.environ.get("RATELIMIT_AUTH") or "10 per minute;60 per hour"
    # Reports from different people that hide a shared scan until a moderator decides.
    AUTO_HIDE_REPORTS = _int("AUTO_HIDE_REPORTS", 3)

    # ── Accounts ──
    PASSWORD_MIN_LENGTH = _int("PASSWORD_MIN_LENGTH", 10)
    # Invite-only sign-up: comma-separated addresses ("ana@example.com") and
    # whole domains ("@example.com"). Empty means anyone can sign up.
    SIGNUP_ALLOWLIST = os.environ.get("SIGNUP_ALLOWLIST") or ""
    # Fernet key for MFA secrets at rest; derived from SECRET_KEY when unset.
    MFA_ENCRYPTION_KEY = os.environ.get("MFA_ENCRYPTION_KEY") or None
    # Base URL used in emailed links; defaults to the URL of the request.
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", IS_PRODUCTION)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_DURATION = 60 * 60 * 24 * _int("REMEMBER_DAYS", 30)
    WTF_CSRF_TIME_LIMIT = None          # token lives as long as the session

    # ── Weather for advice (see weather.py) ──
    WEATHER_ENABLED = _bool("WEATHER_ENABLED", True)
    WEATHER_API_URL = os.environ.get("WEATHER_API_URL") or "https://api.open-meteo.com/v1/forecast"
    WEATHER_TIMEOUT = _int("WEATHER_TIMEOUT", 8)

    # ── Kept photos and heatmaps (see storage.py) ──
    PHOTO_DIR = os.environ.get("PHOTO_DIR") or os.path.join(PROJECT_ROOT, "storage", "photos")
    # local | s3 (see storage.py)
    STORAGE_BACKEND = (os.environ.get("STORAGE_BACKEND") or "local").strip().lower()
    S3_BUCKET = os.environ.get("S3_BUCKET") or None
    S3_PREFIX = os.environ.get("S3_PREFIX") or ""
    S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL") or None     # R2 / B2 endpoint
    S3_REGION = os.environ.get("S3_REGION") or None
    S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID") or None
    S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY") or None

    # Map tiles. OSM's public tiles suit light use; heavier traffic needs a
    # provider such as MapTiler or Stadia (free tiers) and its attribution.
    MAP_TILE_URL = os.environ.get("MAP_TILE_URL") or "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    MAP_TILE_ATTRIBUTION = (os.environ.get("MAP_TILE_ATTRIBUTION")
                            or "&copy; OpenStreetMap contributors")

    # "Sign in with Google" appears only when both are set (Google Cloud
    # console > Credentials > OAuth client ID, type "Web application", with
    # redirect URI <PUBLIC_BASE_URL>/auth/google/callback).
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID") or None
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET") or None
    # Push notifications (push.py). Make a key pair with: flask --app manage vapid-keys
    VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY") or None
    VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT") or None          # mailto:you@example.com
    PUSH_ASYNC = _bool("PUSH_ASYNC", True)

    # Shown on the privacy page for questions (optional).
    CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL") or None

    # ── Email (see mailer.py) ──
    MAIL_BACKEND = (os.environ.get("MAIL_BACKEND") or "console").strip().lower()
    MAIL_FROM = os.environ.get("MAIL_FROM") or "PhytoScan <no-reply@localhost>"
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = _int("SMTP_PORT", 587)
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_STARTTLS = _bool("SMTP_STARTTLS", True)

    LOG_LEVEL = (os.environ.get("LOG_LEVEL") or "INFO").upper()

    @classmethod
    def validate(cls) -> None:
        """Refuse to start a production instance with unsafe settings."""
        if cls.IS_PRODUCTION and cls.SECRET_KEY in ("", "dev-only-insecure-key"):
            raise RuntimeError("SECRET_KEY must be set when APP_ENV=production")
