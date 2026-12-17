"""Employment types in each sector (cleaned as the scraper cleans them; unknown left out).

Every sector is shown; those with fewer than
settings.MIN_SAMPLE_SIZE postings are labelled small sample.

Run from the repo root: .venv/bin/python wev-data/visuals/contract_type_by_sector.py
"""

from collections import Counter

import common


def main() -> None:
    sectors = common.by_group(
        (common.job_sector(j), t)
        for j in common.sse_jobs()
        if (t := common.employment_type(j))
    )
    common.group_share_chart(
        {s: Counter(types) for s, types in sectors.items()},
        title="SSE Job Listings by Employment Type and Sector",
        legend_title="Employment Type",
        filename="contract_type_by_sector.png",
    )


if __name__ == "__main__":
    main()
