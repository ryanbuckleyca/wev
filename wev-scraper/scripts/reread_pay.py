r"""Re-read every posting's pay from its wage text with the current reader.

Pay (unit_text, min_value, max_value, hours_per_week, compensation_meta) is
read from jobs.wage by lib/compensation.py when a posting is saved, and never
again. So a fix to the reader (shorthand ranges like "$78-$80,000", "$86k",
percentages and pay-scale steps read as pay, ...) does not reach postings
already saved. This re-reads them. No model calls: the reader is plain code.

Two steps, so nothing is written before a person has read the changes:

1. Plan: re-read every posting that has wage text, and write the ones whose
   pay would change to reviews/pay_reread_<time>.json and a readable .md.
   No database writes. Changes come in two lists:
   - "changes": plainly read (a percentage or "Step 1" no longer taken as pay,
     "$86k" spelled out, a unit the text names).
   - "to_confirm": interpreted ("$78-$80,000" taken as $78,000-$80,000, a unit
     taken from the amounts over the text's own word). New postings with a
     guessed salary are saved without one (lib.compensation.pay_to_save), so
     they land here too. Each has "confirmed":
     false; set it to true for the ones that are right (or correct "new"
     first). Unconfirmed ones are never written.
2. Apply: --apply-plan <that .json> writes the "changes" and the confirmed
   "to_confirm" entries. A change is skipped if the posting's wage text or
   pay has changed since the plan was made (a re-scrape, or a hand correction).

Usage (from wev-scraper/):
    venv/bin/python -m scripts.reread_pay --prod                    # plan (read-only)
    venv/bin/python -m scripts.reread_pay --prod \
        --apply-plan reviews/pay_reread_<time>.json                 # write
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from settings import ensure_env_loaded

ensure_env_loaded()

from utils.env import is_truthy_env  # noqa: E402
from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run  # noqa: E402


def _writes(argv: list[str]) -> bool:
    """True for --apply-plan FILE and --apply-plan=FILE alike."""
    return any(a == "--apply-plan" or a.startswith("--apply-plan=") for a in argv)


# Ask before writing to production however it was chosen: --prod, or
# USE_PROD_DB=1 already set in the environment.
if _writes(sys.argv[1:]) and ("--prod" in sys.argv[1:] or is_truthy_env("USE_PROD_DB")):
    confirm_prod_run(full_prod=True)
if "--prod" in sys.argv[1:]:
    bootstrap_prod_from_argv(sys.argv, Path(__file__))

from lib.compensation import (  # noqa: E402
    CONFIRMED_PREFIX,
    GUESS_PREFIX,
    CompensationExtraction,
    extract_and_guard,
)
from scripts.backfill_compensation import (  # noqa: E402
    _build_compensation_meta,
    _would_violate_constraints,
)
from utils.db import supabase  # noqa: E402

REVIEWS = Path(__file__).resolve().parents[1] / "reviews"
PAY = ("unit_text", "min_value", "max_value", "hours_per_week")
PAGE = 500


def _fetch_jobs() -> list[dict]:
    """Every posting with wage text (no descriptions, so pages stay light)."""
    columns = "id, job_title, organization, is_sse, wage, compensation_meta, " + ", ".join(PAY)
    rows: list[dict] = []
    last = None
    while True:
        query = supabase.table("jobs").select(columns).not_.is_("wage", "null").order("id").limit(PAGE)
        if last:
            query = query.gt("id", last)
        page = query.execute().data or []
        rows += [r for r in page if (r.get("wage") or "").strip()]
        if len(page) < PAGE:
            return rows
        last = page[-1]["id"]


def plan_changes(jobs: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """(changes, to_confirm, refused): postings whose re-read pay differs from what is stored."""
    changes, to_confirm, refused = [], [], []
    for job in jobs:
        if ((job.get("compensation_meta") or {}).get("notes") or "").startswith(CONFIRMED_PREFIX):
            continue  # a person confirmed this pay: never re-read over it
        extraction = extract_and_guard(job["wage"])
        new = {field: getattr(extraction, field) for field in PAY}
        old = {field: job.get(field) for field in PAY}
        if new == old:
            continue
        entry = {
            "id": job["id"],
            "title": job.get("job_title"),
            "organization": job.get("organization"),
            "is_sse": job.get("is_sse"),
            "wage": job["wage"],
            "old": old,
            # The stored note too: a person's confirmation changes only the
            # note, and must stop an older plan from writing over it.
            "old_notes": (job.get("compensation_meta") or {}).get("notes"),
            "new": new,
            "meta": _build_compensation_meta(extraction, job["wage"]),
        }
        problem = _would_violate_constraints(extraction)
        notes = entry["meta"].get("notes") or ""
        if problem:
            entry["problem"] = problem
            refused.append(entry)
        elif notes.startswith(GUESS_PREFIX):
            entry["why"] = notes[len(GUESS_PREFIX):]
            entry["confirmed"] = False
            to_confirm.append(entry)
        else:
            changes.append(entry)
    return changes, to_confirm, refused


def _money(pay: dict) -> str:
    if pay["min_value"] is None:
        return "no pay"
    def dollars(cents):
        return f"${cents / 100:,.2f}".replace(".00", "")
    text = dollars(pay["min_value"])
    if pay["max_value"] is not None:
        text += f"–{dollars(pay['max_value'])}"
    text += f" / {pay['unit_text'].lower()}"
    if pay["hours_per_week"]:
        text += f", {pay['hours_per_week']} h/week"
    return text


def _rows(entries: list[dict], why: bool = False) -> list[str]:
    head = "| Posting | Wage text | Stored | Re-read |" + (" Guessed |" if why else "")
    lines = [head, "|---|---|---|---|" + ("---|" if why else "")]
    for c in entries:
        name = f"{c['title'] or '?'} ({c['organization'] or '?'})".replace("|", "/")
        row = f"| {name} | {c['wage'][:80].replace('|', '/')} | {_money(c['old'])} | {_money(c['new'])} |"
        lines.append(row + (f" {c['why']} |" if why else ""))
    return lines


def write_plan(changes: list[dict], to_confirm: list[dict], refused: list[dict], scanned: int) -> Path:
    REVIEWS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    path = REVIEWS / f"pay_reread_{stamp}.json"
    plan = {"scanned": scanned, "changes": changes, "to_confirm": to_confirm, "refused": refused}
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False))
    lines = [
        f"# Pay re-read plan ({stamp})",
        "",
        f"Re-read {scanned} postings with wage text. Nothing has been written.",
        "",
        f"## Read plainly ({len(changes)}; {sum(1 for c in changes if c['is_sse'])} SSE): written on apply",
        "",
        *_rows(changes),
        "",
        f"## To confirm ({len(to_confirm)}; {sum(1 for c in to_confirm if c['is_sse'])} SSE): written only once confirmed",
        "",
        "The reader had to interpret these. In the .json, set `\"confirmed\": true` on each",
        "one that is right (correct its `new` first if needed); the rest are left as they are.",
        "",
        *_rows(to_confirm, why=True),
    ]
    if refused:
        lines += ["", f"## Not applied ({len(refused)}): the re-read breaks a database rule", ""]
        lines += [f"- {c['wage'][:80]}: {c['problem']}" for c in refused]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n")
    return path


def _settled_meta(entry: dict) -> dict:
    """A confirmed entry is no longer a guess: say a person confirmed it."""
    meta = dict(entry["meta"])
    if entry.get("confirmed") is True and (meta.get("notes") or "").startswith(GUESS_PREFIX):
        meta["notes"] = CONFIRMED_PREFIX + meta["notes"][len(GUESS_PREFIX):]
        meta["confidence"] = 1.0
    return meta


def apply_plan(path: Path) -> int:
    """Write a saved plan: plain changes, and the to-confirm ones marked confirmed.

    Each update only lands if wage text, pay and its note are unchanged since the plan.
    """
    plan = json.loads(path.read_text())
    unconfirmed = [c for c in plan.get("to_confirm", []) if c.get("confirmed") is not True]
    changes = plan["changes"] + [c for c in plan.get("to_confirm", []) if c.get("confirmed") is True]
    written = skipped = 0
    for c in changes:
        problem = _would_violate_constraints(CompensationExtraction(**c["new"], currency="CAD", raw_note=None, confidence=0.0))
        if problem:  # a hand-corrected "new" must still pass the database's rules
            print(f"  skipped {c['id']} ({c['wage'][:40]}): {problem}")
            skipped += 1
            continue
        if "old_notes" not in c:
            print(f"  skipped {c['id']} ({c['wage'][:40]}): plan made by an older version; make a new plan")
            skipped += 1
            continue
        query = supabase.table("jobs").update({**c["new"], "compensation_meta": _settled_meta(c)})
        query = query.eq("id", c["id"]).eq("wage", c["wage"])
        for field, value in {**c["old"], "compensation_meta->>notes": c["old_notes"]}.items():
            query = query.is_(field, "null") if value is None else query.eq(field, value)
        try:
            rows = query.execute().data
        except Exception as exc:  # one failed row should not stop the rest
            print(f"  failed {c['id']} ({c['wage'][:40]}): {exc}")
            skipped += 1
            continue
        if rows:
            written += 1
        else:
            print(f"  skipped {c['id']} ({c['wage'][:40]}): changed since the plan was made")
            skipped += 1
    print(f"Updated pay on {written} postings; skipped {skipped}; left {len(unconfirmed)} unconfirmed.")
    return 0 if not skipped else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0], allow_abbrev=False)
    parser.add_argument("--prod", action="store_true", help="Use the production database")
    parser.add_argument("--apply-plan", type=Path, metavar="FILE", help="write the changes in a saved plan")
    args = parser.parse_args(argv)

    if args.apply_plan:
        return apply_plan(args.apply_plan)

    jobs = _fetch_jobs()
    changes, to_confirm, refused = plan_changes(jobs)
    path = write_plan(changes, to_confirm, refused, len(jobs))
    print(
        f"Re-read {len(jobs)} postings: {len(changes)} plain changes, "
        f"{len(to_confirm)} to confirm, {len(refused)} refused."
    )
    print(f"Plan: {path}\n      {path.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
