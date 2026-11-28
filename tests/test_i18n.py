"""The interface translation file and the language a person picks."""

import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MS = os.path.join(ROOT, "static", "i18n", "ms.json")


def test_malay_file_is_well_formed():
    d = json.load(open(MS, encoding="utf-8"))
    assert all(isinstance(v, str) and v.strip() for v in d["strings"].values())
    for src, rep in d["patterns"]:
        assert src.startswith("^") and src.endswith("$"), src
        groups = re.compile(src).groups
        for ref in re.findall(r"\$(\d)", rep):
            assert 1 <= int(ref) <= groups, (src, rep)


def test_core_interface_is_translated():
    s = json.load(open(MS, encoding="utf-8"))["strings"]
    for english in ("Home", "Map", "Scan", "Alerts", "Profile", "Sign in", "Analyze leaf", "What to do",
                    "Your fields", "Notes", "Updates", "Privacy", "Bacterial leaf blight", "Tungro"):
        assert english in s, english


def test_quotes_are_never_in_the_dictionary():
    """Sourced sentences must stay as published, so none may be a dictionary key."""
    from phytoscan.services.advice_sources import sources
    keys = set(json.load(open(MS, encoding="utf-8"))["strings"])
    for entry in sources()["diseases"].values():
        quoted = [c["quote"] for c in entry["conditions"]] + entry.get("risk_factors", []) + \
                 [m["text"] for m in entry["management"]] + ([entry["stages"]] if entry.get("stages") else [])
        assert not keys & set(quoted)


def test_sign_up_keeps_the_chosen_language(anon):
    r = anon.post("/auth/signup", json={"email": "siti@example.com", "display_name": "Siti",
                                        "password": "correct horse battery", "language": "ms"})
    assert r.get_json()["user"]["language"] == "ms"
    other = anon.application.test_client()
    r = other.post("/auth/signup", json={"email": "x@example.com", "display_name": "X",
                                         "password": "correct horse battery", "language": "zz"})
    assert r.get_json()["user"]["language"] == "en"
