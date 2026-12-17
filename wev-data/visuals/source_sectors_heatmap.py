"""The sectors of each job board's SSE postings (% of the board's SSE postings).

A posting's sector is its employer's. Every source and sector is shown; boards
with fewer than settings.MIN_SAMPLE_SIZE SSE postings are labelled small sample.

Run from the repo root: .venv/bin/python wev-data/visuals/source_sectors_heatmap.py
"""

import common


def main() -> None:
    sources = common.by_group(
        (board, common.job_sector(j) or "No sector")
        for j in common.sse_jobs()
        for board in common.job_boards(j)
    )
    common.share_heatmap(
        sources,
        title="Sectors of Each Source's SSE Job Listings",
        filename="source_sectors_heatmap.png",
        column_label="sector",
    )


if __name__ == "__main__":
    main()
