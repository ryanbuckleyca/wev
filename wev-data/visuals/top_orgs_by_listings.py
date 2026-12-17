"""Organizations with the most SSE postings, by name (same-name branches counted together; postings with no organization left out).

Run from the repo root: .venv/bin/python wev-data/visuals/top_orgs_by_listings.py [--top N]
"""

import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    orgs = common.organizations_by_id()
    counts = common.present(
        (orgs.get(j.get("organization_id")) or {}).get("name") for j in common.sse_jobs()
    )
    common.bar_chart(
        counts,
        title=f"{common.top_words(top)}Organizations by SSE Job Listings",
        xlabel="Number of Listings",
        ylabel="Organization",
        filename="top_orgs_by_listings.png",
        top=top,
        width=12,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
