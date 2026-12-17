"""How often a group of postings asks for a whole skill family.

A posting "has" a family only when it asks for every skill in it, so the share
is postings with all of the family's skills / postings in the group. Shares
are small by nature (a family of four skills is a demanding filter), so the
report compares groups against each other and against the share across all
SSE postings (the baseline = family support / all postings), not against 100%.
"""

from __future__ import annotations

from collections.abc import Iterable


def postings_with_family(
    skill_lists: Iterable[list[str]], family_skills: set[str]
) -> int:
    """Number of postings that ask for every skill in `family_skills`."""
    return sum(1 for skills in skill_lists if family_skills <= set(skills))


def compared_to_baseline(pct: float, baseline: float) -> str:
    """How a group's share sits against the all-postings share, as a short marker."""
    if pct > 2 * baseline:
        return " ← well above average"
    if pct > baseline:
        return " ← above average"
    if pct == 0:
        return " (never)"
    return ""
