"""Shared loading and drawing for the chart scripts in this folder.

Everything is read from the database backups in supabase/backups/ (the same
files the report uses), so re-running a script after a new backup redraws the
chart with the latest data. Skills are the report's merged skills
(dataset.load in wev-data/: each posting's own phrases, with wordings of one
skill in English and French counted as one, and skills that are not in the
posting's text dropped), so the charts and the report give the same counts.
Governance names come from shared/taxonomy/governance.json, and employment
types are cleaned with the scraper's own normalize_employment_type.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from collections.abc import Iterable
from functools import cache
from itertools import combinations
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # write files only; no window
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BACKUPS = REPO / "supabase" / "backups"
OUTPUT = HERE / "output"

# governance_names lives in wev-data/.
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

from governance_names import subtype_name  # noqa: E402
from settings import MIN_SAMPLE_SIZE  # noqa: E402

DEFAULT_TOP = 30
SECTORS = REPO / "shared" / "taxonomy" / "sectors.json"


# ---------------------------------------------------------------- loading


@cache
def _backup(table: str) -> list[dict]:
    with (BACKUPS / f"backup_public_{table}.json").open() as f:
        return json.load(f)


@cache
def sse_jobs() -> list[dict]:
    """Postings marked SSE (an unknown is_sse counts as not SSE)."""
    return [j for j in _backup("jobs") if j.get("is_sse") is True]


@cache
def organizations_by_id() -> dict:
    return {o["id"]: o for o in _backup("organizations")}


@cache
def sse_organizations() -> list[dict]:
    return [o for o in _backup("organizations") if o.get("is_sse") is True]


@cache
def report_data():
    """The report's dataset (dataset.load): SSE postings with their merged skills.

    Imported here, not at the top, so the charts that need no skills skip the
    merging (about 20 s, longer on a first run while phrases are embedded).
    """
    import dataset

    return dataset.load()


@cache
def skill_name(skill: str) -> str:
    """A merged skill's English name, as the report spells it.

    A group is named after its most common wording. When that wording is
    French, the charts (which are in English) use the group's most common
    English wording instead, if it has one. Wordings the language check cannot
    place ("crisis intervention": the words exist in both languages) keep the
    group's own name. Each wording belongs to a single group, so two skills
    never share a name.
    """
    from naming import SkillNamer

    canonicalizer = report_data().canonicalizer
    name = skill
    if canonicalizer.phrase_language(skill) == "fr":
        english = [
            w for w in canonicalizer.aliases(skill)  # most common first
            if canonicalizer.phrase_language(w) == "en"
        ]
        name = english[0] if english else skill
    return SkillNamer(canonicalizer).label(name)


@cache
def job_skill_sets() -> tuple[tuple[str, ...], ...]:
    """Each SSE posting's merged skills, as sorted distinct names."""
    return tuple(
        tuple(sorted({skill_name(s) for s in skills}))
        for skills in report_data().jobs_df["skills"]
        if len(skills)
    )


def skill_counts() -> Counter:
    """Postings that list each skill."""
    return Counter(name for names in job_skill_sets() for name in names)


def combination_counts(size: int) -> Counter:
    """Postings that list each group of `size` skills together."""
    return Counter(
        group for names in job_skill_sets() for group in combinations(names, size)
    )


def _sector_names() -> dict[str, str]:
    with SECTORS.open() as f:
        return {s["id"]: s["label_en"] for s in json.load(f)["sectors"]}


def sector_name(sector_id) -> str | None:
    """'social-health-care-services' -> 'Social, Health & Care Services'."""
    if not isinstance(sector_id, str) or not sector_id:  # None, or NaN from pandas
        return None
    return _sector_names().get(sector_id, str(sector_id))


def job_organization(job: dict) -> dict:
    return organizations_by_id().get(job.get("organization_id")) or {}


def job_sector(job: dict) -> str | None:
    """The sector of the posting's organization, by name."""
    return sector_name(job_organization(job).get("sector_id"))


def by_group(rows: Iterable[tuple], min_size: int = MIN_SAMPLE_SIZE) -> dict[str, list]:
    """(group, value) pairs -> {group: values}, largest group first.

    Groups with fewer than min_size rows (settings.MIN_SAMPLE_SIZE, the
    report's threshold for any claim) are left out, and so are rows whose
    group is unknown.
    """
    groups: dict[str, list] = {}
    for group, value in rows:
        if group:
            groups.setdefault(group, []).append(value)
    kept = {g: v for g, v in groups.items() if len(v) >= min_size}
    return dict(sorted(kept.items(), key=lambda item: -len(item[1])))


def pay_dollars(job: dict) -> float | None:
    """The posting's pay in dollars (midpoint of a range); stored values are cents."""
    low, high = job.get("min_value"), job.get("max_value")
    if not low:
        return None
    return (low + high) / 200 if high else low / 100


def place(municipality, province) -> str | None:
    """'Montreal (QC)'; None when the municipality is unknown."""
    if not municipality:
        return None
    return f"{municipality} ({province})" if province else str(municipality)


@cache
def _employment_cleaner():
    """The scraper's normalize_employment_type, loaded from its own file by path.

    Not imported as utils.normalize: that module pulls in the scraper's
    settings.py, which would clash with wev-data/settings.py (see
    scraper_checks.py). utils/text_normalize.py needs only the standard library.
    """
    path = REPO / "wev-scraper" / "utils" / "text_normalize.py"
    spec = importlib.util.spec_from_file_location("scraper_text_normalize", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.normalize_employment_type


def employment_type(job: dict) -> str | None:
    """The posting's employment type, cleaned the way the scraper cleans it."""
    return _employment_cleaner()(job.get("employment_type"))


def governance_name(org: dict) -> str | None:
    code = org.get("governance_subtype")
    return subtype_name(code) if code else None


def present(values: Iterable) -> Counter:
    """Count values, leaving out unknowns (None or empty)."""
    return Counter(v for v in values if v)


# ---------------------------------------------------------------- drawing


def top_arg(description: str | None, default: int | None = DEFAULT_TOP) -> int | None:
    """Parse --top for a script run on its own (0 or less shows every value)."""
    parser = argparse.ArgumentParser(description=description, allow_abbrev=False)
    parser.add_argument(
        "--top",
        type=int,
        default=default,
        help="how many bars to show (0 = all)",
    )
    top = parser.parse_args().top
    return top if top and top > 0 else None


def save(fig, filename: str) -> Path:
    OUTPUT.mkdir(exist_ok=True)
    path = OUTPUT / filename
    fig.savefig(path, dpi=100, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {path.relative_to(REPO)}")
    return path


def bar_chart(
    counts: Counter,
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    filename: str,
    top: int | None = DEFAULT_TOP,
    width: float = 10,
    value_format: str = "%g",
) -> Path:
    """Horizontal bars, largest at the top, each labelled with its value."""
    items = counts.most_common(top)
    names = [str(k) for k, _ in items][::-1]
    values = [v for _, v in items][::-1]
    height = max(3.0, 0.3 * len(items) + 1.5)
    fig, ax = plt.subplots(figsize=(width, height))
    bars = ax.barh(names, values, height=0.7, color="tab:blue")
    ax.bar_label(bars, padding=3, fmt=value_format)
    ax.margins(x=0.08, y=0.01)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    fig.tight_layout()
    return save(fig, filename)


def share_chart(
    counts: Counter,
    *,
    title: str,
    legend_title: str,
    filename: str,
    horizontal: bool,
    min_label_share: float = 2.0,
) -> Path:
    """One 100% stacked bar of shares; segments under min_label_share % go unlabelled."""
    total = sum(counts.values())
    items = counts.most_common()
    if horizontal:
        fig, ax = plt.subplots(figsize=(17, 3))
    else:
        items = items[::-1]  # smallest at the bottom, as in a legend read top-down
        fig, ax = plt.subplots(figsize=(7, 5))
    start = 0.0
    for name, count in items:
        share = 100 * count / total
        if horizontal:
            bar = ax.barh([""], [share], left=start, label=name)
        else:
            bar = ax.bar(["SSE listings"], [share], bottom=start, label=name)
        if share >= min_label_share:
            ax.bar_label(bar, labels=[f"{share:.1f}%"], label_type="center")
        start += share
    if horizontal:
        ax.set_xlim(0, 100)
        ax.set_xlabel("Percentage of Listings")
        ax.legend(title=legend_title, bbox_to_anchor=(1.01, 1), loc="upper left")
    else:
        ax.set_ylim(0, 100)
        ax.set_ylabel("Percentage of Listings")
        handles, labels = ax.get_legend_handles_labels()
        ax.legend(handles[::-1], labels[::-1], title=legend_title, loc="upper right")
    ax.set_title(title)
    fig.tight_layout()
    return save(fig, filename)


def top_words(top: int | None) -> str:
    """'Top 30 ' for titles, or nothing when every value is shown."""
    return f"Top {top} " if top else ""


def group_share_chart(
    groups: dict[str, Counter],
    *,
    title: str,
    legend_title: str,
    filename: str,
    order: list[str] | None = None,
    min_label_share: float = 4.0,
) -> Path:
    """One 100% stacked bar per group (first group at the top).

    order fixes the segment order; otherwise segments run from most to least
    common overall. Segments under min_label_share % go unlabelled.
    """
    overall = sum(groups.values(), Counter())
    segments = order or [k for k, _ in overall.most_common()]
    names = [f"{g} (n={sum(c.values())})" for g, c in groups.items()][::-1]
    counts = list(groups.values())[::-1]
    fig, ax = plt.subplots(figsize=(14, 0.45 * len(groups) + 2))
    left = np.zeros(len(groups))
    for segment in segments:
        shares = np.array([100 * c[segment] / sum(c.values()) for c in counts])
        bars = ax.barh(names, shares, left=left, label=segment)
        labels = [f"{v:.0f}%" if v >= min_label_share else "" for v in shares]
        ax.bar_label(bars, labels=labels, label_type="center", fontsize=8)
        left += shares
    ax.set_xlim(0, 100)
    ax.set_xlabel("Percentage of Listings")
    ax.legend(title=legend_title, bbox_to_anchor=(1.01, 1), loc="upper left")
    ax.set_title(title)
    fig.tight_layout()
    return save(fig, filename)


def heatmap(
    values: np.ndarray,
    *,
    rows: list[str],
    columns: list[str],
    labels: list[list[str]],
    title: str,
    colorbar_label: str,
    filename: str,
    cmap: str = "Blues",
    vmin: float | None = None,
    vmax: float | None = None,
) -> Path:
    """A grid of coloured cells, each printed with its label. NaN cells stay blank."""
    fig, ax = plt.subplots(
        figsize=(0.55 * len(columns) + 4, 0.45 * len(rows) + 3)
    )
    image = ax.imshow(
        np.ma.masked_invalid(values), cmap=cmap, vmin=vmin, vmax=vmax, aspect="auto"
    )
    ax.set_xticks(range(len(columns)), columns, rotation=45, ha="right")
    ax.set_yticks(range(len(rows)), rows)
    for i, row in enumerate(labels):
        for j, text in enumerate(row):
            if text:
                ax.text(j, i, text, ha="center", va="center", fontsize=7)
    fig.colorbar(image, ax=ax, label=colorbar_label, shrink=0.8)
    ax.set_title(title)
    fig.tight_layout()
    return save(fig, filename)


def box_chart(
    groups: dict[str, list[float]],
    *,
    title: str,
    xlabel: str,
    filename: str,
) -> Path:
    """One horizontal box per group (first group at the top), outliers not drawn.

    Boxes show the middle half of the values and the line the median; the
    whiskers stop at 1.5 times the box width, so a few mis-read amounts do not
    stretch the axis.
    """
    names = [f"{g} (n={len(v)})" for g, v in groups.items()][::-1]
    fig, ax = plt.subplots(figsize=(11, 0.45 * len(groups) + 2))
    ax.boxplot(list(groups.values())[::-1], vert=False, showfliers=False)
    ax.set_yticks(range(1, len(names) + 1), names)
    ax.set_xlabel(xlabel)
    ax.set_title(title)
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    return save(fig, filename)
