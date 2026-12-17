"""Part 7: surprising patterns - comparisons only visible across many postings.

1. cooperatives vs non-profits      measures/distinctive_skills.py
2. specialist vs generalist sectors measures/sector_specialization.py
3. skill families by governance    measures/family_by_group.py
"""

from __future__ import annotations

from collections import Counter

import pandas as pd

from dataset import Dataset
from governance_names import category_name
from measures import distinctive_skills, family_by_group
from measures.sector_specialization import sector_profiles
from sector_names import is_small, sector_name
from measures.skill_counts import count_skills
from naming import SkillNamer
from settings import MIN_SAMPLE_SIZE, SIGNIFICANCE_LEVEL


def run(
    data: Dataset,
    namer: SkillNamer,
    skill_freq: Counter,
    families: list[dict],
    jobs_with_sector: pd.DataFrame,
    n_jobs_with_sector: int,
    sector_counts: pd.Series,
    jobs_with_gov: pd.DataFrame,
    n_jobs_with_gov: int,
    gov_counts: pd.Series,
) -> None:
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs

    print("\n\n" + "=" * 80)
    print("PART 7: SURPRISING PATTERNS IN THE DATA")
    print("=" * 80)
    print("""
Now for the interesting part: patterns that you wouldn't know without
analyzing the data systematically.

These aren't just "most common" lists. They're insights that emerge when
we look at relationships, compare groups, and apply statistical methods
to lots of job postings at once.

Think of this as "What would I miss if I only read 10-20 job postings by hand?"
""")

    # Insight 1: Governance model skill differences
    print("\n\n1. DOES GOVERNANCE STRUCTURE ACTUALLY MATTER?")
    print("-" * 80)
    print("""
We're comparing Democratic Member-Owned Cooperatives with Participatory
Non-Profits & Social Enterprises to see if organizational structure
correlates with different skill needs.

WHAT WE'RE LOOKING FOR:
Skills that are significantly MORE common in one type versus the other.

THE METHOD:
  • Calculate how often each skill appears in each governance type (as %)
  • Use statistical tests (chi-square) to verify differences aren't random
  • Only show differences that are both large (15+ percentage points) AND
    statistically significant (p < 0.05)

WHAT "P < 0.05" MEANS:
There's less than a 5% chance this pattern happened randomly. In other words,
we're at least 95% confident the difference is real.

IMPORTANT CAVEAT:
We're comparing many skills at once ("multiple comparisons"). This increases
the chance that some "significant" findings are false alarms. Treat these as
exploratory findings that suggest hypotheses, not proven facts.

WHAT THIS CAN'T TELL US:
Whether governance CAUSES these differences. Maybe cooperatives are in different
sectors than nonprofits, or different sizes, or in different regions - and THAT'S
what drives skill differences. This analysis finds correlations, not causes.
""")

    if (
        n_jobs_with_gov >= MIN_SAMPLE_SIZE
        and "GOV_1" in gov_counts.index
        and "GOV_4" in gov_counts.index
    ):
        gov1_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == "GOV_1"]
        gov4_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == "GOV_4"]

        if len(gov1_jobs) >= MIN_SAMPLE_SIZE and len(gov4_jobs) >= MIN_SAMPLE_SIZE:
            gov1_skills = count_skills(gov1_jobs["skills"])
            gov4_skills = count_skills(gov4_jobs["skills"])

            # Skills significantly more common in GOV_1 (cooperatives): 15+ points, p < alpha
            gov1_distinctive = distinctive_skills.by_gap(
                distinctive_skills.contrasts(
                    gov1_skills,
                    len(gov1_jobs),
                    gov4_skills,
                    len(gov4_jobs),
                    min_count=3,
                ),
                min_gap=0.15,
                alpha=SIGNIFICANCE_LEVEL,
            )

            print(
                f"\nSkills more common in {category_name('GOV_1')} (n={len(gov1_jobs)} jobs)"
            )
            print(f"compared to {category_name('GOV_4')} (n={len(gov4_jobs)} jobs):")
            print("-" * 80)
            print(
                "Reading this: '35.0% vs 15.0%' means 35% of cooperative jobs want this skill,"
            )
            print("but only 15% of nonprofit jobs do - a 20 percentage point gap.")
            print()
            if gov1_distinctive:
                for found in gov1_distinctive[:10]:
                    skill, pct1, pct4, p_val = (
                        found.skill,
                        found.share_a,
                        found.share_b,
                        found.p_value,
                    )
                    gap = (pct1 - pct4) * 100
                    print(
                        f"  {namer.label(skill)}: {pct1 * 100:.1f}% vs {pct4 * 100:.1f}% (p={p_val:.3f}, gap={gap:.1f}pp)"
                    )
            else:
                print("  No statistically significant differences found.")
                print(
                    "  (This could mean both types need similar skills, or we need more data)"
                )

            # Skills significantly more common in GOV_4 (nonprofits)
            gov4_distinctive = distinctive_skills.by_gap(
                distinctive_skills.contrasts(
                    gov4_skills,
                    len(gov4_jobs),
                    gov1_skills,
                    len(gov1_jobs),
                    min_count=3,
                ),
                min_gap=0.15,
                alpha=SIGNIFICANCE_LEVEL,
            )

            print(f"\nSkills more common in {category_name('GOV_4')}")
            print(f"compared to {category_name('GOV_1')}:")
            print("-" * 80)
            if gov4_distinctive:
                for found in gov4_distinctive[:10]:
                    skill, pct4, pct1, p_val = (
                        found.skill,
                        found.share_a,
                        found.share_b,
                        found.p_value,
                    )
                    gap = (pct4 - pct1) * 100
                    print(
                        f"  {namer.label(skill)}: {pct4 * 100:.1f}% vs {pct1 * 100:.1f}% (p={p_val:.3f}, gap={gap:.1f}pp)"
                    )
            else:
                print("  No statistically significant differences found.")
        else:
            print("\nInsufficient sample size for one or both governance types.")
            print(
                f"{category_name('GOV_1')}: {len(gov1_jobs)}, "
                f"{category_name('GOV_4')}: {len(gov4_jobs)} (need {MIN_SAMPLE_SIZE} each)"
            )
    else:
        print(f"\nInsufficient data for governance comparison (n={n_jobs_with_gov}).")

    # Insight 2: Sector specialization
    print("\n\n2. SPECIALIST SECTORS VS. GENERALIST SECTORS")
    print("-" * 80)
    print("""
Some sectors need very specialized skills (think: healthcare with medical skills).
Others hire more for skills found across many sectors (office software,
project management, budgeting).

This matters for career planning:
  • Specialist sectors: Need specific training, but once you have it, strong fit
  • Generalist sectors: Easier to enter, skills transfer more broadly

HOW WE MEASURE:
  1. SKILL DIVERSITY: Average number of skills per job
     - More skills = jobs require broader skill sets
     - Fewer skills = more focused roles

  2. SKILL EXCLUSIVITY: % of skills that are sector-specific (80%+ in one sector)
     - High exclusivity = sector has unique skills not used elsewhere
     - Low exclusivity = sector uses common skills

INTERPRETING THE PATTERNS:
  • High diversity + high exclusivity = Very specialized sector
    (many skills needed, most are unique to this sector)

  • Low diversity + low exclusivity = Very generalist sector
    (fewer skills needed, most are common everywhere)

  • High diversity + low exclusivity = Complex generalist sector
    (many skills needed, but they're transferable)

NOTE: The 80% threshold is a practical rule of thumb. A skill appearing in
80%+ of one sector and only 20% elsewhere is clearly sector-specific.

Every sector is listed; those with fewer than 30 jobs are marked small sample,
since a few postings make these measures unreliable.
""")

    if n_jobs_with_sector >= MIN_SAMPLE_SIZE:
        profiles = sector_profiles(
            jobs_with_sector,
            list(sector_counts.index),
            skill_freq,
            1,
        )

        print("\nSector Specialization Metrics (every sector)")
        print("-" * 80)
        print(
            f"{'Sector':<40} {'Avg Skills/Job':<15} {'% Exclusive':<15} {'Total Skills'}"
        )
        print("-" * 80)
        if profiles:
            for profile in profiles:
                sector, avg_skills = profile.sector, profile.avg_skills
                exclusivity, total_skills = (
                    profile.exclusivity_pct,
                    profile.distinct_skills,
                )
                name = str(sector_name(sector))
                # Cut first, then mark, so a long small-sector name keeps its *.
                sector_short = name[:36] if len(name) > 36 else name
                if is_small(int(sector_counts[sector])):
                    sector_short += " *"
                print(
                    f"{sector_short:<40} {avg_skills:<15.1f} {exclusivity:<15.1f} {total_skills}"
                )
            print(f"* small sample: fewer than {MIN_SAMPLE_SIZE} postings.")
        else:
            print("No sectors to profile.")
    else:
        print(
            f"\nInsufficient data for sector specialization analysis (n={n_jobs_with_sector})."
        )

    # Insight 3: Skill family distribution across governance
    print("\n\n3. WHICH GOVERNANCE TYPES ASK FOR WHICH SKILL FAMILIES")
    print("-" * 80)
    print("""
Remember the skill families from Part 4? Now we can see whether different
types of organizations ask for different ones.

EXAMPLE: Maybe cooperatives lean on one family (participatory decision-making
skills?) while nonprofits lean on another (fundraising and grant writing?).

This is exploratory - we're looking for patterns that might suggest how
organizational structure relates to the type of work being done.

HOW TO READ THIS:
"Democratic Member-Owned Cooperatives: 4.5%" means 4.5% of cooperative postings ask for every skill in that
family. These percentages are small by nature: a family of four skills is a
demanding filter, so compare governance types against each other rather than
against 100%.
""")

    if n_jobs_with_gov >= MIN_SAMPLE_SIZE and families:
        comparable_govs = [
            gov
            for gov in sorted(gov_counts.index)
            if gov != "EXCLUDED" and gov_counts[gov] >= MIN_SAMPLE_SIZE
        ]
        skipped_govs = [
            gov
            for gov in sorted(gov_counts.index)
            if gov != "EXCLUDED" and gov_counts[gov] < MIN_SAMPLE_SIZE
        ]

        print("\nHow Different Governance Types Use Skill Families")
        print("-" * 80)
        print("Showing % of jobs in each governance type that ask for the whole family")
        if skipped_govs:
            thin = ", ".join(
                f"{category_name(gov)} ({gov_counts[gov]} jobs)" for gov in skipped_govs
            )
            print(f"Left out, too few postings to compare: {thin}")

        if len(comparable_govs) < 2:
            print()
            print(
                "Only one governance type has enough postings to measure, so there is"
            )
            print(
                "nothing to compare it against. This section becomes useful once more"
            )
            print("cooperatives and social enterprises are classified in the database.")
        else:
            print()
            for family in families[:5]:
                family_skills = set(family["skills"])
                label = " + ".join(namer.label(s) for s in family["skills"])

                print(f"\n{label} (Family #{family['family_id'] + 1})")

                # Flag types that use the family far more or less than the SSE average
                baseline = 100 * family["support"] / n_jobs
                for gov in comparable_govs:
                    gov_jobs_filtered = jobs_with_orgs[
                        jobs_with_orgs["governance_category"] == gov
                    ]
                    jobs_with_family = family_by_group.postings_with_family(
                        gov_jobs_filtered["skills"], family_skills
                    )
                    pct = 100 * jobs_with_family / len(gov_jobs_filtered)
                    marker = family_by_group.compared_to_baseline(pct, baseline)
                    print(
                        f"  {category_name(gov)}: {pct:.1f}% ({jobs_with_family}/{len(gov_jobs_filtered)} jobs){marker}"
                    )

    namer.print_wording_notes(limit=12)
