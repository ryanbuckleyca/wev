#!/usr/bin/env python
"""List non-profit employers whose member governance is not confirmed.

A Member-Governed Non-Profit (GOV_4_*) must be governed by members wider than
its board (Quebec Loi sur l'économie sociale, art. 3). The assessor records
what it found on the employer's own pages as ``membership=open|closed|
unconfirmed`` in ``sse_details.flags`` (see ``verify_membership``). This script
reads the employers (nothing is written to the database) and writes a review
list to ``wev-data/checks/membership_list.md``, with its tables in
``wev-data/checks/tools/membership/``:

    membership_list.md  employers to check by hand, with a verdict line for each
    all.csv        every GOV_4 employer and its membership state
    verdicts.json  every verdict written so far, including employers no
                   longer on the list (they come back with it if they return)

A local run writes everything to ``checks/tools/membership/local/`` so its verdicts (keyed by
organization id) never mix with production's.

    # production (reads only)
    venv/bin/python -m scripts.membership_review

Verdicts you write in membership_list.md are kept when the list is rebuilt.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "wev-scraper"))

# The database is chosen from --prod alone, before any DB client loads.
DB_TARGET = "prod" if "--prod" in sys.argv[1:] else "local"

from settings import ensure_env_loaded  # noqa: E402

ensure_env_loaded()
if DB_TARGET == "prod":
    from utils.prod_env import bootstrap_prod_from_argv  # noqa: E402

    bootstrap_prod_from_argv(["--prod"], Path(__file__))
os.environ["USE_PROD_DB"] = "1" if DB_TARGET == "prod" else "0"

# Verdicts are keyed by organization id, which differs between databases.
OUT = ROOT / "wev-data" / "checks" / "tools" / "membership" / ("" if DB_TARGET == "prod" else "local")
REVIEW = OUT.parents[1] / "membership_list.md" if DB_TARGET == "prod" else OUT / "review.md"
TABLE = OUT / "all.csv"
ARCHIVE = OUT / "verdicts.json"

# Review order: a closed membership still classed as member-governed is a
# contradiction to fix first; then claims the assessor could not confirm.
SECTIONS = (
    ("closed", "Closed membership, still classed as member-governed",
     "The employer's own pages say its directors are its only members, but it is still "
     "stored as a GOV_4 subtype (catch-up records membership but does not change "
     "governance). Under the Quebec test it is Excluded (non-SSE)."),
    ("unconfirmed", "Membership not confirmed",
     "The assessor found nothing on the employer's own pages showing who its voting "
     "members are. Look for a membership page, an AGM notice, or bylaws."),
)
VERDICT_RE = re.compile(r"^- (open|closed|unsure|\?): membership\b(.*)$")
HEADER_RE = re.compile(r"^### .* \(id (\d+)\)$")


def membership_state(sse_details: dict | None) -> tuple[str, str | None]:
    """(state, source url) from stored flags; "not checked" before any run."""
    flags = (sse_details or {}).get("flags") or []
    state, source = "not checked", None
    for flag in flags:
        if not isinstance(flag, str):
            continue
        if flag.startswith("membership=") and flag[len("membership="):] in ("open", "closed", "unconfirmed"):
            state = flag[len("membership="):]
        elif flag.startswith("membership_source="):
            source = flag[len("membership_source="):]
    return state, source


def load_member_governed() -> list[dict]:
    """GOV_4 employers, plus those the model excluded on an unchecked membership claim."""
    from utils.db import get_supabase_client

    sb = get_supabase_client()

    def fetch(narrow) -> list[dict]:
        rows: list[dict] = []
        start = 0
        while True:
            query = sb.table("organizations").select("id,name,website,governance_subtype,is_sse,sse_details")
            batch = narrow(query).order("id").range(start, start + 999).execute().data
            rows += batch
            if len(batch) < 1000:
                return rows
            start += 1000

    return fetch(lambda q: q.like("governance_subtype", "GOV_4_%")) + fetch(
        lambda q: q.eq("governance_subtype", "EXCLUDED_NON_SSE")
        .contains("sse_details", {"flags": ["membership_unverified"]}))


def read_verdicts(path: Path, *, keep_unset: bool = False) -> dict[int, tuple[str, str]]:
    """{org id: (verdict, note)} from an earlier review.md (with ``?`` lines if *keep_unset*)."""
    verdicts: dict[int, tuple[str, str]] = {}
    if not path.exists():
        return verdicts
    current: int | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        header = HEADER_RE.match(line)
        if header:
            current = int(header.group(1))
            continue
        verdict = VERDICT_RE.match(line)
        if verdict and current is not None and (keep_unset or verdict.group(1) != "?"):
            verdicts[current] = (verdict.group(1), verdict.group(2).lstrip(" :").strip())
    return verdicts


def load_verdicts(review: Path, archive: Path) -> dict[int, tuple[str, str]]:
    """Every verdict so far: the archive, overridden by what review.md says now."""
    verdicts: dict[int, tuple[str, str]] = {}
    if archive.exists():
        for key, (verdict, note) in json.loads(archive.read_text(encoding="utf-8")).items():
            verdicts[int(key)] = (verdict, note)
    # An employer on the list with "?" was set back by hand: that clears its
    # saved verdict. One no longer on the list keeps it.
    for org_id, (verdict, note) in read_verdicts(review, keep_unset=True).items():
        if verdict == "?":
            verdicts.pop(org_id, None)
        else:
            verdicts[org_id] = (verdict, note)
    return verdicts


def save_verdicts(archive: Path, verdicts: dict[int, tuple[str, str]]) -> None:
    archive.write_text(
        json.dumps({str(k): list(v) for k, v in sorted(verdicts.items())}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )


def build_review(rows: list[dict], verdicts: dict[int, tuple[str, str]]) -> str:
    counts = Counter(r["state"] for r in rows)
    lines = [
        "# Membership check",
        "",
        f"Built {date.today().isoformat()} from {DB_TARGET} (read only). "
        f"{len(rows)} employers are stored as member-governed non-profits (GOV_4), or were"
        " excluded on a membership claim not found on their pages:",
        "",
        *(f"- {state}: {counts.get(state, 0)}" for state in ("open", "closed", "unconfirmed", "not checked")),
        "",
        "```text",
        "A member-governed non-profit is governed by members wider than its board",
        "(Quebec Loi sur l'economie sociale, art. 3). Directors who are the only",
        "members and choose their own successors do not count.",
        "",
        'Replace each "?" with:',
        "  open     its own pages show people beyond the board can join and vote",
        "  closed   its own pages say the directors are the only members",
        "  unsure   nothing public either way",
        "and put the page you used after it, e.g. \"- open: membership: https://...\".",
        "```",
        "",
        "Employers not yet checked by the assessor are listed in checks/tools/membership/all.csv; they get a",
        "membership state when they are next assessed.",
    ]
    for state, title, explain in SECTIONS:
        group = [r for r in rows if r["state"] == state]
        lines += ["", f"## {title} ({len(group)})", "", explain]
        for r in group:
            verdict, note = verdicts.get(r["id"], ("?", ""))
            lines += [
                "",
                f"### {r['name']} (id {r['id']})",
                "",
                f"- website: {r['website'] or '(none)'}",
                f"- stored: {r['governance_subtype']}, SSE {'yes' if r['is_sse'] else 'no'}",
                *([f"- assessor's source: {r['source']}"] if r["source"] else []),
                f"- {verdict}: membership" + (f": {note}" if note else ""),
            ]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prod", action="store_true", help="No longer available: use npm run publish:prod")
    ap.parse_args()
    rows = []
    for org in load_member_governed():
        state, source = membership_state(org.get("sse_details"))
        rows.append({**org, "state": state, "source": source})
    OUT.mkdir(parents=True, exist_ok=True)
    verdicts = load_verdicts(REVIEW, ARCHIVE)
    save_verdicts(ARCHIVE, verdicts)
    REVIEW.write_text(build_review(rows, verdicts), encoding="utf-8")
    with TABLE.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "name", "website", "governance_subtype", "is_sse", "membership", "source"])
        for r in rows:
            writer.writerow([r["id"], r["name"], r["website"] or "", r["governance_subtype"],
                             r["is_sse"], r["state"], r["source"] or ""])
    counts = Counter(r["state"] for r in rows)
    print(f"{len(rows)} GOV_4 employers: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))
    print(f"Wrote {REVIEW.relative_to(ROOT)} and {TABLE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
