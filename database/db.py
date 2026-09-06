"""
database/db.py
══════════════════════════════════════════════════════════════════════
SQLite connection pool, schema init, and all query helpers for
PhytoScan.

Usage (from app.py or anywhere):
    from database.db import get_db, init_db, DBHelper

    # Initialise once at startup
    init_db()

    # Use helpers
    upload_id = DBHelper.save_upload(sha256, filename, original_name,
                                     filepath, size_kb, mime_type)
    scan_id   = DBHelper.save_scan(upload_id, crop, result, disease_info)
    history   = DBHelper.get_scan_history(limit=20)
"""

import os
import json
import sqlite3
import logging
from contextlib import contextmanager
from typing import Optional

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────
BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
DB_PATH     = os.path.join(BASE_DIR, "phytoscan.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")
SEED_PATH   = os.path.join(os.path.dirname(BASE_DIR), "data", "disease_db.json")


# ── Connection management ─────────────────────────────────────────────

def get_connection() -> sqlite3.Connection:
    """
    Open a SQLite connection with sensible defaults.
    Use the context manager `get_db()` in application code instead.
    """
    conn = sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row          # rows behave like dicts
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def get_db():
    """
    Context manager that yields a connection and commits on success
    or rolls back on error.

    Example:
        with get_db() as conn:
            conn.execute("INSERT INTO scans ...")
    """
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema + seed ─────────────────────────────────────────────────────

def init_db():
    """
    Create all tables (if they don't exist) and seed the disease /
    food_security reference tables from data/disease_db.json.
    Safe to call on every startup — idempotent.
    """
    with get_db() as conn:
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        logger.info("Database schema applied: %s", DB_PATH)

    _migrate()
    _seed_reference_tables()


def _migrate():
    """
    Additive migrations for databases created by an older schema.

    CREATE TABLE IF NOT EXISTS silently does nothing when the table already
    exists, so new columns have to be added explicitly. Each step is
    idempotent and safe to run on every startup.
    """
    with get_db() as conn:
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(scans)")}
        for column, ddl in (
            ("latitude",  "ALTER TABLE scans ADD COLUMN latitude REAL"),
            ("longitude", "ALTER TABLE scans ADD COLUMN longitude REAL"),
        ):
            if column not in existing:
                conn.execute(ddl)
                logger.info("Migration: added scans.%s", column)

        # Created here rather than in schema.sql: on a pre-existing database
        # the columns do not exist yet when schema.sql is executed.
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_scans_location
                ON scans(latitude, longitude)
             WHERE latitude IS NOT NULL AND longitude IS NOT NULL
            """
        )


def _seed_reference_tables():
    """Load disease_db.json into the diseases and food_security tables."""
    if not os.path.exists(SEED_PATH):
        logger.warning("disease_db.json not found at %s — skipping seed", SEED_PATH)
        return

    with open(SEED_PATH, "r") as f:
        db: dict = json.load(f)

    with get_db() as conn:
        for crop, crop_data in db.items():
            # ── diseases ──
            for disease in crop_data.get("diseases", []):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO diseases
                        (crop, disease_id, name, pathogen, severity,
                         symptoms, treatment, prevention, color)
                    VALUES (?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        crop,
                        disease["id"],
                        disease["name"],
                        disease.get("pathogen", "Unknown"),
                        disease.get("severity", "Unknown"),
                        disease.get("symptoms", ""),
                        json.dumps(disease.get("treatment", [])),
                        json.dumps(disease.get("prevention", [])),
                        disease.get("color", "#95a5a6"),
                    ),
                )

            # ── food_security ──
            fs = crop_data.get("food_security", {})
            if fs:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO food_security
                        (crop, global_production_mt, countries_dependent,
                         caloric_contribution_pct, annual_loss_pct,
                         annual_loss_billion_usd, key_stat, region,
                         yield_potential_t_ha, average_yield_t_ha)
                    VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        crop,
                        fs.get("global_production_mt"),
                        fs.get("countries_dependent"),
                        fs.get("caloric_contribution_pct"),
                        fs.get("annual_loss_pct"),
                        fs.get("annual_loss_billion_usd"),
                        fs.get("key_stat", ""),
                        fs.get("region", ""),
                        fs.get("yield_potential_t_ha"),
                        fs.get("average_yield_t_ha"),
                    ),
                )

    logger.info("Reference tables seeded from disease_db.json")


# ── Query helpers ─────────────────────────────────────────────────────

class DBHelper:
    """
    Static helpers for every database operation in PhytoScan.
    All methods open their own connection via `get_db()`.
    """

    # ── Uploads ──────────────────────────────────────────────────────

    @staticmethod
    def find_upload_by_hash(sha256: str) -> Optional[sqlite3.Row]:
        """Return existing upload row if this file was already uploaded."""
        with get_db() as conn:
            return conn.execute(
                "SELECT * FROM uploads WHERE sha256 = ?", (sha256,)
            ).fetchone()

    @staticmethod
    def save_upload(
        sha256: str,
        filename: str,
        original_name: str,
        filepath: str,
        size_kb: float,
        mime_type: str = "image/jpeg",
    ) -> int:
        """
        Insert a new upload record and return its id.
        Caller should first check find_upload_by_hash() to avoid duplicates.
        """
        with get_db() as conn:
            cursor = conn.execute(
                """
                INSERT INTO uploads (sha256, filename, original_name,
                                     filepath, file_size_kb, mime_type)
                VALUES (?,?,?,?,?,?)
                """,
                (sha256, filename, original_name, filepath, size_kb, mime_type),
            )
            return cursor.lastrowid

    # ── Scans ─────────────────────────────────────────────────────────

    @staticmethod
    def save_scan(
        upload_id: int,
        crop: str,
        result: dict,
        disease_info: dict,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ) -> int:
        """
        Persist a classification result. Returns the new scan id.

        Args:
            upload_id:    FK to uploads table
            crop:         e.g. 'rice'
            result:       dict from classify() — must have disease_id,
                          confidence, affected_area_pct, source
            disease_info: dict from DISEASE_DB / diseases table lookup
            latitude:     optional WGS84 latitude, only when the user opted in
            longitude:    optional WGS84 longitude, only when the user opted in
        """
        with get_db() as conn:
            cursor = conn.execute(
                """
                INSERT INTO scans
                    (upload_id, crop, disease_id, disease_name,
                     confidence, affected_area, severity, model_source,
                     top3_json, latitude, longitude)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    upload_id,
                    crop,
                    result["disease_id"],
                    disease_info["name"],
                    result["confidence"],
                    result.get("affected_area_pct", 0.0),
                    disease_info.get("severity", "Unknown"),
                    result.get("source", "mock"),
                    json.dumps(result.get("top3", [])),
                    latitude,
                    longitude,
                ),
            )
            return cursor.lastrowid

    @staticmethod
    def get_scan_history(limit: int = 50, crop: Optional[str] = None) -> list:
        """
        Return recent scans joined with upload info.
        Results are ordered newest-first.
        """
        with get_db() as conn:
            query = """
                SELECT
                    s.id          AS scan_id,
                    s.crop,
                    s.disease_id,
                    s.disease_name,
                    s.confidence,
                    s.affected_area,
                    s.severity,
                    s.model_source,
                    s.top3_json,
                    s.latitude,
                    s.longitude,
                    s.scanned_at,
                    u.original_name,
                    u.filepath,
                    u.file_size_kb,
                    u.sha256
                FROM scans s
                JOIN uploads u ON s.upload_id = u.id
            """
            params: list = []
            if crop:
                query += " WHERE s.crop = ?"
                params.append(crop)
            query += " ORDER BY s.scanned_at DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(query, params).fetchall()
            scans = []
            for row in rows:
                d = dict(row)
                # top3_json was previously written but never read back, which
                # made a stored scan impossible to replay. Decode it here.
                try:
                    d["top3"] = json.loads(d.pop("top3_json") or "[]")
                except (ValueError, TypeError):
                    d["top3"] = []
                scans.append(d)
            return scans

    @staticmethod
    def get_scan_by_id(scan_id: int) -> Optional[dict]:
        """Fetch a single scan with its upload details."""
        with get_db() as conn:
            row = conn.execute(
                """
                SELECT s.*, u.original_name, u.filepath, u.sha256
                FROM scans s JOIN uploads u ON s.upload_id = u.id
                WHERE s.id = ?
                """,
                (scan_id,),
            ).fetchone()
            return dict(row) if row else None

    # ── Disease reference ─────────────────────────────────────────────

    @staticmethod
    def get_disease_info(crop: str, disease_id: str) -> Optional[dict]:
        """
        Fetch disease details from the reference table.
        treatment and prevention are returned as Python lists.
        """
        with get_db() as conn:
            row = conn.execute(
                "SELECT * FROM diseases WHERE crop = ? AND disease_id = ?",
                (crop, disease_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["treatment"]  = json.loads(d["treatment"])
            d["prevention"] = json.loads(d["prevention"])
            return d

    @staticmethod
    def get_all_diseases_for_crop(crop: str) -> list:
        """Return all disease rows for a given crop (lists decoded)."""
        with get_db() as conn:
            rows = conn.execute(
                "SELECT * FROM diseases WHERE crop = ? ORDER BY name",
                (crop,),
            ).fetchall()
            result = []
            for row in rows:
                d = dict(row)
                d["treatment"]  = json.loads(d["treatment"])
                d["prevention"] = json.loads(d["prevention"])
                result.append(d)
            return result

    # ── Food security ─────────────────────────────────────────────────

    @staticmethod
    def get_food_security(crop: str) -> Optional[dict]:
        """Return food security stats row for a crop."""
        with get_db() as conn:
            row = conn.execute(
                "SELECT * FROM food_security WHERE crop = ?", (crop,)
            ).fetchone()
            return dict(row) if row else None

    # ── Analytics ─────────────────────────────────────────────────────

    @staticmethod
    def get_detection_counts(crop: str) -> dict:
        """
        How many times each disease has been diagnosed by THIS instance.

        Keys are disease names, values are scan counts. This is deliberately
        not called "prevalence": it describes what this server has seen, not
        the share of fields affected in any region. Callers must not present
        these numbers as percentages.
        """
        with get_db() as conn:
            rows = conn.execute(
                """
                SELECT disease_name, COUNT(*) AS cnt
                FROM scans
                WHERE crop = ? AND disease_id != 'healthy'
                GROUP BY disease_name
                ORDER BY cnt DESC
                """,
                (crop,),
            ).fetchall()
            return {r["disease_name"]: r["cnt"] for r in rows}

    @staticmethod
    def get_summary_stats() -> dict:
        """Global dashboard stats."""
        with get_db() as conn:
            total_scans = conn.execute(
                "SELECT COUNT(*) FROM scans"
            ).fetchone()[0]
            total_uploads = conn.execute(
                "SELECT COUNT(*) FROM uploads"
            ).fetchone()[0]
            disease_breakdown = conn.execute(
                """
                SELECT crop, disease_id, COUNT(*) AS cnt
                FROM scans GROUP BY crop, disease_id
                ORDER BY cnt DESC LIMIT 10
                """
            ).fetchall()
            return {
                "total_scans": total_scans,
                "total_uploads": total_uploads,
                "top_diseases": [dict(r) for r in disease_breakdown],
            }
