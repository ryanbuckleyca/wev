"""Which two skills appear in the same posting more often than chance.

For skills A and B, across N postings:

    count     postings that ask for both
    expected  postings that would ask for both if A and B were unrelated:
              P(A) × P(B) × N = (postings with A × postings with B) / N
    lift      count / expected. 1.0 is what chance alone produces; 2.0 means
              the pair turns up twice as often as chance would explain.

Lift says how strong a connection is but not whether it could be a fluke, so
each pair also gets a chi-square test (measures/chi_square.py) on the table

                 has B        no B
    has A        both         A not B
    no A         B not A      neither

The test is only run when all four cells hold at least 5 postings, the usual
rule for the test's approximation to hold; other pairs keep p = 1.0, i.e.
"not shown to be significant".
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from itertools import combinations

import numpy as np
import pandas as pd

from measures import chi_square

MIN_CELL_FOR_TEST = 5


def pair_table(
    skill_lists: Iterable[list[str]], skill_freq: Counter, n_jobs: int
) -> pd.DataFrame:
    """Every pair of skills seen together, with count, expected, lift and p_value.

    Sorted by count, then lift, highest first.
    """
    pair_counts: Counter = Counter()
    for skills in skill_lists:
        if len(skills) < 2:
            continue
        pair_counts.update(combinations(skills, 2))

    rows = []
    for (a, b), count in pair_counts.items():
        expected = (skill_freq[a] * skill_freq[b]) / n_jobs
        lift = count / expected if expected > 0 else 0

        both = count
        a_not_b = skill_freq[a] - both
        b_not_a = skill_freq[b] - both
        neither = n_jobs - (both + a_not_b + b_not_a)

        p_value = 1.0
        if all(x >= MIN_CELL_FOR_TEST for x in [both, a_not_b, b_not_a, neither]):
            contingency = np.array([[both, a_not_b], [b_not_a, neither]])
            try:
                p_value = chi_square.p_value(contingency)
            except ValueError:  # a zero expected frequency: no test possible
                p_value = 1.0

        rows.append(
            {
                "skill_a": a,
                "skill_b": b,
                "count": count,
                "expected": expected,
                "lift": lift,
                "p_value": p_value,
            }
        )

    return (
        pd.DataFrame(rows)
        .sort_values(["count", "lift"], ascending=False)
        .reset_index(drop=True)
    )


def significant_pairs(
    pairs: pd.DataFrame, min_count: int, alpha: float
) -> pd.DataFrame:
    """Pairs seen in at least `min_count` postings with p below `alpha`."""
    return pairs[(pairs["count"] >= min_count) & (pairs["p_value"] < alpha)]
