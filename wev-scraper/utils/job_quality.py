"""Scrape-quality helpers: completeness gates and batch health signals.

Used by ``save_job`` (reject thin inserts), override updates (don't wipe good
fields with empty scrape output), layout preflight, and post-scrape warnings.
"""

from __future__ import annotations

import html
import re

# Titles scrapers invent when selectors miss — treat as missing for inserts.
_PLACEHOLDER_TITLES = frozenset({"unknown", "n/a", "na", "none", "untitled"})

# Batch must be at least this large before incomplete-rate warnings fire.
_HEALTH_MIN_JOBS = 3
# Fraction of scraped jobs missing usable title or description that counts as degraded.
_HEALTH_INCOMPLETE_RATE = 0.5


def is_usable_job_title(title) -> bool:
    """True when title is non-empty and not a known placeholder."""
    text = (title or "").strip()
    if not text:
        return False
    return text.lower() not in _PLACEHOLDER_TITLES


def is_usable_description(description) -> bool:
    """True when description has non-whitespace content."""
    return bool((description or "").strip())


# A new posting with less text than this is held for a person to check, not
# saved: an empty page, a file name, or only the job board's details block.
# Short real postings (Eco Canada summaries, ~230 characters) stay above it.
MIN_POSTING_CHARS = 150
HOLD_THIN_POSTING = "posting_text_too_short"

# Ma Communauté ends every posting with its details block ("Domaine: … 35
# heures / semaine Jour, Temps plein Emploi Permanent En présentiel"), which is
# not posting text. Only a short block at the very end is removed.
_DETAILS_BLOCK_RE = re.compile(r"\bDomaine\s*:")
_DETAILS_BLOCK_MAX_CHARS = 400


def posting_text(description) -> str:
    """The posting's own words: tags, the board's details block and extra
    whitespace removed."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", description or ""))
    starts = [m.start() for m in _DETAILS_BLOCK_RE.finditer(text)]
    if starts and len(text) - starts[-1] <= _DETAILS_BLOCK_MAX_CHARS:
        text = text[: starts[-1]]
    return " ".join(text.split())


def review_hold_reason(job: dict) -> str | None:
    """Why a new posting must be checked by a person before it is saved, or
    None. An empty description is handled by ``insert_completeness_issues``."""
    if not is_usable_description(job.get("description")):
        return None
    if len(posting_text(job.get("description"))) < MIN_POSTING_CHARS:
        return HOLD_THIN_POSTING
    return None


def insert_completeness_issues(job: dict) -> list[str]:
    """Return field names that block inserting a new job row.

    Organization / URL remain required at the caller; this covers title and
    description quality so redesigns that leave those empty cannot insert.
    """
    issues: list[str] = []
    if not is_usable_job_title(job.get("job_title")):
        issues.append("job_title")
    if not is_usable_description(job.get("description")):
        issues.append("description")
    return issues


def preserve_core_fields_on_empty_scrape(row: dict, existing_data: dict) -> dict:
    """Keep existing title/description when the scrape produced empty/placeholder values.

    Prevents ``SHOULD_OVERRIDE_EXISTING`` from wiping good DB content after a
    partial selector break.
    """
    if not is_usable_description(row.get("description")) and is_usable_description(
        existing_data.get("description")
    ):
        row["description"] = existing_data["description"]
    if not is_usable_job_title(row.get("job_title")) and is_usable_job_title(
        existing_data.get("job_title")
    ):
        row["job_title"] = existing_data["job_title"]
    return row


def assess_scraped_jobs(jobs: list[dict]) -> dict:
    """Summarize title/description completeness for a scraped batch."""
    total = len(jobs)
    empty_description = 0
    unusable_title = 0
    incomplete = 0
    for job in jobs:
        title_ok = is_usable_job_title(job.get("job_title"))
        desc_ok = is_usable_description(job.get("description"))
        if not title_ok:
            unusable_title += 1
        if not desc_ok:
            empty_description += 1
        if not title_ok or not desc_ok:
            incomplete += 1
    rate = (incomplete / total) if total else 0.0
    return {
        "total": total,
        "incomplete": incomplete,
        "incomplete_rate": rate,
        "empty_description": empty_description,
        "unusable_title": unusable_title,
    }


def quality_warning_for_batch(jobs: list[dict]) -> str | None:
    """Return a warning string when a batch looks degraded, else None."""
    stats = assess_scraped_jobs(jobs)
    if stats["total"] < _HEALTH_MIN_JOBS:
        return None
    if stats["incomplete_rate"] < _HEALTH_INCOMPLETE_RATE:
        return None
    pct = int(round(stats["incomplete_rate"] * 100))
    return (
        f"High incomplete scrape rate: {stats['incomplete']}/{stats['total']} "
        f"({pct}%) missing usable title or description "
        f"(empty_description={stats['empty_description']}, "
        f"unusable_title={stats['unusable_title']})"
    )
