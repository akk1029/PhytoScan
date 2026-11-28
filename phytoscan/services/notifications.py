"""
phytoscan/services/notifications.py — notifications, in the app, by push and by email.

Created when someone notes on your scan or replies to you, when a moderator
hides your post, and when a disease is shared near your field. Nothing is
sent about people you blocked.
"""

from datetime import timedelta

from flask import current_app
from sqlalchemy import select

from phytoscan.database.models import Field, FIELD_RADII_KM, Notification, Scan, User, db, utcnow
from phytoscan.services.access import blocked_ids
from phytoscan.services.geo import bounding_box, km_between
from phytoscan.services.mailer import send_email
from phytoscan.services.webpush import queue


KINDS = ("note_on_scan", "note_reply", "scan_hidden", "note_hidden", "outbreak_nearby")


def notify(user_id, kind, text, *, actor_id=None, scan_id=None, note_id=None,
           field_id=None, disease_id=None) -> Notification | None:
    """Add a notification (not committed). Skips your own actions and blocked people."""
    if user_id is None or (actor_id is not None and actor_id == user_id):
        return None
    if actor_id is not None and actor_id in blocked_ids(user_id):
        return None
    n = Notification(user_id=user_id, kind=kind, text=text[:300], actor_id=actor_id,
                     scan_id=scan_id, note_id=note_id, field_id=field_id, disease_id=disease_id)
    db.session.add(n)
    queue(user_id, {"title": "PhytoScan", "body": text[:300], "tag": kind,
                    "url": f"/#scan={scan_id}" if scan_id else "/#alerts"})
    return n


def display_name_of(u: User | None) -> str:
    return u.display_name if u else "Someone"


def disease_label(name: str, first=False) -> str:
    """Disease names in sentence case, as the app shows them."""
    t = (name or "").lower()
    return t[:1].upper() + t[1:] if first else t


def scan_shared(scan: Scan) -> int:
    """Tell people whose fields are near a newly shared scan. Returns how many."""
    if not scan.is_public or scan.latitude is None or scan.disease_id == "healthy":
        return 0
    places = current_app.config["COORD_PRECISION"]
    lat, lng = round(scan.latitude, places), round(scan.longitude, places)   # what the map shows
    min_lat, max_lat, _, _ = bounding_box(lat, lng, max(FIELD_RADII_KM), margin_deg=0.02)
    fields = db.session.scalars(select(Field).where(
        Field.alerts_on.is_(True), Field.user_id != scan.user_id, Field.latitude.is_not(None),
        Field.latitude.between(min_lat, max_lat)))
    since = utcnow() - timedelta(days=1)
    sent = 0
    for f in fields:
        km = km_between(f.latitude, f.longitude, lat, lng)
        if km > f.alert_radius_km:
            continue
        recent = db.session.scalar(select(Notification.id).where(
            Notification.user_id == f.user_id, Notification.kind == "outbreak_nearby",
            Notification.field_id == f.id, Notification.disease_id == scan.disease_id,
            Notification.created_at >= since))
        if recent:
            continue
        n = notify(f.user_id, "outbreak_nearby",
                   f"{disease_label(scan.disease_name, True)} was shared about {max(1, round(km))} km from {f.name}.",
                   actor_id=scan.user_id, scan_id=scan.id, field_id=f.id, disease_id=scan.disease_id)
        sent += n is not None
    return sent


def note_written(note) -> None:
    """A public note on someone's scan, or a reply to someone's note."""
    if note.visibility != "public":
        return
    scan = note.scan
    who = display_name_of(note.author)
    parent = db.session.get(type(note), note.parent_id) if note.parent_id else None
    told = set()
    if parent is not None and notify(parent.author_id, "note_reply",
                                     f"{who} replied to your note on {disease_label(scan.disease_name)}.",
                                     actor_id=note.author_id, scan_id=scan.id, note_id=note.id):
        told.add(parent.author_id)
    if scan.user_id not in told:
        notify(scan.user_id, "note_on_scan", f"{who} wrote a note on your scan of {disease_label(scan.disease_name)}.",
               actor_id=note.author_id, scan_id=scan.id, note_id=note.id)


def scan_hidden(scan: Scan, reason: str) -> None:
    notify(scan.user_id, "scan_hidden",
           f"Your shared scan of {disease_label(scan.disease_name)} was hidden from the community: {reason}",
           scan_id=scan.id)


def note_hidden(note, reason: str) -> None:
    notify(note.author_id, "note_hidden",
           f"Your note on {disease_label(note.scan.disease_name)} was hidden from the community: {reason}",
           scan_id=note.scan_id, note_id=note.id)


def notification_json(n: Notification) -> dict:
    return {"id": n.id, "kind": n.kind, "text": n.text, "scan_id": n.scan_id, "note_id": n.note_id,
            "field_id": n.field_id, "created_at": n.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "read": n.read_at is not None}


def unread_count(user_id: int) -> int:
    from sqlalchemy import func
    return db.session.scalar(select(func.count()).select_from(Notification).where(
        Notification.user_id == user_id, Notification.read_at.is_(None)))


def send_digests() -> dict:
    """Email each opted-in person their new, unread notifications. Idempotent per notification."""
    base = current_app.config.get("PUBLIC_BASE_URL") or "http://127.0.0.1:5000"
    people = db.session.scalars(select(User).where(User.email_digest.is_(True),
                                                   User.email_verified_at.is_not(None)))
    sent = skipped = 0
    for u in people:
        new = list(db.session.scalars(select(Notification).where(
            Notification.user_id == u.id, Notification.read_at.is_(None),
            Notification.emailed_at.is_(None)).order_by(Notification.created_at)))
        if not new:
            skipped += 1
            continue
        lines = "\n".join(f"- {n.text}" for n in new[:30])
        more = f"\n...and {len(new) - 30} more." if len(new) > 30 else ""
        send_email(u.email, f"PhytoScan: {len(new)} new update{'s' if len(new) != 1 else ''}",
                   f"Hi {u.display_name},\n\nHere is what happened since your last summary:\n\n"
                   f"{lines}{more}\n\nOpen PhytoScan to see them: {base}/#alerts\n\n"
                   "You get this because you turned on the daily summary in your profile. "
                   "Turn it off there at any time.")
        now = utcnow()
        for n in new:
            n.emailed_at = now
        u.digest_sent_at = now
        db.session.commit()
        sent += 1
    return {"sent": sent, "nothing_new": skipped}
