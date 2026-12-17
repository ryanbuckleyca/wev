"""SSE organizations by governance type, named from shared/taxonomy/governance.json (no governance type left out).

Run from the repo root: .venv/bin/python wev-data/visuals/orgs_by_governance.py [--top N]
"""

import common


def main(top: int | None = None) -> None:
    common.bar_chart(
        common.present(common.governance_name(o) for o in common.sse_organizations()),
        title=f"{common.top_words(top)}SSE Organizations by Governance Type",
        xlabel="Number of Organizations",
        ylabel="Governance Type",
        filename="orgs_by_governance.png",
        top=top,
        width=14,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, None))
