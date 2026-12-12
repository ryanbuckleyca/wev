#!/usr/bin/env python
"""Re-check saved jobs marked "office" against their posting text.

The work type used to come from the location field only, so a posting that
says "hybrid" or "fully remote" in its body was stored as "office". This
applies ``utils.location_parser.work_type_from_text`` to those jobs. Only
"office" jobs are changed, and only when the posting clearly says otherwise.

Dry run by default. Every planned change (job id, title, new type and the
words that decided it) is written to a CSV, and the first few are printed, so
a person can check them before ``--write``. ``--write`` saves the changes,
queues match recalculation for changed SSE jobs, and keeps the same CSV as the
record of what changed. A second CSV, ``*_applied.csv``, lists only the rows
actually updated with their previous work_type and is_remote: to undo, set
each listed id back to those two values.

Usage:
    python -m scripts.backfill_work_type                  # test DB, dry run
    python -m scripts.backfill_work_type --write
    CONFIRM_PROD_RUN=YES python -m scripts.backfill_work_type --prod
    CONFIRM_PROD_RUN=YES python -m scripts.backfill_work_type --prod --write
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run

if "--prod" in sys.argv[1:]:
    confirm_prod_run(full_prod=True)
    bootstrap_prod_from_argv(sys.argv[1:], Path(__file__))

from utils.db import fetch_all_rows, supabase  # noqa: E402
from utils.location_parser import work_type_evidence  # noqa: E402

CSV_FIELDS = ["id", "job_title", "organization", "old_work_type", "old_is_remote",
              "work_type", "evidence"]
PRINT_LIMIT = 40


def planned_changes(jobs: list[dict]) -> list[dict]:
    """Office jobs whose posting text says hybrid or remote."""
    changes = []
    for job in jobs:
        if job.get("work_type") != "office":
            continue
        new, evidence = work_type_evidence(job.get("description"))
        if new:
            changes.append({
                "id": job["id"],
                "job_title": job.get("job_title") or "",
                "organization": job.get("organization") or "",
                "old_work_type": "office",
                "old_is_remote": job.get("is_remote"),
                "work_type": new,
                "evidence": evidence,
                "is_sse": job.get("is_sse"),
            })
    return changes


def write_csv(changes: list[dict], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(changes)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prod", action="store_true")
    parser.add_argument("--write", action="store_true", help="Save the changes.")
    parser.add_argument("--csv", help="Where to write the list of changes.")
    args = parser.parse_args()

    jobs = fetch_all_rows(
        "jobs", "id,work_type,is_remote,is_sse,job_title,organization,description"
    )
    changes = planned_changes(jobs)
    office = sum(1 for j in jobs if j.get("work_type") == "office")
    counts = Counter(c["work_type"] for c in changes)
    print(f"{len(jobs)} jobs, {office} marked office; {len(changes)} to change: {dict(counts)}")
    for c in changes[:PRINT_LIMIT]:
        print(f"  {c['id'][:8]} -> {c['work_type']:<6} | {c['job_title'][:50]} | \"{c['evidence']}\"")
    if len(changes) > PRINT_LIMIT:
        print(f"  … and {len(changes) - PRINT_LIMIT} more")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    db = "prod" if args.prod else "test"
    path = Path(args.csv or f"backfill_work_type_{db}_{stamp}.csv")
    write_csv(changes, path)
    print(f"All planned changes: {path.resolve()}")
    if not args.write:
        print("Dry run: nothing saved. Re-run with --write to save.")
        return

    applied: list[dict] = []
    skipped = 0
    applied_path = path.with_name(f"{path.stem}_applied.csv")
    # Written even if an update fails partway: rows already changed are no
    # longer office jobs, so a re-run can't find them again.
    try:
        for n, change in enumerate(changes, 1):
            resp = supabase.table("jobs").update({
                "work_type": change["work_type"],
                "is_remote": change["work_type"] == "remote",
            }).eq("id", change["id"]).eq("work_type", "office").execute()
            # The update returns the rows it changed; none means another writer
            # changed this job since it was read.
            if not resp.data:
                skipped += 1
                continue
            applied.append(change)
            if change.get("is_sse"):
                try:
                    supabase.rpc("enqueue_job_match_recalc", {"p_job_id": change["id"]}).execute()
                except Exception as e:  # noqa: BLE001 - recalculation catches up later
                    print(f"  ! could not queue match recalc for {change['id'][:8]}: {e}")
            if n % 200 == 0:
                print(f"  {n}/{len(changes)} done")
    finally:
        write_csv(applied, applied_path)
        print(f"Saved {len(applied)} changes; skipped {skipped} changed by someone else since reading.")
        print(f"Rows actually changed, with their previous values (for undo): {applied_path.resolve()}")


if __name__ == "__main__":
    main()
