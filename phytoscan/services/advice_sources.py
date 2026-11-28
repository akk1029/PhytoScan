"""
phytoscan/services/advice_sources.py — the quoted IRRI sources (data/advice_sources.json).
"""

import json
import os

from phytoscan.config import PROJECT_ROOT


SOURCES_PATH = os.path.join(PROJECT_ROOT, "data", "advice_sources.json")


_sources = None


def sources() -> dict:
    global _sources
    if _sources is None:
        with open(SOURCES_PATH, encoding="utf-8") as f:
            _sources = json.load(f)
    return _sources
