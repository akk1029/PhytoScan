"""
national.py — country-specific sources next to IRRI's global advice.

Each country has data/national/<ISO code>.json from its own agriculture
department: what is registered or recommended there, local names, and local
action thresholds. The source language is quoted as-is and is authoritative;
an English translation by PhytoScan sits beside it, labelled as such.

Today: Malaysia (Jabatan Pertanian Malaysia, Rice Check Padi 2022) and
Thailand (Rice Department, Rice Knowledge Bank). Other South-East Asian
countries are added by dropping in another file.

Each file names its language in _about.language; quoted text sits under
that code ("ms", "th") with the English translation under "en". Advice can
be country-wide ("general", with applies_to) or per disease ("practices").
"""

import glob
import json
import os

from phytoscan.config import PROJECT_ROOT


NATIONAL_DIR = os.path.join(PROJECT_ROOT, "data", "national")

# Countries a person can pick. Those without a file get IRRI's advice only.
COUNTRY_NAMES = {
    "BN": "Brunei", "KH": "Cambodia", "ID": "Indonesia", "LA": "Laos", "MY": "Malaysia",
    "MM": "Myanmar", "PH": "Philippines", "SG": "Singapore", "TH": "Thailand",
    "TL": "Timor-Leste", "VN": "Vietnam",
}
LANGUAGES = {"en": "English", "ms": "Bahasa Melayu", "th": "ภาษาไทย (Thai)"}
# Languages the whole interface is translated into (static/i18n/<code>.json).
# The others show national advice in that language and the rest in English.
UI_LANGUAGES = {"en", "ms"}

_cache = None


def national_sources() -> dict:
    global _cache
    if _cache is None:
        _cache = {}
        for path in sorted(glob.glob(os.path.join(NATIONAL_DIR, "*.json"))):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            _cache[data["_about"]["country"]] = data
    return _cache


def countries() -> list:
    have = national_sources()
    return [{"code": c, "name": n, "has_sources": c in have}
            for c, n in sorted(COUNTRY_NAMES.items(), key=lambda kv: kv[1])]


def _applies(item: dict, disease_id: str, pathogen_type: str) -> bool:
    a = item.get("applies_to", "all")
    if a == "all":
        return True
    if isinstance(a, list):
        return disease_id in a
    return a == pathogen_type


def advice_for(country: str | None, disease_id: str, tungro_nearby: bool = False) -> dict | None:
    """The national block for one disease, or None when there is nothing for it."""
    data = national_sources().get(country or "")
    if not data:
        return None
    entry = data["diseases"].get(disease_id)
    if entry is None:
        return None
    about = data["_about"]
    source = next(iter(data["sources"].values()))
    out = {
        "country": about["country"],
        "country_name": about["name"],
        "review_status": about["review_status"],
        "translation_note": about["translation_note"],
        "retrieved": about["retrieved"],
        "source": source,
        "local_name": entry["local_name"],
        "language": about.get("language"),
        "general": [g for g in data["general"] if _applies(g, disease_id, entry.get("pathogen_type"))],
        "practices": entry.get("practices", []),
        "registered": entry.get("registered", []),
        "source_url": entry.get("source_url"),
        "published": entry.get("published"),
        "vector": None,
    }
    vec = entry.get("vector")
    if vec:
        # A tungro case here (this scan, or one shared nearby) makes it a tungro
        # area, where DOA's threshold for the leafhopper is lower.
        th = vec["threshold"]
        out["vector"] = {**vec, "applies": "tungro_area" if tungro_nearby else "tungro_free_area",
                         "applied_threshold": th["tungro_area" if tungro_nearby else "tungro_free_area"]}
    return out
