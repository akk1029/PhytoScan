"""
search.py — finding scans: your own history and the community's shared scans.

A search box query matches, case-insensitively:
  * the disease, by its English name, its Malay name in the interface, or the
    local name a national source uses ("karah daun", "โรคไหม้");
  * for your own scans: your field's name and your notes;
  * for shared scans: the name of the person who shared it and public notes.
Filters narrow by disease and by when the scan was taken: the last N days,
or a custom range of date-times (`from`, `to`).
"""

import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, func, or_, select

from phytoscan.config import PROJECT_ROOT
from phytoscan.database.models import Disease, Field, Note, Scan, User, db, utcnow
from phytoscan.errors import ApiError


MAX_Q = 80
DAY_CHOICES = (7, 30, 90, 365)
_names = None


def _disease_names() -> dict:
    """disease_id -> every name it goes by (lowercase)."""
    global _names
    if _names is not None:
        return _names
    names = {}
    for d in db.session.scalars(select(Disease)):
        names.setdefault(d.disease_id, set()).update({d.name.lower(), d.disease_id.replace("_", " ")})
    try:
        ms = json.load(open(os.path.join(PROJECT_ROOT, "static", "i18n", "ms.json"), encoding="utf-8"))["strings"]
    except (OSError, ValueError):
        ms = {}
    for did, ns in names.items():
        for n in list(ns):
            for en, local in ms.items():
                if en.lower() == n:
                    ns.add(local.lower())
    from phytoscan.services.national import national_sources
    for data in national_sources().values():
        for did, entry in data["diseases"].items():
            names.setdefault(did, set()).add(entry["local_name"].lower())
    _names = names
    return names


def disease_ids_matching(q: str) -> list:
    q = q.strip().lower()
    return [did for did, ns in _disease_names().items() if any(q in n or n in q for n in ns)] if q else []


def _days(raw):
    if raw in (None, ""):
        return None
    if not raw.isdigit() or int(raw) not in DAY_CHOICES:
        raise ApiError("bad_request", "days must be one of 7, 30, 90 or 365.")
    return int(raw)


def _moment(raw, name: str):
    """An ISO 8601 date-time as naive UTC, like the database. No zone means UTC."""
    if raw in (None, ""):
        return None
    try:
        t = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ApiError("bad_request", f"{name} must be a date and time like 2026-11-28T09:30:00Z.") from None
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo else t


def parse_filters(args) -> dict:
    """q, disease, days and the from/to range from the query string, cleaned. Raises ApiError."""
    since, until = _moment(args.get("from"), "from"), _moment(args.get("to"), "to")
    if since and until and since > until:
        raise ApiError("bad_request", "The start of the range must be before its end.")
    return {"q": (args.get("q") or "").strip()[:MAX_Q],
            "disease": (args.get("disease") or "").strip()[:64] or None,
            "days": _days(args.get("days")),
            "since": since, "until": until}


def apply_filters(query, f: dict, *, viewer_id: int, own: bool):
    """Add the search conditions to a select(Scan)."""
    if f["disease"]:
        query = query.where(Scan.disease_id == f["disease"])
    if f["days"]:
        query = query.where(Scan.scanned_at >= utcnow() - timedelta(days=f["days"]))
    if f["since"]:
        query = query.where(Scan.scanned_at >= f["since"])
    if f["until"]:
        query = query.where(Scan.scanned_at <= f["until"])
    q = f["q"]
    if q:
        like = f"%{q.lower()}%"
        terms = [func.lower(Scan.disease_name).like(like)]
        ids = disease_ids_matching(q)
        if ids:
            terms.append(Scan.disease_id.in_(ids))
        if own:
            terms.append(Scan.field_id.in_(select(Field.id).where(
                Field.user_id == viewer_id, func.lower(Field.name).like(like))))
            terms.append(exists(select(Note.id).where(
                Note.scan_id == Scan.id, Note.author_id == viewer_id, func.lower(Note.body).like(like))))
        else:
            terms.append(Scan.user_id.in_(select(User.id).where(func.lower(User.display_name).like(like))))
            terms.append(exists(select(Note.id).where(
                Note.scan_id == Scan.id, Note.visibility == "public", Note.hidden_at.is_(None),
                func.lower(Note.body).like(like))))
        query = query.where(or_(*terms))
    return query


def diseases_for_filter() -> list:
    return [{"id": d.disease_id, "name": d.name}
            for d in db.session.scalars(select(Disease).where(Disease.crop == "rice").order_by(Disease.name))]
