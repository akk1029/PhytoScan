"""
database/db.py — query helpers and reference-data seeding for PhytoScan.

Built on SQLAlchemy (see database/models.py), so the same code runs on
SQLite locally and PostgreSQL in hosting. Every helper uses the Flask-
SQLAlchemy session of the current app context, which is scoped per request
and per thread, and commits its own writes.

Usage (inside an app or request context):
    from database.db import DBHelper
    upload_id = DBHelper.save_upload(sha256, filename, original_name,
                                     filepath, size_kb, mime_type)
    scan_id   = DBHelper.save_scan(upload_id, crop, result, disease_info)
    history   = DBHelper.get_scan_history(limit=20)
"""

import json
import logging
import os
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select

from database.models import Disease, FoodSecurity, Scan, Upload, db, utcnow

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEED_PATH = os.path.join(os.path.dirname(BASE_DIR), "data", "disease_db.json")

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"   # UTC, the format the frontend parses


def _ts(value: Optional[datetime]) -> Optional[str]:
    return value.strftime(TIMESTAMP_FORMAT) if value else None


def _round(value: Optional[float], places: Optional[int]) -> Optional[float]:
    if value is None or places is None:
        return value
    return round(value, places)


def _decode_list(raw: Optional[str]) -> list:
    try:
        return json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []


def _disease_dict(d: Disease) -> dict:
    return {
        "id": d.id, "crop": d.crop, "disease_id": d.disease_id, "name": d.name,
        "pathogen": d.pathogen, "severity": d.severity, "symptoms": d.symptoms,
        "treatment": _decode_list(d.treatment), "prevention": _decode_list(d.prevention),
        "color": d.color,
    }


# ── Reference data ────────────────────────────────────────────────────

def seed_reference_tables(seed_path: str = SEED_PATH) -> None:
    """
    Insert any disease / food_security rows from data/disease_db.json that
    are not in the database yet. Existing rows are left untouched, so the
    call is idempotent and safe on every startup.
    """
    if not os.path.exists(seed_path):
        logger.warning("disease_db.json not found at %s; skipping seed", seed_path)
        return

    with open(seed_path, "r", encoding="utf-8") as f:
        data: dict = json.load(f)

    added = 0
    for crop, crop_data in data.items():
        existing = set(db.session.scalars(
            select(Disease.disease_id).where(Disease.crop == crop)))
        for disease in crop_data.get("diseases", []):
            if disease["id"] in existing:
                continue
            db.session.add(Disease(
                crop=crop,
                disease_id=disease["id"],
                name=disease["name"],
                pathogen=disease.get("pathogen", "Unknown"),
                severity=disease.get("severity", "Unknown"),
                symptoms=disease.get("symptoms", ""),
                treatment=json.dumps(disease.get("treatment", [])),
                prevention=json.dumps(disease.get("prevention", [])),
                color=disease.get("color", "#95a5a6"),
            ))
            added += 1

        fs = crop_data.get("food_security", {})
        if fs and db.session.get(FoodSecurity, crop) is None:
            db.session.add(FoodSecurity(
                crop=crop,
                global_production_mt=fs.get("global_production_mt"),
                countries_dependent=fs.get("countries_dependent"),
                caloric_contribution_pct=fs.get("caloric_contribution_pct"),
                annual_loss_pct=fs.get("annual_loss_pct"),
                annual_loss_billion_usd=fs.get("annual_loss_billion_usd"),
                key_stat=fs.get("key_stat", ""),
                region=fs.get("region", ""),
                yield_potential_t_ha=fs.get("yield_potential_t_ha"),
                average_yield_t_ha=fs.get("average_yield_t_ha"),
            ))
            added += 1

    db.session.commit()
    if added:
        logger.info("Seeded %d reference rows from disease_db.json", added)


# ── Query helpers ─────────────────────────────────────────────────────

class DBHelper:
    """Static helpers for every database operation in PhytoScan."""

    # ── Uploads ──────────────────────────────────────────────────────

    @staticmethod
    def find_upload_by_hash(sha256: str, user_id: Optional[int] = None) -> Optional[Upload]:
        """This person's existing upload of the same file, if any."""
        return db.session.scalar(select(Upload).where(
            Upload.sha256 == sha256, Upload.user_id == user_id))

    @staticmethod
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

    # ── Scans ─────────────────────────────────────────────────────────

    @staticmethod
    def save_scan(upload_id: int, crop: str, result: dict, disease_info: dict,
                  latitude: Optional[float] = None, longitude: Optional[float] = None,
                  user_id: Optional[int] = None, heatmap_key: Optional[str] = None,
                  visibility: str = "private") -> int:
        """Persist a classification result. Returns the new scan id."""
        ood = result.get("ood") or {}
        s = Scan(
            visibility=visibility,
            shared_at=utcnow() if visibility == "public" else None,
            user_id=user_id,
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

    @staticmethod
    def get_scan_history(limit: int = 50, crop: Optional[str] = None,
                         coord_precision: Optional[int] = 2,
                         user_id: Optional[int] = None) -> list:
        """
        Recent scans of one person, newest first.

        Never includes the upload's filename, path or SHA-256.
        Coordinates are rounded to `coord_precision` decimal places
        (2 is about 1.1 km); pass None to keep full precision.
        """
        q = (select(Scan).where(Scan.user_id == user_id)
             .order_by(Scan.scanned_at.desc(), Scan.id.desc()).limit(limit))
        if crop:
            q = q.where(Scan.crop == crop)
        return [{
            "scan_id": s.id,
            "crop": s.crop,
            "disease_id": s.disease_id,
            "disease_name": s.disease_name,
            "confidence": s.confidence,
            "affected_area": s.affected_area,
            "severity": s.severity,
            "model_source": s.model_source,
            "top3": _decode_list(s.top3_json),
            "latitude": _round(s.latitude, coord_precision),
            "longitude": _round(s.longitude, coord_precision),
            "scanned_at": _ts(s.scanned_at),
            "has_photo": bool(s.upload and s.upload.photo_key),
            "visibility": s.visibility,
            "hidden": s.hidden_at is not None,
        } for s in db.session.scalars(q)]

    @staticmethod
    def get_owned_scan(scan_id: int, user_id: int) -> Optional[Scan]:
        """The scan, only if this person owns it."""
        s = db.session.get(Scan, scan_id)
        return s if s is not None and s.user_id == user_id else None

    @staticmethod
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

    @staticmethod
    def get_scan_by_id(scan_id: int) -> Optional[dict]:
        """Fetch one scan with its upload details. Server-side use only."""
        s = db.session.get(Scan, scan_id)
        if s is None:
            return None
        return {
            "id": s.id, "upload_id": s.upload_id, "crop": s.crop,
            "disease_id": s.disease_id, "disease_name": s.disease_name,
            "confidence": s.confidence, "affected_area": s.affected_area,
            "severity": s.severity, "model_source": s.model_source,
            "top3": _decode_list(s.top3_json),
            "latitude": s.latitude, "longitude": s.longitude,
            "scanned_at": _ts(s.scanned_at),
            "original_name": s.upload.original_name,
            "filepath": s.upload.filepath,
            "sha256": s.upload.sha256,
        }

    # ── Disease reference ─────────────────────────────────────────────

    @staticmethod
    def get_disease_info(crop: str, disease_id: str) -> Optional[dict]:
        d = db.session.scalar(select(Disease).where(
            Disease.crop == crop, Disease.disease_id == disease_id))
        return None if d is None else _disease_dict(d)

    @staticmethod
    def get_all_diseases_for_crop(crop: str) -> list:
        rows = db.session.scalars(
            select(Disease).where(Disease.crop == crop).order_by(Disease.name))
        return [_disease_dict(d) for d in rows]

    # ── Food security ─────────────────────────────────────────────────

    @staticmethod
    def get_food_security(crop: str) -> Optional[dict]:
        fs = db.session.get(FoodSecurity, crop)
        if fs is None:
            return None
        return {c.name: getattr(fs, c.name) for c in FoodSecurity.__table__.columns}

    # ── Analytics ─────────────────────────────────────────────────────

    @staticmethod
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

    @staticmethod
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
