"""
Fetch and verify the model weights the app needs at runtime.

The .keras models and .pkl OOD detectors are too large for git (two are
over GitHub's 100 MB file limit), so a deployment downloads them from a
place you control and checks every byte against models/weights/manifest.json.

    python scripts/fetch_weights.py                 download missing files, verify all
    python scripts/fetch_weights.py --check         verify only; exit 1 if anything is wrong
    python scripts/fetch_weights.py --write-manifest   record the local files' checksums

Environment:
    WEIGHTS_BASE_URL   where the files live; each file is fetched from
                       {WEIGHTS_BASE_URL}/{filename}. Examples:
                         https://huggingface.co/<you>/phytoscan-weights/resolve/main
                         https://github.com/<you>/PhytoScan/releases/download/weights-v1
    WEIGHTS_TOKEN      optional bearer token (a private Hugging Face repo)
    ENABLED_MODELS     same meaning as in config.py; only those models are fetched

Only the Python standard library is used, so this runs before anything
else is installed.
"""

import argparse
import hashlib
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEIGHTS = os.path.join(ROOT, "models", "weights")
MANIFEST = os.path.join(WEIGHTS, "manifest.json")

# Runtime artifacts per model (JSON class maps and metadata are in git).
RUNTIME_FILES = {
    "vgg16": ["rice_vgg16.keras", "rice_ood_detector.pkl"],
    "simple_cnn": ["rice_simple_cnn.keras", "rice_simple_cnn_ood_detector.pkl"],
    "mobilenetv2": ["rice_mobilenetv2.keras", "rice_mobilenetv2_ood_detector.pkl"],
    "resnet50": ["rice_resnet50.keras", "rice_resnet50_ood_detector.pkl"],
}


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def wanted_models() -> list:
    raw = (os.environ.get("ENABLED_MODELS") or "all").strip().lower()
    if raw in ("", "all"):
        return list(RUNTIME_FILES)
    if raw == "none":
        return []
    return [m.strip() for m in raw.split(",") if m.strip() in RUNTIME_FILES]


def write_manifest() -> int:
    files = {}
    for model, names in RUNTIME_FILES.items():
        for name in names:
            path = os.path.join(WEIGHTS, name)
            if not os.path.exists(path):
                print(f"  skip  {name} (not present)")
                continue
            files[name] = {"model": model, "bytes": os.path.getsize(path), "sha256": sha256(path)}
            print(f"  hash  {name}")
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump({"files": files}, f, indent=2)
        f.write("\n")
    print(f"Wrote {MANIFEST} ({len(files)} files)")
    return 0


def download(url: str, dest: str, token: str = None) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "phytoscan-fetch-weights"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    tmp = dest + ".part"
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as out:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    os.replace(tmp, dest)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="verify only, never download")
    ap.add_argument("--write-manifest", action="store_true", help="record checksums of local files")
    args = ap.parse_args()

    if args.write_manifest:
        return write_manifest()

    with open(MANIFEST, encoding="utf-8") as f:
        manifest = json.load(f)["files"]

    base = (os.environ.get("WEIGHTS_BASE_URL") or "").rstrip("/")
    token = os.environ.get("WEIGHTS_TOKEN") or None
    models = wanted_models()
    problems = 0

    for name, info in manifest.items():
        if info["model"] not in models:
            continue
        path = os.path.join(WEIGHTS, name)
        if os.path.exists(path) and sha256(path) == info["sha256"]:
            print(f"  ok    {name}")
            continue
        if args.check or not base:
            why = "checksum mismatch" if os.path.exists(path) else "missing"
            print(f"  FAIL  {name} ({why}{'' if base or args.check else '; set WEIGHTS_BASE_URL to download'})")
            problems += 1
            continue
        print(f"  get   {name} ({info['bytes'] / 1e6:.0f} MB)")
        try:
            download(f"{base}/{name}", path, token)
        except Exception as exc:
            print(f"  FAIL  {name}: {exc}")
            problems += 1
            continue
        if sha256(path) != info["sha256"]:
            os.remove(path)
            print(f"  FAIL  {name}: downloaded file does not match the manifest checksum")
            problems += 1
        else:
            print(f"  ok    {name}")

    if problems:
        print(f"{problems} weight file(s) missing or invalid.")
        return 1
    print(f"Weights ready for: {', '.join(models) or 'no models'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
