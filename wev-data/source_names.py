"""Readable names for the job boards postings were scraped from (sources table).

Read from the sources backup in supabase/backups/, beside the jobs and
organizations the report already reads.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

BACKUPS = Path(__file__).resolve().parents[1] / "supabase" / "backups"


@cache
def _names() -> dict[str, str]:
    with (BACKUPS / "backup_public_sources.json").open() as f:
        return {s["id"]: s["name"].strip() for s in json.load(f)}


def source_name(source_id) -> str:
    """'d644049f-…' -> 'GoodWork'; 'Unknown source' when missing."""
    if not isinstance(source_id, str) or not source_id:
        return "Unknown source"
    return _names().get(source_id, source_id)
