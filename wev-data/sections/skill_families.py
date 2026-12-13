"""Part 4: skill families - larger groups of skills asked for together."""

from __future__ import annotations

from collections import Counter

from dataset import Dataset
from measures import skill_families
from naming import SkillNamer
from settings import (
    MAX_PATTERN_LEN,
    MIN_COOCCUR_COUNT,
    MIN_PATTERN_SUPPORT,
    TOP_FAMILIES,
)


def run(
    data: Dataset, namer: SkillNamer, skill_freq: Counter
) -> tuple[list[dict], int]:
    """Prints Part 4; returns (families, minimum support count used)."""
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs

    print("\n\n" + "=" * 80)
    print("PART 4: SKILL FAMILIES - GROUPS EMPLOYERS ASK FOR TOGETHER")
    print("=" * 80)
    print(f"""
Pairs only tell us about two skills at a time. Real jobs ask for several
skills at once, so here we look for the whole groups.

WHAT WE'RE LOOKING FOR:
A "skill family" is a set of skills that shows up together in the same
posting often enough that it can't be coincidence. If a hardware store's
receipts keep showing windows, doors and ventilation on the same ticket,
that trio is a pattern worth knowing. Job postings work the same way.

HOW WE FIND THEM (frequent pattern mining):
1. Treat each job posting as a basket of skills. The skills in the basket
   are the merged ones from Part 1, so a posting asking for "spreadsheets"
   and one asking for "Microsoft Excel" both put Spreadsheets in the basket, and
   no family can be padded out with a second name for a skill already in it
2. Count how many baskets contain each possible combination of skills
3. Keep the combinations that appear in at least {100 * MIN_PATTERN_SUPPORT:.1f}% of postings

A family is NOT a set of words meaning the same thing. Every skill in a
family is a distinct skill with its own count elsewhere in this report, and
what the family tells you is that employers want them in the same person.

We let the data decide which groups exist. We never tell it how many
families to find, and we never force a skill into exactly one family -
a skill can belong to several, which is how skills actually work.

TWO WORDS YOU'LL SEE:
  • SUPPORT = how many postings contain the whole group.
    Support of 73 means 73 postings asked for every skill in that family.

  • LIFT = how much more often the group appears than it would if the
    skills were unrelated. Lift of 10 means the group turns up ten times
    more often than chance would produce. Big groups reach very high lift,
    because each extra skill makes a coincidence that much less likely.

WE REPORT "CLOSED" FAMILIES:
If every posting that wants spreadsheets and Word also wants Outlook, there is no
point reporting the pair separately - we report the full trio instead. That
keeps the list short and each family at its most complete.
""")

    min_pattern_count = skill_families.min_support_count(
        n_jobs, MIN_PATTERN_SUPPORT, MIN_COOCCUR_COUNT
    )
    families = skill_families.find_families(
        list(jobs_with_orgs["skills"]),
        skill_freq,
        n_jobs,
        min_pattern_count,
        MAX_PATTERN_LEN,
    )

    print(
        f"\nMinimum support used: {min_pattern_count} postings "
        f"({100 * min_pattern_count / n_jobs:.1f}% of {n_jobs:,})"
    )
    print(f"Skill groups meeting that bar: {len(families):,}")
    print(
        f"  Of those, groups of 3 or more skills: "
        f"{sum(1 for f in families if len(f['skills']) >= 3):,}"
    )
    print(
        f"  Largest group found: {max((len(f['skills']) for f in families), default=0)} skills"
    )

    if not families:
        print(
            "\nNo skill group clears the support threshold. Lower MIN_PATTERN_SUPPORT to see more."
        )

    print(f"\n\nThe Skill Families We Found (top {TOP_FAMILIES} by support)")
    print("-" * 80)
    print("Each line is a group of skills that postings ask for together.")
    print("Support = postings containing the whole group. Lift = vs. chance.\n")

    for family in families[:TOP_FAMILIES]:
        pct = 100 * family["support"] / n_jobs
        label = " + ".join(namer.label(s) for s in family["skills"])
        print(f"\nFamily #{family['family_id'] + 1}: {label}")
        print(f"  Skills in this family: {len(family['skills'])}")
        print(
            f"  Postings asking for all of them: {family['support']} ({pct:.1f}% of all jobs)"
        )
        print(f"  Lift: {family['lift']:.1f}x more common than chance")

        if pct > 3:
            print("  → This is a CORE skill family in the SSE")
        elif pct > 2:
            print("  → This is a COMMON skill family")
        elif pct > 1:
            print("  → This is a SPECIALIZED skill family")
        else:
            print("  → This is a NICHE skill family")

    print("\n\nThe Biggest Families (most skills asked for at once)")
    print("-" * 80)
    print("These are the longest skill lists that still appear together often.\n")
    by_size = sorted(families, key=lambda f: (-len(f["skills"]), -f["support"]))
    for family in by_size[:10]:
        pct = 100 * family["support"] / n_jobs
        label = " + ".join(namer.label(s) for s in family["skills"])
        print(
            f"  [{len(family['skills'])} skills, {family['support']} jobs, {pct:.1f}%] {label}"
        )

    print("\n\nThe Most Surprising Families (highest lift)")
    print("-" * 80)
    print("Groups that beat chance by the widest margin. Longer groups dominate here,")
    print("because every extra skill makes an accidental match less likely.\n")
    for family in sorted(families, key=lambda f: -f["lift"])[:10]:
        label = " + ".join(namer.label(s) for s in family["skills"])
        print(f"  [lift {family['lift']:,.0f}x, {family['support']} jobs] {label}")

    namer.print_wording_notes(limit=12)

    return families, min_pattern_count
