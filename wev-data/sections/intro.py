"""Report opening: what the report shows, and an overview of the data."""

from __future__ import annotations

from dataset import Dataset


def run(data: Dataset) -> None:
    n_jobs = data.n_jobs
    n_jobs_with_org = data.n_jobs_with_org
    orgs_df = data.orgs_df
    jobs_df = data.jobs_df
    raw_phrase_count = data.raw_phrase_count
    canonicalizer = data.canonicalizer

    print("=" * 80)
    print("CANADIAN SSE LABOUR MARKET REPORT")
    print("=" * 80)
    print("\nWhat This Report Shows")
    print("-" * 80)
    print("""
This report analyzes job postings from Canada's Social and Solidarity Economy
(SSE) to reveal patterns in what skills employers actually need when they hire.

THE SSE INCLUDES:
  • Cooperatives (worker-owned businesses, housing co-ops, credit unions)
  • Nonprofits (charities, associations, foundations)
  • Social enterprises (businesses with social missions)
  • Community organizations

WHAT YOU'LL LEARN:
  1. How we decide that two differently worded postings mean the same skill
  2. Which skills show up most often in job postings
  3. Which skills tend to appear together (skill combinations employers look for)
  4. Which whole groups of skills employers ask for at once
  5. How different sectors need different skills
  6. Whether how an organization is governed changes the skills it needs
  7. Patterns that only show up when we analyze lots of data at once
  8. How the work is offered: contracts, volunteering and pay
  9. What the jobs are called

WHY THIS MATTERS:
If you're looking for work in the SSE, this tells you which skills to develop.
If you're hiring, this shows what your peers are looking for. If you're making
policy or designing training programs, this reveals actual labour market needs.

ONE THING TO KNOW BEFORE YOU START:
After Part 1, every "skill" in this report stands for several wordings, never
a single phrase somebody typed. "Spreadsheets" is the name we give to a
skill that employers wrote as "Excel", "Microsoft Excel" and "Google Sheets",
and its count is the number of postings asking for any of them. The first time
the report names a skill it lists every wording behind it, so the short name
can be trusted afterwards.

Two different kinds of grouping happen in this report and it is worth not
confusing them. Merging wordings, just described, decides what counts as ONE
skill. Part 4 does something else entirely: it finds sets of SEPARATE skills
that employers keep asking for in the same posting. Spreadsheets and Word
are two skills that travel together, not two names for one thing.

We'll explain our methods as we go, so you understand where numbers come from
and what they mean - not just what the findings are.
""")

    print("\nDataset Overview")
    print("-" * 80)
    print(f"SSE job postings analyzed: {n_jobs:,}")
    print(
        f"Reposts counted once: {data.n_reposts:,} older copies of an SSE ad reposted"
        " under a new listing id (same employer, title, city and pay) left out;"
        " non-SSE postings are counted the same way"
    )
    print(
        f"Jobs linked to known organizations: {n_jobs_with_org:,} ({100 * n_jobs_with_org / n_jobs:.1f}%)"
    )
    sse_orgs = orgs_df[orgs_df["is_sse"].eq(True)]
    print(f"Organizations in database: {len(orgs_df):,} ({len(sse_orgs):,} marked SSE)")

    org_language = sse_orgs["language"].fillna("unknown").value_counts()
    org_bits = ", ".join(f"{count:,} {lang}" for lang, count in org_language.items())
    print(f"Language of SSE organizations: {org_bits}")
    posting_language = jobs_df["language"].fillna("unknown").value_counts()
    posting_bits = ", ".join(
        f"{count:,} {lang}" for lang, count in posting_language.items()
    )
    print(f"Language of SSE postings: {posting_bits}")
    print("  (the two splits differ mainly because a bilingual organization writes")
    print("   each posting in English or in French. A posting counts as bilingual")
    print("   when it asks for both languages, not when it is written in both.)")
    print(f"Distinct skill phrases written by employers: {raw_phrase_count:,}")
    print(
        f"After merging synonyms and translations: "
        f"{raw_phrase_count - canonicalizer.phrases_merged:,} skills "
        f"({canonicalizer.phrases_merged:,} phrases folded into "
        f"{canonicalizer.groups_with_aliases:,} of them)"
    )
