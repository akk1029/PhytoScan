"""
phytoscan/api/fields.py — creating, changing and deleting your fields.
"""

from flask import Blueprint, jsonify
from flask_login import current_user, login_required
from sqlalchemy import select

from phytoscan.database.models import Field, FIELD_RADII_KM, Scan, db, utcnow
from phytoscan.http import json_body, json_error
from phytoscan.services.fields import MAX_FIELDS, apply_field_changes, field_json, own_field
from phytoscan.services.growth import MAX_DURATION, MIN_DURATION


bp = Blueprint("fields", __name__)


@bp.route("/fields")
@login_required
def list_fields():
    return jsonify({"fields": [field_json(f) for f in current_user.fields],
                    "radii_km": list(FIELD_RADII_KM),
                    "duration_range": [MIN_DURATION, MAX_DURATION]})


@bp.route("/fields", methods=["POST"])
@login_required
def create_field():
    if len(current_user.fields) >= MAX_FIELDS:
        return json_error("too_many_fields", f"You can keep up to {MAX_FIELDS} fields.")
    f = Field(user_id=current_user.id, name=None, alert_radius_km=10, alerts_on=True)
    apply_field_changes(f, json_body())
    db.session.add(f)
    db.session.commit()
    return jsonify({"field": field_json(f)}), 201


@bp.route("/fields/<int:field_id>", methods=["PATCH"])
@login_required
def update_field(field_id: int):
    f = own_field(field_id, current_user.id)
    if f is None:
        return json_error("not_found", "That field does not exist.", 404)
    apply_field_changes(f, json_body())          # on ApiError the request's changes are rolled back
    f.updated_at = utcnow()
    db.session.commit()
    return jsonify({"field": field_json(f)})


@bp.route("/fields/<int:field_id>", methods=["DELETE"])
@login_required
def delete_field(field_id: int):
    f = own_field(field_id, current_user.id)
    if f is None:
        return json_error("not_found", "That field does not exist.", 404)
    # Scans keep their result; they just stop pointing at the field.
    for s in db.session.scalars(select(Scan).where(Scan.field_id == f.id)):
        s.field_id = None
    db.session.delete(f)
    db.session.commit()
    return jsonify({"ok": True})
