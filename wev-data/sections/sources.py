"""Part 10: where the postings come from - each job board's share, sectors and governance."""

from __future__ import annotations

import pandas as pd

from dataset import Dataset
from governance_names import subtype_name
from sector_names import is_small, sector_name
from settings import MIN_SAMPLE_SIZE
from source_names import job_boards

TOP = 3  # sectors / governance types listed per source


def _top(values: pd.Series, name, n: int) -> str:
    counts = values.dropna().value_counts()
    known = int(counts.sum())
    if not known:
        return "none known"
    def pct(v: int) -> str:
        share = 100 * v / known
        return "<1%" if share < 0.5 else f"{share:.0f}%"

    return ", ".join(f"{name(k)} {pct(v)}" for k, v in counts.head(n).items())


def run(data: Dataset) -> None:
    print("\n\n" + "=" * 80)
    print("PART 10: WHERE THE POSTINGS COME FROM")
    print("=" * 80)
    print("""
Every posting was scraped from a job board (a "source"). Boards differ in who
posts on them, so the mix of sources shapes every other number in this report.
The first table counts every posting in the database (reposts once); the
rest count the SSE postings with at least one skill, the base of Parts 2-9,
so a board's count there can be a little lower. A job that ran on two boards
counts once for each board, so the board rows add up to more than the
number of jobs.
""")

    all_jobs = pd.DataFrame(data.all_jobs)
    all_jobs["_source"] = [job_boards(job) for job in data.all_jobs]
    all_jobs = all_jobs.explode("_source")
    status = all_jobs["is_sse"].map({True: "sse", False: "not"}).fillna("unknown")
    table = pd.crosstab(all_jobs["_source"], status)
    for column in ("sse", "not", "unknown"):
        if column not in table:
            table[column] = 0
    table["total"] = table[["sse", "not", "unknown"]].sum(axis=1)
    table = table.sort_values("sse", ascending=False)

    print("Postings by source")
    print("-" * 80)
    print(f"  {'Source':<34} {'All':>6} {'SSE':>6} {'SSE %':>6} {'Share of SSE':>13}")
    n_sse = int(table["sse"].sum())
    for source, row in table.iterrows():
        sse_share = 100 * row["sse"] / row["total"] if row["total"] else 0
        of_sse = 100 * row["sse"] / n_sse if n_sse else 0
        print(
            f"  {str(source)[:34]:<34} {row['total']:6d} {row['sse']:6d} {sse_share:5.0f}% {of_sse:12.1f}%"
        )
    unknown = int(table["unknown"].sum())
    if unknown:
        print(f"  ({unknown} postings not yet classified SSE or not)")

    sse = data.jobs_with_orgs.copy()
    sse["_source"] = [job_boards(job) for job in sse.to_dict("records")]
    sse = sse.explode("_source")
    print(f"\nSectors and governance of each source's SSE postings (top {TOP}; * = fewer than {MIN_SAMPLE_SIZE})")
    print("-" * 80)
    for source, rows in sorted(sse.groupby("_source"), key=lambda item: -len(item[1])):
        mark = " *" if is_small(len(rows)) else ""
        print(f"  {source}{mark} (n={len(rows)})")
        print(f"      sectors:    {_top(rows['sector_id'], sector_name, TOP)}")
        print(f"      governance: {_top(rows['governance_subtype'], subtype_name, TOP)}")
