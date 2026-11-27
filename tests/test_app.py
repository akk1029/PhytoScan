"""Phase 0 behaviour: config safety, privacy of /history, JSON errors, limits."""

import io

import pytest

from tests.conftest import image_bytes


def post_scan(client, data: bytes, name="leaf.png", **form):
    payload = {"image": (io.BytesIO(data), name), "crop": "rice", **form}
    return client.post("/analyze", data=payload, content_type="multipart/form-data")


# ── Health ────────────────────────────────────────────────────────────

def test_healthz_ok_with_demo_classifier(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok" and body["database"] is True
    assert body["demo_classifier"] is True


def test_healthz_unavailable_without_models_or_demo(make_app):
    r = make_app(ALLOW_MOCK=False).test_client().get("/healthz")
    assert r.status_code == 503
    assert r.get_json()["status"] == "unavailable"


# ── Diagnosis ─────────────────────────────────────────────────────────

def test_scan_with_demo_classifier_saves_and_returns_result(client, leaf_png):
    r = post_scan(client, leaf_png)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["scan_id"] > 0
    assert body["model_source"] == "mock"
    assert body["disease"]["name"]


def test_no_fake_diagnosis_when_demo_is_off(make_app, leaf_png):
    """Production default: no model loaded means 503, never a random result."""
    app = make_app(ALLOW_MOCK=False)
    client = app.test_client()
    r = post_scan(client, leaf_png)
    assert r.status_code == 503
    assert r.get_json()["error"] == "model_unavailable"
    # The refused upload must not linger as an orphan row.
    from database.models import Upload, db
    with app.app_context():
        assert db.session.query(Upload).count() == 0


def test_rejects_file_that_is_not_an_image(client):
    r = post_scan(client, b"definitely not an image", name="leaf.png")
    assert r.status_code == 400
    assert r.get_json()["error"] == "invalid_image"


def test_rejects_wrong_extension(client, leaf_png):
    r = post_scan(client, leaf_png, name="leaf.gif")
    assert r.status_code == 400
    assert r.get_json()["error"] == "invalid_file_type"


def test_missing_file_is_json_400(client):
    r = client.post("/analyze", data={"crop": "rice"})
    assert r.status_code == 400
    assert r.get_json()["error"] == "no_image"


# ── Privacy ───────────────────────────────────────────────────────────

def test_history_hides_file_identity_and_rounds_coordinates(client, leaf_png):
    post_scan(client, leaf_png, latitude="3.0832641", longitude="101.5895205")
    scans = client.get("/history").get_json()["scans"]
    assert len(scans) == 1
    s = scans[0]
    for private in ("original_name", "filepath", "sha256", "filename", "file_size_kb"):
        assert private not in s
    assert s["latitude"] == pytest.approx(3.08)
    assert s["longitude"] == pytest.approx(101.59)
    assert len(s["scanned_at"]) == 19          # "YYYY-MM-DD HH:MM:SS"


def test_out_of_range_coordinates_are_dropped(client, leaf_png):
    post_scan(client, leaf_png, latitude="123", longitude="5")
    s = client.get("/history").get_json()["scans"][0]
    assert s["latitude"] is None and s["longitude"] is None


def test_history_rejects_non_numeric_limit(client):
    r = client.get("/history?limit=abc")
    assert r.status_code == 400
    assert r.get_json()["error"] == "bad_request"


# ── Errors are JSON ───────────────────────────────────────────────────

def test_unknown_route_is_json_404(client):
    r = client.get("/no-such-page")
    assert r.status_code == 404
    assert r.is_json


def test_oversized_upload_is_json_413(make_app):
    client = make_app(MAX_CONTENT_LENGTH=2048, MAX_UPLOAD_MB=1).test_client()
    r = post_scan(client, image_bytes(size=(400, 400), fmt="BMP"), name="leaf.png")
    assert r.status_code == 413
    assert r.get_json()["error"] == "file_too_large"


def test_rate_limit_is_json_429(make_app, leaf_png):
    client = make_app(RATELIMIT_ENABLED=True, RATELIMIT_ANALYZE="2 per minute").test_client()
    codes = [post_scan(client, leaf_png).status_code for _ in range(3)]
    assert codes[:2] == [200, 200]
    assert codes[2] == 429
    assert post_scan(client, leaf_png).get_json()["error"] == "rate_limited"


# ── Configuration safety ──────────────────────────────────────────────

def test_production_refuses_default_secret_key(make_app):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        make_app(APP_ENV="production", SECRET_KEY="dev-only-insecure-key")


def test_reference_data_seeded_once(make_app):
    app = make_app()
    make_app()                                  # second startup must not duplicate rows
    from database.models import Disease, db
    with app.app_context():
        assert db.session.query(Disease).filter_by(crop="rice").count() == 10


def test_database_url_normalisation():
    from config import _database_url
    assert _database_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert _database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert _database_url(None).startswith("sqlite:///")
