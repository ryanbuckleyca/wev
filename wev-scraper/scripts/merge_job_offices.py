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
    "employment_type, source_id, close_date"
)


def _split(group: NearDupeCluster, max_days: int) -> list[NearDupeCluster]:
    """Split a cluster into groups where every pair is the same posting.

    Matching isn't transitive: full time ~ unknown and unknown ~ part time
    don't make full time ~ part time. Best rows go first; a row joins the first
    group it matches every member of. Rows left alone aren't merged."""
    parts: list[list[dict]] = []
    for job in group.jobs:  # already best row first
        for part in parts:
            if all(is_other_office_pair(job, other, max_days=max_days) for other in part):
                part.append(job)
                break
        else:
            parts.append([job])
    return [NearDupeCluster(group.org_key, group.org_label, p) for p in parts if len(p) > 1]


def find_office_groups(
    jobs: list[dict], *, max_days: int = 21
) -> tuple[list[NearDupeCluster], list[NearDupeCluster]]:
    """Groups of one posting at several places, and the clusters that had to be split."""
    groups: list[NearDupeCluster] = []
    split: list[NearDupeCluster] = []
    for cluster in cluster_near_duplicate_jobs(jobs, max_days=max_days, pair=is_other_office_pair):
        parts = _split(cluster, max_days)
        if len(parts) != 1 or len(parts[0].jobs) != len(cluster.jobs):
            split.append(cluster)
        groups += parts
    return groups, split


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
        # A secondary place without its own link uses the job's main link
        # ("fallback"), which it keeps when it moves, unless the kept job
        # already has a link of its own for that place.
        {
            **r["places"],
            "listing_url": job.get("listing_url") if r.get("is_primary") else r.get("listing_url") or job.get("listing_url"),
            "fallback": not r.get("is_primary") and not r.get("listing_url"),
        }
        for r in rows
        if r.get("places")
    ]


def _carry_dates(keep: dict, copies: list[dict]) -> None:
    ids = [keep["id"], *(c["id"] for c in copies)]
    rows = supabase.table("jobs").select("id, date_posted, close_date").in_("id", ids).execute().data or []
    current = next((r for r in rows if r["id"] == keep["id"]), None)
    if current is None:
        return
    update = {}
    for field in ("date_posted", "close_date"):
        # ISO date text sorts in date order.
        values = [r[field] for r in rows if r.get(field)]
        if values and max(values) != current.get(field):
            update[field] = max(values)
    if update:
        # Only if the kept job still has the date read above, so a scrape that
        # moved it forward meanwhile isn't undone.
        query = supabase.table("jobs").update(update).eq("id", keep["id"])
        old = current.get("date_posted")
        query = query.eq("date_posted", old) if old else query.is_("date_posted", "null")
        query.execute()
        keep.update(update)


def merge_offices(keep: dict, copies: list[dict], placeless: list[str] | None = None) -> list[str]:
    """Add each copy's places to keep, then remove the copy. Returns the ids removed.

    A copy that changed since it was read (a scrape moved it) is left in place.
    The kept job takes the newest posting date and latest deadline of the group
    first, so merging never makes a live posting look old or closed.
    A copy with no place row to move is left, and its id added to `placeless`."""
    copy_places = {}
    for copy in copies:
        copy_places[copy["id"]] = _places(copy)
        if not copy_places[copy["id"]]:
            # Its location text has no place row to move, so deleting it would
            # lose that location. Leave it for a person to fix.
            print(f"  left {copy['id']}: its location ({copy.get('location') or '?'}) has no place to move")
            if placeless is not None:
                placeless.append(copy["id"])
    copies = [c for c in copies if copy_places[c["id"]]]
    _carry_dates(keep, copies)
    kept_links = {
        (p.get("municipality"), p.get("province")): p["listing_url"]
        for p in _places(keep)
        if p.get("listing_url")
    }
    removed = []
    for copy in copies:
        for place in copy_places[copy["id"]]:
            link = place.get("listing_url")
            if place.get("fallback") and kept_links.get((place.get("municipality"), place.get("province"))):
                link = None  # the kept job's own link for this place stays
            supabase.rpc(
                "add_job_location",
                {
                    "p_job_id": keep["id"],
                    "p_municipality": place.get("municipality"),
                    "p_province": place.get("province"),
                    "p_lat": place.get("lat"),
                    "p_lng": place.get("lng"),
                    "p_accuracy": place.get("geocode_accuracy_type"),
                    "p_listing_url": link,
                },
            ).execute()
            if link:
                # A later copy's fallback mustn't replace this office's own link.
                kept_links.setdefault((place.get("municipality"), place.get("province")), link)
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
    groups, split = find_office_groups(jobs, max_days=args.days)
    if split:
        print("Split, since not every pair matches (check the rest with scripts.review_near_duplicate_jobs):")
        for group in split:
            print(f"  {group.org_label} — {group.jobs[0].get('job_title')}: "
                  f"{'; '.join(sorted({place_label(j) for j in group.jobs}))}")
        print()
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
    unplaced = 0
    for group in groups:
        keep, *rest = sorted(group.jobs, key=job_quality_score, reverse=True)
        places = sorted({place_label(j) for j in group.jobs})
        print(f"{group.org_label} — {keep.get('job_title')}")
        print(f"  keep   {keep['id']}  {place_label(keep)}  {keep.get('listing_url')}")
        for job in rest:
            print(f"  merge  {job['id']}  {place_label(job)}  {job.get('listing_url')}")
        print(f"  places: {'; '.join(places)}")
        if args.apply:
            placeless: list[str] = []
            removed = merge_offices(keep, rest, placeless)
            skipped += len(rest) - len(removed) - len(placeless)
            unplaced += len(placeless)
            print(f"  merged {len(removed)} of {len(rest)}")
        print()

    if unplaced:
        print(f"{unplaced} rows have a location with no place to move; fix their location, then run again.")
    if not args.apply:
        print("Nothing changed. Run with --apply to merge.")
    elif skipped:
        print(f"{skipped} rows changed since they were read and were left; run again.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
