"""SSE postings by work arrangement: remote, hybrid, or office or not stated.

The scraper stores "office" when a posting gives no sign of remote or hybrid
work, so that bar holds postings that don't say as well as on-site ones
(common.work_arrangement).

Run from the repo root: .venv/bin/python wev-data/visuals/work_arrangement.py [--top N]
"""

import common


def main(top: int | None = None) -> None:
    common.bar_chart(
        common.present(common.work_arrangement(j.get("work_type")) for j in common.sse_jobs()),
        title=f"{common.top_words(top)}SSE Job Listings by Work Arrangement\n"
        "(office includes postings that don't say)",
        xlabel="Number of Listings",
        ylabel="Work Arrangement",
        filename="work_arrangement.png",
        top=top,
        width=8,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, None))
