#!/usr/bin/env python
"""Interactive terminal review for organizations' published values.

Runs the values step (utils.org_values) one organization at a time and shows
you the cases that need a person: values named in a sentence rather than a
list, principles, report pages, repaired names, lists the checks threw out.
Clear cases are skipped (or written with --write-clear). Nothing is written
without a y/N.

Every write is appended to a decisions file (one per database:
data/org_values_review_decisions.local.jsonl or .prod.jsonl; dry runs are not
recorded), so a re-run skips what you already decided and the decisions can be copied into
tests/fixtures/org_values_gold.json to improve the extractor. A decision maps
to a gold entry ("orgs" list) as:

    decision accepted / edited / auto_clear  ->  "expected": "extracted",
        "values_raw": items, "source_url": source_url, "heading": heading
    decision no_values                       ->  "expected": "absent"
    (--write-clear records an empty clear result as no_values, not auto_clear)
    id, name, website                        ->  copied as-is

Local DB by default. Production needs --prod (same guard as other scripts).

Usage:
    ./venv/bin/python -m scripts.review_org_values --limit 20
    ./venv/bin/python -m scripts.review_org_values --ids 216,1801,2694
    ./venv/bin/python -m scripts.review_org_values --limit 20 --after-id 1500 # resume after an org id
    ./venv/bin/python -m scripts.review_org_values --limit 50 --all        # review clear cases too
    ./venv/bin/python -m scripts.review_org_values --limit 50 --write-clear # write clear cases without asking
    CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_org_values --prod --limit 20

Keys while reviewing
--------------------
  a      accept: write these values (asks y/N)
  e      edit the list (items separated by " | "), then write (asks y/N)
  x      no published values: write "checked, none" (asks y/N)
  s      skip (not recorded; shows up again next run)
  o      open the source page in your browser
  n      add a note to the decision (e.g. why), then choose again
  q      quit (decisions so far are saved)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import textwrap
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Importing the backfill script applies the same --prod guard and DB setup.
from scripts.backfill_org_published_values import (  # noqa: E402
    DB_TARGET,
    fetch_rows,
    update_for,
    write_update,
)
from utils.org_values import (  # noqa: E402
    ValuesExtraction,
    _safe_public_url,
    employer_hosts,
    extract_published_values,
    host_allowed,
    values_model_name,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def default_decisions(target: str) -> Path:
    """One decisions file per database, so a local decision never hides a prod row."""
    return DATA_DIR / f"org_values_review_decisions.{target}.jsonl"

FLAG_TEXT = {
    "values_from_sentence": "values are named in a sentence, not listed under a heading",
    "principles_not_values": "the list is headed as principles",
    "names_taken_from_lines_above": "the model copied descriptions; names were taken from the line above each",
    "source_is_report_or_plan": "source is a report, plan or dated page — may not be current",
    "items_are_phrases": "each value is part of a longer phrase (e.g. \"We clean with humility\")",
    "items_are_sentences": "values are full sentences",
    "model_list_rejected": "the model found a list but the checks rejected it",
    "values_heading_but_no_list": "a page has a values heading, but no list was kept",
}


def load_decided(path: Path) -> set[int]:
    if not path.exists():
        return set()
    decided = set()
    for line in path.read_text().splitlines():
        try:
            decided.add(int(json.loads(line)["id"]))
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
    return decided


def record(path: Path, row: dict, ex: ValuesExtraction, decision: str, items: list[str], note: str,
           source_url: str | None, target: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "id": row["id"], "name": row["name"], "website": row["website"], "database": target,
        "decision": decision,  # accepted | edited | no_values | auto_clear (--write-clear)
        "items": items,
        "source_url": source_url,
        "heading": ex.heading,
        "kind": ex.kind,
        "model_items": ex.items or ex.dropped,
        "flags": ex.flags,
        "evidence": ex.evidence,
        "note": note or None,
        "model": values_model_name(),
        "decided_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with path.open("a") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def safe(text: object) -> str:
    """Text from websites, with terminal control codes removed (display only)."""
    return _CONTROL_RE.sub(" ", str(text))


def show(i: int, total: int | None, row: dict, ex: ValuesExtraction) -> None:
    print("\n" + "─" * 78)
    print(f"[{i}{f'/{total}' if total else ''}] {row['id']}  {safe(row['name'])}   {safe(row['website'])}")
    if ex.status == "extracted":
        print(f"  Found {ex.kind} ({len(ex.items)}) on {safe(ex.source_url)}")
        if ex.heading:
            print(f"  Heading: {safe(ex.heading)}")
        for n, (item, definition) in enumerate(zip(ex.items, ex.definitions or [None] * len(ex.items), strict=False), 1):
            print(f"   {n:>2}. {safe(item)}" + (f"  — {safe(definition[:90])}" if definition else ""))
    else:
        print(f"  No list kept ({ex.reason}).")
        if ex.dropped:
            print("  The model proposed:")
            for n, item in enumerate(ex.dropped, 1):
                print(f"   {n:>2}. {safe(item)}")
    if ex.flags:
        print("  Why review:")
        for f in ex.flags:
            print(f"   • {FLAG_TEXT.get(f, f)}")
    if ex.evidence:
        print("  On the page:")
        print(textwrap.indent(textwrap.fill(f"“{safe(ex.evidence)}”", 74), "    "))


def confirm(prompt: str) -> bool:
    return input(f"{prompt} [y/N] ").strip().lower() == "y"


def source_for(row: dict, ex: ValuesExtraction, *, ask: bool = False) -> str | None:
    """The employer page the values come from.

    Uses the run's page unless *ask* (edit flow) or the run kept none; when
    asking, Enter keeps the current page and any replacement must be on the
    organization's own site. None = cancelled.
    """
    current = ex.source_url
    if current and not ask:
        return current
    # The org's website plus the host its accepted source page is on (a
    # redirect domain such as cookeseafood.com for cooke.com).
    hosts = employer_hosts(row["website"], current)
    prompt = (f"  page URL the values are on [Enter keeps {safe(current)}]: " if current
              else "  page URL the values are on (empty to cancel): ")
    while True:
        url = input(prompt).strip()
        if not url:
            return current
        if host_allowed(url, hosts):
            return url
        print(f"  that is not on the organization's own site ({', '.join(sorted(hosts))}).")


def write(row: dict, ex: ValuesExtraction, items: list[str], dry_run: bool, source_url: str | None = None) -> str:
    """Write the reviewed values; returns written | dry_run | mapping_failed | changed."""
    final = ValuesExtraction("extracted" if items else "absent", items=items,
                             source_url=(source_url or ex.source_url) if items else None)
    update = update_for(final)
    if update is None:
        print("  Knowdell mapping is unavailable right now; nothing written (try again later).")
        return "mapping_failed"
    if dry_run:
        print(f"  (dry run) would write: {safe(json.dumps(update, ensure_ascii=False)[:200])}")
        return "dry_run"  # nothing written, so nothing to remember
    if not write_update(row, update):
        print("  skipped: this organization's values or website changed meanwhile (nothing written).")
        return "changed"
    print("  written.")
    return "written"


def write_and_track(row: dict, ex: ValuesExtraction, items: list[str], args, source_url: str | None = None) -> bool:
    """write(), noting a mapping failure in args.unwritten; True only when written."""
    status = write(row, ex, items, args.dry_run, source_url)
    if status == "mapping_failed":
        args.unwritten.append(row["id"])
    return status == "written"


def openable_url(url: str | None) -> str | None:
    """*url* when it is safe to hand to the system opener, else None.

    Stored websites can be bare hosts ("example.org"); those get https://. Anything
    else must be an absolute public http(s) URL — never file:, app links or
    private hosts, which the OS opener would happily launch.
    """
    url = (url or "").strip()
    if not url:
        return None
    if not urlparse(url).scheme:
        url = "https://" + url
    return url if _safe_public_url(url) else None


def review_one(row: dict, ex: ValuesExtraction, args, decisions: Path) -> bool:
    """Returns False when the user quits."""
    note = ""
    while True:
        key = input("  a accept · e edit · x no values · s skip · o open · n note · q quit > ").strip().lower()
        if key == "q":
            return False
        if key == "s":
            return True
        if key == "o":
            url = openable_url(ex.source_url or row.get("website"))
            if url:
                webbrowser.open(url)
            else:
                print(f"  not opening {safe(str(ex.source_url or row.get('website') or ''))!r}: "
                      "not a public http(s) web address.")
            continue
        if key == "n":
            note = input("  note: ").strip()
            continue
        if key == "a":
            items = ex.items or ex.dropped
            if not items:
                print("  nothing to accept; use e to type the values or x for none.")
                continue
            source = source_for(row, ex)
            if source and confirm(f"  Write {len(items)} values from {safe(source)}?"):
                if write_and_track(row, ex, items, args, source):
                    record(decisions, row, ex, "accepted", items, note, source, args.target)
                return True
            continue
        if key == "e":
            current = ex.items or ex.dropped
            print(f"  current: {safe(' | '.join(current))}")
            raw = input("  values (separate with \" | \"; Enter keeps the current list): ").strip()
            items = [x.strip() for x in raw.split("|") if x.strip()] or list(current)
            if not items:
                print("  no values to write; use x for none.")
                continue
            # The source page can be corrected too, including on its own.
            source = source_for(row, ex, ask=True)
            if source and confirm(f"  Write {len(items)} values from {safe(source)}?"):
                if write_and_track(row, ex, items, args, source):
                    record(decisions, row, ex, "edited", items, note, source, args.target)
                return True
            continue
        if key == "x":
            if confirm("  Mark as checked, no published values?"):
                if write_and_track(row, ex, [], args):
                    record(decisions, row, ex, "no_values", [], note, None, args.target)
                return True
            continue
        print("  ?")


REVIEW_PAGE_SIZE = 200
MAX_CONSECUTIVE_ERRORS = 5  # in a row: likely a search/model outage, so stop


def candidate_rows(ids: list[int] | None, recheck: bool, decided: set[int], after_id: int = 0):
    """Undecided candidate rows in id order, read one page at a time as needed."""
    after = after_id
    while True:
        page = fetch_rows(ids, REVIEW_PAGE_SIZE, recheck, after)
        yield from (r for r in page if r["id"] not in decided)
        if len(page) < REVIEW_PAGE_SIZE:
            return
        after = page[-1]["id"]


def main() -> int:
    # allow_abbrev=False: see backfill_org_published_values (exact --prod guard).
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("--ids", help="comma-separated organization ids")
    ap.add_argument("--limit", type=int,
                    help="stop after this many orgs are shown or auto-written; clear orgs that are "
                         "skipped do not count, so repeated runs move past them")
    ap.add_argument("--after-id", type=int, default=0, help="start after this organization id (resume a run)")
    ap.add_argument("--recheck", action="store_true", help="include rows already checked")
    ap.add_argument("--all", action="store_true", help="review clear cases too, not only flagged ones")
    ap.add_argument("--write-clear", action="store_true", help="write clear (unflagged) results without asking")
    ap.add_argument("--redo", action="store_true", help="include orgs already in the decisions file")
    ap.add_argument("--decisions", type=Path, help="decisions file (default: one per database)")
    ap.add_argument("--dry-run", action="store_true", help="show what would be written; write nothing to the DB")
    ap.add_argument("--prod", action="store_true")
    args = ap.parse_args()
    if args.limit is not None and args.limit < 0:
        ap.error("--limit must be 0 or more")
    args.unwritten = []  # orgs whose decision could not be saved (Knowdell mapping down)
    args.target = DB_TARGET  # the database actually selected (decided in the backfill module)
    args.decisions = args.decisions or default_decisions(args.target)

    ids = [int(x) for x in args.ids.split(",")] if args.ids else None
    decided = set() if args.redo else load_decided(args.decisions)
    # --redo revisits decided orgs, which are already checked: include checked rows.
    recheck = args.recheck or args.redo or bool(ids)
    print(f"checking organizations after id {args.after_id} "
          f"({'dry run' if args.dry_run else 'writing'}); decisions → {args.decisions}")

    # The limit counts orgs that were shown or written. Clear orgs that are only
    # skipped are neither written nor recorded, so counting them would make every
    # limited run stop at the same clear orgs and never reach flagged ones.
    # The limit counts orgs shown, plus clear orgs handled by --write-clear
    # (written, previewed in a dry run, or failed to write). Clear orgs that are
    # only skipped don't count, so repeated limited runs move past them; every
    # auto-write attempt does, so a dry run or a mapping outage can't sweep the
    # whole cohort.
    shown = auto = written = errors_in_row = 0
    failed: list[int] = []  # orgs that hit an error: unchecked, and a resume cursor may pass them
    current = last_done = None
    quit_early = aborted = False
    candidates = iter(()) if args.limit == 0 else candidate_rows(ids, recheck, decided, args.after_id)
    for row in candidates:
        if args.limit is not None and shown + auto >= args.limit:
            break
        last_done, current = current, row["id"]
        print(f"\n… checking {row['id']} {row['name']!r}", flush=True)
        ex = extract_published_values(row["name"], row["website"])
        if ex.status == "error":
            print(f"  error ({ex.reason}); left unchecked for a later run.")
            failed.append(row["id"])
            errors_in_row += 1
            if errors_in_row >= MAX_CONSECUTIVE_ERRORS:
                # Errors leave nothing to show or record, so without this stop an
                # outage would try the whole remaining queue and look successful.
                print(f"\nstopping: {errors_in_row} extraction errors in a row (search or model outage?).")
                aborted = True
                break
            continue
        errors_in_row = 0
        clear = not ex.flags
        if clear and not args.all:
            if args.write_clear:
                auto += 1
                if write_and_track(row, ex, ex.items, args):
                    # An empty clear result is a "publishes nothing" verdict: record it
                    # as no_values so it maps to an absent gold label, not extracted.
                    if ex.items:
                        record(args.decisions, row, ex, "auto_clear", list(ex.items), "", ex.source_url, args.target)
                    else:
                        record(args.decisions, row, ex, "no_values", [], "auto (--write-clear)", None, args.target)
                    written += 1
            else:
                print(f"  clear: {ex.status} {safe(' | '.join(ex.items))} — not shown (use --all or --write-clear)")
            continue
        shown += 1
        show(shown, args.limit, row, ex)
        if not review_one(row, ex, args, args.decisions):
            quit_early = True
            break
    # After a quit the org on screen was not decided: resume before it, not after.
    resume = (last_done or args.after_id) if quit_early else current
    if aborted:
        # No resume cursor: the orgs that failed must be tried again.
        print("rerun the same command once search and the model are reachable.")
    elif current is not None:
        print("\n" + (f"resume with --after-id {resume}" if resume else "resume by running again without --after-id")
              + ("" if quit_early else " to skip the orgs checked above"))
    # --after-id would pass these by, so name them with a targeted retry.
    if failed:
        print(f"{len(failed)} organizations hit an extraction error and were not reviewed.")
    if args.unwritten:
        print(f"{len(args.unwritten)} organizations were not written because the Knowdell mapping was unavailable.")
    retry = sorted(set(failed) | set(args.unwritten))
    if retry:
        print(f"retry them with --ids {','.join(map(str, retry))}")
    print(f"\ndone: reviewed {shown}, wrote {written} clear cases automatically. Decisions: {args.decisions}")
    # Dry runs and "changed meanwhile" skips are expected; errors and mapping
    # failures leave requested work undone, so automation must see a failure.
    return 1 if aborted or retry else 0


if __name__ == "__main__":
    sys.exit(main())
