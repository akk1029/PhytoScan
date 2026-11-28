"""
phytoscan/services/advice.py — advice for one scan, from cited sources and the local weather.

Everything said about a disease is quoted from data/advice_sources.json.
This module only compares weather with numbers those sources state: a
"check" condition has a range from the source; a "show" condition has no
number, so the weather is shown without a judgement. It never invents a
threshold.
"""

from datetime import timedelta

from flask import current_app
from sqlalchemy import select

from phytoscan.database.models import Scan, User, db, utcnow
from phytoscan.services.advice_sources import sources
from phytoscan.services.fields import field_json
from phytoscan.services.geo import bounding_box, km_between
from phytoscan.services.growth import relevance
from phytoscan.services.national import advice_for
from phytoscan.services.weather import RAIN_DAY_MM, WeatherUnavailable, get_weather


NEARBY_KM = 25


NEARBY_DAYS = 30


NON_CHEMICAL_FIRST = ["fact", "variety", "timing", "water", "nutrients", "spacing",
                      "hygiene", "seed", "cultural", "biological", "chemical"]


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


def nearby_shared(scan: Scan, lat, lng) -> dict:
    """Shared scans of the same condition within NEARBY_KM over NEARBY_DAYS."""
    if lat is None or lng is None:
        return None
    min_lat, max_lat, min_lng, max_lng = bounding_box(lat, lng, NEARBY_KM)
    since = utcnow() - timedelta(days=NEARBY_DAYS)
    rows = db.session.scalars(select(Scan).where(
        Scan.visibility == "public", Scan.hidden_at.is_(None), Scan.id != scan.id,
        Scan.disease_id == scan.disease_id, Scan.scanned_at >= since,
        Scan.latitude.between(min_lat, max_lat), Scan.longitude.between(min_lng, max_lng)))
    count = sum(1 for s in rows if km_between(lat, lng, s.latitude, s.longitude) <= NEARBY_KM)
    return {"count": count, "radius_km": NEARBY_KM, "days": NEARBY_DAYS}


def field_context(field, entry) -> dict:
    """The owner's field, its stage, and whether this disease matters now."""
    f = field_json(field)
    stage = f["stage"]
    return {
        "id": f["id"], "name": f["name"], "variety": f["variety"], "stage": stage,
        "relevance": relevance(stage["key"] if stage else None, entry.get("stage_reading")),
        "reading": entry.get("stage_reading"),
    }


# ── Advice for one scan ───────────────────────────────────────────────

def advice_for_scan(scan: Scan, owner: bool, viewer: User) -> dict:
    """Everything the advice screen shows for this scan, as seen by `viewer`."""
    entry = sources()["diseases"].get(scan.disease_id)
    if entry is None:
        return {"disease_id": scan.disease_id, "healthy": scan.disease_id == "healthy", "has_advice": False}
    field = scan.field if owner else None           # only the owner's own field, which is private
    lat, lng, location_source = _weather_location(scan, field)
    body = _sourced_advice(scan, entry)
    body.update({
        "nearby": nearby_shared(scan, lat, lng),
        "location_source": location_source,
        "field": field_context(field, entry) if field is not None else None,
    })
    nearby = body["nearby"]
    # The viewer's own country: what is registered where *they* farm.
    body["national"] = advice_for(viewer.country, scan.disease_id,
                                  tungro_nearby=scan.disease_id == "tungro" or bool(nearby and nearby["count"]))
    body.update(_weather_comparison(scan, entry, lat, lng))
    return body


def _weather_location(scan: Scan, field):
    """Where to read the weather: the scan's own place, else its field's, else nowhere."""
    if scan.latitude is not None and scan.longitude is not None:
        return scan.latitude, scan.longitude, "scan"
    if field is not None and field.latitude is not None:
        return field.latitude, field.longitude, "field"
    return None, None, None


def _sourced_advice(scan: Scan, entry: dict) -> dict:
    """The quoted management, stages and risk factors, non-chemical steps first."""
    meta, growth = sources()["_about"], sources()["growth"]
    rank = {kind: i for i, kind in enumerate(NON_CHEMICAL_FIRST)}
    return {
        "disease_id": scan.disease_id,
        "has_advice": True,
        "review_status": meta["review_status"],
        "review_note": meta["review_note"],
        "chemical_note": meta["chemical_note"],
        "retrieved": meta["retrieved"],
        "source": entry["source"],
        "stages": entry.get("stages"),
        "risk_factors": entry.get("risk_factors", []),
        "no_weather_note": entry.get("no_weather_note"),
        "management": sorted(entry["management"], key=lambda m: rank.get(m["kind"], 99)),
        "stage_reading_note": meta.get("stage_reading_note"),
        "growth": {"source": growth["source"], "approximation": growth["phytoscan_approximation"]},
    }


def _weather_comparison(scan: Scan, entry: dict, lat, lng) -> dict:
    """The source's conditions next to the local weather, or why there is no weather."""
    result = {"weather": None, "weather_note": None, "conditions": [], "summary": None}
    if not entry["conditions"]:
        result["weather_note"] = "not_weather_driven"
        return result
    if lat is None or lng is None:
        result["weather_note"] = "no_location"
    else:
        try:
            weather = get_weather(lat, lng)
            result["weather"] = weather
            result.update(evaluate(entry, weather["days"]))
            return result
        except WeatherUnavailable as exc:
            current_app.logger.warning("Weather unavailable for scan %s: %s", scan.id, exc)
            result["weather_note"] = "unavailable"
    # No weather, but still show what the source says favours the disease.
    result["conditions"] = [{k: c.get(k) for k in ("id", "label", "quote", "phytoscan_approximation")}
                            | {"kind": "text"} for c in entry["conditions"]]
    return result
