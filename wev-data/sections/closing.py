"""Report ending: key takeaways, methods, limitations."""

from __future__ import annotations

import pandas as pd

from dataset import Dataset, english_share_in_french
from governance_names import category_name
from settings import MAX_PATTERN_LEN, MIN_PATTERN_SUPPORT, MIN_SAMPLE_SIZE


def _governance_takeaway(gov_counts: pd.Series) -> str:
    """Takeaway 4, worded by how many governance types can be compared."""
    total = int(gov_counts.sum())
    comparable = [g for g, n in gov_counts.items() if n >= MIN_SAMPLE_SIZE]
    if total and len(comparable) >= 2:
        return (
            "4. GOVERNANCE TYPES CAN BE COMPARED, WITH CARE\n"
            f"   {len(comparable)} governance types have {MIN_SAMPLE_SIZE}+ postings, so Part 7\n"
            "   compares their skills. Read any difference there as a pattern to look\n"
            "   into, not proof that structure changes the work."
        )
    largest = category_name(str(gov_counts.idxmax())) if total else "one type"
    share = 100 * gov_counts.max() / total if total else 0
    return (
        "4. GOVERNANCE CAN'T BE COMPARED YET\n"
        f"   {share:.0f}% of postings come from one governance type:\n"
        f"   {largest}.\n"
        "   So this report cannot yet say whether how an organization is\n"
        "   structured changes the skills it needs. That needs more cooperatives\n"
        "   and social enterprises classified."
    )


def run(
    data: Dataset,
    cross_language_skills: list[str],
    min_pattern_count: int,
    gov_counts: pd.Series,
) -> None:
    n_jobs = data.n_jobs
    n_jobs_with_org = data.n_jobs_with_org
    raw_phrase_count = data.raw_phrase_count
    canonicalizer = data.canonicalizer

    print("\n\n" + "=" * 80)
    print("KEY TAKEAWAYS")
    print("=" * 80)
    print(f"""
After analyzing thousands of SSE job postings, here's what the data reveals:

1. TOOLS, FIELD METHODS AND RUNNING AN ORGANIZATION
   The most requested skills mix office and digital tools with methods
   specific to the work (in social services, for example) and with running
   an organization: planning, budgets, fundraising. General traits like
   communication or teamwork are not counted as skills here (see Part 1).

2. SKILLS COME IN PACKAGES
   Certain sets of skills keep turning up in the same postings. These
   families likely represent different types of work in the SSE - not
   categories we imposed, but combinations employers actually asked for.

3. SECTORS HAVE DISTINCT SKILL PROFILES
   Healthcare SSE doesn't look like arts & culture SSE. Some sectors are
   highly specialized (unique skills), others draw from a common pool.
   Choose your sector based on the skills you have or want to build.

{_governance_takeaway(gov_counts)}

5. LANGUAGE SHAPES WHAT THE DATA LOOKS LIKE
   This is a bilingual labour market, and employers describe the same skill
   differently in each language. We group those wordings where we can and
   say so when we have, but any skill marked EN or FR only may have a twin
   counted separately.

THE BIG PICTURE:
The SSE labour market isn't one thing - it's a diverse ecosystem. Understanding
where your skills fit (or what skills you need) requires looking at the
intersection of sector, governance type, and work mode. This data analysis
reveals those patterns so you can make informed decisions.
""")

    print("\n\n" + "=" * 80)
    print("ABOUT OUR METHODS (FOR THE CURIOUS)")
    print("=" * 80)
    print(f"""
This report uses data science and statistical methods to find patterns in
job postings. Here's how we did it, in plain language:

HOW WE COLLECTED DATA:
  • Analyzed {n_jobs:,} SSE job postings from Canadian organizations
  • {100 * n_jobs_with_org / n_jobs:.1f}% linked to organizational data (sector, governance type)
  • Used a minimum threshold of {MIN_SAMPLE_SIZE} jobs for most analyses (below that,
    patterns become unreliable)

HOW WE DECIDED WHAT COUNTS AS ONE SKILL:
  • Employers write skills freely, so we merged the variants first. We
    stripped brand and proficiency words ("MS Excel" and "advanced Excel"
    both become Excel), then compared the remaining phrases with a
    multilingual language model so English and French wordings of the same
    skill ("project management" / "gestion de projet") count once.
  • Each group is named after its most common wording, and each member has
    to resemble that wording directly - so a chain of loose matches can't
    quietly merge unrelated skills.
  • {canonicalizer.phrases_merged:,} of {raw_phrase_count:,} phrases were folded into another skill,
    {len(cross_language_skills):,} of the resulting skills from both English and French wordings.
  • Skills are listed under both an English and a French name. Every count
    comes from wordings employers wrote; a name we had to supply ourselves
    is marked with an asterisk and counts zero. Part 1 lists the
    cross-language merges so they can be audited.

HOW WE MEASURED CONNECTIONS:
  • "Lift" = how often skills appear together vs. random chance
    (Lift of 2.0 = appearing together twice as often as random)

  • "Statistical significance" (p < 0.05) = less than 5% chance the pattern
    is random noise. We use chi-square tests to verify pair patterns are real.

  • "Expected frequency" = what we'd see if skills appeared randomly,
    calculated from how common each skill is overall

HOW WE FOUND SKILL FAMILIES:
  • Treated each posting as a basket of skills and used frequent pattern
    mining (the FP-Growth algorithm) to count which combinations recur
  • Kept combinations appearing in at least {100 * MIN_PATTERN_SUPPORT:.1f}% of postings
    ({min_pattern_count} jobs), up to {MAX_PATTERN_LEN} skills per family
  • Reported "closed" families only, meaning a family is shown at its
    fullest size rather than once for every subset of it
  • The number of families is not something we chose - it falls out of the
    support threshold, and skills are free to belong to several families

WHAT THIS CAN TELL US:
  ✓ Which skills appear frequently (demand)
  ✓ Which skills appear together (combinations)
  ✓ How different org types differ (comparisons)
  ✓ Statistical confidence in patterns (not just anecdotes)

WHAT THIS CANNOT TELL US:
  ✗ Causation (only correlation - we see patterns, not causes)
  ✗ Future trends (this is a snapshot, not prediction)
  ✗ Why employers want these skills (we see what, not why)
  ✗ Whether candidates actually have these skills (demand, not supply)
""")

    print("\n\n" + "=" * 80)
    print("LIMITATIONS AND CAVEATS")
    print("=" * 80)
    print("""
Every analysis has limits. Here's what this report cannot tell you:

1. CAUSATION VS. CORRELATION
   Where two groups ask for different skills (two sectors, say), this
   report cannot say WHY. Is it the kind of work itself? Or the size of the
   organizations, or their region? This analysis finds associations, not
   causes.

2. THE MULTIPLE COMPARISONS PROBLEM
   We ran many statistical tests (every skill, every sector, etc.). When you
   run hundreds of tests, some will appear "significant" by pure chance, even
   with p < 0.05. Think of these findings as suggesting hypotheses to explore
   further, not proven facts.

3. THIS IS A SNAPSHOT, NOT A MOVIE
   This analysis captures one moment in time. It doesn't show trends,
   seasonal patterns, or how the labour market is changing. "Most in-demand
   now" doesn't mean "most in-demand in 2 years."

4. GEOGRAPHIC LIMITS
   If jobs are from different regions, and we haven't separated by region,
   we might be mixing different regional labour markets. A skill in-demand
   in Toronto might not be in-demand in rural Saskatchewan.

5. SKILL EXTRACTION QUALITY
   We assume skills are correctly identified and named in job postings.
   Real-world job postings are messy - synonyms, misspellings, vague terms.
   Our skill extraction and normalization does its best, but isn't perfect.

6. MERGING SKILLS IS A JUDGEMENT CALL
   Deciding that two phrases mean the same skill is not always obvious.
   "Volunteer coordination" and "volunteer management" could go either way,
   and the merge is deliberately cautious, so some duplicates survive while
   a few merges are debatable. Counts for any one skill should be read as
   close, not exact. Known bad merges are corrected by hand in
   skill_synonym_overrides.json.

   Separately, where a skill was only ever written in one language, the
   other-language name shown beside it may be one we supplied rather than
   one anyone wrote. Those are marked with an asterisk and listed in
   skill_translations.json, so every supplied name can be checked and
   argued with.

7. FRENCH SKILLS ARE MORE LIKELY TO BE UNDERCOUNTED
   English and French wordings are only grouped automatically when the model
   judges them very close. Translations below that bar are grouped only if
   someone approved the pair by hand, and a pair is only ever put forward
   when the two wordings are each other's closest match across languages.
   Translations that fail that test are never offered for review and stay
   split.
   A skill split this way is counted twice, with both halves too low. The
   skill tables mark these cases: where a name is followed by "(n sep.)",
   those n postings are counted on a different row and the two halves
   belong together.

   A second reason French demand is understated: about {english_in_french} of the skills
   listed in French postings were written in English. Those skills count
   toward their English wording, so the French-language picture that comes
   out of this data is thinner than the French-language labour market is.

8. SAMPLE REPRESENTATION
   Do these job postings represent the whole SSE labour market? Or just the
   part that posts jobs on certain platforms? Selection bias might mean
   we're missing certain types of organizations or jobs.

9. THRESHOLDS ARE HEURISTICS
   Choices like "80% for exclusivity", the similarity bar for merging two
   phrases, or the support cutoff for skill families are practical
   benchmarks, not statistically derived optimal values. A lower support
   threshold surfaces more families, including flukes; a higher one shows
   only the obvious ones. Different thresholds would yield somewhat
   different results.

10. FAMILIES DESCRIBE POSTINGS, NOT JOBS
   A family means those skills were listed together, not that the work
   requires all of them, and not that one skill leads to another.

BOTTOM LINE:
Use these findings as informative patterns and useful signals, not absolute
truths. They're strongest for understanding general trends and making
relative comparisons (X is more common than Y), weaker for precise predictions
or causal claims.
""".replace("{english_in_french}", f"{english_share_in_french(data):.0%}"))

    print("\n" + "=" * 80)
    print("END OF REPORT")
    print("=" * 80)
