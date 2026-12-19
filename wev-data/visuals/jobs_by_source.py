"""Postings from each job board, split into SSE, not SSE and not yet classified.

Counts every posting in the backup (reposts once), not only SSE ones, so you can see how much
each board contributes and how much of it is social economy. Boards with fewer
than settings.MIN_SAMPLE_SIZE postings are labelled small sample.

Run from the repo root: .venv/bin/python wev-data/visuals/jobs_by_source.py
"""

from collections import Counter

import common

STATUS = {True: "SSE", False: "Not SSE", None: "Not yet classified"}


def main() -> None:
    sources = common.by_group(
        (board, STATUS[j.get("is_sse")]) for j in common.all_jobs() for board in common.job_boards(j)
    )
    common.group_share_chart(
        {s: Counter(v) for s, v in sources.items()},
        title="Job Listings by Source (all postings)",
        legend_title="Listing",
        filename="jobs_by_source.png",
        order=list(STATUS.values()),
    )


if __name__ == "__main__":
    main()
