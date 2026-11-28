"""
phytoscan/services/images.py — checking, cleaning and resizing uploaded pictures.

Phone photos carry metadata (often the exact GPS position); every kept image
is re-saved without it.
"""

import hashlib
import io
import logging
import os
import uuid

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError


logger = logging.getLogger(__name__)


ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}


MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def sha256_of_file(filepath: str) -> str:
    """Read in 64KB blocks to avoid memory spikes on large uploads."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_real_image(filepath: str) -> bool:
    """The extension says image; check the bytes agree before going further."""
    try:
        with Image.open(filepath) as im:
            im.verify()
        return True
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        return False


def save_temp_upload(file) -> str:
    """Save the upload under a random name for analysis; returns its path."""
    ext = file.filename.rsplit(".", 1)[1].lower()
    tmp_path = os.path.join(current_app.config["UPLOAD_FOLDER"], f"tmp_{uuid.uuid4().hex}.{ext}")
    file.save(tmp_path)
    return tmp_path


def delete_upload_file(filepath: str) -> None:
    """Remove a temporary upload from disk; called on every exit path."""
    try:
        if filepath and os.path.exists(filepath):
            os.remove(filepath)
    except Exception as exc:
        logger.warning("Could not delete upload file %s: %s", filepath, exc)


def strip_metadata(path: str) -> None:
    """
    Re-save the image without its metadata. Phone photos often carry the
    exact GPS position they were taken at in their EXIF data, which would
    leak through a shared scan even though shared locations are rounded.
    The EXIF orientation is applied first, so the picture still shows upright.
    """
    with Image.open(path) as im:
        fmt = im.format
        im.load()
        clean = ImageOps.exif_transpose(im)
    if fmt == "JPEG":
        clean = clean.convert("RGB")
        clean.save(path, format="JPEG", quality=92, optimize=True)
    elif fmt == "WEBP":
        clean.save(path, format="WEBP", quality=92)
    else:
        clean.save(path, format=fmt or "PNG")


AVATAR_SIZE = 256


MAX_AVATAR_PIXELS = 40_000_000           # refuse decompression bombs before decoding


AVATAR_FORMATS = {"JPEG", "PNG", "WEBP"}


def square_jpeg(raw: bytes) -> bytes:
    with Image.open(io.BytesIO(raw)) as im:
        if im.format not in AVATAR_FORMATS:
            raise ValueError("format")
        if im.width * im.height > MAX_AVATAR_PIXELS:
            raise ValueError("too big")
        im.load()
        im = ImageOps.exif_transpose(im).convert("RGB")
    im = ImageOps.fit(im, (AVATAR_SIZE, AVATAR_SIZE), method=Image.LANCZOS)     # centre crop
    out = io.BytesIO()
    im.save(out, format="JPEG", quality=85, optimize=True)        # no EXIF carried over
    return out.getvalue()
