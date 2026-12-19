"""Score every AI-filled field against the reviewed postings.

For each field, the share of answers marked ok, out of those judged ok or
wrong ("unsure" is counted separately, not as right or wrong). Each file has
two blocks, confirmed separately: "basics reviewed: yes" in a job file confirms
the fields judged from the posting, "stored reviewed: yes" in an employer file
the fields about the employer.
Unconfirmed drafts are listed apart so they can never pass for a result.

    .venv/bin/python wev-data/checks/tools/fields/score.py
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from review_files import JOBS, ORGS, read_block, with_block  # noqa: E402

_LINE = re.compile(r"^- (\?|ok|wrong|unsure): ([^:]+):")
ORDER = [
    "language",
    "summary",
    "work type",
    "posting SSE",
    "values found",
    "work value",
    "org name",
    "org SSE",
    "sector",
    "governance",
    "mission",
    "org description",
]


# (section, block, folder): the posting part is each job's "basics" block, the
# employer part each employer's "stored" block.
PARTS = (("From the posting", "basics", JOBS), ("About the employer", "stored", ORGS))


def read(path: Path, title: str, block: str) -> list[tuple[str, str, bool]]:
    """(field, verdict, confirmed by a person) for every verdict line."""
    text = read_block(path, block) or ""
    header = text.split("\n## ", 1)[0]
    confirmed = re.search(r"^reviewed: yes$", header, re.M) is not None
    match = re.search(rf"^## {title}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return [
        (m.group(2).strip(), m.group(1), confirmed)
        for line in (match.group(1) if match else "").splitlines()
        if (m := _LINE.match(line))
    ]


def report(rows: list[tuple[str, str]], heading: str) -> None:
    print(f"\n{heading}")
    print("-" * 72)
    if not rows:
        print("  none yet")
        return
    tally: dict[str, Counter] = defaultdict(Counter)
    for field, verdict in rows:
        tally[field][verdict] += 1
    for field in ORDER + sorted(set(tally) - set(ORDER)):
        if field not in tally:
            continue
        t = tally[field]
        judged = t["ok"] + t["wrong"]
        share = f"{100 * t['ok'] / judged:5.0f}% right" if judged else "     -     "
        extra = ", ".join(f"{t[k]} {k}" for k in ("unsure", "?") if t[k])
        print(
            f"  {field:<16} {share}  ({t['ok']} ok, {t['wrong']} wrong{', ' + extra if extra else ''})"
        )


def main() -> None:
    rows = [row for title, block, folder in PARTS for p in with_block(folder, block) for row in read(p, title, block)]
    report(
        [(f, v) for f, v, done in rows if done],
        "CONFIRMED BY A PERSON (the real result)",
    )
    report(
        [(f, v) for f, v, done in rows if not done],
        "NOT CONFIRMED YET (drafts - do not quote)",
    )


if __name__ == "__main__":
    main()
