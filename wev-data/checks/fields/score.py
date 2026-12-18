"""Score every AI-filled field against the reviewed postings.

For each field, the share of answers marked ok, out of those judged ok or
wrong ("unsure" is counted separately, not as right or wrong). Each file has
two parts, confirmed separately: "reviewed: yes" confirms the fields judged
from the posting, "employer reviewed: yes" the fields about the employer.
Unconfirmed drafts are listed apart so they can never pass for a result.

    .venv/bin/python wev-data/checks/fields/score.py
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

POSTINGS = Path(__file__).resolve().parent / "postings"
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


PARTS = {"From the posting": "reviewed", "About the employer": "employer reviewed"}


def read(path: Path) -> list[tuple[str, str, bool]]:
    """(field, verdict, confirmed by a person) for every verdict line."""
    text = path.read_text()
    header = text.split("\n## ", 1)[0]
    found = []
    for title, flag in PARTS.items():
        confirmed = re.search(rf"^{flag}: yes$", header, re.M) is not None
        match = re.search(rf"^## {title}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
        for line in (match.group(1) if match else "").splitlines():
            if m := _LINE.match(line):
                found.append((m.group(2).strip(), m.group(1), confirmed))
    return found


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
    rows = [row for p in sorted(POSTINGS.glob("*.md")) for row in read(p)]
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
