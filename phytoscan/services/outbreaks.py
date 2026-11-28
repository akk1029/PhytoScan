"""
phytoscan/services/outbreaks.py — alerts: your serious results and diseases shared nearby.

Distances use the same rounded locations everyone sees on the map, so an
alert never reveals more about someone's scan than the map does.
"""

from datetime import timedelta

from sqlalchemy import select

from phytoscan.database.models import Field, OutbreakCheck, Scan, db, utcnow
from phytoscan.errors import ApiError
from phytoscan.formatting import timestamp
from phytoscan.services.access import blocked_ids
from phytoscan.services.geo import bounding_box, km_between, round_shared


OUTBREAK_DAYS = 14


URGENT = ("high", "critical")


ALERT_NOTE_MAX = 500


def scan_alert_json(s: Scan) -> dict:
    return {
        "scan_id": s.id,
        "disease_id": s.disease_id,
        "disease_name": s.disease_name,
        "severity": s.severity,
        "scanned_at": timestamp(s.scanned_at),
        "field": {"id": s.field.id, "name": s.field.name} if s.field else None,
        "status": s.alert_status or "open",
        "status_at": timestamp(s.alert_status_at),
        "note": s.alert_note,
    }


def nearby_outbreaks(field: Field) -> list:
    """Diseases shared by others near this field, one alert per disease, newest first."""
    if field.latitude is None or field.longitude is None or not field.alerts_on:
        return []
    groups = _group_by_disease(field, _shared_scans_near(field))
    checks = {c.disease_id: c for c in field.checks}
    alerts = [_alert(field, group, checks.get(group["disease_id"])) for group in groups.values()]
    return sorted(alerts, key=lambda a: a["latest_at"], reverse=True)


def _shared_scans_near(field: Field):
    """Recent shared disease scans by other (unblocked) people around the field."""
    min_lat, max_lat, min_lng, max_lng = bounding_box(field.latitude, field.longitude,
                                                      field.alert_radius_km, margin_deg=0.02)
    since = utcnow() - timedelta(days=OUTBREAK_DAYS)
    blocked = blocked_ids(field.user_id)
    rows = db.session.scalars(select(Scan).where(
        Scan.visibility == "public", Scan.hidden_at.is_(None),
        Scan.user_id != field.user_id, Scan.disease_id != "healthy",
        Scan.scanned_at >= since, Scan.latitude.is_not(None),
        Scan.latitude.between(min_lat, max_lat), Scan.longitude.between(min_lng, max_lng)))
    return [s for s in rows if s.user_id not in blocked]


def _group_by_disease(field: Field, scans) -> dict:
    """Count, nearest distance and latest share per disease, within the alert radius.
    Distances use the rounded location everyone sees on the map, never the exact one."""
    groups = {}
    for s in scans:
        km = km_between(field.latitude, field.longitude, round_shared(s.latitude), round_shared(s.longitude))
        if km > field.alert_radius_km:
            continue
        shared = s.shared_at or s.scanned_at
        g = groups.setdefault(s.disease_id, {"disease_id": s.disease_id, "disease_name": s.disease_name,
                                             "count": 0, "nearest_km": km, "latest": shared})
        g["count"] += 1
        g["nearest_km"] = min(g["nearest_km"], km)
        g["latest"] = max(g["latest"], shared)
    return groups


def _alert(field: Field, group: dict, check) -> dict:
    """One nearby-disease alert; a check made after the latest share clears it."""
    checked = check is not None and check.checked_at >= group["latest"]
    found = checked and check.found_scan_id is not None
    return {
        "field": {"id": field.id, "name": field.name},
        "disease_id": group["disease_id"],
        "disease_name": group["disease_name"],
        "count": group["count"],
        "nearest_km": max(1, round(group["nearest_km"])),
        "latest_at": timestamp(group["latest"]),
        "radius_km": field.alert_radius_km,
        "days": OUTBREAK_DAYS,
        "status": ("found" if found else "checked") if checked else "new",
        "checked_at": timestamp(check.checked_at) if check else None,
        "note": check.note if check else None,
        "found_scan_id": check.found_scan_id if found else None,
    }


def clean_alert_note(d: dict):
    """The optional note on an alert follow-up, trimmed; None when empty."""
    note = str(d.get("note") or "").strip()
    if len(note) > ALERT_NOTE_MAX:
        raise ApiError("note_too_long", f"Keep the note under {ALERT_NOTE_MAX} characters.")
    return note or None


def record_found(scan: Scan) -> bool:
    """Your scan from a field found a disease that was shared nearby: mark that
    alert as found, linked to the scan. Not committed. Returns True if it did."""
    if scan.field is None or scan.disease_id == "healthy":
        return False
    for g in nearby_outbreaks(scan.field):
        if g["disease_id"] != scan.disease_id or g["status"] != "new":
            continue
        c = db.session.scalar(select(OutbreakCheck).where(
            OutbreakCheck.field_id == scan.field_id, OutbreakCheck.disease_id == scan.disease_id))
        if c is None:
            c = OutbreakCheck(field_id=scan.field_id, disease_id=scan.disease_id)
            db.session.add(c)
        c.checked_at, c.found_scan_id = utcnow(), scan.id
        c.note = c.note or "Found in your own scan from this field."
        return True
    return False
