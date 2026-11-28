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

from datetime import date, datetime, timezone

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Community roles a person can hold. "farmer" is self-selected; the others
# are professional roles that show a badge only after an admin verifies them.
COMMUNITY_ROLES = {
    "farmer": "Farmer",
    "agronomist": "Agronomist",
    "extension_officer": "Extension officer",
    "researcher": "Researcher",
}
PROFESSIONAL_ROLES = {"agronomist", "extension_officer", "researcher"}


class User(UserMixin, db.Model):
    """An account. Staff powers (admin, moderator) are flags, separate from
    the community role a person holds."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    email_verified_at: Mapped[datetime | None] = mapped_column()

    # Community role. `role` is what others see; a professional role sits in
    # `requested_role` with role_status "pending" until an admin decides.
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="farmer")
    requested_role: Mapped[str | None] = mapped_column(String(32))
    role_status: Mapped[str] = mapped_column(String(16), nullable=False, default="none")
    role_evidence: Mapped[str | None] = mapped_column(Text)   # what the person submitted
    role_reviewed_at: Mapped[datetime | None] = mapped_column()

    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_moderator: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Optional authenticator-app MFA (TOTP)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    mfa_secret: Mapped[str | None] = mapped_column(String(255))   # encrypted, see secretbox.py
    mfa_last_counter: Mapped[int | None] = mapped_column(Integer)   # blocks code reuse

    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column()
    # "private" or "public": what new scans start as. Sharing needs a confirmed email.
    default_visibility: Mapped[str] = mapped_column(
        String(16), nullable=False, default="private", server_default="private")
    # Bumped to sign out every device (sessions and remember-me cookies).
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Where the person farms (ISO 3166 code, e.g. "MY") and the language they read.
    country: Mapped[str | None] = mapped_column(String(2))
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="en", server_default="en")
    # Daily email of new notifications (needs SMTP); see notify.py.
    email_digest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                               server_default="0")
    digest_sent_at: Mapped[datetime | None] = mapped_column()
    # "Sign in with Google": Google's stable account id, once linked.
    google_sub: Mapped[str | None] = mapped_column(String(255))
    # Profile picture (avatars.py): the storage key, and the random id it is served under.
    avatar_key: Mapped[str | None] = mapped_column(String(255))
    avatar_id: Mapped[str | None] = mapped_column(String(64), index=True)

    scans: Mapped[list["Scan"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    uploads: Mapped[list["Upload"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    recovery_codes: Mapped[list["RecoveryCode"]] = relationship(
        back_populates="user", cascade="all, delete-orphan")
    notes: Mapped[list["Note"]] = relationship(back_populates="author", cascade="all, delete-orphan")
    fields: Mapped[list["Field"]] = relationship(back_populates="user", cascade="all, delete-orphan",
                                                 order_by="Field.id")

    __table_args__ = (UniqueConstraint("google_sub", name="uq_users_google_sub"),)

    def get_id(self) -> str:
        # The version rides along in the session and the remember-me cookie,
        # so bumping it signs out every device.
        return f"{self.id}.{self.session_version or 0}"

    @property
    def role_label(self) -> str:
        return COMMUNITY_ROLES.get(self.role, self.role)

    @property
    def is_verified_professional(self) -> bool:
        return self.role in PROFESSIONAL_ROLES and self.role_status == "verified"


class RecoveryCode(db.Model):
    """Single-use MFA backup codes, stored as SHA-256 digests only."""
    __tablename__ = "recovery_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column()

    user: Mapped[User] = relationship(back_populates="recovery_codes")


class Upload(db.Model):
    """One row per file a person uploaded, identified by its SHA-256 digest.
    The same photo uploaded by two people is two rows: each owns its copy."""
    __tablename__ = "uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_uploads_user_id_users"), index=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    filepath: Mapped[str] = mapped_column(String(512), nullable=False)
    file_size_kb: Mapped[float] = mapped_column(Float, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False, default="image/jpeg")
    uploaded_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow, index=True)
    # Storage key of the kept photo (see storage.py); None if not kept.
    photo_key: Mapped[str | None] = mapped_column(String(255))

    user: Mapped[User | None] = relationship(back_populates="uploads")
    scans: Mapped[list["Scan"]] = relationship(back_populates="upload", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("user_id", "sha256", name="uq_uploads_user_sha256"),)


class Scan(db.Model):
    """One row per successful /analyze call: the full result, replayable."""
    __tablename__ = "scans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_scans_user_id_users"), index=True)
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
    # Kept so a past result can be replayed in full
    heatmap_key: Mapped[str | None] = mapped_column(String(255))   # Grad-CAM PNG in storage
    rice_score: Mapped[float | None] = mapped_column(Float)          # OOD similarity 0-100

    # Sharing. A public scan appears in the community feed and on everyone's
    # map (at a rounded location). Moderators can hide it.
    visibility: Mapped[str] = mapped_column(
        String(16), nullable=False, default="private", server_default="private")
    shared_at: Mapped[datetime | None] = mapped_column()
    hidden_at: Mapped[datetime | None] = mapped_column()
    hidden_reason: Mapped[str | None] = mapped_column(String(255))

    # Which of the owner's fields this leaf came from (private to the owner).
    field_id: Mapped[int | None] = mapped_column(
        ForeignKey("fields.id", ondelete="SET NULL", name="fk_scans_field_id_fields"), index=True)
    # Alert follow-up, owner only: None (open) | watching | solved.
    alert_status: Mapped[str | None] = mapped_column(String(16))
    alert_status_at: Mapped[datetime | None] = mapped_column()
    alert_note: Mapped[str | None] = mapped_column(Text)

    user: Mapped[User | None] = relationship(back_populates="scans")
    field: Mapped["Field | None"] = relationship(back_populates="scans")
    reports: Mapped[list["Report"]] = relationship(back_populates="scan", cascade="all, delete-orphan")
    notes: Mapped[list["Note"]] = relationship(back_populates="scan", cascade="all, delete-orphan",
                                               order_by="Note.created_at")
    upload: Mapped[Upload] = relationship(back_populates="scans")

    __table_args__ = (
        Index("idx_scans_location", "latitude", "longitude"),
        Index("idx_scans_feed", "visibility", "shared_at"),
    )

    @property
    def is_public(self) -> bool:
        return self.visibility == "public" and self.hidden_at is None


class Field(db.Model):
    """A grower's field. Private: never shown to anyone else.

    The location drives weather for scans without one of their own and the
    nearby-outbreak alerts; sowing date and days to harvest give the growth
    stage (see growth.py).
    """
    __tablename__ = "fields"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_fields_user_id_users"),
        nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    variety: Mapped[str | None] = mapped_column(String(80))
    sowing_date: Mapped[date | None] = mapped_column()
    duration_days: Mapped[int | None] = mapped_column(Integer)     # sowing to harvest
    # Seen flowering: when set, the stage counts from it instead of from sowing,
    # which also works outside the tropics (see growth.py).
    flowering_date: Mapped[date | None] = mapped_column()
    alert_radius_km: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    alerts_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    user: Mapped[User] = relationship(back_populates="fields")
    scans: Mapped[list["Scan"]] = relationship(back_populates="field", passive_deletes=True)
    checks: Mapped[list["OutbreakCheck"]] = relationship(back_populates="field",
                                                         cascade="all, delete-orphan")
    seasons: Mapped[list["FieldSeason"]] = relationship(back_populates="field", cascade="all, delete-orphan",
                                                        order_by="FieldSeason.sowing_date.desc()")


class FieldSeason(db.Model):
    """A past crop on a field, kept when a new sowing date replaces it."""
    __tablename__ = "field_seasons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    field_id: Mapped[int] = mapped_column(
        ForeignKey("fields.id", ondelete="CASCADE", name="fk_field_seasons_field_id_fields"),
        nullable=False, index=True)
    variety: Mapped[str | None] = mapped_column(String(80))
    sowing_date: Mapped[date] = mapped_column(nullable=False)
    duration_days: Mapped[int | None] = mapped_column(Integer)
    flowering_date: Mapped[date | None] = mapped_column()
    ended_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    field: Mapped["Field"] = relationship(back_populates="seasons")


class OutbreakCheck(db.Model):
    """'I checked my field' for one condition shared nearby. The alert comes
    back when a scan is shared after checked_at."""
    __tablename__ = "outbreak_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    field_id: Mapped[int] = mapped_column(
        ForeignKey("fields.id", ondelete="CASCADE", name="fk_outbreak_checks_field_id_fields"),
        nullable=False, index=True)
    disease_id: Mapped[str] = mapped_column(String(64), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)
    note: Mapped[str | None] = mapped_column(Text)
    # "Found it": the person's own scan that confirmed the disease in this field.
    found_scan_id: Mapped[int | None] = mapped_column(
        ForeignKey("scans.id", ondelete="SET NULL", name="fk_outbreak_checks_found_scan_id_scans"))

    field: Mapped[Field] = relationship(back_populates="checks")

    __table_args__ = (UniqueConstraint("field_id", "disease_id", name="uq_outbreak_checks_field_disease"),)


class NoteHelpful(db.Model):
    """'This helped': one mark per person per note."""
    __tablename__ = "note_helpful"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    note_id: Mapped[int] = mapped_column(
        ForeignKey("notes.id", ondelete="CASCADE", name="fk_note_helpful_note_id_notes"),
        nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_note_helpful_user_id_users"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    __table_args__ = (UniqueConstraint("note_id", "user_id", name="uq_note_helpful_note_user"),)


class Block(db.Model):
    """The blocker no longer sees the blocked person's scans, notes or alerts,
    and the blocked person can no longer write notes on the blocker's scans."""
    __tablename__ = "blocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    blocker_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_blocks_blocker_id_users"),
        nullable=False, index=True)
    blocked_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_blocks_blocked_id_users"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)

    blocked: Mapped[User] = relationship(foreign_keys=[blocked_id])

    __table_args__ = (UniqueConstraint("blocker_id", "blocked_id", name="uq_blocks_pair"),)


class Notification(db.Model):
    """Something that happened that the person should hear about."""
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_notifications_user_id_users"),
        nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(String(300), nullable=False)
    scan_id: Mapped[int | None] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE", name="fk_notifications_scan_id_scans"))
    note_id: Mapped[int | None] = mapped_column(
        ForeignKey("notes.id", ondelete="CASCADE", name="fk_notifications_note_id_notes"))
    field_id: Mapped[int | None] = mapped_column(
        ForeignKey("fields.id", ondelete="CASCADE", name="fk_notifications_field_id_fields"))
    disease_id: Mapped[str | None] = mapped_column(String(64))
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_notifications_actor_id_users"))
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column()
    emailed_at: Mapped[datetime | None] = mapped_column()


class PushSubscription(db.Model):
    """A browser or phone that asked for push notifications (push.py)."""
    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_push_subscriptions_user_id_users"),
        nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(String(1024), nullable=False)
    p256dh: Mapped[str] = mapped_column(String(255), nullable=False)
    auth: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)
    last_sent_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (UniqueConstraint("endpoint", name="uq_push_subscriptions_endpoint"),)


ALERT_STATUSES = ("watching", "solved")
FIELD_RADII_KM = (5, 10, 25, 50)


REPORT_REASONS = {
    "not_rice": "Not a rice leaf",
    "wrong_diagnosis": "Diagnosis looks wrong",
    "personal_info": "Shows personal information",
    "offensive": "Offensive or inappropriate",
    "spam": "Spam",
    "other": "Something else",
}


class Note(db.Model):
    """
    A note on a scan. Private notes are seen only by the scan's owner (and
    only the owner can write them). Public notes are seen by everyone who can
    see the scan.
    """
    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_id: Mapped[int] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE", name="fk_notes_scan_id_scans"),
        nullable=False, index=True)
    author_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_notes_author_id_users"),
        nullable=False, index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    visibility: Mapped[str] = mapped_column(String(16), nullable=False, default="public")
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)
    edited_at: Mapped[datetime | None] = mapped_column()
    hidden_at: Mapped[datetime | None] = mapped_column()
    hidden_reason: Mapped[str | None] = mapped_column(String(255))
    # A reply points at the note it answers (one level: replies to replies
    # attach to the same top-level note).
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("notes.id", ondelete="CASCADE", name="fk_notes_parent_id_notes"), index=True)

    scan: Mapped["Scan"] = relationship(back_populates="notes")
    author: Mapped[User] = relationship(back_populates="notes")
    replies: Mapped[list["Note"]] = relationship(cascade="all, delete-orphan", passive_deletes=True,
                                                 order_by="Note.created_at")
    helpful_marks: Mapped[list["NoteHelpful"]] = relationship(cascade="all, delete-orphan",
                                                              passive_deletes=True)
    reports: Mapped[list["Report"]] = relationship(back_populates="note", cascade="all, delete-orphan")


class Report(db.Model):
    """Someone flagging a shared scan, or a note on one, for a moderator.
    `note_id` is set for a note report; `scan_id` is always the scan."""
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_id: Mapped[int] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE", name="fk_reports_scan_id_scans"),
        nullable=False, index=True)
    note_id: Mapped[int | None] = mapped_column(
        ForeignKey("notes.id", ondelete="CASCADE", name="fk_reports_note_id_notes"), index=True)
    reporter_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_reports_reporter_id_users"),
        nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column()
    resolution: Mapped[str | None] = mapped_column(String(32))     # hidden | kept

    scan: Mapped[Scan] = relationship(back_populates="reports")
    note: Mapped[Note | None] = relationship(back_populates="reports")
    # One report per person per target; the NULL note_id case (a scan report)
    # is enforced in community.py, since SQL treats NULLs as distinct.
    __table_args__ = (UniqueConstraint("scan_id", "note_id", "reporter_id",
                                       name="uq_reports_target_reporter"),)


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
    # Treatment and prevention used to live here without sources; advice now
    # comes from data/advice_sources.json and data/national/ (see advice.py).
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
