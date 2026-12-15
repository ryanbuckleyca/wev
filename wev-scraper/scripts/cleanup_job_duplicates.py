#!/usr/bin/env python
"""Clean up duplicate jobs based on listing_url.

Usage:
    python -m scripts.cleanup_job_duplicates --dry-run          # preview (test DB)
    python -m scripts.cleanup_job_duplicates                    # delete dupes (test DB)
    python -m scripts.cleanup_job_duplicates --prod --dry-run   # preview (prod DB)
    python -m scripts.cleanup_job_duplicates --prod             # delete dupes (prod DB)
"""

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run

# --prod must load .env.production before utils.db is imported, or the
# client is built from the local .env settings.
if "--prod" in sys.argv[1:]:
    confirm_prod_run(full_prod=True)
    bootstrap_prod_from_argv(sys.argv[1:], Path(__file__))
    print("Using PRODUCTION database")
else:
    print("Using TEST database")

from utils.db import fetch_all_rows, supabase


def _row_quality_score(job: dict) -> tuple:
    """Higher score = more data. Used to pick the best row to keep.

    jobs.values is not scored: a job's values are its employer's, and new rows
    never get them, so ranking on it would keep an older, emptier duplicate.
    """
    has_summary = bool((job.get("summary") or "").strip())
    has_description = bool((job.get("description") or "").strip())
    return (has_summary, has_description, job.get("scraped_at", ""))


def cleanup_job_duplicates(dry_run: bool = False):
    """Find and remove duplicate jobs. Keeps the row with the most data."""

    print("Fetching all jobs (paginated)...")
    jobs = fetch_all_rows(
        "jobs",
        "id, organization, job_title, listing_url, values, summary, description, scraped_at",
    )
    print(f"Total jobs: {len(jobs)}")

    groups: dict[str, list[dict]] = defaultdict(list)
    for job in jobs:
        url = (job.get("listing_url") or "").strip().rstrip("/")
        if url:
            groups[url].append(job)

    ids_to_delete: list[str] = []
    for url, group in sorted(groups.items()):
        if len(group) <= 1:
            continue
        group.sort(key=_row_quality_score, reverse=True)
        keeper = group[0]
        dupes = group[1:]
        print(f"\n  Keep: {url} (id={keeper['id']})")
        for d in dupes:
            print(f"  Delete: id={d['id']}")
            ids_to_delete.append(d["id"])

    if not ids_to_delete:
        print("\nNo duplicates found.")
        return

    print(f"\nDuplicates to delete: {len(ids_to_delete)}")
    print(f"Jobs remaining after cleanup: {len(jobs) - len(ids_to_delete)}")

    if dry_run:
        print("DRY RUN — no rows deleted.")
        return

    batch_size = 100
    deleted = 0
    for i in range(0, len(ids_to_delete), batch_size):
        batch = ids_to_delete[i : i + batch_size]
        try:
            resp = supabase.table("jobs").delete().in_("id", batch).execute()
            n = len(resp.data) if resp.data else 0
            deleted += n
            print(f"  Batch {i // batch_size + 1}: deleted {n}")
        except Exception as e:
            print(f"  Batch {i // batch_size + 1}: error — {e}")

    print(f"\nDone. Deleted {deleted} duplicate rows.")


def main():
    parser = argparse.ArgumentParser(
        description="Remove duplicate jobs by listing_url, keeping the best row."
    )
    parser.add_argument("--prod", action="store_true", help="Use production database (confirmed at startup).")
    parser.add_argument("--dry-run", action="store_true", help="Preview what would be deleted without actually deleting.")
    args = parser.parse_args()
    cleanup_job_duplicates(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
