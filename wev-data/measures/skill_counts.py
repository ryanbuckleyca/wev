"""How many postings ask for each skill.

Every posting carries a list of merged skills (see skill_canon.py), each
listed once, so a skill's count is the number of postings that ask for it,
never the number of times it was written. Its share is that count divided by
the number of postings in the group being described.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable


def count_skills(skill_lists: Iterable[list[str]]) -> Counter:
    """Postings per skill, for any group of postings (all, one sector, ...)."""
    return Counter(skill for skills in skill_lists for skill in skills)
