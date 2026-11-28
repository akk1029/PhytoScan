"""
phytoscan/services/fields.py — a grower's fields: validation and presentation.

A field is private to its owner. Changing the sowing date starts a new
season; the old one is kept in the season history.
"""

import math
from datetime import date, timedelta

from phytoscan.database.models import Field, FIELD_RADII_KM, FieldSeason, db
from phytoscan.errors import ApiError
from phytoscan.formatting import timestamp
from phytoscan.services.growth import MAX_DURATION, MIN_DURATION, field_stage


MAX_FIELDS = 20


def own_field(field_id, user_id):
    """The field if this person owns it, else None."""
    try:
        f = db.session.get(Field, int(field_id))
    except (TypeError, ValueError):
        return None
    return f if f is not None and f.user_id == user_id else None


def field_json(f: Field) -> dict:
    return {
        "id": f.id,
        "name": f.name,
        "latitude": f.latitude,
        "longitude": f.longitude,
        "variety": f.variety,
        "sowing_date": f.sowing_date.isoformat() if f.sowing_date else None,
        "duration_days": f.duration_days,
        "alert_radius_km": f.alert_radius_km,
        "alerts_on": f.alerts_on,
        "flowering_date": f.flowering_date.isoformat() if f.flowering_date else None,
        "stage": field_stage(f.sowing_date, f.duration_days, flowering=f.flowering_date),
        "seasons": [{"variety": x.variety, "sowing_date": x.sowing_date.isoformat(),
                     "duration_days": x.duration_days,
                     "flowering_date": x.flowering_date.isoformat() if x.flowering_date else None,
                     "ended_at": timestamp(x.ended_at)} for x in f.seasons[:10]],
    }


def apply_field_changes(field: Field, posted: dict) -> None:
    """Validate the posted values and copy them onto the field. Raises ApiError on bad input."""
    old_season = {"variety": field.variety, "duration_days": field.duration_days,
                  "flowering_date": field.flowering_date}
    if "name" in posted or field.name is None:
        field.name = _valid_name(posted.get("name"))
    if "latitude" in posted or "longitude" in posted:
        field.latitude, field.longitude = _valid_location(posted.get("latitude"), posted.get("longitude"))
    if "variety" in posted:
        field.variety = _valid_variety(posted.get("variety"))
    if "sowing_date" in posted:
        _set_sowing_date(field, _optional_date(posted.get("sowing_date"), "2026-08-15", "sowing"), old_season,
                         keep_flowering="flowering_date" in posted)
    if "flowering_date" in posted:
        field.flowering_date = _valid_flowering(field, _optional_date(posted.get("flowering_date"),
                                                                      "2026-10-01", "flowering"))
    if "duration_days" in posted:
        field.duration_days = _valid_duration(posted.get("duration_days"))
    if "alert_radius_km" in posted:
        field.alert_radius_km = _valid_radius(posted.get("alert_radius_km"))
    if "alerts_on" in posted:
        field.alerts_on = bool(posted["alerts_on"])


def _is_blank(value) -> bool:
    return value in (None, "")


def _valid_name(raw) -> str:
    name = str(raw or "").strip()
    if not name or len(name) > 60:
        raise ApiError("invalid_name", "Give the field a name of up to 60 characters.")
    return name


def _valid_location(lat, lng):
    """(lat, lng) as floats on the map, or (None, None) when both are blank."""
    if _is_blank(lat) and _is_blank(lng):
        return None, None
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        raise ApiError("invalid_location", "The location needs a latitude and a longitude.")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or not all(map(math.isfinite, (lat, lng))):
        raise ApiError("invalid_location", "That location is not on the map.")
    return lat, lng


def _valid_variety(raw):
    variety = str(raw or "").strip()
    if len(variety) > 80:
        raise ApiError("invalid_variety", "Keep the variety under 80 characters.")
    return variety or None


def _optional_date(raw, example: str, what: str):
    if _is_blank(raw):
        return None
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        raise ApiError("invalid_date", f"The {what} date should look like {example}.")


def _set_sowing_date(field: Field, sown, old_season: dict, keep_flowering: bool) -> None:
    """A different sowing date is a new crop: the old one goes into the season history."""
    if sown is not None:
        today = date.today()
        if not (today - timedelta(days=730) <= sown <= today + timedelta(days=365)):
            raise ApiError("invalid_date", "The sowing date should be within the last two years.")
        if field.id is not None and field.sowing_date is not None and sown != field.sowing_date:
            db.session.add(FieldSeason(field_id=field.id, sowing_date=field.sowing_date, **old_season))
            if not keep_flowering:
                field.flowering_date = None
    field.sowing_date = sown


def _valid_flowering(field: Field, flowered):
    if flowered is None:
        return None
    if flowered > date.today():
        raise ApiError("invalid_date", "Enter the day you saw the crop flower, not a future date.")
    if field.sowing_date is not None and flowered <= field.sowing_date:
        raise ApiError("invalid_date", "Flowering comes after sowing.")
    return flowered


def _valid_duration(raw):
    if _is_blank(raw):
        return None
    try:
        days = int(raw)
    except (TypeError, ValueError):
        raise ApiError("invalid_duration", "Days to harvest should be a whole number.")
    if not MIN_DURATION <= days <= MAX_DURATION:
        raise ApiError("invalid_duration", f"Days to harvest should be between {MIN_DURATION} and {MAX_DURATION}.")
    return days


def _valid_radius(raw) -> int:
    try:
        radius = int(raw)
    except (TypeError, ValueError):
        radius = None
    if radius not in FIELD_RADII_KM:
        raise ApiError("invalid_radius", "Choose 5, 10, 25 or 50 km.")
    return radius
