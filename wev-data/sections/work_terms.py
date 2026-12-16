"""Part 8: how the work is organized - contracts, volunteering, pay."""

from __future__ import annotations

import pandas as pd

from dataset import Dataset
from measures.pay import median_pay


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
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs.assign(
        employment_type=lambda d: d["employment_type"].apply(contract_type)
    )

    print("\n\n" + "=" * 80)
    print("PART 8: HOW THE WORK IS ORGANIZED")
    print("=" * 80)
    print("""
Skill demand says what the work is. This section says on what terms it is
offered: paid or volunteer, what kind of contract, whether the posting says
what it pays, and how much when it does.

The pay figures are read from min_value. That column stores dollars with the
decimal point removed, so 25,34$ an hour is stored as 2534 and $62,860 a year
as 6286000. Every figure below is divided by 100, then hourly amounts outside
$10–$100 and annual amounts outside $20,000–$250,000 are dropped as
mis-scaled.
""")
    collected = {
        field: int(jobs_with_orgs[field].apply(lambda v: isinstance(v, list) and bool(v)).sum())
        if field in jobs_with_orgs
        else 0
        for field in ("benefits", "qualifications")
    }
    print(
        "Benefits and qualifications (education, experience, licences) have been\n"
        "collected since December 2026, each with the posting's own words. So far\n"
        f"{collected['benefits']:,} and {collected['qualifications']:,} of {n_jobs:,} SSE postings "
        "have them, too few to analyse yet.\n"
    )

    employment = jobs_with_orgs["employment_type"]
    employment_counts = employment.value_counts()
    print("Contract type")
    print("-" * 80)
    for kind, count in employment_counts.items():
        print(f"  {kind:<16} {count:5d}  ({100 * count / n_jobs:4.1f}%)")

    volunteer = jobs_with_orgs["employment_type"].eq("volunteer")
    print(
        f"\nVolunteer postings: {int(volunteer.sum()):,} ({100 * volunteer.mean():.1f}% of SSE postings)"
    )

    print("\nVolunteer share by sector (largest sectors)")
    print("-" * 80)
    if "sector_id" in jobs_with_orgs.columns:
        for sector in jobs_with_orgs["sector_id"].value_counts().head(8).index:
            sector_jobs = jobs_with_orgs[jobs_with_orgs["sector_id"] == sector]
            n_volunteer = int(sector_jobs["employment_type"].eq("volunteer").sum())
            print(
                f"  {sector:<48} {100 * n_volunteer / len(sector_jobs):4.1f}%  ({n_volunteer} of {len(sector_jobs)})"
            )

    disclosed = jobs_with_orgs["has_compensation"].eq(True)
    print(
        f"\nPay disclosed: {int(disclosed.sum()):,} of {n_jobs:,} SSE postings ({100 * disclosed.mean():.1f}%)"
    )

    non_sse = pd.DataFrame(data.all_jobs)
    non_sse = non_sse[non_sse["is_sse"].eq(False)]
    if len(non_sse):
        non_volunteer = non_sse["employment_type"].apply(contract_type).eq("volunteer").mean()
        non_disclosed = non_sse["has_compensation"].eq(True).mean()
        print("\nSame scrape, postings that are not SSE, for scale:")
        print(
            f"  volunteer {100 * non_volunteer:.1f}%   pay disclosed {100 * non_disclosed:.1f}%"
        )
        print(
            f"  ({len(non_sse):,} postings — not the Canadian labour market, just the rest of this database)"
        )

    hourly_median, hourly_kept, hourly_seen = median_pay(
        jobs_with_orgs, "HOUR", 10, 100
    )
    annual_median, annual_kept, annual_seen = median_pay(
        jobs_with_orgs, "YEAR", 20_000, 250_000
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
