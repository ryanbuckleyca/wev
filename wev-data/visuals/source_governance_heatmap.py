"""The governance types of each job board's SSE postings (% of the board's SSE postings).

A posting's governance type is its employer's. Boards with fewer than
settings.MIN_SAMPLE_SIZE SSE postings are labelled small sample.

Run from the repo root: .venv/bin/python wev-data/visuals/source_governance_heatmap.py
"""

import common


def main() -> None:
    sources = common.by_group(
        (board, common.governance_name(common.job_organization(j)) or "Not known")
        for j in common.sse_jobs()
        for board in common.job_boards(j)
    )
    common.share_heatmap(
        sources,
        title="Governance Types of Each Source's SSE Job Listings",
        filename="source_governance_heatmap.png",
        column_label="governance type",
    )


if __name__ == "__main__":
    main()
