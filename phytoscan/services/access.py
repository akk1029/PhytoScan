"""
phytoscan/services/access.py — who may see a scan, and how shared things are shown.

A scan is private until its owner shares it. Shared scans show a location
rounded to COORD_PRECISION; email addresses and exact places never leave the
server for someone else's scan. Staff see reported shared scans, never
private ones. Blocked people are filtered out of what the blocker sees.
"""

from sqlalchemy import select

from phytoscan.database.models import Block, Scan, User, db, utcnow
from phytoscan.errors import ApiError
from phytoscan.formatting import timestamp
from phytoscan.services.avatars import avatar_url
from phytoscan.services.geo import round_shared


VISIBILITIES = {"private", "public"}


def viewable_scan(scan_id: int, user):
    """
    (scan, is_owner) if `user` may see the scan, else (None, False).
    Owners see their own scans; everyone sees shared, unhidden ones; staff
    also see shared scans that were reported (including hidden ones), so they
    can moderate. Nobody else ever sees a private scan, staff included.
    """
    s = db.session.get(Scan, scan_id)
    if s is None:
        return None, False
    if s.user_id == user.id:
        return s, True
    if s.is_public:
        return s, False
    staff = user.is_admin or user.is_moderator
    if staff and s.visibility == "public" and s.reports:
        return s, False
    return None, False


def author_json(u: User) -> dict:
    if u is None:
        return {"display_name": "Former member", "role_label": None, "verified": False, "avatar_url": None}
    return {"display_name": u.display_name,
            "role_label": u.role_label if u.is_verified_professional else None,
            "verified": u.is_verified_professional,
            "avatar_url": avatar_url(u)}


def card_json(s: Scan, viewer_id: int, notes_count: int = 0) -> dict:
    """One shared scan as anyone may see it."""
    mine = s.user_id == viewer_id
    return {
        "scan_id": s.id,
        "disease_id": s.disease_id,
        "disease_name": s.disease_name,
        "severity": s.severity,
        "confidence": s.confidence,
        "scanned_at": timestamp(s.scanned_at),
        "shared_at": timestamp(s.shared_at),
        "author": author_json(s.user),
        "is_mine": mine,
        "latitude": s.latitude if mine else round_shared(s.latitude),
        "longitude": s.longitude if mine else round_shared(s.longitude),
        "photo_url": f"/scans/{s.id}/photo" if s.upload and s.upload.photo_key else None,
        "notes_count": notes_count,
    }


def set_visibility(scan: Scan, visibility: str, user: User):
    """Apply a visibility change. Raises ApiError if it is not allowed."""
    if visibility not in VISIBILITIES:
        raise ApiError("invalid_visibility", "Visibility must be private or public.")
    if visibility == "public" and user.email_verified_at is None:
        raise ApiError("email_unverified", "Confirm your email before sharing scans.", 403)
    if visibility == "public" and scan.visibility != "public":
        scan.shared_at = utcnow()
    scan.visibility = visibility


def public_scans():
    return select(Scan).where(Scan.visibility == "public", Scan.hidden_at.is_(None))


def blocked_ids(user_id: int) -> set:
    """People this person has blocked."""
    return set(db.session.scalars(select(Block.blocked_id).where(Block.blocker_id == user_id)))


def is_staff(user) -> bool:
    return bool(user.is_admin or user.is_moderator)
