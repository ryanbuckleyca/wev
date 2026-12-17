"""Share of SSE postings by employment type (unknown left out).

Run from the repo root: .venv/bin/python wev-data/visuals/employment_type_share.py
"""

import common


def main() -> None:
    common.share_chart(
        common.present(common.employment_type(j) for j in common.sse_jobs()),
        title="SSE Job Listings by Employment Type",
        legend_title="Employment Type",
        filename="employment_type_share.png",
        horizontal=True,
    )


if __name__ == "__main__":
    main()
