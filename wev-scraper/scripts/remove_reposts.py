#!/usr/bin/env python
r"""Find job ads reposted under a new id, and remove the older copies.

Boards like Work in Nonprofits repost the same ad every few weeks under a new
listing id, and the same ad can run on two boards. Before save_job updated the
one row for a job (utils.db._find_same_job), the copies piled up: one job
counted three or five times in every chart. This removes the copies already
saved, on any board; each removed copy's links move to the kept job in
job_sightings, so the count of jobs per board is unchanged.

A repost is the same employer and the same role title, not in a different
city (a different city is a separate opening). The newest copy is kept: its
link is the one still live. Two steps, so a person sees everything first:

1. Plan: write reviews/reposts_<time>.json and a readable .md. No writes.
   - "plain": same city, same pay and the same description. Removed on apply.
   - "to_confirm": something differs (reworded description, changed pay, a
     city on only one copy). Each has "confirmed": false; set true on the
     ones that really are the same job. Unconfirmed ones are never removed.
     Copies that differ only in wording and are at least 95% alike come
     pre-marked "confirmed": true; set false on any that are separate jobs.
2. Apply: --apply-plan <that .json> moves each older copy's sightings to the
   kept job, then deletes the copy (its skills and matches go with it). Run
   the job_sightings migration first. Hiring rounds (jobs.posting_rounds) are
   not worked out for copies already saved; they count from now on. A copy is skipped if its kept copy is gone or
   either has changed since the plan (listing_url or date_posted).

Usage (from wev-scraper/):
    venv/bin/python -m scripts.remove_reposts --prod                     # plan (read-only)
    venv/bin/python -m scripts.remove_reposts --prod \\
        --apply-plan reviews/reposts_<time>.json                         # delete
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from settings import ensure_env_loaded

ensure_env_loaded()

from utils.env import is_truthy_env  # noqa: E402
from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run  # noqa: E402


def _writes(argv: list[str]) -> bool:
    """True for --apply-plan FILE and --apply-plan=FILE alike."""
    return any(a == "--apply-plan" or a.startswith("--apply-plan=") for a in argv)


# Ask before deleting in production however it was chosen: --prod, or
# USE_PROD_DB=1 already set in the environment.
if _writes(sys.argv[1:]) and ("--prod" in sys.argv[1:] or is_truthy_env("USE_PROD_DB")):
    confirm_prod_run(full_prod=True)
if "--prod" in sys.argv[1:]:
    bootstrap_prod_from_argv(sys.argv, Path(__file__))

from utils.db import supabase  # noqa: E402
from utils.job_near_dupes import (  # noqa: E402
    cities_same,
    description_is_thin,
    description_normalized,
    description_ratio,
    job_city_key,
    material_role_conflict,
    normalize_job_title_tokens,
    parse_job_date,
)

REVIEWS = Path(__file__).resolve().parents[1] / "reviews"
PAY = ("unit_text", "min_value", "max_value")
COLUMNS = (
    "id, organization_id, organization, job_title, is_sse, listing_url, date_posted, scraped_at, "
    "location, municipality, province, employment_type, description, " + ", ".join(PAY)
)
PAGE = 200
# Copies whose only difference is wording this close are pre-marked as the
# same ad (still listed for a person to see, and to unmark).
PREMARK_ALIKE = 0.95


def _fetch_jobs() -> list[dict]:
    rows: list[dict] = []
    last = None
    while True:
        query = supabase.table("jobs").select(COLUMNS).order("id").limit(PAGE)
        if last:
            query = query.gt("id", last)
        page = query.execute().data or []
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        last = page[-1]["id"]


def _newest_first(job: dict) -> tuple:
    return (parse_job_date(job.get("date_posted")) or date.min, job.get("scraped_at") or "")


def _group_key(job: dict) -> tuple | None:
    employer = job.get("organization_id") or (job.get("organization") or "").strip().lower()
    title = frozenset(normalize_job_title_tokens(job.get("job_title")))
    return (employer, title) if employer and title else None


def _same_place(a: dict, b: dict) -> bool | None:
    """True same city, False different cities, None when a city is missing."""
    if job_city_key(a) and job_city_key(b):
        return cities_same(a, b)
    if not job_city_key(a) and not job_city_key(b):
        return True
    return None


def _differences(kept: dict, copy: dict) -> list[str]:
    """What stops this copy being plainly the same ad; empty when it is."""
    why = []
    if _same_place(kept, copy) is None:
        why.append("city on only one copy")
    if tuple(kept.get(f) for f in PAY) != tuple(copy.get(f) for f in PAY):
        why.append("pay differs")
    if material_role_conflict(kept, copy):
        why.append("hours or job type differ")
    if description_is_thin(kept) or description_is_thin(copy):
        why.append("description missing or too short to compare")
    elif description_normalized(kept.get("description")) != description_normalized(copy.get("description")):
        why.append(f"description reworded ({description_ratio(kept.get('description'), copy.get('description')):.0%} alike)")
    return why


def _summary(job: dict) -> dict:
    return {
        "id": job["id"],
        "date_posted": job.get("date_posted"),
        "listing_url": job.get("listing_url"),
        "city": job_city_key(job),
    }


def plan_reposts(jobs: list[dict]) -> tuple[list[dict], list[dict]]:
    """(plain, to_confirm): one entry per older copy, naming the copy kept."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for job in jobs:
        key = _group_key(job)
        if key:
            groups[key].append(job)

    plain, to_confirm = [], []
    for rows in groups.values():
        if len(rows) < 2:
            continue
        kept: list[dict] = []
        for job in sorted(rows, key=_newest_first, reverse=True):
            match = next((k for k in kept if _same_place(k, job) is not False), None)
            if match is None:  # the newest copy of an opening, or another city's
                kept.append(job)
                continue
            entry = {
                "title": job.get("job_title"),
                "organization": job.get("organization"),
                "is_sse": bool(job.get("is_sse")),
                "keep": _summary(match),
                "remove": _summary(job),
            }
            why = _differences(match, job)
            if why:
                alike = description_ratio(match.get("description"), job.get("description"))
                entry["why"] = "; ".join(why)
                entry["confirmed"] = len(why) == 1 and why[0].startswith("description reworded") and alike >= PREMARK_ALIKE
                entry["premarked"] = entry["confirmed"]
                to_confirm.append(entry)
            else:
                plain.append(entry)
    return plain, to_confirm


def _rows(entries: list[dict], why: bool = False) -> list[str]:
    head = "| Posting | Kept (newest) | Removed |" + (" Differs |" if why else "")
    lines = [head, "|---|---|---|" + ("---|" if why else "")]
    for e in entries:
        name = f"{e['title'] or '?'} ({e['organization'] or '?'})".replace("|", "/")
        keep = f"{e['keep']['date_posted']} {e['keep']['city'] or ''}".strip()
        gone = f"{e['remove']['date_posted']} {e['remove']['city'] or ''}".strip()
        lines.append(f"| {name} | {keep} | {gone} |" + (f" {e['why']} |" if why else ""))
    return lines


def write_plan(plain: list[dict], to_confirm: list[dict], scanned: int) -> Path:
    REVIEWS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    path = REVIEWS / f"reposts_{stamp}.json"
    path.write_text(json.dumps({"scanned": scanned, "plain": plain, "to_confirm": to_confirm}, indent=2, ensure_ascii=False))
    premarked = [e for e in to_confirm if e.get("premarked")]
    unmarked = [e for e in to_confirm if not e.get("premarked")]
    lines = [
        f"# Repost plan ({stamp})",
        "",
        f"Checked {scanned} postings. Nothing has been deleted. The newest copy of each ad is kept.",
        "",
        f"## Plainly the same ad ({len(plain)}; {sum(e['is_sse'] for e in plain)} SSE): removed on apply",
        "",
        *_rows(plain),
        "",
        f"## Pre-marked: only the wording differs, {PREMARK_ALIKE:.0%}+ alike ({len(premarked)}; "
        f"{sum(e['is_sse'] for e in premarked)} SSE): removed on apply unless unmarked",
        "",
        'In the .json these have `"confirmed": true`; set it to false on any that are separate jobs.',
        "",
        *_rows(premarked, why=True),
        "",
        f"## To confirm ({len(unmarked)}; {sum(e['is_sse'] for e in unmarked)} SSE): removed only once confirmed",
        "",
        'In the .json, set `"confirmed": true` on each one that really is the same job;',
        "the rest are left as they are.",
        "",
        *_rows(unmarked, why=True),
    ]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n")
    return path


def _unchanged(row: dict) -> bool:
    """The row still exists with the same link and date as in the plan."""
    found = (
        supabase.table("jobs").select("id, listing_url, date_posted").eq("id", row["id"]).execute().data or []
    )
    return bool(found) and all(found[0].get(f) == row.get(f) for f in ("listing_url", "date_posted"))


def apply_plan(path: Path) -> int:
    """Delete the plain older copies and the confirmed ones. Exit 1 if any were skipped."""
    plan = json.loads(path.read_text())
    confirmed = [e for e in plan.get("to_confirm", []) if e.get("confirmed") is True]
    left = len(plan.get("to_confirm", [])) - len(confirmed)
    removed = skipped = 0
    for e in plan["plain"] + confirmed:
        if not (_unchanged(e["keep"]) and _unchanged(e["remove"])):
            print(f"  skipped {e['remove']['id']} ({e['title']}): changed or gone since the plan")
            skipped += 1
            continue
        # Keep the copy's links (and so its board's count) on the job we keep.
        supabase.table("job_sightings").update({"job_id": e["keep"]["id"]}).eq(
            "job_id", e["remove"]["id"]
        ).execute()
        supabase.table("jobs").delete().eq("id", e["remove"]["id"]).execute()
        removed += 1
    print(f"Removed {removed} older copies; skipped {skipped}; left {left} unconfirmed.")
    return 1 if skipped else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0], allow_abbrev=False)
    parser.add_argument("--prod", action="store_true", help="Use the production database")
    parser.add_argument("--apply-plan", type=Path, metavar="FILE", help="delete the copies in a saved plan")
    args = parser.parse_args(argv)

    if args.apply_plan:
        return apply_plan(args.apply_plan)

    jobs = _fetch_jobs()
    plain, to_confirm = plan_reposts(jobs)
    path = write_plan(plain, to_confirm, len(jobs))
    print(f"Checked {len(jobs)} postings: {len(plain)} plain reposts, {len(to_confirm)} to confirm.")
    print(f"Plan: {path}\n      {path.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
