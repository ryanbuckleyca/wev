"""SSE postings by work arrangement (office, hybrid, remote; unknown left out).

Run from the repo root: .venv/bin/python wev-data/visuals/work_arrangement.py [--top N]
"""

import common


def main(top: int | None = None) -> None:
    common.bar_chart(
        common.present(j.get("work_type") for j in common.sse_jobs()),
        title=f"{common.top_words(top)}SSE Job Listings by Work Arrangement",
        xlabel="Number of Listings",
        ylabel="Work Arrangement",
        filename="work_arrangement.png",
        top=top,
        width=8,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, None))
