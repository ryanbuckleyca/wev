r"""Finish the CSI employer repair: merge duplicate employers, note unconfirmed jobs.

repair_csi_employers re-linked the CSI jobs still on the board (2026-12-16).
Two things were left:

1. Employers created twice. With Gemini out of quota, the repair's employer
   lookup created bare rows for card names that differ from a stored employer
   ("NABORS (... residential supports)" vs #133), and two older duplicates
   were found while checking. Each is merged into the employer that has the
   jobs and the assessment: its jobs move there, its name is kept as one of
   that employer's other names (so the next card with that name finds it),
   and the duplicate row is deleted. Same steps as merge_duplicate_organizations.

2. Jobs no longer on the board. Their employer, location and contract type
   came from another job's card (the bug fixed in #267), and with the card
   gone nothing says which employer is right. They stay listed; each gets a
   note in jobs.extra (backend only) saying the employer is unconfirmed and
   why, so reports and scripts can count and exclude them.

Nothing is written without --apply.

Usage (from wev-scraper/):
    venv/bin/python -m scripts.cleanup_csi_repair --prod \\
        --report reviews/csi_employers_<time>.md                  # report only
    venv/bin/python -m scripts.cleanup_csi_repair --prod \\
        --report reviews/csi_employers_<time>.md --apply          # write
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

from settings import ensure_env_loaded

ensure_env_loaded()

from utils.env import is_truthy_env  # noqa: E402
from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run  # noqa: E402

# Ask before writing to production however it was chosen: --prod, or
# USE_PROD_DB=1 already set in the environment.
if "--apply" in sys.argv[1:] and ("--prod" in sys.argv[1:] or is_truthy_env("USE_PROD_DB")):
    confirm_prod_run(full_prod=True)
if "--prod" in sys.argv[1:]:
    bootstrap_prod_from_argv(sys.argv, Path(__file__))

from utils.db import supabase  # noqa: E402

# Employer kept -> duplicates merged into it (production ids, checked 2026-12-16).
MERGES: dict[int, list[int]] = {
    133: [3449, 1939],  # NABORS: repair-created "... supports"; older copy with no jobs
    2324: [3451],  # ASL19 <- "ASL19 Inc." (repair-created)
    739: [3452],  # Tapestry Community Capital <- "TREC/Tapestry Community Capital" (repair-created)
    314: [2945],  # Ontario Land Trust Alliance <- "... Inc." (same website)
    3269: [3450],  # SolarShare Co-op <- "SolarShare" (repair-created; same Finance Manager posting)
}

NOTE_KEY = "employer_check"
_UNLISTED = re.compile(
    r"^- .*\(([0-9a-f-]{36})\): .*\(#(\d+)\), (named|NOT named|card has no employer)\s*$"
)


def unlisted_jobs(report: str) -> list[dict]:
    """The "Not on the board any more" jobs of a repair_csi_employers report."""
    section = report.split("## Not on the board", 1)
    if len(section) < 2:
        return []
    jobs = []
    for line in section[1].splitlines():
        m = _UNLISTED.match(line)
        if m:
            jobs.append(
                {
                    "id": m.group(1),
                    "organization_id": int(m.group(2)),
                    "named": m.group(3) == "named",
                    "card_has_no_employer": m.group(3) == "card has no employer",
                }
            )
    return jobs


def employer_note(named: bool, today: str, card_has_no_employer: bool = False) -> dict:
    """What jobs.extra records when a CSI card cannot confirm the employer."""
    reason = (
        "CSI job scraped with another job's card details (employer, location, contract type; "
        "bug fixed in #267). The card is no longer on the board, so the employer can't be checked."
    )
    if card_has_no_employer:
        reason = (
            "CSI job scraped with another job's card details (employer, location, contract type; "
            "bug fixed in #267). The card is on the board but has no employer, so the employer can't be checked."
        )
    if named:
        reason += " The stored employer is named in the posting, so it may be right."
    return {
        "status": "likely" if named else "unconfirmed",
        "reason": reason,
        "source": "csi card has no employer" if card_has_no_employer else "csi card gone",
        "checked": today,
    }


def with_note(extra, note: dict) -> dict:
    """jobs.extra with the note added; everything already there is kept."""
    merged = dict(extra) if isinstance(extra, dict) else {}
    merged[NOTE_KEY] = note
    return merged


def merge_plan(orgs: dict[int, dict]) -> list[tuple[int, list[int]]]:
    """(kept employer, duplicates to merge into it), skipping rows already gone."""
    plan = []
    for survivor, duplicates in MERGES.items():
        present = [d for d in duplicates if d in orgs]
        if survivor in orgs and present:
            plan.append((survivor, present))
    return plan


def _apply_merges(plan: list[tuple[int, list[int]]], orgs: dict[int, dict]) -> None:
    # Imported here only: that module asks its own production YES when loaded
    # with --prod, which a report-only run must not do.
    from scripts.merge_duplicate_organizations import ClusterDecision, apply_clusters

    apply_clusters(
        [
            ClusterDecision(
                bucket="auto-merge",
                normalized_name=orgs[survivor]["name"],
                reason="CSI repair duplicate (checked by hand)",
                survivor_id=survivor,
                merge_ids=duplicates,
                domains=[orgs[i].get("website") for i in [survivor, *duplicates]],
                rows=[orgs[i] for i in [survivor, *duplicates]],
            )
            for survivor, duplicates in plan
        ]
    )


def _fetch(ids: list[int]) -> dict[int, dict]:
    rows = (
        supabase.table("organizations").select("id, name, alternative_names, website").in_("id", ids).execute().data
        or []
    )
    return {r["id"]: r for r in rows}


def _job_count(org_id: int) -> int:
    return len(supabase.table("jobs").select("id").eq("organization_id", org_id).execute().data or [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0], allow_abbrev=False)
    parser.add_argument("--prod", action="store_true", help="Use the production database")
    parser.add_argument("--apply", action="store_true", help="Merge and write the notes (default: report only)")
    parser.add_argument("--report", type=Path, required=True, help="a reviews/csi_employers_<time>.md report")
    args = parser.parse_args(argv)

    orgs = _fetch(sorted({i for k, v in MERGES.items() for i in (k, *v)}))
    plan = merge_plan(orgs)
    print("Employers to merge (jobs move to the first; its other names gain the rest):")
    for survivor, duplicates in plan:
        print(f"  #{survivor} {orgs[survivor]['name']} ({_job_count(survivor)} jobs)")
        for i in duplicates:
            print(f"    <- #{i} {orgs[i]['name']} ({_job_count(i)} jobs)")
    if not plan:
        print("  none (already merged)")

    jobs = unlisted_jobs(args.report.read_text(encoding="utf-8"))
    if not jobs:
        print(f"No 'Not on the board' jobs found in {args.report}")
        return 1
    stored = {
        r["id"]: r
        for r in supabase.table("jobs").select("id, organization_id, extra").in_("id", [j["id"] for j in jobs]).execute().data
        or []
    }
    named = sum(j["named"] for j in jobs)
    print(
        f"\nJobs to note in jobs.extra.{NOTE_KEY}: {len(jobs)} "
        f"({len(jobs) - named} unconfirmed, {named} likely: employer named in the posting)"
    )
    missing = [j["id"] for j in jobs if j["id"] not in stored]
    if missing:
        print(f"  {len(missing)} no longer in the database: {', '.join(missing)}")

    if not args.apply:
        print("\nReport only. Re-run with --apply to write.")
        return 0

    _apply_merges(plan, orgs)
    today = date.today().isoformat()
    written = 0
    for j in jobs:
        row = stored.get(j["id"])
        if row is None:
            continue
        extra = with_note(
            row.get("extra"),
            employer_note(j["named"], today, j["card_has_no_employer"]),
        )
        try:
            supabase.table("jobs").update({"extra": extra}).eq("id", j["id"]).execute()
            written += 1
        except Exception as exc:  # noqa: BLE001 - report it and go on with the rest
            print(f"  ✗ {j['id']} note not written: {exc}")
    print(f"\nNoted {written} of {len(jobs)} jobs. Assess the one new employer left (The W-EDGE, #3453):")
    print("  venv/bin/python -m scripts.process_unprocessed   # always production")
    return 0


if __name__ == "__main__":
    sys.exit(main())
