"""Share of SSE postings in each sector (the employer's sector; unknown left out).

Run from the repo root: .venv/bin/python wev-data/visuals/sector_distribution.py
"""

from collections import Counter

import common


def main() -> None:
    counts = common.present(common.job_sector(j) for j in common.sse_jobs())
    total = sum(counts.values())
    shares = Counter({k: 100 * v / total for k, v in counts.items()})
    common.bar_chart(
        shares,
        title=f"SSE Job Listings by Sector (n={total})",
        xlabel="Percentage of Listings",
        ylabel="Sector",
        filename="sector_distribution.png",
        top=None,
        width=11,
        value_format="%.1f%%",
    )


if __name__ == "__main__":
    main()
