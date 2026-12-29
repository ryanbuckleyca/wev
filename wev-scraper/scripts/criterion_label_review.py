#!/usr/bin/env python
"""List criteria labels the assessor was unsure about, for a person to decide.

When the model says an employer meets one of the SSE criteria but its
explanation has a word of doubt ("Participatory governance: not evident", or
"Social good: supports families of missing children"), the assessor doesn't
count it as met. It records it in ``sse_details.flags`` as
``criterion_to_confirm=<label>`` instead (see ``_keep_allowed_criterion_labels``).

This script reads the employers (nothing is written to the database) and
writes the list to ``wev-data/checks/criterion_labels_list.md``, with saved
verdicts in ``wev-data/checks/tools/criterion_labels/verdicts.json``. Verdicts
you write in the list are kept when it is rebuilt, including for employers no
longer on it.

    venv/bin/python -m scripts.criterion_label_review

It reads main, the local database prod is published from.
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

from utils.organization_assessment import CRITERION_TO_CONFIRM_FLAG  # noqa: E402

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


def main() -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    rows = load_employers()
    OUT.mkdir(parents=True, exist_ok=True)
    verdicts = load_verdicts(REVIEW, ARCHIVE)
    ARCHIVE.write_text(json.dumps(dict(sorted(verdicts.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    REVIEW.write_text(build_review(rows, verdicts), encoding="utf-8")
    print(f"{len(rows)} employers with labels to confirm")
    print(f"Wrote {REVIEW.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
