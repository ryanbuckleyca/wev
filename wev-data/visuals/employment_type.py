"""SSE postings by employment type, cleaned with the scraper's normalize_employment_type (unknown left out).

Run from the repo root: .venv/bin/python wev-data/visuals/employment_type.py [--top N]
"""

import common


def main(top: int | None = None) -> None:
    common.bar_chart(
        common.present(common.employment_type(j) for j in common.sse_jobs()),
        title=f"{common.top_words(top)}SSE Job Listings by Employment Type",
        xlabel="Number of Listings",
        ylabel="Employment Type",
        filename="employment_type.png",
        top=top,
        width=10,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, None))
