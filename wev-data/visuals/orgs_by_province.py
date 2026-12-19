"""SSE organizations by province (unknown province left out).

Run from the repo root: .venv/bin/python wev-data/visuals/orgs_by_province.py [--top N]
"""

import common


def main(top: int | None = None) -> None:
    common.bar_chart(
        common.present(o.get("province") for o in common.sse_organizations()),
        title=f"{common.top_words(top)}SSE Organizations by Province",
        xlabel="Number of Organizations",
        ylabel="Province",
        filename="orgs_by_province.png",
        top=top,
        width=10,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, None))
