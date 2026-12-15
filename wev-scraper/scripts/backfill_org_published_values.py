#!/usr/bin/env python
"""Fill organizations.values_raw from each org's own published values section.

Values-only: runs utils.org_values (Tavily on the employer domain → small model
→ verbatim check → optional Knowdell match) without re-running the full
assessment. Rows with values_raw IS NULL (never checked) are processed;
--recheck also redoes rows already checked.

Local DB by default. Production needs --prod (same guard as other scripts).

    python scripts/backfill_org_published_values.py --limit 50 --dry-run
    python scripts/backfill_org_published_values.py --ids 530,3270,8
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

# The database is decided here, from --prod alone, before any DB client loads.
# Also used by scripts/review_org_values.py (it imports this module).
DB_TARGET = "prod" if "--prod" in sys.argv[1:] else "local"
if DB_TARGET == "prod" and os.environ.get("CONFIRM_PROD_RUN") != "YES":
    print("Refusing to write production. Set CONFIRM_PROD_RUN=YES with --prod.")
    sys.exit(1)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from settings import ensure_env_loaded  # noqa: E402

ensure_env_loaded()
if DB_TARGET == "prod":
    # Same as the other prod scripts: load .env.production credentials
    # before any DB client is created.
    from utils.prod_env import bootstrap_prod_from_argv  # noqa: E402

    bootstrap_prod_from_argv(["--prod"], Path(__file__))
# After the .env files load: an inherited or .env USE_PROD_DB=1 must never
# point a run without --prod at production.
os.environ["USE_PROD_DB"] = "1" if DB_TARGET == "prod" else "0"

from utils.db import supabase  # noqa: E402
from utils.org_values import extract_published_values  # noqa: E402
from utils.org_values_knowdell import knowdell_labels  # noqa: E402

COLUMNS = "id,name,website,values_raw,values_source_url"


PAGE_SIZE = 500  # below PostgREST's per-response cap


def fetch_rows(ids: list[int] | None, limit: int | None, recheck: bool, after_id: int = 0) -> list[dict]:
    """Rows to check, ordered by id, paged by id so every row is reachable."""
    rows: list[dict] = []
    while limit is None or len(rows) < limit:
        q = (supabase.table("organizations").select(COLUMNS).not_.is_("website", "null")
             .gt("id", rows[-1]["id"] if rows else after_id).order("id"))
        if ids:
            q = q.in_("id", ids)
        elif not recheck:
            q = q.is_("values_raw", "null")
        size = PAGE_SIZE if limit is None else min(PAGE_SIZE, limit - len(rows))
        try:
            page = q.limit(size).execute().data or []
        except Exception as exc:
            if "values_raw" in str(exc):
                sys.exit("organizations.values_raw is missing — apply "
                         "supabase/migrations/20261209130000_org_published_values.sql first.")
            raise
        rows += page
        if len(page) < size:
            break
    return rows


def update_for(extraction) -> dict | None:
    if not extraction.checked:
        return None
    items = list(extraction.items) if extraction.status == "extracted" else []
    labels = knowdell_labels(items) if items else []
    if labels is None:
        # Knowdell mapping could not run: write nothing, so the list and its
        # matcher labels never disagree and a later run maps it again.
        return None
    return {
        "values_raw": items,
        "values_source_url": extraction.source_url if items else None,
        "values": "; ".join(items) if items else None,
        "values_list": labels,
        "values_rated": [{"value": v, "rank": i + 1} for i, v in enumerate(labels)] or None,
    }


def pg_text_array(items: list[str]) -> str:
    """Postgres array literal for a text[] filter value (every element quoted)."""
    quoted = ('"' + str(i).replace("\\", "\\\\").replace('"', '\\"') + '"' for i in items)
    return "{" + ",".join(quoted) + "}"


def write_update(row: dict, update: dict) -> bool:
    """Write *update* only if the stored values are still what this run read.

    False means another writer (catch-up, a reviewer, another run) changed the
    org's values after this run loaded it, so nothing was written. An unchecked
    row must still be NULL; a checked row (--recheck / --ids) must still hold
    the same list and source URL, so a correction saved meanwhile is never
    replaced. In both cases the website must be the one the values were
    extracted from, so a site corrected meanwhile never gets the old site's values.
    """
    q = supabase.table("organizations").update(update).eq("id", row["id"])
    website = row.get("website")
    q = q.is_("website", "null") if website is None else q.eq("website", website)
    if row.get("values_raw") is None:
        q = q.is_("values_raw", "null")
    else:
        q = q.eq("values_raw", pg_text_array(row["values_raw"]))
        # A reviewer may correct only the source page: that must survive too.
        source = row.get("values_source_url")
        q = q.is_("values_source_url", "null") if source is None else q.eq("values_source_url", source)
    return bool(q.execute().data)


def main() -> int:
    # allow_abbrev=False: the --prod guard above matches the exact flag, so a
    # shortened "--pro" must be an error, not a prod run against the local DB.
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--ids", help="comma-separated organization ids")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--recheck", action="store_true", help="also redo rows already checked")
    ap.add_argument("--after-id", type=int, default=0, help="start after this organization id (resume a run)")
    ap.add_argument("--dry-run", action="store_true", help="print, do not write")
    ap.add_argument("--prod", action="store_true")
    ap.add_argument("--report", default=".tmp/org_values_backfill.json")
    args = ap.parse_args()

    if args.limit is not None and args.limit < 0:
        ap.error("--limit must be 0 or more")
    ids = [int(x) for x in args.ids.split(",")] if args.ids else None
    rows = fetch_rows(ids, args.limit, args.recheck, args.after_id)
    print(f"{len(rows)} organizations to check ({'dry run' if args.dry_run else 'writing'})")
    report = []
    counts = {"extracted": 0, "absent": 0, "error": 0, "mapping_failed": 0, "skipped_checked_meanwhile": 0}
    for i, row in enumerate(rows, 1):
        t0 = time.perf_counter()
        ex = extract_published_values(row["name"], row["website"])
        update = update_for(ex)
        # A checked result with no update means the Knowdell mapping could not
        # run: nothing was written, and the org still needs this backfill.
        status = "mapping_failed" if ex.checked and update is None else ex.status
        counts[status] += 1
        print(f"[{i}/{len(rows)}] {row['id']} {row['name']!r}: {status}"
              f" {ex.items or ex.reason} ({time.perf_counter() - t0:.1f}s)", flush=True)
        if update and not args.dry_run and not write_update(row, update):
            counts["skipped_checked_meanwhile"] += 1
            print("  skipped: this organization's values or website changed meanwhile", flush=True)
        report.append({"id": row["id"], "name": row["name"], "website": row["website"],
                       "status": status, "reason": ex.reason, "items": ex.items,
                       "dropped": ex.dropped, "source_url": ex.source_url,
                       "knowdell": (update or {}).get("values_list")})
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"done: {counts} → {args.report}")
    if args.dry_run:
        return 0
    failed = False
    if counts["mapping_failed"]:
        print(f"{counts['mapping_failed']} organizations were not written because the Knowdell "
              "mapping was unavailable; run again when Jina is reachable.")
        failed = True
    if counts["error"]:
        # Errors leave values_raw NULL, so these orgs stay in the queue; a nonzero
        # exit lets automation notice an outage instead of reading it as success.
        print(f"{counts['error']} organizations hit extraction errors (search, fetch or "
              "model); they stay unchecked — see the report and run again.")
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
