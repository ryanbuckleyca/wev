"""Part 5: how different sectors need different skills."""

from __future__ import annotations

import pandas as pd

from dataset import Dataset
from measures.skill_counts import count_skills
from naming import SkillNamer
from sections import sector_heatmap
from sections.common import validate_sample_size
from settings import MIN_SAMPLE_SIZE


def run(data: Dataset, namer: SkillNamer) -> tuple[pd.DataFrame, int, pd.Series]:
    """Prints Part 5; returns (postings with a sector, their number, postings per sector)."""
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs

    print("\n\n" + "=" * 80)
    print("PART 5: HOW DIFFERENT SECTORS NEED DIFFERENT SKILLS")
    print("=" * 80)
    print("""
The SSE isn't one labour market - it's many. Organizations work in different
sectors (healthcare, arts, housing, environment, etc.), and each has its own
skill needs.

WHY THIS MATTERS:
  • Job seekers: See which sectors value skills you have (or want to build)
  • Sector switchers: Understand what new skills you'd need
  • Employers: Benchmark your skill needs against your sector
  • Training providers: See actual demand by sector

We analyze which skills are most wanted within each sector, revealing both
sector-specific needs and cross-sector patterns.
""")

    jobs_with_sector = jobs_with_orgs[jobs_with_orgs["sector_id"].notna()].copy()
    n_jobs_with_sector = len(jobs_with_sector)

    print(
        f"\nJobs with sector information: {n_jobs_with_sector:,} ({100 * n_jobs_with_sector / n_jobs:.1f}%)"
    )

    # Counted before the size check so later sections can always read it.
    sector_counts = jobs_with_sector["sector_id"].value_counts()

    if n_jobs_with_sector >= MIN_SAMPLE_SIZE:
        validate_sample_size(n_jobs_with_sector, "sector analysis")
        print(f"Number of sectors represented: {len(sector_counts)}")

        print("\nTop 10 Sectors by Job Volume")
        print("-" * 80)
        for sector, count in sector_counts.head(10).items():
            pct = 100 * count / n_jobs_with_sector
            print(f"  {sector}: {count} jobs ({pct:.1f}%)")

        # Top skills per sector
        print("\n\nTop 5 Skills by Sector (for largest 5 sectors)")
        print("-" * 80)
        for sector in sector_counts.head(5).index:
            sector_jobs = jobs_with_sector[jobs_with_sector["sector_id"] == sector]
            sector_skills = count_skills(sector_jobs["skills"])

            print(f"\n{sector.upper().replace('-', ' ')} ({len(sector_jobs)} jobs)")
            for skill, count in sector_skills.most_common(5):
                pct = 100 * count / len(sector_jobs)
                print(f"  • {namer.label(skill)}: {count} jobs ({pct:.1f}%)")

        sector_heatmap.write(jobs_with_sector, sector_counts, namer)

    namer.print_wording_notes(limit=12)

    return jobs_with_sector, n_jobs_with_sector, sector_counts
