"""Skills as stored in jobs.skills_raw: a label, the posting's words, and a check.

Each item is ``{"label": ..., "quote": ..., "verified": ...}``. The label is
the skill's name, made from the posting's own words; the quote is the words it
came from; ``verified`` says whether that quote was found in the posting. A
skill whose quote is not found is kept but flagged, and listed for a person to
check after the run (``scripts/apply_skill_review.py``).

Jobs extracted before quotes were kept hold ``{"label", "quote": None,
"verified": False}``; older code paths may still hand over plain strings.
Everything that reads skills goes through ``skill_entries`` or
``skill_labels`` so both shapes work.
"""

from __future__ import annotations

import re

from utils.org_values import normalize_for_match


def quote_in_posting(quote: str | None, description: str | None) -> bool:
    """True when the quote appears in the posting, as whole words.

    Case, accents, curly quotes and punctuation are ignored, as for employers'
    published values, so a quote the model re-typed with straight quotes still
    matches, but a paraphrase or a translation does not.
    """
    needle = normalize_for_match(quote or "")
    if not needle:
        return False
    # Whole words, but an apostrophe counts as a break: "alphabétisation"
    # is found in "d'alphabétisation".
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", normalize_for_match(description or "")) is not None


def skill_entries(raw) -> list[dict]:
    """The stored or returned skills as ``{label, quote, verified}`` dicts.

    Accepts the new objects, the model's ``{label, quote}`` answers and plain
    strings; blank labels are dropped, and so is a repeated label.
    """
    if not isinstance(raw, list):
        return []
    entries: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            label = str(item.get("label") or item.get("skill") or "").strip()
            quote = str(item.get("quote") or "").strip() or None
            verified = bool(item.get("verified"))
        else:
            label, quote, verified = str(item or "").strip(), None, False
        key = " ".join(label.split()).casefold()
        if not label or key in seen:
            continue
        seen.add(key)
        entries.append({"label": label, "quote": quote, "verified": verified})
    return entries


def skill_labels(raw) -> list[str]:
    """Just the skill names, in order."""
    return [entry["label"] for entry in skill_entries(raw)]


def checked_skills(raw, description: str | None) -> list[dict]:
    """The model's skills with ``verified`` set from the posting text."""
    return [
        {**entry, "verified": quote_in_posting(entry["quote"], description)}
        for entry in skill_entries(raw)
    ]
