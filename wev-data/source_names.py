"""Readable names for the job boards postings were scraped from (sources table),
and every board each job was seen on (job_sightings).

Read from the backups in supabase/backups/, beside the jobs and organizations
the report already reads. A job is saved once even when it ran on several
boards; job_sightings keeps each board's link, so counts per board count
sightings. Backups from before job_sightings existed fall back to the job's
own board.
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


@cache
def _sightings() -> dict[str, frozenset[str]]:
    path = BACKUPS / "backup_public_job_sightings.json"
    if not path.exists():
        print(
            "Note: no job_sightings backup; each job counts for its own board only, "
            "so a job that ran on two boards counts for one."
        )
        return {}
    seen: dict[str, set[str]] = {}
    with path.open() as f:
        for row in json.load(f):
            if row.get("job_id") and row.get("source_id"):
                seen.setdefault(row["job_id"], set()).add(row["source_id"])
    return {job_id: frozenset(boards) for job_id, boards in seen.items()}


def job_boards(job: dict) -> list[str]:
    """Names of every board the job was seen on (its own board at least), sorted."""
    ids: set[str] = set(_sightings().get(str(job.get("id")), frozenset()))
    own = job.get("source_id")
    if isinstance(own, str) and own:
        ids.add(own)
    return sorted({source_name(i) for i in ids} or {source_name(None)})
