"""Part 5's sector × skill table, and the same as an image in figures/."""

from __future__ import annotations

from pathlib import Path

from measures.skill_counts import count_skills
from naming import SkillNamer
from sector_names import is_small, sector_name, with_count


def write(jobs_with_sector, sector_counts, namer: SkillNamer) -> None:
    """Sector × skill matrix, every sector (small ones marked). The governance
    split is too lopsided for one."""
    sectors = list(sector_counts.index)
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
    print("Rows are every sector, columns the skills most often asked for across")
    print("them. A high cell means that sector asks for that skill, not that the")
    print("skill is rare elsewhere. Small-sample rows rest on few postings.\n")
    rows = [
        with_count(str(sector_name(s)), int(sector_counts[s])) for s in sectors
    ]
    width = max(len(r) for r in rows) + 2
    header = f"{'sector':<{width}}" + "".join(f"{namer.label(s)[:12]:>13}" for s in skills)
    print(header)
    for label, row in zip(rows, shares, strict=True):
        cells = "".join(f"{value:13.0f}" for value in row)
        print(f"{label:<{width}}{cells}")

    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("\n  (matplotlib is not installed, so no image was written)")
        return

    figure, axis = plt.subplots(figsize=(14, 0.4 * len(sectors) + 3))
    # Scale colour to the sectors with enough postings, so one cell of an
    # 8-posting sector does not wash out the rest; higher cells show full colour.
    large = [row for s, row in zip(sectors, shares, strict=True) if not is_small(int(sector_counts[s]))]
    vmax = max((max(row) for row in large), default=None)
    image = axis.imshow(shares, aspect="auto", cmap="Blues", vmin=0, vmax=vmax)
    axis.set_xticks(range(len(skills)))
    axis.set_xticklabels(
        [namer.label(s) for s in skills], rotation=40, ha="right", fontsize=8
    )
    axis.set_yticks(range(len(sectors)))
    axis.set_yticklabels(rows, fontsize=8)
    axis.set_xlabel("Merged skill")
    axis.set_ylabel("Sector")
    axis.set_title("Share of a sector's postings asking for each skill (%)")
    figure.colorbar(image, ax=axis, label="% of sector postings", extend="max" if vmax else "neither")
    figure.tight_layout()
    out = Path(__file__).resolve().parents[1] / "figures" / "sector_skill_heatmap.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(out, dpi=140)
    plt.close(figure)
    print(f"\n  Image: {out}")
