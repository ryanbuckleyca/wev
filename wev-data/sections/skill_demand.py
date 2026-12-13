"""Part 2: skill demand - how many postings ask for each skill."""

from __future__ import annotations

from collections import Counter

import pandas as pd

from dataset import Dataset
from measures.skill_counts import count_skills
from naming import SkillNamer
from skill_canon import embed_phrases
from skill_labels import BRAND, MERGED, SEPARATE, TRANSLATED, BilingualLabels


def run(data: Dataset, namer: SkillNamer) -> Counter:
    """Prints Part 2; returns postings per skill across all SSE postings."""
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs
    canonicalizer = data.canonicalizer

    print("\n\n" + "=" * 80)
    print("PART 2: SKILL DEMAND - WHAT EMPLOYERS ARE LOOKING FOR")
    print("=" * 80)
    print("""
Now that each skill is counted once, which skills appear most often?

Every skill is shown with an English and a French name, because this is a
bilingual labour market and a reader should not have to work in only one of
the two languages. Where those names came from matters, so each one is
marked:

  • no mark   an employer wrote this wording, and its postings are counted
              in this row
  • (n) after the other-language name
              that wording exists in the data but as its own skill, so its
              n postings are counted on a separate row, not in this one
  • *         nobody wrote this wording. We supplied it so the row can be
              read in both languages, and its count is 0 because it is not
              evidence of anything. The asterisk is the linguistics
              convention for a form that was never actually attested.
  • product name
              a tool like Outlook or Canva, which keeps the same name in both
              languages and is not translated

HOW TO READ THIS:
  • "Jobs" column = number of postings that mentioned this skill
  • "Pct" column = percentage of ALL jobs that want this skill

WHAT THE PERCENTAGES MEAN:
  • 40%+ = Nearly universal skill (most jobs want it)
  • 20-40% = Very common skill (many jobs want it)
  • 10-20% = Common skill (substantial demand)
  • 5-10% = Specialized but significant
  • Under 5% = Niche or emerging skill

Think of these as your "market signals" - if you're building skills,
start with the most common ones in your area of interest.
""")

    skill_freq = count_skills(jobs_with_orgs["skills"])
    unique_skills = sorted(skill_freq)

    # Resolve an English and a French name for each skill, recording for each one
    # whether an employer wrote it or we supplied it.
    bilingual = BilingualLabels(
        canonicalizer,
        embed_phrases(canonicalizer.phrases, verbose=False),
        skill_freq,
    )

    TOP_N = 40
    top_skills = pd.DataFrame(
        skill_freq.most_common(TOP_N), columns=["skill", "jobs"]
    ).assign(pct=lambda d: (100 * d["jobs"] / n_jobs).round(1))

    def _label_cell(skill, language):
        """Render one language's name for a skill, with its provenance marker."""
        entry = bilingual.labels(skill)[language]
        if entry["source"] == BRAND:
            return f"{entry['text']} (product name)"
        if entry["text"] is None:
            return "-"
        if entry["source"] == TRANSLATED:
            return f"{entry['text']}*"
        if entry["source"] == SEPARATE:
            return f"{entry['text']} ({entry['count']} sep.)"
        return entry["text"]

    print(f"\nTotal unique skills identified: {len(unique_skills):,}")
    print(f"\nTop {TOP_N} Most In-Demand Skills")
    print("-" * 80)
    bilingual_table = pd.DataFrame(
        {
            "english": [_label_cell(s, "en") for s in top_skills["skill"]],
            "french": [_label_cell(s, "fr") for s in top_skills["skill"]],
            "jobs": top_skills["jobs"],
            "pct": top_skills["pct"],
        }
    )
    print(bilingual_table.to_string(index=False))
    print()
    print("  * = wording supplied by us, never written by an employer (0 postings)")
    print("  (n sep.) = that wording exists in the data as its own skill with n")
    print("             postings, counted on its own row rather than in this one")

    label_sources = bilingual.source_counts(top_skills["skill"])
    print(f"\nWhere the {2 * TOP_N} names above came from:")
    print(f"  written by employers and counted here: {label_sources.get(MERGED, 0)}")
    print(
        f"  written by employers but counted on another row: {label_sources.get(SEPARATE, 0)}"
    )
    print(f"  supplied by us, marked *: {label_sources.get(TRANSLATED, 0)}")
    print(f"  product names left untranslated: {label_sources.get(BRAND, 0)}")

    split_rows = [
        s
        for s in top_skills["skill"]
        if any(bilingual.labels(s)[lang]["source"] == SEPARATE for lang in ("en", "fr"))
    ]
    if split_rows:
        print(
            f"\n{len(split_rows)} of the top {TOP_N} have a likely equivalent counted separately."
        )
        print("Those skills are more in demand than their row suggests; the two")
        print("counts have to be read together.")

    # Identify most common skill for context
    most_common_skill, most_common_count = skill_freq.most_common(1)[0]
    print(
        f"\nThe most frequently requested skill is '{namer.label(most_common_skill)}',"
    )
    print(
        f"appearing in {most_common_count} jobs ({100 * most_common_count / n_jobs:.1f}% of postings)."
    )

    for skill in top_skills["skill"]:
        namer.mention(skill)
    namer.print_wording_notes()

    return skill_freq
