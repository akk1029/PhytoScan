"""
storage.py — where kept scan photos and Grad-CAM heatmaps live.

Files are addressed by a storage *key* such as "17/3f9a….jpg" (owner id,
then a random name). Keys never contain user input, so they cannot escape
the storage root. Nothing here is publicly served: the app streams a file
only after checking the person may see that scan.

Two backends, chosen by STORAGE_BACKEND:

  * "local" (default): files under PHOTO_DIR. Hosted, PHOTO_DIR must be a
    persistent volume.
  * "s3": any S3-compatible bucket (AWS S3, Cloudflare R2, Backblaze B2),
    for hosts without a persistent disk. Needs `pip install boto3` and
    S3_BUCKET, plus S3_ENDPOINT_URL for R2/B2 and the access keys. The bucket
    stays private: the app streams each file after its own access check.
"""

import io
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

    def exists(self, key: str) -> bool:
        return bool(key) and self.path_for(key) is not None

    def open(self, key: str):
        """A readable binary file object, or None if the file is gone."""
        path = self.path_for(key) if key else None
        return open(path, "rb") if path else None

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


class S3Storage:
    """S3-compatible object storage. Same interface as LocalStorage."""

    def __init__(self, bucket: str, prefix: str = "", client=None, **client_kwargs):
        if client is None:
            import boto3                      # only needed when this backend is chosen
            client = boto3.client("s3", **{k: v for k, v in client_kwargs.items() if v})
        self.client, self.bucket = client, bucket
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""

    def _k(self, key: str) -> str:
        if not key or ".." in key or key.startswith("/"):
            raise ValueError("bad storage key")
        return self.prefix + key

    new_key = LocalStorage.new_key

    def put_file(self, key: str, src_path: str) -> None:
        with open(src_path, "rb") as f:
            self.client.put_object(Bucket=self.bucket, Key=self._k(key), Body=f.read())
        os.remove(src_path)

    def put_bytes(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=self._k(key), Body=data)

    def path_for(self, key: str):
        return None                           # nothing is on local disk

    def exists(self, key: str) -> bool:
        if not key:
            return False
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._k(key))
            return True
        except Exception:                     # botocore ClientError 404, or a fake client's KeyError
            return False

    def open(self, key: str):
        if not key:
            return None
        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=self._k(key))
        except Exception:
            return None
        return io.BytesIO(obj["Body"].read())

    def delete(self, key: str) -> None:
        if key:
            self.client.delete_object(Bucket=self.bucket, Key=self._k(key))

    def remove_owner(self, owner_id: int) -> None:
        pass                                  # buckets have no folders to tidy


def make_storage(config):
    if (config.get("STORAGE_BACKEND") or "local") == "s3":
        if not config.get("S3_BUCKET"):
            raise RuntimeError("STORAGE_BACKEND=s3 needs S3_BUCKET")
        return S3Storage(config["S3_BUCKET"], config.get("S3_PREFIX") or "",
                         endpoint_url=config.get("S3_ENDPOINT_URL"),
                         region_name=config.get("S3_REGION"),
                         aws_access_key_id=config.get("S3_ACCESS_KEY_ID"),
                         aws_secret_access_key=config.get("S3_SECRET_ACCESS_KEY"))
    return LocalStorage(config["PHOTO_DIR"])


def get_storage():
    app = current_app._get_current_object()
    store = app.extensions.get("phytoscan_storage")
    if store is None:
        store = make_storage(app.config)
        app.extensions["phytoscan_storage"] = store
    return store
