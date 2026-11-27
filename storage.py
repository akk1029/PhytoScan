"""
storage.py — where kept scan photos and Grad-CAM heatmaps live.

Files are addressed by a storage *key* such as "17/3f9a….jpg" (owner id,
then a random name). Keys never contain user input, so they cannot escape
the storage root. Nothing here is publicly served: the app streams a file
only after checking the person may see that scan.

Only local disk storage exists today (PHOTO_DIR). A hosted deployment on a
platform with an ephemeral disk needs a persistent volume mounted at
PHOTO_DIR, or an S3-compatible backend implementing the same three methods.
"""

import os
import shutil
import uuid

from flask import current_app

_EXT_OK = {"jpg", "jpeg", "png", "webp"}


class LocalStorage:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key: str) -> str:
        path = os.path.abspath(os.path.join(self.root, key))
        if not path.startswith(self.root + os.sep):
            raise ValueError("storage key escapes the storage root")
        return path

    def new_key(self, owner_id: int, ext: str, suffix: str = "") -> str:
        ext = ext.lower().lstrip(".")
        if ext not in _EXT_OK:
            raise ValueError(f"unsupported extension {ext!r}")
        return f"{int(owner_id)}/{uuid.uuid4().hex}{suffix}.{ext}"

    def put_file(self, key: str, src_path: str) -> None:
        """Move a local file into storage under `key`."""
        dest = self._path(key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(src_path, dest)

    def put_bytes(self, key: str, data: bytes) -> None:
        dest = self._path(key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)

    def path_for(self, key: str) -> str:
        """Local path for streaming. None if the file is gone."""
        path = self._path(key)
        return path if os.path.exists(path) else None

    def delete(self, key: str) -> None:
        if not key:
            return
        try:
            os.remove(self._path(key))
        except FileNotFoundError:
            pass

    def remove_owner(self, owner_id: int) -> None:
        """Remove a deleted account's folder once it is empty."""
        try:
            os.rmdir(self._path(str(int(owner_id))))
        except OSError:
            pass        # not empty, or already gone


def get_storage() -> LocalStorage:
    app = current_app._get_current_object()
    store = app.extensions.get("phytoscan_storage")
    if store is None:
        store = LocalStorage(app.config["PHOTO_DIR"])
        app.extensions["phytoscan_storage"] = store
    return store
