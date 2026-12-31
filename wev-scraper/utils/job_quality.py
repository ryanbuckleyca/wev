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
# Only the opening lines of a posting whose full text is on another site.
HOLD_CUT_OFF_POSTING = "posting_text_cut_off"
# The same, and that site asks for a bot check no one completed.
HOLD_BEHIND_HUMAN_CHECK = "original_behind_human_check"
# The full text was found there, and does not show the job is open to Canada.
HOLD_NOT_SHOWN_OPEN_TO_CANADA = "not_shown_open_to_canada"

# Canadians cannot be assumed to have the right to work in the US.
HOLD_US_WORK_AUTHORIZATION = "needs_us_work_authorization"

# "US" alone counts only in capitals ("join us").
_US = r"(?:(?i:United\s+States(?:\s+of\s+America)?|U\.\s?S\.?(?:\s?A\.?)?)|USA?)(?!\w)"
_CANADA = r"(?i:Canada)\b"
_AND_OR = r"\s*\(?(?:,|/|&|(?i:and/or|and|or|as\s+well\s+as))\s*(?i:in\s+)?(?i:the\s+)?"
US_RE = re.compile(rf"(?<!\w){_US}")
US_AND_CANADA_RE = re.compile(rf"(?<!\w)(?:{_US}{_AND_OR}{_CANADA}|{_CANADA}{_AND_OR}{_US})")
_US_WORK_RE = re.compile(
    rf"(?i:(?:authori[sz]\w*|eligib\w*|right|permit\w*|(?:legally|lawfully)\s+able)\s+to\s+work\s+(?:[\w-]+\s+){{0,5}}?(?:with)?in\s+(?:both\s+)?(?:the\s+)?)"
    rf"(?:{_CANADA}{_AND_OR})?{_US}"
    # "US work authorization is required"
    rf"|(?<!\w){_US}\s+(?i:(?:work|employment)\s+(?:authori[sz]ation|eligibility|permit|visa))"
    rf"|(?i:\b(?:work|employment)\s+authori[sz]ation\s+(?:in|for)\s+(?:both\s+)?(?:the\s+)?)(?:{_CANADA}{_AND_OR})?{_US}"
)
# The whole sentence: "not required to apply, but …" can still need it later.
_NOT_NEEDED_RE = re.compile(
    r"(?i)\s+(?:is|are)\s+not\s+(?:required|needed|necessary)"
    r"(?:\s+for\s+this\s+(?:[\w-]+\s+)?(?:role|position|job))?\s*(?:[.;!]|$)"
)

# A complete posting can end in "…"; a board's cut-off opening is also short.
_CUT_OFF_MAX_CHARS = 600
_CUT_OFF_END_RE = re.compile(r"(?:…|\.\.\.)[\s\])\"']*$")

# Ma Communauté ends every posting with its details block ("Domaine: … 35
# heures / semaine Jour, Temps plein Emploi Permanent En présentiel"), which is
# not posting text. Only a short block at the very end is removed.
_DETAILS_BLOCK_RE = re.compile(r"\bDomaine\s*:")
_DETAILS_BLOCK_MAX_CHARS = 400


_BLOCK_TAG_RE = re.compile(r"(?i)<\s*(?:br|/p|/li|/h[1-6]|/div|/tr)\b[^>]*>")
_HIDDEN_RE = re.compile(r"(?is)<(script|style|noscript)\b.*?</\1\s*>")
# A tag starts with a letter, "/" or "!" right after "<": "need <5 years" or
# "salary > $50,000" in a plain-text posting is not markup.
_TAG_RE = re.compile(r"<[/!]?[A-Za-z][^<>]*>|<!--.*?-->", re.S)
_DATA_URI_RE = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=\s]+")


def description_text(description) -> str:
    """A stored description as plain text, for the model to read.

    Descriptions are often HTML, sometimes with an embedded image: a posting
    cut at a length limit before this would lose its words to markup (one lost
    all but 1,380 of its first 8,000 characters). Line breaks are kept where
    paragraphs, list items and headings end.
    """
    text = _HIDDEN_RE.sub(" ", description or "")
    text = _DATA_URI_RE.sub(" ", text)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = html.unescape(_TAG_RE.sub(" ", text))
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def without_details_block(text: str) -> tuple[str, str]:
    """(the posting, the board's details block at its end or "")."""
    starts = [m.start() for m in _DETAILS_BLOCK_RE.finditer(text)]
    if starts and len(text) - starts[-1] <= _DETAILS_BLOCK_MAX_CHARS:
        return text[: starts[-1]], text[starts[-1]:]
    return text, ""


def posting_text(description) -> str:
    """The posting's own words: tags, the board's details block and extra
    whitespace removed."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", description or ""))
    return " ".join(without_details_block(text)[0].split())


def is_cut_off(description) -> bool:
    """True when the text is only the opening of a posting, ending in "…"."""
    text = posting_text(description)
    return len(text) <= _CUT_OFF_MAX_CHARS and bool(_CUT_OFF_END_RE.search(text))


def needs_us_work_authorization(description) -> bool:
    """True when applicants need the right to work in the US. "The US or Canada"
    leaves a choice; "the US and Canada" may need both."""
    text = US_AND_CANADA_RE.sub(
        lambda m: m.group() if re.search(r"(?i)\band\b(?!/or)|&|as\s+well\s+as", m.group()) else " ",
        posting_text(description),
    )
    return any(not _NOT_NEEDED_RE.match(text, m.end()) for m in _US_WORK_RE.finditer(text))


def review_hold_reason(job: dict) -> str | None:
    """Why a new posting must be checked by a person before it is saved, or
    None. An empty description is handled by ``insert_completeness_issues``."""
    if not is_usable_description(job.get("description")):
        return None
    if len(posting_text(job.get("description"))) < MIN_POSTING_CHARS:
        return HOLD_THIN_POSTING
    if is_cut_off(job.get("description")):
        if (job.get("extra") or {}).get("behind_human_check"):
            return HOLD_BEHIND_HUMAN_CHECK
        return HOLD_CUT_OFF_POSTING
    if (job.get("extra") or {}).get("open_to_canada") is False:
        return HOLD_NOT_SHOWN_OPEN_TO_CANADA
    if needs_us_work_authorization(job.get("description")):
        return HOLD_US_WORK_AUTHORIZATION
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
    """Keep existing title/description when the scrape produced empty, cut-off or
    placeholder values.

    Prevents ``SHOULD_OVERRIDE_EXISTING`` from wiping good DB content after a
    partial selector break.
    """
    scraped, existing = row.get("description"), existing_data.get("description")
    if is_usable_description(existing) and (
        not is_usable_description(scraped) or (is_cut_off(scraped) and not is_cut_off(existing))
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
