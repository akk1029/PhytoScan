"""Fields, growth stage, stage-aware advice, nearby-outbreak alerts, follow-up."""

import json
from datetime import date, timedelta

import pytest

from tests.conftest import PASSWORD, signup
from tests.test_advice import fake_weather, set_disease, weather_calls  # noqa: F401 (fixture)
from tests.test_community import confirm_email, post_scan, share

HOME = {"latitude": 14.1234, "longitude": 100.6123}


def add_field(client, **values):
    body = {"name": "North plot", **HOME, "alert_radius_km": 10, **values}
    r = client.post("/fields", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["field"]


def set_severity(app, scan_id, severity="High"):
    from phytoscan.database.models import Scan, db
    with app.app_context():
        db.session.get(Scan, scan_id).severity = severity
        db.session.commit()


def set_shared_at(app, scan_id, when):
    from phytoscan.database.models import Scan, db
    with app.app_context():
        db.session.get(Scan, scan_id).shared_at = when
        db.session.commit()


@pytest.fixture
def pair(make_app):
    """Ana farms; Ben, a neighbour with a confirmed email, shares scans."""
    app = make_app()
    ana, ben = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com", name="Ana")
    signup(ben, email="ben@example.com", name="Ben")
    confirm_email(app, "ben@example.com")
    return app, ana, ben


def ben_shares(app, ben, disease, lat, lng):
    sid = post_scan(ben, latitude=str(lat), longitude=str(lng))["scan_id"]
    set_disease(app, sid, disease)
    assert share(ben, sid).status_code == 200
    return sid


# ── Growth stage (IRRI: reproductive ~35 days, ripening ~30) ──────────

def test_stage_follows_irri_example_for_a_110_day_variety():
    from phytoscan.services.growth import field_stage
    sown = date(2026, 6, 1)
    at = lambda n: field_stage(sown, 110, today=sown + timedelta(days=n))["key"]
    # IRRI: "IR64 which matures in 110 days has a 45-day vegetative stage"
    assert [at(-1), at(0), at(44), at(45), at(79), at(80), at(110), at(111)] == [
        "not_sown", "vegetative", "vegetative", "reproductive", "reproductive",
        "ripening", "ripening", "past_harvest"]
    s = field_stage(sown, 130, today=sown)
    assert s["reproductive_from"] == (sown + timedelta(days=65)).isoformat()   # IR8: 65-day vegetative
    assert field_stage(None, 110) is None and field_stage(sown, None) is None


def test_stage_lengths_come_from_the_sourced_file():
    from phytoscan.services.advice_sources import sources
    g = sources()["growth"]
    assert (g["reproductive_days"], g["ripening_days"]) == (35, 30)
    assert "35 days" in " ".join(g["quotes"]) and "30 days" in " ".join(g["quotes"])
    assert g["source"]["url"].startswith("http://www.knowledgebank.irri.org/")


def test_relevance_reads_the_stage_mapping():
    from phytoscan.services.growth import relevance
    neck = {"most": ["reproductive"], "also": ["ripening"]}
    assert relevance("vegetative", neck) == "later"
    assert relevance("reproductive", neck) == "now"
    assert relevance("ripening", neck) == "possible"
    assert relevance("past_harvest", neck) is None
    assert relevance("vegetative", None) is None


def test_every_stage_reading_uses_known_stages():
    from phytoscan.services.advice_sources import sources
    from phytoscan.services.growth import STAGES
    for key, entry in sources()["diseases"].items():
        r = entry.get("stage_reading")
        if r is None:
            continue
        assert entry["stages"], key                      # a reading needs IRRI's sentence
        assert set(r["most"]) | set(r["also"]) <= set(STAGES), key
        assert r["most"], key


# ── Fields ────────────────────────────────────────────────────────────

def test_create_list_update_delete_field(client):
    sown = (date.today() - timedelta(days=50)).isoformat()
    f = add_field(client, variety="IR64", sowing_date=sown, duration_days=110)
    assert f["stage"]["key"] == "reproductive" and f["stage"]["day"] == 50
    assert client.get("/fields").get_json()["fields"][0]["name"] == "North plot"
    r = client.patch(f"/fields/{f['id']}", json={"name": "South plot", "alert_radius_km": 25})
    assert r.get_json()["field"]["name"] == "South plot"
    assert r.get_json()["field"]["alert_radius_km"] == 25
    assert client.delete(f"/fields/{f['id']}").status_code == 200
    assert client.get("/fields").get_json()["fields"] == []


@pytest.mark.parametrize("bad", [
    {"name": ""},
    {"name": "x" * 61},
    {"latitude": 120, "longitude": 5},
    {"latitude": 14.1, "longitude": None},
    {"sowing_date": "15/08/2026"},
    {"sowing_date": "2001-01-01"},
    {"duration_days": 30},
    {"duration_days": "lots"},
    {"alert_radius_km": 7},
])
def test_field_validation(client, bad):
    body = {"name": "Plot", **bad}
    r = client.post("/fields", json=body)
    assert r.status_code == 400, (bad, r.get_json())


def test_fields_are_private(pair):
    app, ana, ben = pair
    f = add_field(ana)
    assert ben.get("/fields").get_json()["fields"] == []
    assert ben.patch(f"/fields/{f['id']}", json={"name": "Mine"}).status_code == 404
    assert ben.delete(f"/fields/{f['id']}").status_code == 404
    assert ben.post(f"/fields/{f['id']}/outbreaks/tungro/check", json={}).status_code == 404


def test_scan_links_to_own_field_only(pair):
    app, ana, ben = pair
    fa = add_field(ana)
    fb = add_field(ben, name="Ben's")
    mine = post_scan(ana, field_id=str(fa["id"]))
    assert mine["field"] == {"id": fa["id"], "name": "North plot"}
    sneaky = post_scan(ana, field_id=str(fb["id"]))
    assert sneaky["field"] is None
    # Link and unlink afterwards
    assert ana.patch(f"/scans/{sneaky['scan_id']}", json={"field_id": fa["id"]}).get_json()["field"]["id"] == fa["id"]
    assert ana.patch(f"/scans/{sneaky['scan_id']}", json={"field_id": fb["id"]}).status_code == 404
    assert ana.patch(f"/scans/{sneaky['scan_id']}", json={"field_id": None}).get_json()["field"] is None


def test_field_is_never_shown_to_others(pair):
    app, ana, ben = pair
    confirm_email(app, "ana@example.com")
    f = add_field(ana)
    sid = post_scan(ana, field_id=str(f["id"]))["scan_id"]
    share(ana, sid)
    seen = ben.get(f"/scans/{sid}").get_json()
    assert "field" not in seen and "alert" not in seen
    mine = ana.get(f"/scans/{sid}").get_json()
    assert mine["field"]["name"] == "North plot" and mine["alert"]["status"] == "open"
    card = ben.get("/feed").get_json()["items"][0]
    assert "field" not in json.dumps(card)


def test_deleting_a_field_keeps_its_scans(client, app):
    f = add_field(client)
    sid = post_scan(client, field_id=str(f["id"]))["scan_id"]
    client.delete(f"/fields/{f['id']}")
    d = client.get(f"/scans/{sid}").get_json()
    assert d["scan_id"] == sid and d["field"] is None


def test_account_delete_and_export_cover_fields(client, app):
    add_field(client, variety="IR64")
    exported = json.loads(client.get("/account/export").data)
    assert exported["fields"][0]["variety"] == "IR64"
    assert client.post("/account/delete", json={"password": PASSWORD}).status_code == 200
    from phytoscan.database.models import Field, db
    with app.app_context():
        assert db.session.query(Field).count() == 0


# ── Stage-aware advice ────────────────────────────────────────────────

def test_advice_says_whether_the_disease_matters_now(client, app):
    sown = (date.today() - timedelta(days=50)).isoformat()      # reproductive for 110 days
    f = add_field(client, sowing_date=sown, duration_days=110)
    sid = post_scan(client, field_id=str(f["id"]))["scan_id"]
    set_disease(app, sid, "neck_blast")
    a = client.get(f"/scans/{sid}/advice").get_json()
    assert a["field"]["stage"]["key"] == "reproductive"
    assert a["field"]["relevance"] == "now"
    assert a["growth"]["source"]["url"].startswith("http://www.knowledgebank.irri.org/")
    set_disease(app, sid, "leaf_scald")                          # late season
    assert client.get(f"/scans/{sid}/advice").get_json()["field"]["relevance"] == "later"


def test_advice_uses_the_field_location_when_the_scan_has_none(make_app, weather_calls):
    calls, _ = weather_calls
    app = make_app(WEATHER_ENABLED=True)
    c = app.test_client()
    signup(c)
    f = add_field(c)
    sid = post_scan(c, field_id=str(f["id"]))["scan_id"]
    set_disease(app, sid, "bacterial_leaf_blight")
    a = c.get(f"/scans/{sid}/advice").get_json()
    assert a["location_source"] == "field" and a["weather"] is not None
    assert calls == [(14.12, 100.61)]                            # still rounded to ~1 km


def test_others_never_get_weather_from_the_owners_field(make_app, weather_calls):
    calls, _ = weather_calls
    app = make_app(WEATHER_ENABLED=True)
    ana, ben = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com")
    signup(ben, email="ben@example.com")
    confirm_email(app, "ana@example.com")
    f = add_field(ana)
    sid = post_scan(ana, field_id=str(f["id"]))["scan_id"]       # no location of its own
    set_disease(app, sid, "bacterial_leaf_blight")
    share(ana, sid)
    a = ben.get(f"/scans/{sid}/advice").get_json()
    assert a["field"] is None and a["weather"] is None and a["weather_note"] == "no_location"
    assert calls == []


# ── Nearby-outbreak alerts ────────────────────────────────────────────

def test_shared_scans_near_a_field_raise_an_alert(pair):
    app, ana, ben = pair
    f = add_field(ana)                                           # 10 km radius
    ben_shares(app, ben, "tungro", 14.15, 100.63)                # ~3.5 km
    ben_shares(app, ben, "tungro", 14.16, 100.64)                # ~4.6 km
    ben_shares(app, ben, "brown_spot", 14.60, 100.60)            # ~53 km: outside
    ben_shares(app, ben, "healthy", 14.13, 100.62)               # not an outbreak
    private = post_scan(ben, latitude="14.13", longitude="100.62")["scan_id"]
    set_disease(app, private, "leaf_blast")                      # never shared
    mine = post_scan(ana, latitude="14.13", longitude="100.62")["scan_id"]
    set_disease(app, mine, "sheath_blight")                      # your own scans are not "nearby"
    a = ana.get("/alerts").get_json()
    assert [(g["disease_id"], g["count"], g["status"]) for g in a["nearby"]] == [("tungro", 2, "new")]
    g = a["nearby"][0]
    assert g["field"]["id"] == f["id"] and g["nearest_km"] in (3, 4) and g["radius_km"] == 10
    assert a["fields"] == {"total": 1, "watching": 1}


def test_alerts_off_or_no_location_means_no_outbreak_alerts(pair):
    app, ana, ben = pair
    f = add_field(ana, alerts_on=False)
    add_field(ana, name="No location", latitude=None, longitude=None)
    ben_shares(app, ben, "tungro", 14.15, 100.63)
    a = ana.get("/alerts").get_json()
    assert a["nearby"] == [] and a["fields"]["watching"] == 0
    ana.patch(f"/fields/{f['id']}", json={"alerts_on": True})
    assert len(ana.get("/alerts").get_json()["nearby"]) == 1


def test_old_shared_scans_do_not_alert(pair):
    app, ana, ben = pair
    add_field(ana)
    sid = ben_shares(app, ben, "tungro", 14.15, 100.63)
    from phytoscan.database.models import Scan, db, utcnow
    with app.app_context():
        s = db.session.get(Scan, sid)
        s.scanned_at = utcnow() - timedelta(days=20)
        db.session.commit()
    assert ana.get("/alerts").get_json()["nearby"] == []


def test_checking_an_outbreak_clears_it_until_a_newer_share(pair):
    app, ana, ben = pair
    f = add_field(ana)
    first = ben_shares(app, ben, "tungro", 14.15, 100.63)
    from phytoscan.database.models import utcnow
    set_shared_at(app, first, utcnow() - timedelta(hours=2))
    assert ana.get("/alerts").get_json()["open_count"] == 1
    r = ana.post(f"/fields/{f['id']}/outbreaks/tungro/check", json={"note": "Walked the field, none seen"})
    assert r.status_code == 200
    a = ana.get("/alerts").get_json()
    assert a["nearby"] == [] and a["open_count"] == 0
    assert a["done"]["nearby"][0]["note"] == "Walked the field, none seen"
    ben_shares(app, ben, "tungro", 14.16, 100.64)               # newer than the check
    a = ana.get("/alerts").get_json()
    assert a["nearby"][0]["status"] == "new" and a["nearby"][0]["count"] == 2
    # Undo
    ana.post(f"/fields/{f['id']}/outbreaks/tungro/check", json={})
    ana.delete(f"/fields/{f['id']}/outbreaks/tungro/check")
    assert ana.get("/alerts").get_json()["nearby"][0]["status"] == "new"


def test_distance_uses_the_rounded_shared_location(pair):
    """An alert says no more about a scan's place than the shared map does."""
    app, ana, ben = pair
    add_field(ana, latitude=14.0049, longitude=100.0, alert_radius_km=5)
    # The exact spot is 4.97 km north (inside 5 km); the shared, rounded spot
    # 14.05 is 5.01 km away (outside), and the alert follows the shared one.
    ben_shares(app, ben, "tungro", 14.0496, 100.0)
    assert ana.get("/alerts").get_json()["nearby"] == []


# ── Your own alerts and follow-up ─────────────────────────────────────

def test_follow_up_moves_an_alert_through_watching_and_solved(client, app):
    sid = post_scan(client)["scan_id"]
    set_severity(app, sid, "High")
    calm = post_scan(client)["scan_id"]
    set_severity(app, calm, "Low")
    a = client.get("/alerts").get_json()
    assert [x["scan_id"] for x in a["yours"]] == [sid] and a["open_count"] == 1

    r = client.post(f"/scans/{sid}/follow-up", json={"status": "watching", "note": "Drained the field"})
    assert r.get_json()["alert"]["status"] == "watching"
    a = client.get("/alerts").get_json()
    assert a["yours"][0]["status"] == "watching" and a["open_count"] == 0   # still listed, not counted

    client.post(f"/scans/{sid}/follow-up", json={"status": "solved"})
    a = client.get("/alerts").get_json()
    assert a["yours"] == [] and a["done"]["yours"][0]["note"] == "Drained the field"
    assert client.get(f"/scans/{sid}").get_json()["alert"]["status"] == "solved"

    client.post(f"/scans/{sid}/follow-up", json={"status": "open"})
    assert client.get("/alerts").get_json()["open_count"] == 1


def test_follow_up_is_owner_only_and_validated(pair):
    app, ana, ben = pair
    sid = post_scan(ana)["scan_id"]
    assert ben.post(f"/scans/{sid}/follow-up", json={"status": "solved"}).status_code == 404
    assert ana.post(f"/scans/{sid}/follow-up", json={"status": "gone"}).status_code == 400
    assert ana.post(f"/scans/{sid}/follow-up",
                    json={"status": "solved", "note": "x" * 501}).status_code == 400
