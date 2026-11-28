"""
advice.py — advice for one scan, from cited sources and the local weather.

Everything said about a disease comes from data/advice_sources.json, where
each sentence is quoted from its source (IRRI's Rice Knowledge Bank). This
module only *compares* weather with numbers those sources state:

  * a "check" condition has a range from the source (e.g. 25–34 °C); each
    day is marked as inside or outside it;
  * a "show" condition has no number in the source ("wet weather"), so the
    app shows the relevant weather and makes no judgement.

It never invents thresholds. The two approximations PhytoScan does make
(air humidity for canopy humidity, humid hours for leaf wetness) are
labelled where they are used.
"""

import json
import math
import os
from datetime import timedelta

from flask import Blueprint, current_app, jsonify
from flask_login import current_user, login_required
from sqlalchemy import select

from community import viewable_scan
from config import BASE_DIR
from database.models import Scan, db, utcnow
from weather import RAIN_DAY_MM, WeatherUnavailable, get_weather

bp = Blueprint("advice", __name__)

SOURCES_PATH = os.path.join(BASE_DIR, "data", "advice_sources.json")
NEARBY_KM = 25
NEARBY_DAYS = 30
NON_CHEMICAL_FIRST = ["fact", "variety", "timing", "water", "nutrients", "spacing",
                      "hygiene", "seed", "cultural", "biological", "chemical"]

_sources = None


def sources() -> dict:
    global _sources
    if _sources is None:
        with open(SOURCES_PATH, encoding="utf-8") as f:
            _sources = json.load(f)
    return _sources


# ── Weather comparisons ───────────────────────────────────────────────

def _in_range(value, check) -> bool:
    if value is None:
        return False
    lo, hi = check.get("min"), check.get("max")
    return (lo is None or value >= lo) and (hi is None or value <= hi)


def _period_values(days: list) -> dict:
    """Figures a 'show' condition can display for a run of days."""
    if not days:
        return {}
    mean = lambda k: round(sum(d[k] for d in days) / len(days), 1)
    winds = [d["wind_max"] for d in days if d["wind_max"] is not None]
    return {
        "rain_total": round(sum(d["rain"] for d in days), 1),
        "rain_days": sum(1 for d in days if d["rain"] >= RAIN_DAY_MM),
        "temp_mean": mean("temp_mean"),
        "temp_max_mean": mean("temp_max"),
        "temp_range_mean": mean("temp_range"),
        "rh_mean": mean("rh_mean"),
        "wind_max": max(winds) if winds else None,
        "days": len(days),
    }


def evaluate(entry: dict, days: list) -> dict:
    past = [d for d in days if not d["forecast"]][-7:]
    nxt = [d for d in days if d["forecast"]][:7]
    conditions, numeric = [], []
    for c in entry["conditions"]:
        out = {k: c.get(k) for k in ("id", "label", "quote", "phytoscan_approximation")}
        if "check" in c:
            chk = c["check"]
            out.update({
                "kind": "check", "check": chk,
                "favourable_next": sum(_in_range(d[chk["metric"]], chk) for d in nxt),
                "favourable_past": sum(_in_range(d[chk["metric"]], chk) for d in past),
                "next_days": len(nxt), "past_days": len(past),
            })
            numeric.append(chk)
        else:
            out.update({"kind": "show", "show": c["show"],
                        "next": _period_values(nxt), "past": _period_values(past)})
        conditions.append(out)

    def all_met(ds):
        return sum(1 for d in ds if numeric and all(_in_range(d[c["metric"]], c) for c in numeric))

    return {
        "conditions": conditions,
        "summary": {
            "numeric_conditions": len(numeric),
            "all_met_next": all_met(nxt), "next_days": len(nxt),
            "all_met_past": all_met(past), "past_days": len(past),
        },
    }


# ── Shared scans nearby ───────────────────────────────────────────────

def _km(lat1, lng1, lat2, lng2) -> float:
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2 +
         math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lng2 - lng1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def nearby_shared(scan: Scan) -> dict:
    """Shared scans of the same condition within NEARBY_KM over NEARBY_DAYS."""
    if scan.latitude is None or scan.longitude is None:
        return None
    dlat = NEARBY_KM / 111.0
    dlng = NEARBY_KM / max(1e-6, 111.0 * math.cos(math.radians(scan.latitude)))
    since = utcnow() - timedelta(days=NEARBY_DAYS)
    rows = db.session.scalars(select(Scan).where(
        Scan.visibility == "public", Scan.hidden_at.is_(None), Scan.id != scan.id,
        Scan.disease_id == scan.disease_id, Scan.scanned_at >= since,
        Scan.latitude.between(scan.latitude - dlat, scan.latitude + dlat),
        Scan.longitude.between(scan.longitude - dlng, scan.longitude + dlng)))
    count = sum(1 for s in rows if _km(scan.latitude, scan.longitude, s.latitude, s.longitude) <= NEARBY_KM)
    return {"count": count, "radius_km": NEARBY_KM, "days": NEARBY_DAYS}


# ── Route ─────────────────────────────────────────────────────────────

@bp.route("/scans/<int:scan_id>/advice")
@login_required
def scan_advice(scan_id: int):
    s, _owner = viewable_scan(scan_id, current_user)
    if s is None:
        return jsonify({"error": "not_found", "message": "That scan does not exist."}), 404
    meta = sources()["_about"]
    entry = sources()["diseases"].get(s.disease_id)
    if entry is None:
        return jsonify({"disease_id": s.disease_id, "healthy": s.disease_id == "healthy",
                        "has_advice": False})

    management = sorted(entry["management"], key=lambda m: NON_CHEMICAL_FIRST.index(m["kind"])
                        if m["kind"] in NON_CHEMICAL_FIRST else 99)
    body = {
        "disease_id": s.disease_id,
        "has_advice": True,
        "review_status": meta["review_status"],
        "review_note": meta["review_note"],
        "chemical_note": meta["chemical_note"],
        "retrieved": meta["retrieved"],
        "source": entry["source"],
        "stages": entry.get("stages"),
        "risk_factors": entry.get("risk_factors", []),
        "no_weather_note": entry.get("no_weather_note"),
        "management": management,
        "weather": None, "weather_note": None,
        "conditions": [], "summary": None,
        "nearby": nearby_shared(s),
    }

    if not entry["conditions"]:
        body["weather_note"] = "not_weather_driven"
    elif s.latitude is None or s.longitude is None:
        body["weather_note"] = "no_location"
    else:
        try:
            w = get_weather(s.latitude, s.longitude)
            body["weather"] = w
            body.update(evaluate(entry, w["days"]))
        except WeatherUnavailable as exc:
            current_app.logger.warning("Weather unavailable for scan %s: %s", s.id, exc)
            body["weather_note"] = "unavailable"
    if body["conditions"] == [] and entry["conditions"]:
        # No weather, but still show what the source says favours the disease.
        body["conditions"] = [{k: c.get(k) for k in ("id", "label", "quote", "phytoscan_approximation")}
                              | {"kind": "text"} for c in entry["conditions"]]
    return jsonify(body)
