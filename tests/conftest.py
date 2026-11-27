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


def _db_url(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        from config import _database_url
        return _database_url(url)
    return "sqlite:///" + str(tmp_path / "test.db").replace("\\", "/")


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    """Build an app with test settings; pass overrides per test."""
    import app as app_module
    from database.models import Scan, Upload, db

    monkeypatch.setattr(app_module.time, "sleep", lambda *_: None)   # demo classifier delay
    created = []

    def _make(**overrides):
        cfg = {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": _db_url(tmp_path),
            "AUTO_MIGRATE": True,
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "ENABLED_MODELS": set(),
            "ALLOW_MOCK": True,
            "RATELIMIT_ENABLED": False,
            "TRUSTED_PROXIES": 0,
        }
        cfg.update(overrides)
        application = app_module.create_app(overrides=cfg, load_models=False)
        created.append(application)
        return application

    yield _make

    # Leave a shared (Postgres) database empty for the next test.
    for application in created:
        with application.app_context():
            db.session.query(Scan).delete()
            db.session.query(Upload).delete()
            db.session.commit()
            db.engine.dispose()


@pytest.fixture
def client(make_app):
    return make_app().test_client()


def image_bytes(fmt="PNG", size=(64, 64), color=(60, 140, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def leaf_png():
    return image_bytes()
