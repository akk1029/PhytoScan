"""Advice: sourced content, weather comparisons, privacy of the weather call."""

import json
import os
import re
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import signup
from tests.test_community import confirm_email, post_scan, share

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def set_disease(app, scan_id, disease_id):
    """The demo classifier picks a random disease; tests need a known one."""
    from phytoscan.database.models import Scan, db
    with app.app_context():
        s = db.session.get(Scan, scan_id)
        s.disease_id = disease_id
        db.session.commit()


def fake_weather(temp=30.0, rh=80.0, rain=2.0):
    """Open-Meteo-shaped hourly data: 7 past days and 7 forecast days, steady values."""
    today = datetime.now(timezone.utc).date()
    times, t, h, p, w = [], [], [], [], []
    for d in range(-7, 7):
        day = today + timedelta(days=d)
        for hour in range(24):
            times.append(f"{day.isoformat()}T{hour:02d}:00")
            t.append(temp); h.append(rh); p.append(rain / 24); w.append(12.0)
    return {"timezone": "UTC", "utc_offset_seconds": 0,
            "hourly": {"time": times, "temperature_2m": t, "relative_humidity_2m": h,
                       "precipitation": p, "wind_speed_10m": w}}


@pytest.fixture
def weather_calls(monkeypatch):
    """Replace the network call; record the coordinates it was asked for."""
    from phytoscan.services import weather
    weather._cache.clear()
    calls = []
    state = {"data": fake_weather(), "fail": False}

    def _fake(lat, lng):
        calls.append((lat, lng))
        if state["fail"]:
            raise weather.WeatherUnavailable("offline")
        return state["data"]

    monkeypatch.setattr(weather, "_fetch_raw", _fake)
    return calls, state


@pytest.fixture
def wapp(make_app):
    return make_app(WEATHER_ENABLED=True)


def located_scan(client, app, disease="bacterial_leaf_blight"):
    sid = post_scan(client, latitude="14.123456", longitude="100.654321")["scan_id"]
    set_disease(app, sid, disease)
    return sid


# ── The source file itself ────────────────────────────────────────────

def test_every_disease_has_sourced_advice():
    sources = json.load(open(os.path.join(ROOT, "data", "advice_sources.json"), encoding="utf-8"))
    seed = json.load(open(os.path.join(ROOT, "data", "disease_db.json"), encoding="utf-8"))
    diseases = {d["id"] for d in seed["rice"]["diseases"]} - {"healthy"}
    assert diseases == set(sources["diseases"])
    for did, entry in sources["diseases"].items():
        assert entry["source"]["url"].startswith("http"), did
        assert entry["management"], did
        for c in entry["conditions"]:
            assert c["quote"], (did, c["id"])
            # A numeric check may only use numbers its quote states.
            if "check" in c and c["check"]["metric"] != "humid_hours":
                nums = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", c["quote"])}
                for bound in ("min", "max"):
                    if bound in c["check"]:
                        assert float(c["check"][bound]) in nums, (did, c["id"], bound)


def test_no_antibiotics_in_sourced_advice():
    text = open(os.path.join(ROOT, "data", "advice_sources.json"), encoding="utf-8").read().lower()
    assert "streptomycin" not in text and "tetracycline" not in text


# ── Advice for a scan ─────────────────────────────────────────────────

def test_advice_without_location_still_gives_sourced_management(client, app):
    sid = post_scan(client)["scan_id"]
    set_disease(app, sid, "sheath_blight")
    a = client.get(f"/scans/{sid}/advice").get_json()
    assert a["has_advice"] and a["source"]["publisher"] == "IRRI Rice Knowledge Bank"
    assert a["weather"] is None and a["weather_note"] == "no_location"
    assert a["review_status"] == "unreviewed"
    kinds = [m["kind"] for m in a["management"]]
    assert kinds.index("chemical") == len(kinds) - 1          # chemicals come last
    assert {c["kind"] for c in a["conditions"]} == {"text"}   # still shows what favours it


def test_weather_in_range_counts_favourable_days(wapp, weather_calls):
    calls, state = weather_calls
    c = wapp.test_client()
    signup(c)
    sid = located_scan(c, wapp)                       # bacterial leaf blight: 25–34 °C, RH > 70%
    state["data"] = fake_weather(temp=30, rh=80)
    a = c.get(f"/scans/{sid}/advice").get_json()
    assert a["summary"]["numeric_conditions"] == 2
    assert a["summary"]["all_met_next"] == a["summary"]["next_days"] == 7
    temp = next(x for x in a["conditions"] if x["id"] == "temperature")
    assert temp["favourable_next"] == 7 and temp["check"] == {"metric": "temp_mean", "min": 25, "max": 34, "unit": "°C"}
    rain = next(x for x in a["conditions"] if x["id"] == "rain_wind")
    assert rain["kind"] == "show" and rain["next"]["rain_total"] == pytest.approx(14.0, abs=0.2)


def test_weather_out_of_range(wapp, weather_calls):
    calls, state = weather_calls
    c = wapp.test_client()
    signup(c)
    sid = located_scan(c, wapp)
    state["data"] = fake_weather(temp=20, rh=50)      # too cool and too dry
    a = c.get(f"/scans/{sid}/advice").get_json()
    assert a["summary"]["all_met_next"] == 0


def test_weather_call_uses_rounded_coordinates_and_is_cached(wapp, weather_calls):
    calls, state = weather_calls
    c = wapp.test_client()
    signup(c)
    sid = located_scan(c, wapp)
    c.get(f"/scans/{sid}/advice")
    c.get(f"/scans/{sid}/advice")
    assert calls == [(14.12, 100.65)]                 # about 1 km, and only fetched once


def test_weather_failure_is_reported_not_hidden(wapp, weather_calls):
    calls, state = weather_calls
    state["fail"] = True
    c = wapp.test_client()
    signup(c)
    sid = located_scan(c, wapp)
    r = c.get(f"/scans/{sid}/advice")
    assert r.status_code == 200
    a = r.get_json()
    assert a["weather"] is None and a["weather_note"] == "unavailable"
    assert a["management"]


def test_tungro_is_not_weather_driven(client, app):
    sid = post_scan(client, latitude="14.1", longitude="100.6")["scan_id"]
    set_disease(app, sid, "tungro")
    a = client.get(f"/scans/{sid}/advice").get_json()
    assert a["weather_note"] == "not_weather_driven" and "leafhopper" in a["no_weather_note"]
    # No weather comparison, but the location still counts nearby cases (virus sources).
    assert a["weather"] is None and a["nearby"] == {"count": 0, "radius_km": 25, "days": 30}


def test_healthy_scan_has_no_disease_advice(client, app):
    sid = post_scan(client)["scan_id"]
    set_disease(app, sid, "healthy")
    a = client.get(f"/scans/{sid}/advice").get_json()
    assert a["has_advice"] is False and a["healthy"] is True


def test_nearby_counts_shared_scans_of_the_same_disease(make_app):
    app = make_app()
    me, near = app.test_client(), app.test_client()
    signup(me, email="me@example.com")
    signup(near, email="near@example.com")
    confirm_email(app, "near@example.com")
    mine = located_scan(me, app)
    close = post_scan(near, latitude="14.20", longitude="100.70")["scan_id"]      # ~10 km away
    far = post_scan(near, latitude="15.50", longitude="101.50")["scan_id"]        # ~170 km away
    other = post_scan(near, latitude="14.13", longitude="100.66")["scan_id"]      # close, other disease
    for sid, dis in ((close, "bacterial_leaf_blight"), (far, "bacterial_leaf_blight"), (other, "tungro")):
        set_disease(app, sid, dis)
        share(near, sid)
    a = me.get(f"/scans/{mine}/advice").get_json()
    assert a["nearby"] == {"count": 1, "radius_km": 25, "days": 30}


def test_advice_follows_scan_privacy(make_app):
    app = make_app()
    owner, other = app.test_client(), app.test_client()
    signup(owner, email="o@example.com")
    signup(other, email="x@example.com")
    sid = post_scan(owner)["scan_id"]
    assert other.get(f"/scans/{sid}/advice").status_code == 404
