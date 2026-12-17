"""Share of SSE postings by work arrangement: remote, hybrid, or office or not stated.

The scraper stores "office" when a posting gives no sign of remote or hybrid
work, so that share holds postings that don't say as well as on-site ones
(common.work_arrangement).

Run from the repo root: .venv/bin/python wev-data/visuals/work_arrangement_share.py
"""

import common


def main() -> None:
    common.share_chart(
        common.present(common.work_arrangement(j.get("work_type")) for j in common.sse_jobs()),
        title="SSE Job Listings by Work Arrangement\n(office includes postings that don't say)",
        legend_title="Work Arrangement",
        filename="work_arrangement_share.png",
        horizontal=False,
    )


if __name__ == "__main__":
    main()
