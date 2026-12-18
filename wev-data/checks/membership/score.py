"""How often is the "member-governed" label right? From the reviewed sample.

    .venv/bin/python wev-data/checks/membership/score.py
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

ORGS = Path(__file__).resolve().parent / "orgs"


def main() -> int:
    verdicts: Counter = Counter()
    files = sorted(ORGS.glob("*.md")) if ORGS.exists() else []
    for path in files:
        text = path.read_text(encoding="utf-8")
        if not re.search(r"^reviewed: yes$", text.split("\n## ", 1)[0], re.M):
            continue
        found = re.search(r"^- (open|closed|unsure): membership", text, re.M)
        verdicts[found.group(1) if found else "?"] += 1
    reviewed = sum(verdicts.values())
    print(f"{reviewed} of {len(files)} sampled employers reviewed")
    known = verdicts["open"] + verdicts["closed"]
    if known:
        print(f"  member-governed (open): {verdicts['open']} of {known} with an answer = {verdicts['open'] / known:.0%}")
    print(f"  open {verdicts['open']}, closed {verdicts['closed']}, unsure {verdicts['unsure']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
