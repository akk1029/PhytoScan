"""Sharing, the community feed and map, reports, moderation, photo metadata."""

import io

import pytest
from PIL import Image

from tests.conftest import image_bytes, signup


def post_scan(client, data=None, name="leaf.png", **form):
    payload = {"image": (io.BytesIO(data or image_bytes()), name), "crop": "rice", **form}
    r = client.post("/analyze", data=payload, content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def confirm_email(app, email):
    from phytoscan.database.models import User, db, utcnow
    with app.app_context():
        db.session.query(User).filter_by(email=email).one().email_verified_at = utcnow()
        db.session.commit()


def make_staff(app, email, flag="is_moderator"):
    from phytoscan.database.models import User, db
    with app.app_context():
        setattr(db.session.query(User).filter_by(email=email).one(), flag, True)
        db.session.commit()


@pytest.fixture
def people(make_app):
    """An app with two confirmed people, Ana and Ben, signed in on their own clients."""
    app = make_app()
    ana, ben = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com", name="Ana")
    signup(ben, email="ben@example.com", name="Ben")
    confirm_email(app, "ana@example.com")
    confirm_email(app, "ben@example.com")
    return app, ana, ben


def share(client, scan_id, visibility="public"):
    return client.patch(f"/scans/{scan_id}", json={"visibility": visibility})


# ── Sharing ───────────────────────────────────────────────────────────

def test_scans_start_private(people):
    app, ana, ben = people
    sid = post_scan(ana)["scan_id"]
    assert ben.get(f"/scans/{sid}").status_code == 404
    assert ben.get(f"/scans/{sid}/photo").status_code == 404
    assert ben.get("/feed").get_json()["items"] == []


def test_sharing_needs_a_confirmed_email(make_app):
    app = make_app()
    c = app.test_client()
    signup(c, email="new@example.com")
    sid = post_scan(c)["scan_id"]
    r = share(c, sid)
    assert r.status_code == 403 and r.get_json()["error"] == "email_unverified"
    r = post_scan(c, visibility="public")
    assert r["visibility"] == "private" and "confirm your email" in r["share_note"]


def test_shared_scan_shows_name_not_email_and_rounds_location(people):
    app, ana, ben = people
    sid = post_scan(ana, latitude="3.0832641", longitude="101.5895205")["scan_id"]
    assert share(ana, sid).get_json()["visibility"] == "public"

    card = ben.get("/feed").get_json()["items"][0]
    assert card["scan_id"] == sid and card["author"]["display_name"] == "Ana"
    assert card["is_mine"] is False
    assert card["latitude"] == pytest.approx(3.08) and card["longitude"] == pytest.approx(101.59)
    assert "ana@example.com" not in str(card)

    d = ben.get(f"/scans/{sid}").get_json()
    assert d["is_mine"] is False and d["latitude"] == pytest.approx(3.08)
    assert "ana@example.com" not in str(d)
    assert ben.get(f"/scans/{sid}/photo").status_code == 200
    # Only the owner can change or delete it.
    assert share(ben, sid, "private").status_code == 404
    assert ben.delete(f"/scans/{sid}").status_code == 404
    # The owner keeps full precision.
    assert ana.get(f"/scans/{sid}").get_json()["latitude"] == pytest.approx(3.0832641)


def test_unsharing_removes_it_for_everyone_else(people):
    app, ana, ben = people
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    assert ben.get(f"/scans/{sid}").status_code == 200
    share(ana, sid, "private")
    assert ben.get(f"/scans/{sid}").status_code == 404
    assert ben.get(f"/scans/{sid}/photo").status_code == 404
    assert ben.get("/feed").get_json()["items"] == []


def test_default_visibility_applies_to_new_scans(people):
    app, ana, ben = people
    r = ana.patch("/account/preferences", json={"default_visibility": "public"})
    assert r.get_json()["user"]["default_visibility"] == "public"
    sid = post_scan(ana)["scan_id"]
    assert [c["scan_id"] for c in ben.get("/feed").get_json()["items"]] == [sid]
    # Asking explicitly still wins over the default.
    assert post_scan(ana, visibility="private")["visibility"] == "private"


def test_feed_pages_newest_first(people):
    app, ana, ben = people
    ids = []
    for _ in range(5):
        sid = post_scan(ana)["scan_id"]
        share(ana, sid)
        ids.append(sid)
    first = ben.get("/feed?limit=2").get_json()
    assert [c["scan_id"] for c in first["items"]] == ids[::-1][:2] and first["has_more"]
    nxt = ben.get(f"/feed?limit=2&before={first['items'][-1]['scan_id']}").get_json()
    assert [c["scan_id"] for c in nxt["items"]] == ids[::-1][2:4]


def test_map_points_mine_exact_others_rounded(people):
    app, ana, ben = people
    a = post_scan(ana, latitude="3.0832641", longitude="101.5895205")["scan_id"]
    share(ana, a)
    post_scan(ana, latitude="1.5", longitude="103.7")            # private: only Ana sees it
    pts = ben.get("/map/points").get_json()
    assert pts["mine"] == []
    assert [p["scan_id"] for p in pts["community"]] == [a]
    assert pts["community"][0]["latitude"] == pytest.approx(3.08)
    own = ana.get("/map/points").get_json()
    assert len(own["mine"]) == 2 and own["community"] == []      # own scans are not repeated
    assert own["mine"][-1]["latitude"] == pytest.approx(3.0832641)


# ── Reports and moderation ────────────────────────────────────────────

def test_reports_auto_hide_and_moderator_decides(make_app):
    app = make_app(AUTO_HIDE_REPORTS=2)
    owner, r1, r2, mod = (app.test_client() for _ in range(4))
    for c, e in ((owner, "o@example.com"), (r1, "r1@example.com"),
                 (r2, "r2@example.com"), (mod, "m@example.com")):
        signup(c, email=e)
    confirm_email(app, "o@example.com")
    make_staff(app, "m@example.com")
    sid = post_scan(owner)["scan_id"]
    share(owner, sid)

    assert owner.post(f"/scans/{sid}/report", json={"reason": "spam"}).status_code == 404   # not your own
    assert r1.post(f"/scans/{sid}/report", json={"reason": "made_up"}).status_code == 400
    assert r1.post(f"/scans/{sid}/report", json={"reason": "not_rice"}).status_code == 200
    assert r1.post(f"/scans/{sid}/report", json={"reason": "not_rice"}).get_json()["already_reported"]
    assert r2.get("/feed").get_json()["items"]                      # still visible after one
    r2.post(f"/scans/{sid}/report", json={"reason": "spam", "details": "Same photo posted daily"})

    # Two reports from different people hide it until a moderator decides.
    assert r2.get("/feed").get_json()["items"] == []
    assert r2.get(f"/scans/{sid}").status_code == 404
    assert owner.get(f"/scans/{sid}").get_json()["hidden"] is True

    assert r1.get("/moderation/reports").status_code == 403
    queue = mod.get("/moderation/reports").get_json()["items"]
    assert [q["scan_id"] for q in queue] == [sid] and len(queue[0]["reports"]) == 2
    assert mod.get(f"/scans/{sid}").status_code == 200            # staff can see reported posts
    assert mod.post(f"/moderation/scans/{sid}", json={"action": "keep"}).get_json()["hidden"] is False
    assert r2.get("/feed").get_json()["items"]                      # back in the feed
    assert mod.get("/moderation/reports").get_json()["items"] == []  # reports resolved


def test_staff_cannot_see_private_scans(people):
    app, ana, ben = people
    make_staff(app, "ben@example.com", "is_admin")
    sid = post_scan(ana)["scan_id"]
    assert ben.get(f"/scans/{sid}").status_code == 404
    assert ben.get(f"/scans/{sid}/photo").status_code == 404


# ── Photo metadata ────────────────────────────────────────────────────

def test_kept_photos_lose_their_gps_metadata(client):
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (3.0, 5.0, 0.0), 3: "E", 4: (101.0, 35.0, 0.0)}   # GPSInfo
    exif[0x010F] = "PhoneMaker"                                                  # camera make
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (60, 140, 60)).save(buf, format="JPEG", exif=exif)
    assert Image.open(io.BytesIO(buf.getvalue())).getexif()                       # it had metadata
    sid = post_scan(client, buf.getvalue(), name="leaf.jpg")["scan_id"]
    kept = Image.open(io.BytesIO(client.get(f"/scans/{sid}/photo").data))
    assert dict(kept.getexif()) == {}
    assert kept.size == (64, 64)
