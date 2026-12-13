"""Part 6: how organizational structure (governance) shapes skill needs."""

from __future__ import annotations

import pandas as pd

from dataset import Dataset
from governance_names import categories, category_name, subtype_name, subtypes_of
from measures.skill_counts import count_skills
from naming import SkillNamer
from sections.common import validate_sample_size
from settings import MIN_SAMPLE_SIZE


def run(data: Dataset, namer: SkillNamer) -> tuple[pd.DataFrame, int, pd.Series]:
    """Prints Part 6; returns (postings with a governance type, their number, postings per type)."""
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs

    print("\n\n" + "=" * 80)
    print("PART 6: HOW ORGANIZATIONAL STRUCTURE SHAPES SKILL NEEDS")
    print("=" * 80)
    print("""
Not all SSE organizations are structured the same way. Their GOVERNANCE MODEL
(who owns them and who holds democratic control) falls into five categories,
as defined in the project's governance taxonomy (shared/taxonomy/governance.json):
""")
    for code in categories():
        print(f"  • {category_name(code)}")
        print(f"    Includes: {', '.join(subtypes_of(code))}")
    print("""
INTERESTING QUESTION:
Does how an organization is structured affect what skills it needs?
For example, do worker cooperatives (where workers are also owners) look for
different skills than traditional charities?

This matters because it reveals whether governance is just a legal detail or
actually shapes the nature of work itself.
""")

    jobs_with_gov = jobs_with_orgs[jobs_with_orgs["governance_category"].notna()].copy()
    n_jobs_with_gov = len(jobs_with_gov)

    print(
        f"\nJobs with governance information: {n_jobs_with_gov:,} ({100 * n_jobs_with_gov / n_jobs:.1f}%)"
    )

    # Counted before the size check so later sections can always read it.
    gov_counts = jobs_with_gov["governance_category"].value_counts()

    if n_jobs_with_gov >= MIN_SAMPLE_SIZE:
        validate_sample_size(n_jobs_with_gov, "governance analysis")

        print("\nJobs by Governance Category")
        print("-" * 80)
        for gov, count in gov_counts.items():
            pct = 100 * count / n_jobs_with_gov
            print(f"  {category_name(str(gov))}: {count} jobs ({pct:.1f}%)")

        # Top skills per governance type
        print("\n\nTop 5 Skills by Governance Type")
        print("-" * 80)
        for gov in sorted(gov_counts.index):
            if gov == "EXCLUDED":
                continue
            gov_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == gov]
            gov_skills = count_skills(gov_jobs["skills"])

            print(f"\n{category_name(gov)} ({len(gov_jobs)} jobs)")
            if len(gov_jobs) < MIN_SAMPLE_SIZE:
                print(
                    f"  Too few postings to describe a skill profile (need {MIN_SAMPLE_SIZE})."
                )
                continue
            for skill, count in gov_skills.most_common(5):
                pct = 100 * count / len(gov_jobs)
                print(f"  • {namer.label(skill)}: {count} jobs ({pct:.1f}%)")

        comparable = sum(1 for n in gov_counts if n >= MIN_SAMPLE_SIZE)
        print(
            f"\nNo governance × skill heatmap: {comparable} governance "
            f"{'category is' if comparable == 1 else 'categories are'} large enough "
            f"to compare. A heatmap of the rest would be noise."
        )

    # Governance subtype analysis
    print("\n\nGovernance Subtypes (detailed breakdown)")
    print("-" * 80)
    jobs_with_subtype = jobs_with_orgs[
        jobs_with_orgs["governance_subtype"].notna()
    ].copy()
    if len(jobs_with_subtype) > 0:
        subtype_counts = jobs_with_subtype["governance_subtype"].value_counts()
        print(f"\nTotal subtypes represented: {len(subtype_counts)}")
        print("\nTop subtypes by job volume:")
        for subtype, count in subtype_counts.head(10).items():
            pct = 100 * count / len(jobs_with_subtype)
            print(f"  {subtype_name(str(subtype))}: {count} jobs ({pct:.1f}%)")

    namer.print_wording_notes(limit=12)

    return jobs_with_gov, n_jobs_with_gov, gov_counts
