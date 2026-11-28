"""
phytoscan/database/seed.py — loads the disease and food-security reference rows once.
"""

import json
import logging
import os

from sqlalchemy import select

from phytoscan.config import PROJECT_ROOT
from phytoscan.database.models import Disease, FoodSecurity, db


logger = logging.getLogger(__name__)
SEED_PATH = os.path.join(PROJECT_ROOT, "data", "disease_db.json")


def seed_reference_tables(seed_path: str = SEED_PATH) -> None:
    """Insert the rows from data/disease_db.json that are not in the database yet.

    Existing rows are left untouched, so this is safe on every startup.
    """
    if not os.path.exists(seed_path):
        logger.warning("disease_db.json not found at %s; skipping seed", seed_path)
        return
    with open(seed_path, "r", encoding="utf-8") as f:
        data: dict = json.load(f)
    added = 0
    for crop, crop_data in data.items():
        added += _seed_diseases(crop, crop_data.get("diseases", []))
        added += _seed_food_security(crop, crop_data.get("food_security", {}))
    db.session.commit()
    if added:
        logger.info("Seeded %d reference rows from disease_db.json", added)


def _seed_diseases(crop: str, diseases: list) -> int:
    existing = set(db.session.scalars(select(Disease.disease_id).where(Disease.crop == crop)))
    new = [d for d in diseases if d["id"] not in existing]
    for d in new:
        db.session.add(Disease(crop=crop, disease_id=d["id"], name=d["name"],
                               pathogen=d.get("pathogen", "Unknown"), severity=d.get("severity", "Unknown"),
                               symptoms=d.get("symptoms", ""), color=d.get("color", "#95a5a6")))
    return len(new)


FOOD_SECURITY_FIELDS = ("global_production_mt", "countries_dependent", "caloric_contribution_pct",
                        "annual_loss_pct", "annual_loss_billion_usd", "yield_potential_t_ha", "average_yield_t_ha")


def _seed_food_security(crop: str, figures: dict) -> int:
    if not figures or db.session.get(FoodSecurity, crop) is not None:
        return 0
    db.session.add(FoodSecurity(crop=crop, key_stat=figures.get("key_stat", ""), region=figures.get("region", ""),
                                **{k: figures.get(k) for k in FOOD_SECURITY_FIELDS}))
    return 1
