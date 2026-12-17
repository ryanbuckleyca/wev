"""Skill pairs listed together most often in SSE postings.

Run from the repo root: .venv/bin/python wev-data/visuals/skill_pairs.py [--top N]
"""


import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    common.bar_chart(
        common.combination_counts(2),
        label=lambda group: " + ".join(group),
        title=f"{common.top_words(top)}Most Frequent Skill Pairs in SSE Job Listings",
        xlabel="Number of Co-occurrences",
        ylabel="Skill Pair",
        filename="skill_pairs.png",
        top=top,
        width=13,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
