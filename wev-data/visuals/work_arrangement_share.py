"""Share of SSE postings by work arrangement (unknown left out).

Run from the repo root: .venv/bin/python wev-data/visuals/work_arrangement_share.py
"""

import common


def main() -> None:
    common.share_chart(
        common.present(j.get("work_type") for j in common.sse_jobs()),
        title="SSE Job Listings by Work Arrangement",
        legend_title="Work Arrangement",
        filename="work_arrangement_share.png",
        horizontal=False,
    )


if __name__ == "__main__":
    main()
