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

from database.models import Disease, FoodSecurity, Scan, Upload, db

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
    def find_upload_by_hash(sha256: str) -> Optional[dict]:
        """Return the existing upload row (as a dict) for this file, if any."""
        u = db.session.scalar(select(Upload).where(Upload.sha256 == sha256))
        return None if u is None else {"id": u.id, "sha256": u.sha256, "filename": u.filename}

    @staticmethod
    def save_upload(sha256: str, filename: str, original_name: str,
                    filepath: str, size_kb: float, mime_type: str = "image/jpeg") -> int:
        """Insert a new upload record and return its id."""
        u = Upload(sha256=sha256, filename=filename, original_name=original_name,
                   filepath=filepath, file_size_kb=size_kb, mime_type=mime_type)
        db.session.add(u)
        db.session.commit()
        return u.id

    @staticmethod
    def delete_upload_if_unused(upload_id: int) -> None:
        """Remove an upload row that no scan refers to (a rejected image)."""
        u = db.session.get(Upload, upload_id)
        if u is not None and not u.scans:
            db.session.delete(u)
            db.session.commit()

    # ── Scans ─────────────────────────────────────────────────────────

    @staticmethod
    def save_scan(upload_id: int, crop: str, result: dict, disease_info: dict,
                  latitude: Optional[float] = None, longitude: Optional[float] = None) -> int:
        """Persist a classification result. Returns the new scan id."""
        s = Scan(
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
                         coord_precision: Optional[int] = 2) -> list:
        """
        Recent scans, newest first, safe to send to any client.

        Deliberately excludes the upload's filename, path and SHA-256: they
        identify the person's file and served no purpose in the UI.
        Coordinates are rounded to `coord_precision` decimal places
        (2 is about 1.1 km); pass None to keep full precision.
        """
        q = select(Scan).order_by(Scan.scanned_at.desc(), Scan.id.desc()).limit(limit)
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
        } for s in db.session.scalars(q)]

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
    def get_detection_counts(crop: str) -> dict:
        """
        How many times each disease has been diagnosed by THIS instance.
        Counts, not prevalence: never present these numbers as percentages.
        """
        cnt = func.count().label("cnt")
        rows = db.session.execute(
            select(Scan.disease_name, cnt)
            .where(Scan.crop == crop, Scan.disease_id != "healthy")
            .group_by(Scan.disease_name)
            .order_by(cnt.desc()))
        return {name: n for name, n in rows}

    @staticmethod
    def get_summary_stats() -> dict:
        cnt = func.count().label("cnt")
        breakdown = db.session.execute(
            select(Scan.crop, Scan.disease_id, cnt)
            .group_by(Scan.crop, Scan.disease_id)
            .order_by(cnt.desc())
            .limit(10))
        return {
            "total_scans": db.session.scalar(select(func.count()).select_from(Scan)),
            "total_uploads": db.session.scalar(select(func.count()).select_from(Upload)),
            "top_diseases": [{"crop": c, "disease_id": d, "cnt": n} for c, d, n in breakdown],
        }
