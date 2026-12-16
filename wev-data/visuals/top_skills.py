"""Most requested skills: SSE postings that list each skill (the report's merged skills).

Run from the repo root: .venv/bin/python wev-data/visuals/top_skills.py [--top N]
"""

import common


def main(top: int | None = common.DEFAULT_TOP) -> None:
    common.bar_chart(
        common.skill_counts(),
        title=f"{common.top_words(top)}Most Requested Skills in SSE Job Listings",
        xlabel="Number of Listings",
        ylabel="Skill",
        filename="top_skills.png",
        top=top,
        width=12,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, common.DEFAULT_TOP))
