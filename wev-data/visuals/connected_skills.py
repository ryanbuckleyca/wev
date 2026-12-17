"""Most connected skills: how many other skills each one is listed with, across SSE postings.

Run from the repo root: .venv/bin/python wev-data/visuals/connected_skills.py [--top N]
"""

from collections import Counter

import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    common.bar_chart(
        Counter(s for pair in common.combination_counts(2) for s in pair),
        title=f"{common.top_words(top)}Most Connected Skills in SSE Job Listings",
        xlabel="Number of Unique Connections",
        ylabel="Skill",
        filename="connected_skills.png",
        top=top,
        width=14,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
