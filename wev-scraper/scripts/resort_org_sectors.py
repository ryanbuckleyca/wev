r"""Re-sort organizations that already have a sector, under the current taxonomy.

backfill_org_sectors only fills organizations with no sector, so a change to
shared/taxonomy/sectors.json never reaches the ones already sorted. The case
that prompted this: taxonomy v2.5's RULE_07 puts emergency, homeless, women's
and youth shelters in Social, Health & Care Services, but shelters sorted
before it are still in Housing & Collective Real Estate.

Two steps, so nothing is written before a person has read the changes:

1. Assess: ask the current sector prompt (utils/sector_assessor.py, which
   carries the taxonomy's scope notes, exclusions and rules) about every
   organization in the chosen sectors, and write the answers that differ from
   the stored sector to reviews/sector_resort_<time>.json and a readable .md.
   No database writes. Costs one model call per --batch-size organizations.
2. Apply: --apply-plan <that .json> writes exactly those changes, with no
   model calls. A change is skipped if the organization's sector has changed
   since the plan was made. An answer of "no sector" never clears one.

A sector a person decided is kept: shared/taxonomy/sector_keep.json lists
those organizations, and the plan shows them apart instead of moving them.
Known limit: a sector set by hand in the admin form leaves no record, so add
it to that file when it matters.

Usage (from wev-scraper/):
    venv/bin/python -m scripts.resort_org_sectors \
        --sector housing-collective-real-estate              # assess (report only)
    venv/bin/python -m scripts.resort_org_sectors --all   # every SSE org with a sector
    venv/bin/python -m scripts.resort_org_sectors \
        --apply-plan reviews/sector_resort_<time>.json       # write
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from settings import ensure_env_loaded

ensure_env_loaded()

from utils.env import is_truthy_env  # noqa: E402
from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run  # noqa: E402


# --prod and USE_PROD_DB=1 are refused: prod only changes through publish:prod.
def _writes(argv: list[str]) -> bool:
    """True for --apply-plan FILE and --apply-plan=FILE alike."""
    return any(a == "--apply-plan" or a.startswith("--apply-plan=") for a in argv)


if _writes(sys.argv[1:]) and ("--prod" in sys.argv[1:] or is_truthy_env("USE_PROD_DB")):
    confirm_prod_run(full_prod=True)
if "--prod" in sys.argv[1:]:
    bootstrap_prod_from_argv(sys.argv, Path(__file__))

from utils.db import get_supabase_url, supabase  # noqa: E402
from utils.sector_prompts import canonicalize_sector_id, get_sector_taxonomy_document  # noqa: E402

REVIEWS = Path(__file__).resolve().parents[1] / "reviews"
KEEP = Path(__file__).resolve().parents[2] / "shared" / "taxonomy" / "sector_keep.json"
SELECT = "id, name, website, description, mission_statement, sector_id"  # production has no extra column
PAGE = 1000


def sector_label(sector_id: str | None) -> str:
    """'housing-collective-real-estate' -> 'Housing & Collective Real Estate'."""
    if not sector_id:
        return "(none)"
    for s in get_sector_taxonomy_document().get("sectors") or []:
        if s.get("id") == sector_id:
            return s.get("label_en") or sector_id
    return sector_id


def fetch_orgs(sectors: list[str] | None) -> list[dict]:
    """SSE organizations in the given sectors (every sector when None), by id."""
    rows: list[dict] = []
    last_id = 0
    while True:
        query = supabase.table("organizations").select(SELECT).eq("is_sse", True)
        query = query.in_("sector_id", sectors) if sectors else query.not_.is_("sector_id", "null")
        page = query.gt("id", last_id).order("id").limit(PAGE).execute().data or []
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        last_id = page[-1]["id"]


def database() -> str:
    """The database a plan is made from and applied to (its host)."""
    return urlparse(get_supabase_url()).netloc


def sse_posting_counts(org_ids: list[int]) -> Counter:
    """SSE postings per organization, to show how much each change moves in reports.

    A count that fails is left out (shown as "?"): the plan, and the model
    calls behind it, must not be lost over a report figure.
    """
    counts: Counter = Counter()
    for org_id in org_ids:  # one count per org: a row list would stop at 1000
        try:
            resp = (
                supabase.table("jobs")
                .select("id", count="exact", head=True)
                .eq("organization_id", org_id)
                .eq("is_sse", True)
                .execute()
            )
        except Exception as exc:
            print(f"  could not count postings for #{org_id}: {exc}")
            continue
        counts[org_id] = resp.count or 0
    return counts


def kept_by_a_person() -> set[int]:
    """Organization ids whose sector a person decided (sector_keep.json)."""
    if not KEEP.exists():
        return set()
    return {int(k) for k in json.loads(KEEP.read_text(encoding="utf-8")) if k.isdigit()}


def changes_from(
    orgs: list[dict], answers: dict[int, str | None], keep: set[int] | None = None
) -> tuple[list[dict], Counter, dict[str, list[dict]]]:
    """The answers that move an organization, a tally, and the ones a person should see.

    No answer, or an answer of no sector, keeps the stored sector: this tool
    re-sorts, it never clears a sector. An organization in `keep` (a person
    decided its sector) is never moved; a different answer is only listed.
    """
    keep = keep or set()
    changes: list[dict] = []
    tally: Counter = Counter()
    listed: dict[str, list[dict]] = {"kept by a person": [], "model gave no sector (kept)": []}
    for org in orgs:
        if org["id"] not in answers:
            tally["no answer"] += 1
            continue
        new = answers[org["id"]]
        entry = {"id": org["id"], "name": org.get("name"), "old": org["sector_id"], "new": new}
        if new is None:
            tally["model gave no sector (kept)"] += 1
            listed["model gave no sector (kept)"].append(entry)
        elif new == org["sector_id"]:
            tally["unchanged"] += 1
        elif org["id"] in keep:
            tally["kept by a person"] += 1
            listed["kept by a person"].append(entry)
        else:
            tally["moved"] += 1
            changes.append(entry)
    return changes, tally, listed


def write_plan(
    changes: list[dict], tally: Counter, scope: str, postings: Counter,
    listed: dict[str, list[dict]] | None = None,
) -> Path:
    """Save the changes as .md (to read) and .json (for --apply-plan).

    Each plan gets its own name, claimed by creating its .md in one step (so
    two runs in the same second can never share a name), and the .json is
    written last, so a plan that can be applied always has the report that
    describes it.
    """
    REVIEWS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    n = 1
    while True:
        path = REVIEWS / (f"sector_resort_{stamp}.json" if n == 1 else f"sector_resort_{stamp}_{n}.json")
        n += 1
        if path.exists():
            continue
        try:
            path.with_suffix(".md").open("x", encoding="utf-8").close()  # fails if another run has it
        except FileExistsError:
            continue
        break
    for c in changes:
        c["sse_postings"] = postings.get(c["id"])
    db = database()
    prod = "--prod " if is_truthy_env("USE_PROD_DB") else ""

    by_move: dict[tuple, list[dict]] = defaultdict(list)
    for c in changes:
        by_move[(c["old"], c["new"])].append(c)
    lines = [f"# Sector re-sort plan ({scope})", ""]
    lines += [f"- {k}: {v}" for k, v in sorted(tally.items())]
    lines += ["", f"Database: {db}"]
    lines += ["", f"Apply with: `venv/bin/python -m scripts.resort_org_sectors {prod}--apply-plan {path.relative_to(REVIEWS.parent)}`"]
    for (old, new), group in sorted(by_move.items(), key=lambda item: -len(item[1])):
        moved = sum(c["sse_postings"] or 0 for c in group)
        lines += ["", f"## {sector_label(old)} → {sector_label(new)} ({len(group)} organizations, {moved} SSE postings)", ""]
        lines += [
            f"- {c['name']} (#{c['id']}, {'?' if c['sse_postings'] is None else c['sse_postings']} postings)"
            for c in sorted(group, key=lambda c: -(c["sse_postings"] or 0))
        ]
    for heading, entries in (listed or {}).items():
        if not entries:
            continue
        lines += ["", f"## Not moved: {heading} ({len(entries)}; never applied, for a person to look at)", ""]
        lines += [
            f"- {c['name']} (#{c['id']}): stays {sector_label(c['old'])}"
            + (f"; the model said {sector_label(c['new'])}" if c["new"] else "")
            for c in entries
        ]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    plan = {"database": db, "scope": scope, "tally": dict(tally), "changes": changes}
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def apply_plan(path: Path) -> int:
    """Write a saved plan. Each update only lands if the sector is still the old one.

    A plan made from another database is refused. An organization a person
    has put on the keep list is skipped, even if it was added while this runs
    (the list is read again before each write), and so is one that is no
    longer in the social economy.
    """
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("database") != database():
        print(f"Refused: this plan was made from {plan.get('database') or 'an unknown database'}, "
              f"not {database()}. Make a new plan against this database.")
        return 1
    written = skipped = 0
    for c in plan["changes"]:
        if c["id"] in kept_by_a_person():
            print(f"  skipped #{c['id']} {c['name']}: a person has since decided its sector (sector_keep.json)")
            skipped += 1
            continue
        if not c.get("new") or canonicalize_sector_id(c["new"]) != c["new"]:  # never clear
            print(f"  skipped #{c['id']} {c['name']}: {c['new']!r} is not a current sector id")
            skipped += 1
            continue
        try:
            rows = (
                supabase.table("organizations")
                .update({"sector_id": c["new"]})
                .eq("id", c["id"])
                .eq("sector_id", c["old"])
                .eq("is_sse", True)  # an admin may have taken it out of the social economy since
                .execute()
                .data
            )
        except Exception as exc:  # one failed row should not stop the rest
            print(f"  failed #{c['id']} {c['name']}: {exc}")
            skipped += 1
            continue
        if rows:
            written += 1
        else:
            print(f"  skipped #{c['id']} {c['name']}: sector changed, or no longer in the social economy, since the plan was made")
            skipped += 1
    print(f"Moved {written} organizations; skipped {skipped}.")
    return 0 if not skipped else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0], allow_abbrev=False)
    parser.add_argument("--prod", action="store_true", help="No longer available: use npm run publish:prod")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--sector", action="append", metavar="ID", help="re-sort organizations in this sector (repeatable)")
    scope.add_argument("--all", action="store_true", help="re-sort every SSE organization that has a sector")
    scope.add_argument("--apply-plan", type=Path, metavar="JSON", help="write a plan made by an earlier run")
    parser.add_argument("--batch-size", type=int, default=10, help="organizations per model call (default 10)")
    parser.add_argument("--limit", type=int, help="assess at most this many organizations")
    args = parser.parse_args(argv)

    if args.apply_plan:
        return apply_plan(args.apply_plan)

    sectors = None
    if args.sector:
        sectors = [canonicalize_sector_id(s) for s in args.sector]
        unknown = [s for s, c in zip(args.sector, sectors, strict=True) if c is None]
        if unknown:
            print(f"Unknown sector id(s): {', '.join(unknown)}", file=sys.stderr)
            return 2
    orgs = fetch_orgs(sectors)[: args.limit]
    scope_text = "all sectors" if sectors is None else ", ".join(sector_label(s) for s in sectors)
    print(f"Assessing {len(orgs)} SSE organizations in {scope_text} "
          f"({-(-len(orgs) // args.batch_size)} model calls)...")

    from utils.sector_assessor import SectorBatchAssessor

    assessor = SectorBatchAssessor()
    answers: dict[int, str | None] = {}
    failed_in_a_row = 0
    for i in range(0, len(orgs), args.batch_size):
        batch = orgs[i : i + args.batch_size]
        batch_ids = {org["id"] for org in batch}
        # An id the model made up is not an answer, and does not count as one
        # when deciding whether the model has stopped answering.
        got = {
            org_id: sector
            for org_id, sector in assessor.assess_batch(batch).items()
            if org_id in batch_ids
        }
        answers.update(got)
        failed_in_a_row = 0 if got else failed_in_a_row + 1
        print(f"  {min(i + args.batch_size, len(orgs))}/{len(orgs)}")
        if failed_in_a_row >= 3:  # quota out or Gemini down: stop spending calls
            print("  Three batches in a row got no answer; stopping early.")
            break

    changes, tally, listed = changes_from(orgs, answers, kept_by_a_person())
    path = write_plan(changes, tally, scope_text, sse_posting_counts([c["id"] for c in changes]), listed)
    print(", ".join(f"{k}: {v}" for k, v in sorted(tally.items())))
    print(f"Plan: {path.with_suffix('.md')}\nNothing written. Read it, then re-run with --apply-plan {path}")
    if tally["no answer"]:
        print(
            f"WARNING: {tally['no answer']} organizations were not assessed (Gemini failed or "
            "quota ran out). The plan covers only the rest; re-run the assessment later for them."
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
