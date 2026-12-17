"""Part 8: how the work is organized - contracts, volunteering, pay."""

from __future__ import annotations

import pandas as pd

from dataset import Dataset, all_sse_postings
from measures.pay import median_pay
from sector_names import is_small, sector_name
from settings import MIN_SAMPLE_SIZE, PAY_RANGE


_CONTRACT_TYPES = frozenset(
    {"full-time", "part-time", "volunteer", "contract", "temporary",
     "internship", "seasonal", "casual"}
)


def contract_type(value) -> str:
    """One of the standard contract types, for the few raw job-board values."""
    if not isinstance(value, str) or not value.strip():
        return "(not stated)"
    text = value.strip().lower().replace(" ", "-")
    if text in _CONTRACT_TYPES:
        return text
    if "/" in text:  # a list of categories ("HR / Volunteer Management"), not a type
        return "(other)"
    for kind in ("volunteer", "contract", "full-time", "part-time"):
        if kind in text:
            return kind
    return "(other)"


def run(data: Dataset) -> None:
    # Every SSE posting, not just those with a skill left after the word check:
    # a posting states its terms whether or not a skill was found in it.
    postings = all_sse_postings(data.all_jobs, data.orgs_df).assign(
        employment_type=lambda d: d["employment_type"].apply(contract_type)
    )
    n_jobs = len(postings)

    print("\n\n" + "=" * 80)
    print("PART 8: HOW THE WORK IS ORGANIZED")
    print("=" * 80)
    print("""
Skill demand says what the work is. This section says on what terms it is
offered: paid or volunteer, what kind of contract, whether the posting says
what it pays, and how much when it does.

The pay figures are read from min_value. That column stores dollars with the
decimal point removed, so 25,34$ an hour is stored as 2534 and $62,860 a year
as 6286000. Every figure below is divided by 100. Amounts that can't be in
their unit are left out as mis-read: an hourly rate under $10 or over $1,000
(often a yearly salary written "$78-$80,000"), or a salary under $10,000 a
year (either end of a range). There is no upper limit on salaries.
""")
    print(
        f"Base: all {n_jobs:,} SSE postings (reposts counted once), including\n"
        f"{n_jobs - data.n_jobs:,} with no skill (none extracted, or none left after the word check), which the skill\n"
        "sections leave out.\n"
    )
    collected = {
        field: int(postings[field].apply(lambda v: isinstance(v, list) and bool(v)).sum())
        if field in postings
        else 0
        for field in ("benefits", "qualifications")
    }
    print(
        "Benefits and qualifications (education, experience, licences) have been\n"
        "collected since December 2026, each with the posting's own words. So far\n"
        f"{collected['benefits']:,} and {collected['qualifications']:,} of {n_jobs:,} SSE postings "
        "have them, too few to analyse yet.\n"
    )

    employment = postings["employment_type"]
    employment_counts = employment.value_counts()
    print("Contract type")
    print("-" * 80)
    for kind, count in employment_counts.items():
        print(f"  {kind:<16} {count:5d}  ({100 * count / n_jobs:4.1f}%)")

    volunteer = postings["employment_type"].eq("volunteer")
    print(
        f"\nVolunteer postings: {int(volunteer.sum()):,} ({100 * volunteer.mean():.1f}% of SSE postings)"
    )

    print("\nVolunteer share by sector (every sector; * = small sample)")
    print("-" * 80)
    if "sector_id" in postings.columns:
        for sector in postings["sector_id"].value_counts().index:
            sector_jobs = postings[postings["sector_id"] == sector]
            n_volunteer = int(sector_jobs["employment_type"].eq("volunteer").sum())
            name = str(sector_name(sector)) + (" *" if is_small(len(sector_jobs)) else "")
            print(
                f"  {name:<48} {100 * n_volunteer / len(sector_jobs):4.1f}%  ({n_volunteer} of {len(sector_jobs)})"
            )
        print(f"  * fewer than {MIN_SAMPLE_SIZE} postings")

    # An amount, not just wage text: has_compensation is also true for "N/A"
    # and "depends on experience", which state no pay.
    disclosed = postings["min_value"].notna()
    print(
        f"\nPay disclosed (an amount stated): {int(disclosed.sum()):,} of {n_jobs:,} SSE postings ({100 * disclosed.mean():.1f}%)"
    )
    print(
        "  (includes amounts per day, week or month, which the hourly and"
        " annual medians below leave out)"
    )

    non_sse = pd.DataFrame(data.all_jobs)
    non_sse = non_sse[non_sse["is_sse"].eq(False)]
    if len(non_sse):
        non_volunteer = non_sse["employment_type"].apply(contract_type).eq("volunteer").mean()
        non_disclosed = non_sse["min_value"].notna().mean()  # same test as above
        print("\nSame scrape, postings that are not SSE, for scale:")
        print(
            f"  volunteer {100 * non_volunteer:.1f}%   pay disclosed (an amount stated) {100 * non_disclosed:.1f}%"
        )
        print(
            f"  ({len(non_sse):,} postings — not the Canadian labour market, just the rest of this database)"
        )

    hourly_median, hourly_kept, hourly_seen = median_pay(
        postings, "HOUR", *PAY_RANGE["HOUR"]
    )
    annual_median, annual_kept, annual_seen = median_pay(
        postings, "YEAR", *PAY_RANGE["YEAR"]
    )
    print("\nPay, where a number was given and survived the range check")
    print("-" * 80)
    if hourly_median is not None:
        print(
            f"  Hourly minimum, median: ${hourly_median:,.2f}  ({hourly_kept:,} of {hourly_seen:,} hourly figures kept)"
        )
    if annual_median is not None:
        print(
            f"  Annual minimum, median: ${annual_median:,.0f}  ({annual_kept:,} of {annual_seen:,} annual figures kept)"
        )
