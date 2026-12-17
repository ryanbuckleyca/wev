"""SSE postings by municipality (unknown municipality left out).

Run from the repo root: .venv/bin/python wev-data/visuals/jobs_by_municipality.py [--top N]
"""

import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    common.bar_chart(
        common.present(common.place(j.get("municipality"), j.get("province")) for j in common.sse_jobs()),
        title=f"{common.top_words(top)}SSE Job Listings by Municipality",
        xlabel="Number of Listings",
        ylabel="Municipality",
        filename="jobs_by_municipality.png",
        top=top,
        width=10,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
