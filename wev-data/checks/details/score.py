"""Score the posting-details check: how often each answer is right.

    .venv/bin/python wev-data/checks/details/score.py

Only files marked "reviewed: yes" count. For qualifications and benefits it
prints the share of listed items that are right (precision) and the share of
all real items the model found (recall: right ones / right + missed).
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

POSTINGS = Path(__file__).resolve().parent / "postings"
_VERDICT = re.compile(r"^- (\?|ok|wrong|unsure|n/a): (.+)$")


def section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return match.group(1) if match else ""


def verdicts(text: str, title: str) -> Counter:
    out: Counter = Counter()
    for line in section(text, title).splitlines():
        found = _VERDICT.match(line.strip())
        if found:
            out[found.group(1)] += 1
    return out


def missed(text: str, title: str) -> int:
    return sum(1 for line in section(text, title).splitlines() if line.strip().startswith("- ") and line.strip()[2:].strip())


def read(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    header = text.split("\n## ", 1)[0]
    details: dict[str, str] = {}
    for line in section(text, "Job details").splitlines():
        found = _VERDICT.match(line.strip())
        if found:
            details[found.group(2).split(":", 1)[0]] = found.group(1)
    return {
        "reviewed": bool(re.search(r"^reviewed: yes$", header, re.M)),
        "details": details,
        "quals": verdicts(text, "Qualifications the model listed"),
        "quals_missed": missed(text, "Qualifications the model missed"),
        "benefits": verdicts(text, "Benefits the model listed"),
        "benefits_missed": missed(text, "Benefits the model missed"),
    }


def _share(right: int, total: int) -> str:
    return f"{right / total:.0%}" if total else "–"


def main() -> int:
    rows = [read(p) for p in sorted(POSTINGS.glob("*.md"))]
    done = [r for r in rows if r["reviewed"]]
    print(f"{len(done)} of {len(rows)} postings reviewed\n")
    per_field: dict[str, Counter] = defaultdict(Counter)
    for r in done:
        for field, verdict in r["details"].items():
            per_field[field][verdict] += 1
    for field, c in per_field.items():
        judged = c["ok"] + c["wrong"]
        print(f"  {field:<26} right {_share(c['ok'], judged):>4}  (ok {c['ok']}, wrong {c['wrong']}, unsure {c['unsure']})")
    for name, key in (("qualifications", "quals"), ("benefits", "benefits")):
        c = sum((r[key] for r in done), Counter())
        miss = sum(r[f"{key}_missed"] for r in done)
        listed = c["ok"] + c["wrong"]
        print(
            f"  {name:<26} precision {_share(c['ok'], listed):>4}  recall {_share(c['ok'], c['ok'] + miss):>4}"
            f"  (ok {c['ok']}, wrong {c['wrong']}, missed {miss})"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
