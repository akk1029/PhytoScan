"""
Shared fixtures. Tests never load the TensorFlow models: they run the app
with ENABLED_MODELS=none and, where a diagnosis is needed, the demo
classifier. That keeps CI fast and lets it run without the weights.

TEST_DATABASE_URL (e.g. a Postgres service in CI) replaces the per-test
SQLite file, so the same suite proves both databases work.
"""

import io
import os
import sys

import pytest
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PASSWORD = "correct horse battery"


def _db_url(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        from phytoscan.config import _database_url
        return _database_url(url)
    return "sqlite:///" + str(tmp_path / "test.db").replace("\\", "/")


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    """Build an app with test settings; pass overrides per test."""
    from phytoscan.factory import create_app
    from phytoscan.services import diagnosis
    from phytoscan.database.models import Field, Scan, Upload, User, db

    monkeypatch.setattr(diagnosis.time, "sleep", lambda *_: None)   # demo classifier delay
    created = []

    def _make(**overrides):
        cfg = {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": _db_url(tmp_path),
            "AUTO_MIGRATE": True,
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "PHOTO_DIR": str(tmp_path / "photos"),
            "ENABLED_MODELS": set(),
            "ALLOW_MOCK": True,
            "RATELIMIT_ENABLED": False,
            "TRUSTED_PROXIES": 0,
            "WTF_CSRF_ENABLED": False,
            "MAIL_BACKEND": "console",
            "WEATHER_ENABLED": False,       # never call the real weather API from tests
            "PUSH_ASYNC": False,            # push sending runs inline (to a fake) in tests
        }
        cfg.update(overrides)
        application = create_app(overrides=cfg, load_models=False)
        created.append(application)
        return application

    yield _make

    # Leave a shared (Postgres) database empty for the next test.
    for application in created:
        with application.app_context():
            db.session.query(Scan).delete()
            db.session.query(Field).delete()          # outbreak checks cascade
            db.session.query(Upload).delete()
            db.session.query(User).delete()
            db.session.commit()
            db.engine.dispose()


def signup(client, email="farmer@example.com", name="Ana", role="farmer", **extra):
    r = client.post("/auth/signup", json={"email": email, "display_name": name,
                                          "password": PASSWORD, "role": role, **extra})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["user"]


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def anon(app):
    """A visitor who is not signed in."""
    return app.test_client()


@pytest.fixture
def client(app):
    """A signed-in farmer."""
    c = app.test_client()
    signup(c)
    return c


def image_bytes(fmt="PNG", size=(64, 64), color=(60, 140, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def leaf_png():
    return image_bytes()
