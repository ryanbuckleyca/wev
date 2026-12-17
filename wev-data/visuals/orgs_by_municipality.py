"""SSE organizations by municipality (unknown municipality left out).

Run from the repo root: .venv/bin/python wev-data/visuals/orgs_by_municipality.py [--top N]
"""

import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    common.bar_chart(
        common.present(common.place(o.get("municipality"), o.get("province")) for o in common.sse_organizations()),
        title=f"{common.top_words(top)}SSE Organizations by Municipality",
        xlabel="Number of Organizations",
        ylabel="Municipality",
        filename="orgs_by_municipality.png",
        top=top,
        width=10,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
