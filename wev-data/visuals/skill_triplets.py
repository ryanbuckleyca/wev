"""Skill triplets listed together most often in SSE postings.

Run from the repo root: .venv/bin/python wev-data/visuals/skill_triplets.py [--top N]
"""

from collections import Counter

import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    common.bar_chart(
        Counter({" + ".join(k): v for k, v in common.combination_counts(3).items()}),
        title=f"{common.top_words(top)}Most Frequent Skill Triplets in SSE Job Listings",
        xlabel="Number of Co-occurrences",
        ylabel="Skill Triplet",
        filename="skill_triplets.png",
        top=top,
        width=16,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
