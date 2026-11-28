"""
phytoscan/formatting.py — how values are written in API responses.
"""

import json
from datetime import datetime
from typing import Optional


TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"   # UTC, the format the frontend parses


def timestamp(value: Optional[datetime]) -> Optional[str]:
    return value.strftime(TIMESTAMP_FORMAT) if value else None


def decode_json_list(raw: Optional[str]) -> list:
    try:
        return json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
