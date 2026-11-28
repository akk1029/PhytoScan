"""Scanning, history, kept photos, errors and limits."""

import io
import os

import pytest

from tests.conftest import image_bytes, signup


def post_scan(client, data: bytes, name="leaf.png", **form):
    payload = {"image": (io.BytesIO(data), name), "crop": "rice", **form}
    return client.post("/analyze", data=payload, content_type="multipart/form-data")


# ── Health ────────────────────────────────────────────────────────────

def test_healthz_ok_with_demo_classifier(anon):
    r = anon.get("/healthz")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok" and body["database"] is True
    assert body["demo_classifier"] is True


def test_healthz_unavailable_without_models_or_demo(make_app):
    r = make_app(ALLOW_MOCK=False).test_client().get("/healthz")
    assert r.status_code == 503
    assert r.get_json()["status"] == "unavailable"


# ── Diagnosis ─────────────────────────────────────────────────────────

def test_scanning_requires_sign_in(anon, leaf_png):
    r = post_scan(anon, leaf_png)
    assert r.status_code == 401
    assert r.get_json()["error"] == "not_signed_in"
    assert anon.get("/history").status_code == 401


def test_scan_saves_result_and_keeps_photo(client, leaf_png, app):
    r = post_scan(client, leaf_png)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["model_source"] == "mock" and body["disease"]["name"]
    photo = client.get(body["photo_url"])
    assert photo.status_code == 200
    # Re-saved without metadata, so compare pixels rather than bytes.
    from PIL import Image
    assert Image.open(io.BytesIO(photo.data)).tobytes() == Image.open(io.BytesIO(leaf_png)).tobytes()
    assert photo.headers["Cache-Control"] == "private, no-store"
    # The kept file lives under PHOTO_DIR, never under the public static folder.
    assert not [f for f in os.listdir(app.config["UPLOAD_FOLDER"]) if f.startswith("tmp_")]


def test_same_photo_twice_is_stored_once(client, leaf_png, app):
    a = post_scan(client, leaf_png).get_json()
    b = post_scan(client, leaf_png).get_json()
    assert a["scan_id"] != b["scan_id"]
    from phytoscan.database.models import Upload, db
    with app.app_context():
        assert db.session.query(Upload).count() == 1


def test_scan_detail_replays_the_result(client, leaf_png):
    sid = post_scan(client, leaf_png, latitude="3.0832641", longitude="101.5895205").get_json()["scan_id"]
    d = client.get(f"/scans/{sid}").get_json()
    assert d["scan_id"] == sid
    assert d["photo_url"] == f"/scans/{sid}/photo"
    assert "treatment" not in d["disease"]          # advice comes from /advice, with sources
    assert d["latitude"] == pytest.approx(3.0832641)     # your own scan keeps full precision


def test_other_people_cannot_see_your_scans(make_app, leaf_png):
    app = make_app()
    owner, other = app.test_client(), app.test_client()
    signup(owner, email="owner@example.com")
    signup(other, email="other@example.com")
    sid = post_scan(owner, leaf_png).get_json()["scan_id"]
    for url in (f"/scans/{sid}", f"/scans/{sid}/photo", f"/scans/{sid}/heatmap"):
        assert other.get(url).status_code == 404
    assert other.delete(f"/scans/{sid}").status_code == 404
    assert other.get("/history").get_json()["count"] == 0
    assert owner.get(f"/scans/{sid}").status_code == 200


def test_deleting_a_scan_removes_its_photo(client, leaf_png, app):
    sid = post_scan(client, leaf_png).get_json()["scan_id"]
    photos = app.config["PHOTO_DIR"]
    count = lambda: sum(len(f) for _, _, f in os.walk(photos))
    assert count() == 1
    assert client.delete(f"/scans/{sid}").status_code == 200
    assert count() == 0
    assert client.get(f"/scans/{sid}").status_code == 404


def test_no_fake_diagnosis_when_demo_is_off(make_app, leaf_png):
    """Production default: no model loaded means 503, never a random result."""
    app = make_app(ALLOW_MOCK=False)
    client = app.test_client()
    signup(client)
    r = post_scan(client, leaf_png)
    assert r.status_code == 503
    assert r.get_json()["error"] == "model_unavailable"
    from phytoscan.database.models import Upload, db
    with app.app_context():
        assert db.session.query(Upload).count() == 0          # nothing kept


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


# ── History ───────────────────────────────────────────────────────────

def test_history_hides_file_identity(client, leaf_png):
    post_scan(client, leaf_png)
    s = client.get("/history").get_json()["scans"][0]
    for private in ("original_name", "filepath", "sha256", "filename", "file_size_kb"):
        assert private not in s
    assert s["has_photo"] is True
    assert len(s["scanned_at"]) == 19          # "YYYY-MM-DD HH:MM:SS"


def test_out_of_range_coordinates_are_dropped(client, leaf_png):
    post_scan(client, leaf_png, latitude="123", longitude="5")
    s = client.get("/history").get_json()["scans"][0]
    assert s["latitude"] is None and s["longitude"] is None


def test_history_rejects_non_numeric_limit(client):
    r = client.get("/history?limit=abc")
    assert r.status_code == 400
    assert r.get_json()["error"] == "bad_request"


def test_stats_are_per_person(make_app, leaf_png):
    app = make_app()
    a, b = app.test_client(), app.test_client()
    signup(a, email="a@example.com")
    signup(b, email="b@example.com")
    post_scan(a, leaf_png)
    assert a.get("/stats").get_json()["total_scans"] == 1
    assert b.get("/stats").get_json()["total_scans"] == 0


# ── Errors are JSON ───────────────────────────────────────────────────

def test_unknown_route_is_json_404(anon):
    r = anon.get("/no-such-page")
    assert r.status_code == 404
    assert r.is_json


def test_oversized_upload_is_json_413(make_app):
    client = make_app(MAX_CONTENT_LENGTH=2048, MAX_UPLOAD_MB=1).test_client()
    signup(client)
    r = post_scan(client, image_bytes(size=(400, 400), fmt="BMP"), name="leaf.png")
    assert r.status_code == 413
    assert r.get_json()["error"] == "file_too_large"


def test_rate_limit_is_json_429(make_app, leaf_png):
    client = make_app(RATELIMIT_ENABLED=True, RATELIMIT_ANALYZE="2 per minute",
                      RATELIMIT_AUTH="100 per minute").test_client()
    signup(client)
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
    from phytoscan.database.models import Disease, db
    with app.app_context():
        assert db.session.query(Disease).filter_by(crop="rice").count() == 10


def test_database_url_normalisation():
    from phytoscan.config import _database_url
    assert _database_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert _database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert _database_url(None).startswith("sqlite:///")
