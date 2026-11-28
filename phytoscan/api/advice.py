"""
phytoscan/api/advice.py — advice for a scan, and the countries and languages on offer.
"""

from flask import Blueprint, jsonify
from flask_login import current_user, login_required

from phytoscan.http import json_error
from phytoscan.services.access import viewable_scan
from phytoscan.services.advice import advice_for_scan
from phytoscan.services.national import LANGUAGES, UI_LANGUAGES, countries


bp = Blueprint("advice", __name__)


@bp.route("/countries")
@login_required
def country_list():
    """Countries and languages a person can choose; which have national sources."""
    return jsonify({"countries": countries(),
                    "languages": [{"code": k, "name": v, "whole_interface": k in UI_LANGUAGES}
                                  for k, v in LANGUAGES.items()]})


@bp.route("/scans/<int:scan_id>/advice")
@login_required
def scan_advice(scan_id: int):
    s, owner = viewable_scan(scan_id, current_user)
    if s is None:
        return json_error("not_found", "That scan does not exist.", 404)
    return jsonify(advice_for_scan(s, owner, current_user))
