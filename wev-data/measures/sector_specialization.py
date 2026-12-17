"""How specialized each sector's skill needs are.

Two numbers per sector:

    skill diversity   average number of skills per posting in the sector
    exclusivity       share of the sector's skills that are concentrated in
                      it: a skill counts as exclusive when at least 80% of all
                      the postings asking for it are in this sector

High exclusivity means the sector asks for skills that other sectors rarely
do. The 80% bar is a rule of thumb, not a statistically derived cutoff.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import pandas as pd

from measures.skill_counts import count_skills

EXCLUSIVE_SHARE = 0.8


@dataclass
class SectorProfile:
    sector: str
    avg_skills: float
    exclusivity_pct: float  # 0..100
    distinct_skills: int


def sector_profiles(
    jobs_with_sector: pd.DataFrame,
    sectors: list[str],
    skill_freq: Counter,
    min_jobs: int,
) -> list[SectorProfile]:
    """Profiles for `sectors` with at least `min_jobs` postings, most exclusive first."""
    profiles = []
    for sector in sectors:
        sector_jobs = jobs_with_sector[jobs_with_sector["sector_id"] == sector]
        if len(sector_jobs) < min_jobs:
            continue

        sector_skills = count_skills(sector_jobs["skills"])
        avg_skills = sector_jobs["skills"].apply(len).mean()

        exclusive = 0
        for skill, count in sector_skills.items():
            total = skill_freq[skill]
            if total > 0 and count / total >= EXCLUSIVE_SHARE:
                exclusive += 1
        exclusivity_pct = 100 * exclusive / len(sector_skills) if sector_skills else 0

        profiles.append(
            SectorProfile(sector, avg_skills, exclusivity_pct, len(sector_skills))
        )

    profiles.sort(key=lambda p: p.exclusivity_pct, reverse=True)
    return profiles
