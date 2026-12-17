"""Paid, internship and volunteer postings in each sector.

Read from the cleaned employment type: volunteer and internship as such, every
other stated type as paid, and postings with no type as "Type not stated".
Every sector is shown; those with fewer than
settings.MIN_SAMPLE_SIZE postings are labelled small sample.

Run from the repo root: .venv/bin/python wev-data/visuals/paid_vs_volunteer_by_sector.py
"""

from collections import Counter

import common

ORDER = ["Paid", "Internship", "Volunteer", "Type not stated"]


def kind(job: dict) -> str:
    employment = common.employment_type(job)
    if employment == "volunteer":
        return "Volunteer"
    if employment == "internship":
        return "Internship"
    return "Paid" if employment else "Type not stated"


def main() -> None:
    sectors = common.by_group((common.job_sector(j), kind(j)) for j in common.sse_jobs())
    common.group_share_chart(
        {s: Counter(kinds) for s, kinds in sectors.items()},
        title="Paid and Volunteer SSE Job Listings by Sector",
        legend_title="Listing",
        filename="paid_vs_volunteer_by_sector.png",
        order=ORDER,
    )


if __name__ == "__main__":
    main()
