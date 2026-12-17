"""Organizations with the most SSE postings, each organization record on its own, with its province (postings with no organization left out).

Run from the repo root: .venv/bin/python wev-data/visuals/top_orgs_by_listings_province.py [--top N]
"""

from collections import Counter

import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    orgs = common.organizations_by_id()
    counts = Counter()
    for job in common.sse_jobs():
        org = orgs.get(job.get("organization_id"))
        if org and org.get("name"):
            province = org.get("province")
            counts[f"{org['name']} ({province})" if province else org["name"]] += 1
    common.bar_chart(
        counts,
        title=f"{common.top_words(top)}Organizations by SSE Job Listings",
        xlabel="Number of Listings",
        ylabel="Organization",
        filename="top_orgs_by_listings_province.png",
        top=top,
        width=12,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
