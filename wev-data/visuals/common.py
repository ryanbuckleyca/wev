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
from collections.abc import Callable, Iterable
from functools import cache
from itertools import combinations
from pathlib import Path
from typing import Any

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
from sector_names import is_small, sector_name, with_count  # noqa: E402,F401
from source_names import job_boards as _job_boards, source_name  # noqa: E402,F401
import settings  # noqa: E402
from reposts import drop_reposts  # noqa: E402

DEFAULT_TOP = 30


# ---------------------------------------------------------------- loading


@cache
def _backup(table: str) -> list[dict]:
    with (BACKUPS / f"backup_public_{table}.json").open() as f:
        return json.load(f)


@cache
def sse_jobs() -> list[dict]:
    """Postings marked SSE (an unknown is_sse counts as not SSE), reposts once."""
    return drop_reposts([j for j in _backup("jobs") if j.get("is_sse") is True])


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


def job_organization(job: dict) -> dict:
    return organizations_by_id().get(job.get("organization_id")) or {}


@cache
def all_jobs() -> list[dict]:
    """Every posting in the backup, SSE or not, reposts once."""
    return drop_reposts(_backup("jobs"), by_sse=True)


def job_source(job: dict) -> str:
    """The job board the posting was scraped from, by name."""
    return source_name(job.get("source_id"))


def job_boards(job: dict) -> list[str]:
    """Every board the job was seen on, by name (job_sightings; its own board at least)."""
    return _job_boards(job)


def share_heatmap(groups: dict[str, list], title: str, filename: str, column_label: str) -> Path:
    """Rows = groups (e.g. sources), columns = the values seen, each cell the % of
    that row's postings. Small rows are labelled; the colour scale is set by the
    rows with enough postings, so one posting in a 4-posting row does not wash
    out the rest."""
    columns = [c for c, _ in Counter(v for vs in groups.values() for v in vs if v).most_common()]
    shares = np.array(
        [[100 * Counter(vs)[c] / len(vs) for c in columns] for vs in groups.values()]
    )
    large = [row.max() for row, vs in zip(shares, groups.values(), strict=True) if not is_small(len(vs))]
    return heatmap(
        shares,
        rows=[with_count(g, len(vs)) for g, vs in groups.items()],
        columns=columns,
        labels=[[("<1" if v < 0.5 else f"{v:.0f}") if v else "" for v in row] for row in shares],
        title=title,
        colorbar_label=f"% of the row's SSE postings ({column_label})",
        filename=filename,
        vmin=0,
        vmax=max(large, default=None),
        extend="max",
    )


def job_sector(job: dict) -> str | None:
    """The sector of the posting's organization, by name."""
    return sector_name(job_organization(job).get("sector_id"))


def by_group(rows: Iterable[tuple]) -> dict[str, list]:
    """(group, value) pairs -> {group: values}, largest group first.

    Every group is kept; charts label the ones under settings.MIN_SAMPLE_SIZE
    as small samples (sector_names.with_count). Rows whose group is unknown
    are left out.
    """
    groups: dict[str, list] = {}
    for group, value in rows:
        if group:
            groups.setdefault(group, []).append(value)
    return dict(sorted(groups.items(), key=lambda item: -len(item[1])))


def plausible_pay(job: dict, unit: str) -> float | None:
    """The posting's pay per `unit` ("HOUR", "YEAR") in dollars, midpoint of the
    range, or None when it is not quoted that way or either end falls outside
    settings.PAY_RANGE (a mis-read amount, e.g. a salary stored as hourly)."""
    if job.get("unit_text") != unit or not job.get("min_value"):
        return None
    low_limit, high_limit = settings.PAY_RANGE[unit]
    ends = [v / 100 for v in (job.get("min_value"), job.get("max_value")) if v]
    if not all(low_limit <= end <= high_limit for end in ends):
        return None
    return sum(ends) / len(ends)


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


def work_arrangement(value) -> str | None:
    """A posting's work arrangement as the charts name it.

    The scraper stores "office" whenever a posting gives no sign of remote or
    hybrid work (wev-scraper/utils/normalize.py), so "office" also covers
    postings that never say; it is labelled that way here.
    """
    return "office or not stated" if value == "office" else value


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
    label: Callable[[Any], str] = str,
) -> Path:
    """Horizontal bars, largest at the top, each labelled with its value.

    Each key keeps its own bar even if two keys get the same label."""
    items = counts.most_common(top)
    names = [label(k) for k, _ in items][::-1]
    values = [v for _, v in items][::-1]
    height = max(3.0, 0.3 * len(items) + 1.5)
    fig, ax = plt.subplots(figsize=(width, height))
    bars = ax.barh(range(len(names)), values, height=0.7, color="tab:blue")
    ax.set_yticks(range(len(names)), names)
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
    names = [with_count(g, sum(c.values())) for g, c in groups.items()][::-1]
    counts = list(groups.values())[::-1]
    small = [is_small(sum(c.values())) for c in counts]
    fig, ax = plt.subplots(figsize=(14, 0.45 * len(groups) + 2))
    left = np.zeros(len(groups))
    for segment in segments:
        shares = np.array([100 * c[segment] / sum(c.values()) for c in counts])
        bars = ax.barh(names, shares, left=left, label=segment)
        for bar, faint in zip(bars, small, strict=True):
            if faint:  # small samples drawn paler
                bar.set_alpha(0.45)
        labels = [f"{v:.0f}%" if v >= min_label_share else "" for v in shares]
        ax.bar_label(bars, labels=labels, label_type="center", fontsize=8)
        left += shares
    ax.set_xlim(0, 100)
    ax.set_xlabel("Percentage of Listings")
    legend = ax.legend(title=legend_title, bbox_to_anchor=(1.01, 1), loc="upper left")
    for handle in legend.legend_handles:  # not the paler small-sample shade
        if handle is not None:
            handle.set_alpha(1)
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
    extend: str = "neither",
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
                # White on dark cells so every number stays legible.
                shade = float(np.asarray(image.norm(values[i, j]))) if np.isfinite(values[i, j]) else 0.0
                dark = abs(shade - 0.5) > 0.35 if vmin is not None and vmin < 0 else shade > 0.6
                ax.text(j, i, text, ha="center", va="center", fontsize=7, color="white" if dark else "black")
    fig.colorbar(image, ax=ax, label=colorbar_label, shrink=0.8, extend=extend)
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
    stretch the axis. Groups with fewer than settings.MIN_SAMPLE_SIZE values
    show each value as a dot instead: a box drawn from two or three values
    would look like a finding.
    """
    order = list(groups)[::-1]
    fig, ax = plt.subplots(figsize=(11, 0.45 * len(groups) + 2))
    for y, group in enumerate(order, start=1):
        values = groups[group]
        if is_small(len(values)):
            ax.scatter(values, [y] * len(values), s=22, color="#1f77b4", alpha=0.7, zorder=3)
        else:
            ax.boxplot([values], positions=[y], orientation="horizontal", showfliers=False, widths=0.5)
    ax.set_yticks(range(1, len(order) + 1), [with_count(g, len(groups[g])) for g in order])
    ax.set_xlabel(xlabel)
    ax.set_title(title)
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    return save(fig, filename)
