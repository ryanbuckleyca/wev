"""Part 5's sector × skill table, and the same as an image in figures/."""

from __future__ import annotations

from pathlib import Path

from measures.skill_counts import count_skills
from naming import SkillNamer


def write(jobs_with_sector, sector_counts, namer: SkillNamer) -> None:
    """Sector × skill matrix. The governance split is too lopsided for one."""
    sectors = list(sector_counts.head(8).index)
    if len(sectors) < 2:
        return

    in_sectors = jobs_with_sector[jobs_with_sector["sector_id"].isin(sectors)]
    skill_totals = count_skills(in_sectors["skills"])
    skills = [skill for skill, _ in skill_totals.most_common(12)]
    if not skills:
        return

    shares = []
    for sector in sectors:
        sector_jobs = jobs_with_sector[jobs_with_sector["sector_id"] == sector]
        counts = count_skills(sector_jobs["skills"])
        shares.append([100 * counts[skill] / len(sector_jobs) for skill in skills])

    print("\n\nSector × Skill Heatmap (share of that sector's postings, %)")
    print("-" * 80)
    print("Rows are the largest sectors, columns the skills most often asked for")
    print("inside them. A high cell means that sector asks for that skill, not")
    print("that the skill is rare elsewhere.\n")
    header = f"{'sector':<42}" + "".join(f"{namer.label(s)[:12]:>13}" for s in skills)
    print(header)
    for sector, row in zip(sectors, shares, strict=True):
        cells = "".join(f"{value:13.0f}" for value in row)
        print(f"{sector[:42]:<42}{cells}")

    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("\n  (matplotlib is not installed, so no image was written)")
        return

    figure, axis = plt.subplots(figsize=(14, 6))
    image = axis.imshow(shares, aspect="auto", cmap="Blues", vmin=0)
    axis.set_xticks(range(len(skills)))
    axis.set_xticklabels(
        [namer.label(s) for s in skills], rotation=40, ha="right", fontsize=8
    )
    axis.set_yticks(range(len(sectors)))
    axis.set_yticklabels(sectors, fontsize=8)
    axis.set_xlabel("Merged skill")
    axis.set_ylabel("Sector")
    axis.set_title("Share of a sector's postings asking for each skill (%)")
    figure.colorbar(image, ax=axis, label="% of sector postings")
    figure.tight_layout()
    out = Path(__file__).resolve().parents[1] / "figures" / "sector_skill_heatmap.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(out, dpi=140)
    plt.close(figure)
    print(f"\n  Image: {out}")
