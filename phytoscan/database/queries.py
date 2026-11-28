"""
phytoscan/database/queries.py — reads and writes that several routes share.

Each function is one question or one change ("save this scan", "this
person's detection counts"). Timestamps are written in the format the
frontend parses (phytoscan.formatting).
"""

import json
from typing import Optional

from sqlalchemy import func, select

from phytoscan.database.models import Disease, FoodSecurity, Scan, Upload, db, utcnow
from phytoscan.formatting import decode_json_list, timestamp
from phytoscan.services.geo import round_coord


def _disease_dict(d: Disease) -> dict:
    return {
        "id": d.id, "crop": d.crop, "disease_id": d.disease_id, "name": d.name,
        "pathogen": d.pathogen, "severity": d.severity, "symptoms": d.symptoms,
        "color": d.color,
    }


def find_upload_by_hash(sha256: str, user_id: Optional[int] = None) -> Optional[Upload]:
    """This person's existing upload of the same file, if any."""
    return db.session.scalar(select(Upload).where(
        Upload.sha256 == sha256, Upload.user_id == user_id))


def save_upload(sha256: str, filename: str, original_name: str,
                filepath: str, size_kb: float, mime_type: str = "image/jpeg",
                user_id: Optional[int] = None, photo_key: Optional[str] = None) -> int:
    """Insert a new upload record and return its id."""
    u = Upload(sha256=sha256, filename=filename, original_name=original_name,
               filepath=filepath, file_size_kb=size_kb, mime_type=mime_type,
               user_id=user_id, photo_key=photo_key)
    db.session.add(u)
    db.session.commit()
    return u.id


def save_scan(upload_id: int, crop: str, result: dict, disease_info: dict,
              latitude: Optional[float] = None, longitude: Optional[float] = None,
              user_id: Optional[int] = None, heatmap_key: Optional[str] = None,
              visibility: str = "private", field_id: Optional[int] = None) -> int:
    """Persist a classification result. Returns the new scan id."""
    ood = result.get("ood") or {}
    s = Scan(
        visibility=visibility,
        shared_at=utcnow() if visibility == "public" else None,
        user_id=user_id,
        field_id=field_id,
        heatmap_key=heatmap_key,
        rice_score=ood.get("rice_score"),
        upload_id=upload_id,
        crop=crop,
        disease_id=result["disease_id"],
        disease_name=disease_info["name"],
        confidence=result["confidence"],
        affected_area=result.get("affected_area_pct", 0.0),
        severity=disease_info.get("severity", "Unknown"),
        model_source=result.get("source", "mock"),
        top3_json=json.dumps(result.get("top3", [])),
        latitude=latitude,
        longitude=longitude,
    )
    db.session.add(s)
    db.session.commit()
    return s.id


def history_dict(s: Scan, coord_precision: Optional[int] = None) -> dict:
    """One scan as it appears in its owner's history."""
    return {
        "scan_id": s.id,
        "crop": s.crop,
        "disease_id": s.disease_id,
        "disease_name": s.disease_name,
        "confidence": s.confidence,
        "affected_area": s.affected_area,
        "severity": s.severity,
        "model_source": s.model_source,
        "top3": decode_json_list(s.top3_json),
        "latitude": round_coord(s.latitude, coord_precision),
        "longitude": round_coord(s.longitude, coord_precision),
        "scanned_at": timestamp(s.scanned_at),
        "has_photo": bool(s.upload and s.upload.photo_key),
        "visibility": s.visibility,
        "hidden": s.hidden_at is not None,
        "field_id": s.field_id,
        "field_name": s.field.name if s.field else None,
        "alert_status": s.alert_status or "open",
    }


def get_owned_scan(scan_id: int, user_id: int) -> Optional[Scan]:
    """The scan, only if this person owns it."""
    s = db.session.get(Scan, scan_id)
    return s if s is not None and s.user_id == user_id else None


def delete_scan(scan: Scan, storage) -> None:
    """Delete a scan, its heatmap, and its photo if no other scan uses it."""
    upload = scan.upload
    storage.delete(scan.heatmap_key)
    db.session.delete(scan)
    db.session.flush()
    if upload is not None and not upload.scans:
        storage.delete(upload.photo_key)
        db.session.delete(upload)
    db.session.commit()


def get_disease_info(crop: str, disease_id: str) -> Optional[dict]:
    d = db.session.scalar(select(Disease).where(
        Disease.crop == crop, Disease.disease_id == disease_id))
    return None if d is None else _disease_dict(d)


def get_all_diseases_for_crop(crop: str) -> list:
    rows = db.session.scalars(
        select(Disease).where(Disease.crop == crop).order_by(Disease.name))
    return [_disease_dict(d) for d in rows]


def get_food_security(crop: str) -> Optional[dict]:
    fs = db.session.get(FoodSecurity, crop)
    if fs is None:
        return None
    return {c.name: getattr(fs, c.name) for c in FoodSecurity.__table__.columns}


def get_detection_counts(crop: str, user_id: Optional[int] = None) -> dict:
    """
    How many times each disease was diagnosed in this person's scans.
    Counts, not prevalence: never present these numbers as percentages.
    """
    cnt = func.count().label("cnt")
    rows = db.session.execute(
        select(Scan.disease_name, cnt)
        .where(Scan.crop == crop, Scan.disease_id != "healthy", Scan.user_id == user_id)
        .group_by(Scan.disease_name)
        .order_by(cnt.desc()))
    return {name: n for name, n in rows}


def get_summary_stats(user_id: Optional[int] = None) -> dict:
    """One person's totals and most-detected diseases."""
    cnt = func.count().label("cnt")
    breakdown = db.session.execute(
        select(Scan.crop, Scan.disease_id, cnt)
        .where(Scan.user_id == user_id)
        .group_by(Scan.crop, Scan.disease_id)
        .order_by(cnt.desc())
        .limit(10))
    return {
        "total_scans": db.session.scalar(
            select(func.count()).select_from(Scan).where(Scan.user_id == user_id)),
        "total_uploads": db.session.scalar(
            select(func.count()).select_from(Upload).where(Upload.user_id == user_id)),
        "top_diseases": [{"crop": c, "disease_id": d, "cnt": n} for c, d, n in breakdown],
    }
