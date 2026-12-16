"""Skill profiles by sector: the share of each sector's postings asking for each top skill.

Sectors with fewer than settings.MIN_SAMPLE_SIZE postings are left out. Skills
are the report's merged skills; postings with no skill left after the report's
check are not counted.

Run from the repo root: .venv/bin/python wev-data/visuals/skills_by_sector_heatmap.py [--top N]
"""

import numpy as np

import common


def main(top: int | None = 25) -> None:
    data = common.report_data()
    rows = (
        (common.sector_name(sector), skills)
        for sector, skills in zip(
            data.jobs_with_orgs["sector_id"], data.jobs_with_orgs["skills"], strict=True
        )
    )
    sectors = common.by_group(rows)
    skills = [s for s, _ in common.skill_counts().most_common(top)]
    shares = np.zeros((len(sectors), len(skills)))
    for i, postings in enumerate(sectors.values()):
        named = [{common.skill_name(s) for s in skills_of} for skills_of in postings]
        for j, skill in enumerate(skills):
            shares[i, j] = 100 * sum(skill in n for n in named) / len(postings)
    common.heatmap(
        shares,
        rows=[f"{s} (n={len(p)})" for s, p in sectors.items()],
        columns=skills,
        labels=[[f"{v:.0f}" for v in row] for row in shares],
        title="Skill Profiles by Sector (% of the sector's SSE job listings)",
        colorbar_label="% of the sector's listings",
        filename="skills_by_sector_heatmap.png",
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, 25))
