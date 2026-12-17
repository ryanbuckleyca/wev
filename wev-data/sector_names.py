"""Readable names for sector ids, and the marker for sectors with few postings.

Read from shared/taxonomy/sectors.json, the same file the website and the
scraper use. Every sector is shown in the report and the charts; the ones with
fewer than settings.MIN_SAMPLE_SIZE postings are marked, since a handful of
postings says little about a whole sector.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from settings import MIN_SAMPLE_SIZE

TAXONOMY = Path(__file__).resolve().parents[1] / "shared" / "taxonomy" / "sectors.json"


@cache
def _names() -> dict[str, str]:
    with TAXONOMY.open() as f:
        return {s["id"]: s["label_en"] for s in json.load(f)["sectors"]}


def sector_name(sector_id) -> str | None:
    """'social-health-care-services' -> 'Social, Health & Care Services'.

    None for a missing id (None, or NaN from pandas); unknown ids as they are.
    """
    if not isinstance(sector_id, str) or not sector_id:
        return None
    return _names().get(sector_id, sector_id)


def is_small(n: int) -> bool:
    return n < MIN_SAMPLE_SIZE


def with_count(name: str, n: int) -> str:
    """'Technology & Digital Infrastructure (n=8, small sample)'."""
    return f"{name} (n={n}, small sample)" if is_small(n) else f"{name} (n={n})"
