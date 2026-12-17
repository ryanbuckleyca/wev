"""Part 3: skill combinations - which two skills go together (lift)."""

from __future__ import annotations

from collections import Counter

from dataset import Dataset
from measures import pair_lift
from naming import SkillNamer
from settings import MIN_COOCCUR_COUNT, SIGNIFICANCE_LEVEL


def run(data: Dataset, namer: SkillNamer, skill_freq: Counter) -> None:
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs

    print("\n\n" + "=" * 80)
    print("PART 3: SKILL COMBINATIONS - WHAT GOES TOGETHER")
    print("=" * 80)
    print("""
Skills rarely work alone. Most jobs need multiple skills working together.
Understanding which skills appear in the SAME job posting tells us about
natural skill combinations.

The skills paired up here are the merged ones from Part 1, not raw phrases.
That matters for this section in particular: without the merge, "excel" and
"spreadsheets" would have looked like two skills that go together, when they
are one skill written twice.

EXAMPLE: If "project management" and "budgeting" appear together often,
that suggests employers want these as a package. If you have one, learning
the other makes you more competitive.

HOW WE MEASURE CONNECTIONS:
We use a measure called "lift" (think of it as "connection strength"):

  • Lift = How often two skills appear together ÷ How often we'd expect by random chance
  • Lift = 1.0 means "appearing together at random rates" (no special connection)
  • Lift = 2.0 means "appearing together TWICE as often as random" (strong connection)
  • Lift = 3.0 means "appearing together THREE times as often" (very strong connection)

WHY THIS MATTERS:
High lift scores reveal skill combinations employers specifically look for.
If two skills have high lift, having both makes you much more valuable than
having just one.

STATISTICAL NOTE: We only show pairs that appear in 5+ jobs AND pass a
statistical test (p < 0.05), which means we're confident the pattern is real,
not just random chance. "Expected" column shows what we'd see if skills
appeared randomly - compare to actual "count" to see the difference.

Pairs are the warm-up. Part 4 looks for the larger groups of skills that
employers ask for all at once.
""")

    cooccur = pair_lift.pair_table(jobs_with_orgs["skills"], skill_freq, n_jobs)

    print(f"\nTotal unique skill pairs found: {len(cooccur):,}")

    # Filter for statistically significant pairs
    significant_pairs = pair_lift.significant_pairs(
        cooccur, MIN_COOCCUR_COUNT, SIGNIFICANCE_LEVEL
    )

    print(
        f"Pairs that appear together frequently and reliably: {len(significant_pairs):,}"
    )
    print(
        "(These passed our quality tests: appear in 5+ jobs, statistically significant)"
    )
    print("\nTop 30 Skill Combinations")
    print("-" * 80)
    print("Reading this table:")
    print("  • Count = jobs where both skills appear")
    print("  • Expected = jobs we'd expect if random (baseline)")
    print("  • Lift = how much stronger than random (higher = stronger connection)")
    print()
    shown = significant_pairs.head(30)
    print(shown[["skill_a", "skill_b", "count", "expected", "lift"]].to_string(index=False))
    # A pair can name a skill outside Part 2's top list; record it for the notes.
    for a, b in zip(shown["skill_a"], shown["skill_b"], strict=True):
        namer.mention(a)
        namer.mention(b)

    namer.print_wording_notes(limit=12)
