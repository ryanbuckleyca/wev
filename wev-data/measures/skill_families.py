"""Skill families: groups of skills that postings ask for together.

Each posting is treated as a basket of skills. Frequent pattern mining
(fpgrowth.py, the FP-Growth algorithm) counts how many baskets hold every
skill of each possible group and keeps the groups that reach a minimum count,
the "support".

Only "closed" groups are reported: a group is dropped when a bigger group
containing it has exactly the same support, because then every posting asking
for the smaller group asks for the bigger one too, and the bigger one says
more. A group is "maximal" when no bigger group clears the support bar at all.

A family's lift compares its support with what chance would give if its skills
were unrelated:

    expected = N × P(skill 1) × P(skill 2) × ... × P(skill k)
    lift     = support / expected

Big groups reach very high lift, because each extra skill makes an accidental
match less likely.
"""

from __future__ import annotations

from collections import Counter

import fpgrowth


def min_support_count(n_jobs: int, min_share: float, floor: int) -> int:
    """Postings a group must appear in: `min_share` of all postings, at least `floor`."""
    return max(floor, int(round(min_share * n_jobs)))


def pattern_lift(items, support: int, skill_freq: Counter, n_jobs: int) -> float:
    """How much more often a group appears than if its skills were unrelated."""
    expected = float(n_jobs)
    for skill in items:
        expected *= skill_freq[skill] / n_jobs
    return support / expected if expected > 0 else 0.0


def find_families(
    skill_lists: list[list[str]],
    skill_freq: Counter,
    n_jobs: int,
    min_count: int,
    max_len: int,
) -> list[dict]:
    """Closed skill groups of 2+ skills seen in at least `min_count` postings.

    Each family: family_id (0 = highest support), skills (most common first),
    support, lift, is_maximal. Sorted by support, highest first.
    """
    all_patterns = fpgrowth.frequent_itemsets(skill_lists, min_count, max_len=max_len)
    closed = {
        items: count
        for items, count in fpgrowth.closed_itemsets(all_patterns).items()
        if len(items) >= 2
    }
    maximal = {
        items: count
        for items, count in fpgrowth.maximal_itemsets(all_patterns).items()
        if len(items) >= 2
    }
    return [
        {
            "family_id": index,
            "skills": sorted(items, key=lambda s: (-skill_freq[s], s)),
            "support": support,
            "lift": pattern_lift(items, support, skill_freq, n_jobs),
            "is_maximal": items in maximal,
        }
        for index, (items, support) in enumerate(
            sorted(closed.items(), key=lambda kv: (-kv[1], sorted(kv[0])))
        )
    ]
