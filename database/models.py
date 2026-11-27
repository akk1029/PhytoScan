"""
database/models.py — SQLAlchemy models for PhytoScan.

The same models run on SQLite (local development) and PostgreSQL (hosting).
Schema changes go through Alembic migrations in migrations/; never edit a
live database by hand. To change a model:

    flask db migrate -m "describe the change"   # writes a new revision
    flask db upgrade                             # applies it

Timestamps are stored as naive UTC datetimes and serialised by the helpers
in database/db.py as "YYYY-MM-DD HH:MM:SS", the format the frontend expects.
"""

from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Upload(db.Model):
    """One row per unique file, identified by its SHA-256 digest."""
    __tablename__ = "uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    filepath: Mapped[str] = mapped_column(String(512), nullable=False)
    file_size_kb: Mapped[float] = mapped_column(Float, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False, default="image/jpeg")
    uploaded_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow, index=True)

    scans: Mapped[list["Scan"]] = relationship(back_populates="upload", cascade="all, delete-orphan")


class Scan(db.Model):
    """One row per successful /analyze call: the full result, replayable."""
    __tablename__ = "scans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    upload_id: Mapped[int] = mapped_column(
        ForeignKey("uploads.id", ondelete="CASCADE"), nullable=False, index=True)
    crop: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    disease_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    disease_name: Mapped[str] = mapped_column(String(128), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)          # 0–100
    affected_area: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="Unknown")
    model_source: Mapped[str] = mapped_column(String(32), nullable=False, default="mock")
    top3_json: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Float)     # only when the user opted in
    longitude: Mapped[float | None] = mapped_column(Float)
    scanned_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow, index=True)

    upload: Mapped[Upload] = relationship(back_populates="scans")

    __table_args__ = (Index("idx_scans_location", "latitude", "longitude"),)


class Disease(db.Model):
    """Reference data seeded from data/disease_db.json."""
    __tablename__ = "diseases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    crop: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    disease_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    pathogen: Mapped[str] = mapped_column(String(255), nullable=False, default="Unknown")
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="Unknown")
    symptoms: Mapped[str] = mapped_column(Text, nullable=False, default="")
    treatment: Mapped[str] = mapped_column(Text, nullable=False, default="[]")    # JSON array
    prevention: Mapped[str] = mapped_column(Text, nullable=False, default="[]")   # JSON array
    color: Mapped[str] = mapped_column(String(16), nullable=False, default="#95a5a6")

    __table_args__ = (UniqueConstraint("crop", "disease_id", name="uq_diseases_crop_disease"),)


class FoodSecurity(db.Model):
    """One row per crop, seeded from data/disease_db.json."""
    __tablename__ = "food_security"

    crop: Mapped[str] = mapped_column(String(32), primary_key=True)
    global_production_mt: Mapped[float | None] = mapped_column(Float)
    countries_dependent: Mapped[int | None] = mapped_column(db.BigInteger)
    caloric_contribution_pct: Mapped[float | None] = mapped_column(Float)
    annual_loss_pct: Mapped[float | None] = mapped_column(Float)
    annual_loss_billion_usd: Mapped[float | None] = mapped_column(Float)
    key_stat: Mapped[str | None] = mapped_column(Text)
    region: Mapped[str | None] = mapped_column(Text)
    yield_potential_t_ha: Mapped[float | None] = mapped_column(Float)
    average_yield_t_ha: Mapped[float | None] = mapped_column(Float)
