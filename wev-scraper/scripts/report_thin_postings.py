#!/usr/bin/env python3
"""List saved jobs whose posting text is too thin to use. Read-only.

New postings like these are now held at scrape time (see
``utils.job_quality.review_hold_reason``); this finds the ones saved before
that, so a person can check each link and decide what to remove.

Usage:
    python -m scripts.report_thin_postings [--prod] [--csv PATH]

Options:
    --prod      Read production (loads ``.env.production``; requires
                ``CONFIRM_PROD_RUN=YES`` or a typed YES).
    --csv PATH  Also write the list to a CSV file.
"""

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run

if "--prod" in sys.argv[1:]:
    confirm_prod_run(full_prod=True)
    bootstrap_prod_from_argv(sys.argv[1:], Path(__file__))

from utils.db import fetch_all_rows  # noqa: E402
from utils.job_quality import MIN_POSTING_CHARS, posting_text  # noqa: E402


def thin_jobs(jobs: list[dict], sources: dict[str, str]) -> list[dict]:
    """Jobs whose posting text is under MIN_POSTING_CHARS, shortest first."""
    found = []
    for job in jobs:
        text = posting_text(job.get("description"))
        if len(text) >= MIN_POSTING_CHARS:
            continue
        found.append({
            "chars": len(text),
            "board": sources.get(job.get("source_id"), job.get("source_id") or "?"),
            "title": job.get("job_title") or "",
            "organization": job.get("organization") or "",
            "url": job.get("listing_url") or "",
            "id": job.get("id"),
            "text": text,
        })
    return sorted(found, key=lambda r: (r["chars"], r["board"], r["title"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prod", action="store_true")
    parser.add_argument("--csv", help="Also write the list to this CSV file.")
    args = parser.parse_args()

    sources = {s["id"]: s["name"] for s in fetch_all_rows("sources", "id,name")}
    jobs = fetch_all_rows(
        "jobs", "id,source_id,job_title,organization,listing_url,description"
    )
    rows = thin_jobs(jobs, sources)

    print(
        f"{len(rows)} of {len(jobs)} jobs have under {MIN_POSTING_CHARS} "
        "characters of posting text."
    )
    for board, n in Counter(r["board"] for r in rows).most_common():
        print(f"  {board}: {n}")
    print()
    for r in rows:
        print(f"[{r['chars']:>3}] [{r['board']}] {r['title']} | {r['organization']}")
        print(f"      {r['url']}")
        if r["text"]:
            print(f"      text: {r['text'][:120]}")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f, fieldnames=["chars", "board", "title", "organization", "url", "id", "text"]
            )
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nWrote {args.csv}")


if __name__ == "__main__":
    main()
