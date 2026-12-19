"""Which skills are asked for together: the top skills against each other.

Colour is lift: how many times more often two skills appear in the same
posting than they would by chance, given how common each one is (log scale,
so 2x together and 2x apart look equally strong). Each cell prints how many
postings list both; pairs seen in fewer than settings.MIN_COOCCUR_COUNT
postings are printed but not coloured, since a lift from 1-4 postings is noise.
Skills are the report's merged skills.

Run from the repo root: .venv/bin/python wev-data/visuals/skill_cooccurrence_heatmap.py [--top N]
"""

from collections import Counter
from itertools import combinations

import numpy as np

import common
from settings import MIN_COOCCUR_COUNT


def main(top: int | None = 25) -> None:
    sets = common.job_skill_sets()
    postings = len(sets)
    counts = common.skill_counts()
    skills = [s for s, _ in counts.most_common(top)]
    together = Counter(
        pair for names in sets for pair in combinations(sorted(set(names) & set(skills)), 2)
    )
    size = len(skills)
    log_lift = np.full((size, size), np.nan)
    labels = [[""] * size for _ in range(size)]
    for i, a in enumerate(skills):
        for j, b in enumerate(skills):
            if i == j:
                continue
            both = together[tuple(sorted((a, b)))]
            labels[i][j] = str(both) if both else ""
            if both >= MIN_COOCCUR_COUNT:
                log_lift[i, j] = np.log2(both * postings / (counts[a] * counts[b]))
    limit = float(np.nanmax(np.abs(log_lift))) if np.isfinite(log_lift).any() else 1.0
    common.heatmap(
        log_lift,
        rows=skills,
        columns=skills,
        labels=labels,
        title=f"Skills Asked for Together ({common.top_words(top)}Skills in SSE Job Listings)",
        colorbar_label="Lift, log2 (red: together more than chance; blue: less)",
        filename="skill_cooccurrence_heatmap.png",
        cmap="RdBu_r",
        vmin=-limit,
        vmax=limit,
    )


if __name__ == "__main__":
    main(common.top_arg(__doc__, 25))
