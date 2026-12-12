#!/usr/bin/env python
"""Re-check saved jobs marked "office" against their posting text.

The work type used to come from the location field only, so a posting that
says "hybrid" or "fully remote" in its body was stored as "office". This
applies ``utils.location_parser.work_type_from_text`` to those jobs. Only
"office" jobs are changed, and only when the posting clearly says otherwise.

Dry run by default: prints what would change. ``--write`` saves the changes
and queues match recalculation for changed SSE jobs.

Usage:
    python -m scripts.backfill_work_type                  # test DB, dry run
    python -m scripts.backfill_work_type --write
    CONFIRM_PROD_RUN=YES python -m scripts.backfill_work_type --prod
    CONFIRM_PROD_RUN=YES python -m scripts.backfill_work_type --prod --write
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run

if "--prod" in sys.argv[1:]:
    confirm_prod_run(full_prod=True)
    bootstrap_prod_from_argv(sys.argv[1:], Path(__file__))

from utils.db import fetch_all_rows, supabase  # noqa: E402
from utils.location_parser import work_type_from_text  # noqa: E402


def planned_changes(jobs: list[dict]) -> list[dict]:
    """Office jobs whose posting text says hybrid or remote."""
    changes = []
    for job in jobs:
        if job.get("work_type") != "office":
            continue
        new = work_type_from_text(job.get("description"))
        if new:
            changes.append({"id": job["id"], "work_type": new, "is_sse": job.get("is_sse")})
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prod", action="store_true")
    parser.add_argument("--write", action="store_true", help="Save the changes.")
    args = parser.parse_args()

    jobs = fetch_all_rows("jobs", "id,work_type,is_sse,description")
    changes = planned_changes(jobs)
    office = sum(1 for j in jobs if j.get("work_type") == "office")
    counts = Counter(c["work_type"] for c in changes)
    print(f"{len(jobs)} jobs, {office} marked office; {len(changes)} to change: {dict(counts)}")
    if not args.write:
        print("Dry run: nothing saved. Re-run with --write to save.")
        return

    for n, change in enumerate(changes, 1):
        supabase.table("jobs").update({
            "work_type": change["work_type"],
            "is_remote": change["work_type"] == "remote",
        }).eq("id", change["id"]).eq("work_type", "office").execute()
        if change.get("is_sse"):
            try:
                supabase.rpc("enqueue_job_match_recalc", {"p_job_id": change["id"]}).execute()
            except Exception as e:  # noqa: BLE001 - recalculation catches up later
                print(f"  ! could not queue match recalc for {change['id'][:8]}: {e}")
        if n % 200 == 0:
            print(f"  {n}/{len(changes)} saved")
    print(f"Saved {len(changes)} changes.")


if __name__ == "__main__":
    main()
