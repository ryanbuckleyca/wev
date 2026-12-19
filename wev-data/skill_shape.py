"""Skill names out of jobs.skills_raw, whichever shape it is stored in.

Since 2026-12-15 each item is {label, quote, verified}; earlier rows, backups
and older runs hold plain labels.
"""

from __future__ import annotations


def skill_items(raw) -> list:
    """Items for the scraper's grounded_skills.

    The v12 shape {"skill", "quote"} keeps its quote, so the strict check applies
    (the quote must be in the posting and the skill's words in the quote). The
    v6 shape {label, quote} names the skill in the posting's words, changed
    enough to make a skill name, so it goes as a plain name: production keeps
    it and flags a quote not found for review instead of dropping it.
    """
    if not isinstance(raw, list):
        return []
    items: list = []
    for item in raw:
        if isinstance(item, dict) and item.get("skill") and item.get("quote"):
            items.append({"skill": str(item["skill"]).strip(), "quote": item["quote"]})
        else:
            items.extend(skill_names([item]))
    return items


def skill_names(raw) -> list[str]:
    """The skill names alone."""
    if not isinstance(raw, list):
        return []
    labels = []
    for item in raw:
        label = item.get("label") or item.get("skill") if isinstance(item, dict) else item
        label = str(label or "").strip()
        if label:
            labels.append(label)
    return labels
