"""
weather.py — recent and forecast weather for a scan's location, from
Open-Meteo (https://open-meteo.com, free, no API key; data under CC BY 4.0,
so the page shows "Weather data by Open-Meteo.com").

Privacy: coordinates are rounded to 2 decimal places (about 1 km) before
they leave the server. Responses are cached per rounded location for an hour.

Note for hosting: Open-Meteo's free API is for non-commercial use. A
commercial deployment needs their paid plan (WEATHER_API_URL can point at it).
"""

import json
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone

from flask import current_app


HUMID_HOUR_RH = 90          # % — "humid hour", PhytoScan's leaf-wetness stand-in
RAIN_DAY_MM = 1.0           # mm — the usual meteorological threshold for a wet day
CACHE_TTL = 3600
_cache: dict = {}
_lock = threading.Lock()


class WeatherUnavailable(Exception):
    pass


def _fetch_raw(lat: float, lng: float) -> dict:
    """One HTTP call to Open-Meteo. Separate so tests can replace it."""
    cfg = current_app.config
    query = urllib.parse.urlencode({
        "latitude": f"{lat:.2f}", "longitude": f"{lng:.2f}",
        "hourly": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m",
        "past_days": 7, "forecast_days": 7, "timezone": "auto",
    })
    req = urllib.request.Request(f"{cfg['WEATHER_API_URL']}?{query}",
                                 headers={"User-Agent": "PhytoScan/1.0 (rice disease advice)"})
    try:
        with urllib.request.urlopen(req, timeout=cfg["WEATHER_TIMEOUT"]) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:                      # network, HTTP, JSON: all the same to the caller
        raise WeatherUnavailable(str(exc)) from exc


def _daily(raw: dict, today: str) -> list:
    """Hourly series -> one summary per local day."""
    h = raw["hourly"]
    days = defaultdict(lambda: {"t": [], "rh": [], "rain": [], "wind": []})
    for i, ts in enumerate(h["time"]):
        d = days[ts[:10]]
        for key, src in (("t", "temperature_2m"), ("rh", "relative_humidity_2m"),
                         ("rain", "precipitation"), ("wind", "wind_speed_10m")):
            v = h[src][i]
            if v is not None:
                d[key].append(v)
    out = []
    for day in sorted(days):
        d = days[day]
        if len(d["t"]) < 12 or not d["rh"]:       # skip partial days at the edges
            continue
        out.append({
            "date": day,
            "forecast": day >= today,
            "temp_mean": round(sum(d["t"]) / len(d["t"]), 1),
            "temp_max": round(max(d["t"]), 1),
            "temp_min": round(min(d["t"]), 1),
            "temp_range": round(max(d["t"]) - min(d["t"]), 1),
            "rh_mean": round(sum(d["rh"]) / len(d["rh"]), 1),
            "humid_hours": sum(1 for v in d["rh"] if v >= HUMID_HOUR_RH),
            "rain": round(sum(d["rain"]), 1),
            "wind_max": round(max(d["wind"]), 1) if d["wind"] else None,
        })
    return out


def get_weather(lat: float, lng: float) -> dict:
    """Daily weather for the past 7 days and the next 7, for a rounded location."""
    if not current_app.config["WEATHER_ENABLED"]:
        raise WeatherUnavailable("weather is switched off")
    key = (round(lat, 2), round(lng, 2))
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
    raw = _fetch_raw(*key)
    if "hourly" not in raw:
        raise WeatherUnavailable(raw.get("reason", "unexpected response"))
    tz_today = _local_today(raw)
    result = {
        "latitude": key[0], "longitude": key[1],
        "timezone": raw.get("timezone"),
        "days": _daily(raw, tz_today),
        "fetched_at": int(now),
        "attribution": {"text": "Weather data by Open-Meteo.com", "url": "https://open-meteo.com/"},
    }
    with _lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[key] = (now, result)
    return result


def _local_today(raw: dict) -> str:
    """Today's date at the location: UTC now plus the location's UTC offset."""
    offset = raw.get("utc_offset_seconds", 0) or 0
    return datetime.fromtimestamp(time.time() + offset, tz=timezone.utc).date().isoformat()
