"""SSE postings by their employer's governance type (unknown left out).

Shows how lopsided the split is: most SSE postings come from member-governed
non-profits, so comparisons between governance types rest on few postings.

Run from the repo root: .venv/bin/python wev-data/visuals/jobs_by_governance.py
"""

import common


def main() -> None:
    common.bar_chart(
        common.present(common.governance_name(common.job_organization(j)) for j in common.sse_jobs()),
        title="SSE Job Listings by Governance Type",
        xlabel="Number of Listings",
        ylabel="Governance Type",
        filename="jobs_by_governance.png",
        top=None,
        width=12,
    )


if __name__ == "__main__":
    main()
