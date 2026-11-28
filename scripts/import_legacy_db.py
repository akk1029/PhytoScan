"""
Copy uploads and scans from a pre-SQLAlchemy `phytoscan.db` (raw SQLite,
schema.sql era) into the database at DATABASE_URL.

    flask --app manage db upgrade
    flask --app manage import-legacy-db database/phytoscan.db

Rows keep their original ids. Rows whose id already exists are skipped, so
running it twice is harmless. Disease and food-security reference rows are
not copied: they are re-seeded from data/disease_db.json.
The legacy file is opened read-only and never modified.
"""

import sqlite3
from datetime import datetime

from sqlalchemy import func, select, text

from phytoscan.database.models import Scan, Upload, db


def _dt(value):
    if not value:
        return None
    return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")


def run(path: str) -> None:
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row

    have_uploads = set(db.session.scalars(select(Upload.id)))
    have_scans = set(db.session.scalars(select(Scan.id)))
    added_u = added_s = 0

    for r in src.execute("SELECT * FROM uploads ORDER BY id"):
        if r["id"] in have_uploads:
            continue
        db.session.add(Upload(
            id=r["id"], sha256=r["sha256"], filename=r["filename"],
            original_name=r["original_name"], filepath=r["filepath"],
            file_size_kb=r["file_size_kb"], mime_type=r["mime_type"],
            uploaded_at=_dt(r["uploaded_at"]),
        ))
        added_u += 1
    db.session.flush()

    cols = {row[1] for row in src.execute("PRAGMA table_info(scans)")}
    for r in src.execute("SELECT * FROM scans ORDER BY id"):
        if r["id"] in have_scans:
            continue
        db.session.add(Scan(
            id=r["id"], upload_id=r["upload_id"], crop=r["crop"],
            disease_id=r["disease_id"], disease_name=r["disease_name"],
            confidence=r["confidence"], affected_area=r["affected_area"],
            severity=r["severity"], model_source=r["model_source"],
            top3_json=r["top3_json"],
            latitude=r["latitude"] if "latitude" in cols else None,
            longitude=r["longitude"] if "longitude" in cols else None,
            scanned_at=_dt(r["scanned_at"]),
        ))
        added_s += 1
    db.session.commit()
    src.close()

    # PostgreSQL sequences do not advance when ids are inserted explicitly.
    if db.engine.dialect.name == "postgresql":
        for table in ("uploads", "scans"):
            db.session.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {table}), 1))"))
        db.session.commit()

    total_s = db.session.scalar(select(func.count()).select_from(Scan))
    total_u = db.session.scalar(select(func.count()).select_from(Upload))
    print(f"Imported {added_u} uploads and {added_s} scans "
          f"(database now holds {total_u} uploads, {total_s} scans).")
