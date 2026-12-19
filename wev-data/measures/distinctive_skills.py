"""Skills that are more common in one group of postings than in another.

Used in the report to compare cooperatives with non-profits and social
enterprises (Part 7).
For each skill seen at least `min_count` times in group A:

    share in A = postings in A asking for it / postings in A
    share in B = postings in B asking for it / postings in B

A big difference in shares could still be chance when the groups are small,
so each skill also gets a chi-square test (measures/chi_square.py) on

                 has skill    doesn't
    group A      has_a        n_a - has_a
    group B      has_b        n_b - has_b

A skill is reported only when the difference is both large enough to matter
(the gap rule below) and significant (p below alpha). Skills whose
table cannot be tested are left out.

Testing hundreds of skills at once means some "significant" results will be
false alarms; the report says so where it shows these.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from measures import chi_square


@dataclass
class SkillContrast:
    skill: str
    share_a: float  # 0..1
    share_b: float  # 0..1
    count_a: int  # postings in group A asking for the skill
    p_value: float


def contrasts(
    a_counts: Counter, n_a: int, b_counts: Counter, n_b: int, min_count: int
) -> list[SkillContrast]:
    """Share in A vs share in B, with p-value, for every testable skill common enough in A."""
    found = []
    for skill in a_counts:
        if a_counts[skill] < min_count:
            continue
        has_a = a_counts[skill]
        has_b = b_counts.get(skill, 0)
        try:
            p = chi_square.p_value(
                np.array([[has_a, n_a - has_a], [has_b, n_b - has_b]])
            )
        except ValueError:  # zero expected frequency: no test possible
            continue
        found.append(SkillContrast(skill, has_a / n_a, has_b / n_b, has_a, p))
    return found


def by_gap(
    found: list[SkillContrast], min_gap: float, alpha: float
) -> list[SkillContrast]:
    """Skills whose share in A beats B by more than `min_gap` (0.15 = 15 points), biggest gap first."""
    kept = [c for c in found if c.share_a > c.share_b + min_gap and c.p_value < alpha]
    kept.sort(key=lambda c: c.share_a - c.share_b, reverse=True)
    return kept
