"""
phytoscan/services/avatars.py — profile pictures: where they live and how they are addressed.
"""

from phytoscan.database.models import User
from phytoscan.services.storage import get_storage


def avatar_url(u: User | None):
    return f"/avatars/{u.avatar_id}" if u is not None and u.avatar_id else None


def remove_avatar(u: User) -> None:
    """Delete the stored picture (not committed)."""
    if u.avatar_key:
        get_storage().delete(u.avatar_key)
    u.avatar_key = u.avatar_id = None
