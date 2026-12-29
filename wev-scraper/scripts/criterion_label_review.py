#!/usr/bin/env python
"""List criteria labels the assessor was unsure about, for a person to decide.

When the model says an employer meets one of the SSE criteria but its
explanation has a word of doubt ("Participatory governance: not evident", or
"Social good: supports families of missing children"), the assessor doesn't
count it as met. It records it in ``sse_details.flags`` as
``criterion_to_confirm=<label>`` instead (see ``_keep_allowed_criterion_labels``).

This script reads the employers and writes the list to
``wev-data/checks/criterion_labels_list.md``, with saved verdicts in
``wev-data/checks/tools/criterion_labels/verdicts.json``. Verdicts you write in
the list are kept when it is rebuilt, including for employers no longer on it.

    venv/bin/python -m scripts.criterion_label_review                    # build the list
    venv/bin/python -m scripts.criterion_label_review --apply --dry-run  # show what would change
    venv/bin/python -m scripts.criterion_label_review --apply            # write the verdicts

``--apply`` writes each decided label to the employer's ``sse_details``:
``met`` adds the criterion's name to must_haves_met or nice_to_haves_met;
both verdicts take the label off the list and record the decision in the
flags (``criterion_confirmed=`` / ``criterion_not_met=``). The rating is the
model's judgement and is not changed: an employer that now meets all three
must-haves but isn't rated SSE is printed as a rating to check.

It reads and writes main, the local database prod is published from.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "wev-scraper"))

from settings import ensure_env_loaded  # noqa: E402

ensure_env_loaded()
os.environ["USE_PROD_DB"] = "0"

from utils.organization_assessment import (  # noqa: E402
    CRITERION_TO_CONFIRM_FLAG,
    confirmed_criterion,
    has_all_must_haves,
    lists_criterion,
)

CONFIRMED_FLAG = "criterion_confirmed="
NOT_MET_FLAG = "criterion_not_met="

OUT = ROOT / "wev-data" / "checks" / "tools" / "criterion_labels"
REVIEW = OUT.parents[1] / "criterion_labels_list.md"
ARCHIVE = OUT / "verdicts.json"

HEADER_RE = re.compile(r"^### .* \(id (\d+)\)$")
VERDICT_RE = re.compile(r"^- (met|not met|\?): (.+)$")


def labels_to_confirm(sse_details: dict | None) -> list[str]:
    """The labels recorded as to confirm in an employer's stored flags."""
    flags = (sse_details or {}).get("flags") or []
    # One line per label, spaces and line breaks collapsed, so a verdict
    # written against it is found again on the next rebuild.
    labels = (
        " ".join(f[len(CRITERION_TO_CONFIRM_FLAG):].split())
        for f in flags
        if isinstance(f, str) and f.startswith(CRITERION_TO_CONFIRM_FLAG)
    )
    return list(dict.fromkeys(label for label in labels if label))


def load_employers() -> list[dict]:
    """Employers with at least one label to confirm, by id."""
    from utils.db import get_supabase_client

    sb = get_supabase_client()
    rows: list[dict] = []
    start = 0
    while True:
        batch = (
            sb.table("organizations")
            .select("id,name,website,sse_rating,sse_details")
            .not_.is_("sse_details", "null")
            .order("id")
            .range(start, start + 999)
            .execute()
            .data
        )
        rows += [r for r in batch if labels_to_confirm(r.get("sse_details"))]
        if len(batch) < 1000:
            return rows
        start += 1000


Verdicts = dict[str, str]  # "<org id>|<label>" -> "met" | "not met"


def read_verdicts(path: Path) -> dict[str, str]:
    """Verdicts written in an earlier list, "?" included (it clears a saved one)."""
    verdicts: dict[str, str] = {}
    if not path.exists():
        return verdicts
    current: int | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        header = HEADER_RE.match(line)
        if header:
            current = int(header.group(1))
            continue
        verdict = VERDICT_RE.match(line)
        if verdict and current is not None:
            verdicts[f"{current}|{verdict.group(2).strip()}"] = verdict.group(1)
    return verdicts


def load_verdicts(review: Path, archive: Path) -> Verdicts:
    """Every verdict so far: the archive, overridden by what the list says now."""
    verdicts: Verdicts = json.loads(archive.read_text(encoding="utf-8")) if archive.exists() else {}
    for key, verdict in read_verdicts(review).items():
        if verdict == "?":
            verdicts.pop(key, None)
        else:
            verdicts[key] = verdict
    return verdicts


def build_review(rows: list[dict], verdicts: Verdicts) -> str:
    total = sum(len(labels_to_confirm(r.get("sse_details"))) for r in rows)
    lines = [
        "# Criteria labels to confirm",
        "",
        f"Built {date.today().isoformat()} from main (read only). {total} labels on"
        f" {len(rows)} employers: the model said the criterion was met, but its"
        " explanation has a word of doubt, so the label isn't counted yet.",
        "",
        "```text",
        'Replace each "?" with:',
        "  met      the explanation shows the criterion is met",
        "  not met  it says the criterion is not met, or isn't shown",
        "```",
    ]
    for r in rows:
        lines += [
            "",
            f"### {r['name']} (id {r['id']})",
            "",
            f"- website: {r.get('website') or '(none)'}",
            f"- stored rating: {r.get('sse_rating') or '(none)'}",
        ]
        for label in labels_to_confirm(r.get("sse_details")):
            key = f"{r['id']}|{label}"
            lines.append(f"- {verdicts.get(key, '?')}: {label}")
    return "\n".join(lines) + "\n"


def apply_verdicts(org_id: int, sse_details: dict, verdicts: Verdicts) -> tuple[dict | None, list[str]]:
    """(updated sse_details, or None if nothing was decided; what changed)."""
    details = dict(sse_details)
    for field in ("flags", "must_haves_met", "nice_to_haves_met"):
        if details.get(field) is not None and not isinstance(details[field], list):
            return None, [f"skipped: {field} is stored as {type(details[field]).__name__}, not a list"]
    flags = list(details.get("flags") or [])
    changes: list[str] = []
    for label in labels_to_confirm(details):
        verdict = verdicts.get(f"{org_id}|{label}")
        if verdict not in ("met", "not met"):
            continue
        if verdict == "met":
            placed = confirmed_criterion(label)
            if placed is None:
                changes.append(f"left on the list (names no criterion): {label}")
                continue
            field, name = placed
            current = list(details.get(field) or [])
            if not lists_criterion(current, name):
                details[field] = [*current, name]
            changes.append(f"met: {name} ({field}) from {label!r}")
        else:
            changes.append(f"not met: {label}")
            # The model may also have listed the same criterion plainly as met.
            # Which one is right is for a person to say, so it's shown, not removed.
            placed = confirmed_criterion(label)
            if placed and lists_criterion(list(details.get(placed[0]) or []), placed[1]):
                changes.append(f"  still listed as met in {placed[0]}: {placed[1]} (remove it by hand if wrong)")
        flags = [
            f for f in flags
            if not (isinstance(f, str) and f.startswith(CRITERION_TO_CONFIRM_FLAG)
                    and " ".join(f[len(CRITERION_TO_CONFIRM_FLAG):].split()) == label)
        ]
        flags.append(f"{CONFIRMED_FLAG if verdict == 'met' else NOT_MET_FLAG}{label}")
    if not changes or flags == list(details.get("flags") or []):
        return None, changes
    details["flags"] = flags
    return details, changes


def apply_all(rows: list[dict], verdicts: Verdicts, *, dry_run: bool) -> None:
    from utils.db import get_supabase_client

    sb = None if dry_run else get_supabase_client()
    updated = 0
    for r in rows:
        if sb is not None:
            # Read the row again just before writing, so a run that changed it
            # since the list was loaded isn't overwritten.
            fresh = sb.table("organizations").select("sse_details,sse_rating").eq("id", r["id"]).execute().data
            if not fresh or not isinstance(fresh[0].get("sse_details"), dict):
                continue
            r = {**r, **fresh[0]}
        details, changes = apply_verdicts(r["id"], r["sse_details"], verdicts)
        for change in changes:
            print(f"{r['name']} (id {r['id']}): {change}")
        if details is None:
            continue
        updated += 1
        if sb is not None:
            sb.table("organizations").update({"sse_details": details}).eq("id", r["id"]).execute()
        before = has_all_must_haves(r["sse_details"].get("must_haves_met") or [])
        after = has_all_must_haves(details.get("must_haves_met") or [])
        if after and not before and r.get("sse_rating") not in ("strong_yes", "weak_yes"):
            print(f"  rating to check: now meets all three must-haves but is rated {r.get('sse_rating') or '(none)'}")
    print(f"{'Would update' if dry_run else 'Updated'} {updated} employers")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="Write the decided verdicts to the employers")
    ap.add_argument("--dry-run", action="store_true", help="With --apply: show the changes without writing")
    args = ap.parse_args()
    if args.dry_run and not args.apply:
        ap.error("--dry-run goes with --apply")
    rows = load_employers()
    verdicts = load_verdicts(REVIEW, ARCHIVE)
    if args.dry_run:
        apply_all(rows, verdicts, dry_run=True)
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    if args.apply:
        ARCHIVE.write_text(json.dumps(dict(sorted(verdicts.items())), ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8")
        apply_all(rows, verdicts, dry_run=False)
        rows = load_employers()
    ARCHIVE.write_text(json.dumps(dict(sorted(verdicts.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    REVIEW.write_text(build_review(rows, verdicts), encoding="utf-8")
    print(f"{len(rows)} employers with labels to confirm")
    print(f"Wrote {REVIEW.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
