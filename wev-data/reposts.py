"""Count a reposted ad once.

Boards repost the same ad every few weeks under a new listing id, so one job
can sit in the backup three or five times. Copies with the same employer,
title, city and pay are one job here; the newest copy is kept (its link is
the live one). A different city is a separate opening and is kept.

The scraper's scripts/remove_reposts.py removes these from the database
after a person has checked them; this keeps the report right in the meantime.
"""

from __future__ import annotations

import re

_NOT_WORD = re.compile(r"[^\w]+")


def _norm(text: object) -> str:
    return _NOT_WORD.sub(" ", str(text or "").lower()).strip()


def _key(job: dict) -> tuple:
    employer = job.get("organization_id") or _norm(job.get("organization"))
    city = _norm(job.get("municipality") or (job.get("location") or "").split(",")[0])
    pay = (job.get("unit_text"), job.get("min_value"), job.get("max_value"))
    return (employer, _norm(job.get("job_title")), city, pay)


def drop_reposts(jobs: list[dict], *, by_sse: bool = False) -> list[dict]:
    """The newest copy of each ad, in the input's order. With by_sse, an SSE
    copy and a non-SSE (or unclassified) copy are never merged, so each group
    keeps its own count."""
    newest: dict[tuple, dict] = {}
    for job in jobs:
        key = (*_key(job), job.get("is_sse")) if by_sse else _key(job)
        held = newest.get(key)
        when = (job.get("date_posted") or "", job.get("scraped_at") or "")
        if held is None or when > (held.get("date_posted") or "", held.get("scraped_at") or ""):
            newest[key] = job
    kept = {id(j) for j in newest.values()}
    return [j for j in jobs if id(j) in kept]
