"""Readable names for governance codes (GOV_1, GOV_3_1_COMMUNITY_LAND_TRUST...).

Read from shared/taxonomy/governance.json, the same file the website uses, so
the report and the site can never describe a governance type differently.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

TAXONOMY = (
    Path(__file__).resolve().parents[1] / "shared" / "taxonomy" / "governance.json"
)


@cache
def _taxonomy() -> dict:
    with TAXONOMY.open() as f:
        return json.load(f)


def category_name(code: str) -> str:
    """'GOV_1' -> 'Democratic Member-Owned Cooperatives'. Unknown codes are returned as is."""
    taxonomy = _taxonomy()
    if code == "EXCLUDED":
        return taxonomy["excluded"]["label_en"]
    entry = taxonomy["categories"].get(code)
    return entry["label_en"] if entry else str(code)


def subtype_name(code: str) -> str:
    """'GOV_1_1_WORKER_COOP' -> 'Worker Cooperative'. Unknown codes are returned as is."""
    entry = _taxonomy()["subtypes"].get(code)
    return entry["label_en"] if entry else str(code)


def categories() -> list[str]:
    """Every governance category code, in taxonomy order (EXCLUDED left out)."""
    return [code for code in _taxonomy()["categories"] if code != "EXCLUDED"]


def subtypes_of(category: str) -> list[str]:
    """Readable names of the subtypes that make up a category."""
    return [
        entry["label_en"]
        for entry in _taxonomy()["subtypes"].values()
        if entry.get("category") == category
    ]
