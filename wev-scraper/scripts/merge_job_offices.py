#!/usr/bin/env python
"""Merge one posting listed once per city into one job with several places.

Boards like Eco Canada list one requisition under a new link for each office.
This finds those copies (same employer, same role, the same text, another
place: utils.job_near_dupes.is_other_office_pair), keeps the best row, adds
the other rows' places to it, moves their links and bookmarks, and deletes
them. New postings are merged as they are saved (utils.db.save_job).

Usage:
    ./venv/bin/python -m scripts.merge_job_offices            # list what would merge
    ./venv/bin/python -m scripts.merge_job_offices --apply    # merge

Run --apply while no scrape is running.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlparse

from utils.prod_env import bootstrap_prod_from_argv, database_name

bootstrap_prod_from_argv(sys.argv[1:], Path(__file__))

from scripts.remove_reposts import _remove  # noqa: E402
from utils.db import fetch_all_rows, supabase  # noqa: E402
from utils.job_near_dupes import (  # noqa: E402
    NearDupeCluster,
    cluster_near_duplicate_jobs,
    is_other_office_pair,
    job_quality_score,
)

_JOB_COLUMNS = (
    "id, organization, organization_id, job_title, listing_url, date_posted, "
    "description, summary, scraped_at, location, municipality, province, "
    "employment_type, source_id"
)


def find_office_groups(jobs: list[dict], *, max_days: int = 21) -> list[NearDupeCluster]:
    """Groups of one posting at several places, best row first."""
    return cluster_near_duplicate_jobs(jobs, max_days=max_days, pair=is_other_office_pair)


def _on_host(job: dict, hosts: list[str]) -> bool:
    host = urlparse(job.get("listing_url") or "").hostname or ""
    return any(host == h or host.endswith("." + h) for h in hosts)


def place_label(job: dict) -> str:
    return ", ".join(p for p in (job.get("municipality"), job.get("province")) if p) or (job.get("location") or "?")


def _places(job: dict) -> list[dict]:
    """The job's places, each with its own posting (the job's own for its main place)."""
    rows = (
        supabase.table("job_locations")
        .select("is_primary, listing_url, places(municipality, province, lat, lng, geocode_accuracy_type)")
        .eq("job_id", job["id"])
        .execute()
        .data
        or []
    )
    return [
        {**r["places"], "listing_url": job.get("listing_url") if r.get("is_primary") else r.get("listing_url")}
        for r in rows
        if r.get("places")
    ]


def merge_offices(keep: dict, copies: list[dict]) -> list[str]:
    """Add each copy's places to keep, then remove the copy. Returns the ids removed.

    A copy that changed since it was read (a scrape moved it) is left in place."""
    removed = []
    for copy in copies:
        for place in _places(copy):
            supabase.rpc(
                "add_job_location",
                {
                    "p_job_id": keep["id"],
                    "p_municipality": place.get("municipality"),
                    "p_province": place.get("province"),
                    "p_lat": place.get("lat"),
                    "p_lng": place.get("lng"),
                    "p_accuracy": place.get("geocode_accuracy_type"),
                    "p_listing_url": place.get("listing_url"),
                },
            ).execute()
        if _remove(keep["id"], copy):
            removed.append(copy["id"])
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Merge (default: only list).")
    parser.add_argument("--days", type=int, default=21, help="Max days between postings (default 21).")
    parser.add_argument(
        "--skip-host",
        action="append",
        default=[],
        metavar="HOST",
        help="Leave groups with a posting on this site for the review tool (repeatable).",
    )
    args = parser.parse_args(argv)

    print(f"Using {database_name()}")
    jobs = fetch_all_rows("jobs", _JOB_COLUMNS)
    groups = find_office_groups(jobs, max_days=args.days)
    left = [g for g in groups if any(_on_host(j, args.skip_host) for j in g.jobs)]
    groups = [g for g in groups if g not in left]
    if left:
        print(f"Left for scripts.review_near_duplicate_jobs (on {', '.join(args.skip_host)}):")
        for group in left:
            print(f"  {group.org_label} — {group.jobs[0].get('job_title')}: "
                  f"{'; '.join(sorted({place_label(j) for j in group.jobs}))}")
        print()
    copies = sum(len(g.jobs) - 1 for g in groups)
    print(f"{len(jobs)} jobs: {len(groups)} postings listed at several places, {copies} extra rows.\n")

    skipped = 0
    for group in groups:
        keep, *rest = sorted(group.jobs, key=job_quality_score, reverse=True)
        places = sorted({place_label(j) for j in group.jobs})
        print(f"{group.org_label} — {keep.get('job_title')}")
        print(f"  keep   {keep['id']}  {place_label(keep)}  {keep.get('listing_url')}")
        for job in rest:
            print(f"  merge  {job['id']}  {place_label(job)}  {job.get('listing_url')}")
        print(f"  places: {'; '.join(places)}")
        if args.apply:
            removed = merge_offices(keep, rest)
            skipped += len(rest) - len(removed)
            print(f"  merged {len(removed)} of {len(rest)}")
        print()

    if not args.apply:
        print("Nothing changed. Run with --apply to merge.")
    elif skipped:
        print(f"{skipped} rows changed since they were read and were left; run again.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
