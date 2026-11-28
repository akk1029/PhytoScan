"""Searching your own scans and the community's shared scans."""

from datetime import timedelta

from tests.conftest import signup
from tests.test_advice import set_disease
from tests.test_community import confirm_email, post_scan, share
from tests.test_fields import add_field


def ids(r):
    return sorted(s["scan_id"] for s in r.get_json()["scans"])


def _three(client, app):
    a = post_scan(client)["scan_id"]
    b = post_scan(client)["scan_id"]
    c = post_scan(client)["scan_id"]
    set_disease(app, a, "bacterial_leaf_blight")
    set_disease(app, b, "leaf_blast")
    set_disease(app, c, "tungro")
    from phytoscan.database.models import Scan, db
    with app.app_context():
        names = {"bacterial_leaf_blight": "Bacterial Leaf Blight", "leaf_blast": "Leaf Blast", "tungro": "Rice Tungro Disease"}
        for sid in (a, b, c):
            s = db.session.get(Scan, sid)
            s.disease_name = names[s.disease_id]
        db.session.commit()
    return a, b, c


def test_search_your_scans_by_disease_in_english_malay_or_local_name(client, app):
    a, b, c = _three(client, app)
    assert ids(client.get("/history?q=blight")) == [a]
    assert ids(client.get("/history?q=karah")) == [b]                 # Malay: karah daun
    assert ids(client.get("/history?q=โรคไหม้")) == [b]               # Thai local name
    assert ids(client.get("/history?q=TUNGRO")) == [c]
    assert ids(client.get("/history?disease=leaf_blast")) == [b]
    assert client.get("/history?q=zzz").get_json()["total"] == 0


def test_search_your_field_names_and_notes(client, app):
    f = add_field(client, name="Sawah Kampung Baru")
    a = post_scan(client, field_id=str(f["id"]))["scan_id"]
    b = post_scan(client)["scan_id"]
    client.post(f"/scans/{b}/notes", json={"body": "Sprayed copper on Monday", "visibility": "private"})
    assert ids(client.get("/history?q=kampung")) == [a]
    assert ids(client.get("/history?q=copper")) == [b]


def test_recent_filter_and_paging(client, app):
    old = post_scan(client)["scan_id"]
    from phytoscan.database.models import Scan, db, utcnow
    with app.app_context():
        db.session.get(Scan, old).scanned_at = utcnow() - timedelta(days=40)
        db.session.commit()
    for _ in range(3):
        post_scan(client)
    assert old not in ids(client.get("/history?days=30"))
    page = client.get("/history?limit=2").get_json()
    assert page["total"] == 4 and page["has_more"] and page["count"] == 2
    rest = client.get("/history?limit=2&offset=2").get_json()
    assert not rest["has_more"] and {s["scan_id"] for s in rest["scans"]}.isdisjoint({s["scan_id"] for s in page["scans"]})
    assert client.get("/history?days=12").status_code == 400


def test_search_shared_scans_by_author_and_public_notes(make_app):
    app = make_app()
    ana, ben = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com", name="Aminah")
    signup(ben, email="ben@example.com", name="Ben")
    confirm_email(app, "ana@example.com")
    confirm_email(app, "ben@example.com")
    a = post_scan(ana)["scan_id"]
    share(ana, a)
    b = post_scan(ben)["scan_id"]
    share(ben, b)
    ben.post(f"/scans/{b}/notes", json={"body": "Seen after heavy rain"})
    ben.post(f"/scans/{b}/notes", json={"body": "secret plan", "visibility": "private"})
    feed = lambda q: [c["scan_id"] for c in ana.get(f"/feed?q={q}").get_json()["items"]]
    assert feed("aminah") == [a]
    assert feed("heavy rain") == [b]
    assert feed("secret") == []                                           # private notes never match
    assert ana.get("/feed?days=5").status_code == 400



def test_filters_endpoint(client):
    d = client.get("/scan-filters").get_json()
    assert {"id": "tungro", "name": "Rice Tungro Disease"} in d["diseases"] and d["days"] == [7, 30, 90, 365]


def _scan_at(client, app, when):
    sid = post_scan(client)["scan_id"]
    from phytoscan.database.models import Scan, db
    with app.app_context():
        db.session.get(Scan, sid).scanned_at = when
        db.session.commit()
    return sid


def test_custom_date_time_range(client, app):
    from datetime import datetime
    early = _scan_at(client, app, datetime(2026, 11, 1, 8, 0))
    mid = _scan_at(client, app, datetime(2026, 11, 10, 14, 30))
    late = _scan_at(client, app, datetime(2026, 11, 20, 23, 59))
    assert ids(client.get("/history?from=2026-11-05T00:00:00Z&to=2026-11-15T00:00:00Z")) == [mid]
    assert ids(client.get("/history?from=2026-11-10T14:30:00Z")) == [mid, late]           # the start is included
    assert ids(client.get("/history?to=2026-11-10T14:30:00Z")) == [early, mid]            # so is the end
    # A time with an offset is converted to UTC: 22:30 in Malaysia (+08:00) is 14:30 UTC
    assert ids(client.get("/history?from=2026-11-10T22:30:00%2B08:00&to=2026-11-10T22:30:00%2B08:00")) == [mid]


def test_custom_range_is_checked(client):
    bad = client.get("/history?from=yesterday")
    assert bad.status_code == 400 and "from must be a date and time" in bad.get_json()["message"]
    backwards = client.get("/history?from=2026-11-20T00:00:00Z&to=2026-11-01T00:00:00Z")
    assert backwards.status_code == 400 and "before its end" in backwards.get_json()["message"]
    assert client.get("/feed?from=2026-11-20T00:00:00Z&to=2026-11-01T00:00:00Z").status_code == 400
