"""Write a person's keep/drop answers from a skills review file back to the jobs.

Usage (from wev-scraper/):
    venv/bin/python -m scripts.apply_skill_review reviews/skills/<run>.md [--prod] [--dry-run]
    venv/bin/python -m scripts.apply_skill_review --list [--prod]

``--list`` writes a new review file from the database: every skill with a quote
that was not found in its posting and that nobody has kept yet. Use it when a
run's own file was lost (runs inside the scraper container).

``keep`` marks the skill verified; ``drop`` removes it. Items still marked "?"
are left as they are. A job that lost a skill needs its ESCO tags refreshed:
the script prints the command.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from settings import ensure_env_loaded

ensure_env_loaded()
from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run  # noqa: E402

if "--prod" in sys.argv[1:]:
    confirm_prod_run(full_prod=True)
    bootstrap_prod_from_argv(sys.argv, Path(__file__))

from utils.db import supabase  # noqa: E402
from utils.skill_quotes import skill_entries  # noqa: E402
from utils.skill_review import (  # noqa: E402
    apply_decisions,
    read_review_file,
    unverified,
    write_review_file,
)


def list_from_database() -> int:
    """Write a review file of every unverified skill that has a quote."""
    rows: list[dict] = []
    start, page = 0, 1000
    while True:
        batch = (
            supabase.table("jobs")
            .select("id, job_title, listing_url, skills_raw")
            # A JSON string: postgrest-py joins a list as a Postgres array, which
            # fails for objects. As a string it is sent as jsonb @> (any element).
            .contains("skills_raw", json.dumps([{"verified": False}]))
            .order("id")
            .range(start, start + page - 1)
            .execute()
            .data
        ) or []
        for job in batch:
            # Skills extracted before quotes were kept have none to check.
            quoted = [s for s in skill_entries(job.get("skills_raw")) if s["quote"]]
            rows.extend(unverified(job, quoted))
        if len(batch) < page:
            break
        start += page
    path = write_review_file(rows)
    print(f"{len(rows)} skills to check: {path}" if path else "Nothing to check.")
    return 0


_CHUNK = 100


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("review_file", type=Path, nargs="?")
    parser.add_argument("--list", action="store_true", help="Write a review file from the database")
    parser.add_argument("--prod", action="store_true", help="Write to the production database")
    parser.add_argument("--dry-run", action="store_true", help="Show the changes without writing")
    args = parser.parse_args(argv)
    if args.list:
        return list_from_database()
    if args.review_file is None:
        parser.error("give a review file, or --list")

    decisions = read_review_file(args.review_file)
    if not decisions:
        print("No keep/drop answers in the file yet.")
        return 0
    rows: list[dict] = []
    ids = list(decisions)
    # In chunks: one request for every id would pass the 1,000-row cap and the
    # URL length limit.
    for start in range(0, len(ids), _CHUNK):
        rows.extend(
            supabase.table("jobs")
            .select("id, skills_raw, is_sse")
            .in_("id", ids[start:start + _CHUNK])
            .execute()
            .data
            or []
        )
    retag: list[str] = []
    try:
        for row in rows:
            before = skill_entries(row.get("skills_raw"))
            after = apply_decisions(before, decisions[row["id"]])
            if after == before:
                continue
            dropped = [s["label"] for s in before if s["label"] not in {a["label"] for a in after}]
            if not args.dry_run:
                supabase.table("jobs").update({"skills_raw": after}).eq("id", row["id"]).execute()
            print(f"{row['id'][:8]}: {len(before) - len(after)} dropped {dropped or ''}".rstrip())
            if dropped and row.get("is_sse") is True:
                retag.append(row["id"])
    finally:
        # Printed even when a later write fails: a re-run skips the jobs
        # already changed, so this is the only record of their stale tags.
        if retag:
            target = " --prod" if args.prod else ""
            print(
                "\nRefresh the ESCO tags of the jobs that lost a skill:\n"
                f"  venv/bin/python -m scripts.tag_esco_skills_vector{target} --retag "
                f"--job-ids {' '.join(retag)}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
