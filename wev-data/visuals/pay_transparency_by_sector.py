"""How many non-volunteer postings in each sector state an amount of pay.

"States pay" means the posting gives an amount (min_value). Wage text with no
amount ("N/A", "depends on experience") counts as no pay stated, even though
the database's has_compensation flag is true for it. Volunteer postings are
left out (they have no pay to state). Every sector is shown; those with
fewer than settings.MIN_SAMPLE_SIZE postings are labelled small sample.

Run from the repo root: .venv/bin/python wev-data/visuals/pay_transparency_by_sector.py
"""

from collections import Counter

import common

ORDER = ["States pay", "No pay stated"]


def main() -> None:
    rows = (
        (common.job_sector(j), ORDER[0] if common.pay_dollars(j) is not None else ORDER[1])
        for j in common.sse_jobs()
        if common.employment_type(j) != "volunteer"
    )
    sectors = common.by_group(rows)
    common.group_share_chart(
        {s: Counter(v) for s, v in sectors.items()},
        title="Pay Transparency in SSE Job Listings by Sector (volunteer listings left out)",
        legend_title="Pay",
        filename="pay_transparency_by_sector.png",
        order=ORDER,
    )


if __name__ == "__main__":
    main()
