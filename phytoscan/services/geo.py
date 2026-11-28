"""
phytoscan/services/geo.py — distances, search boxes and coordinate rounding.
"""

import math
from typing import Optional

from flask import current_app


KM_PER_DEGREE = 111.0


def km_between(lat1, lng1, lat2, lng2) -> float:
    """Great-circle distance in kilometres (haversine)."""
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2 +
         math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lng2 - lng1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def bounding_box(lat: float, lng: float, km: float, margin_deg: float = 0.0):
    """(min_lat, max_lat, min_lng, max_lng) around a point: a cheap database filter
    before the exact distance check. The margin covers rounded coordinates."""
    dlat = km / KM_PER_DEGREE + margin_deg
    dlng = km / max(1e-6, KM_PER_DEGREE * math.cos(math.radians(lat))) + margin_deg
    return lat - dlat, lat + dlat, lng - dlng, lng + dlng


def round_coord(value: Optional[float], places: Optional[int]) -> Optional[float]:
    """value rounded to `places` decimals; None places keeps full precision."""
    if value is None or places is None:
        return value
    return round(value, places)


def round_shared(v):
    """A coordinate as others see it: rounded to COORD_PRECISION (about 1 km at 2)."""
    places = current_app.config["COORD_PRECISION"]
    return None if v is None else round(v, places)
