"""SSE postings by province (unknown province left out).

Run from the repo root: .venv/bin/python wev-data/visuals/jobs_by_province.py [--top N]
"""

import common


def main(top: int | None = None) -> None:
    common.bar_chart(
        common.present(j.get("province") for j in common.sse_jobs()),
        title=f"{common.top_words(top)}SSE Job Listings by Province",
        xlabel="Number of Listings",
        ylabel="Province",
        filename="jobs_by_province.png",
        top=top,
        width=12,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, None))
