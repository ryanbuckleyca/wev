"""Score the model's skill extraction against the reviewed postings.

Reads the "skills" block of every job file in checks/jobs/ and reports, per language:

    precision    of the skills the model listed, the share that are real
                 ("ok" or "translated")
    recall       of the skills the posting really asks for, the share the
                 model found: real / (real + missed)
    translated   of the real skills, the share written in the wrong language
    generic      of the skills the model listed, the share that are generic
                 workplace skills such as communication; these count as
                 neither right nor wrong (see README.md)

Only files marked "reviewed: yes" count. Files still marked "reviewed: no"
(including drafts nobody has checked) are scored separately and labelled as
unreviewed, so a draft can never pass for a result.

    ../.venv/bin/python checks/tools/skills/score.py
"""

from __future__ import annotations

import re
from collections import Counter
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from review_files import JOBS, read_block, with_block  # noqa: E402
VERDICTS = ("ok", "translated", "wrong")  # judged; "generic" is set aside
_VERDICT_LINE = re.compile(r"^- (\?|ok|translated|wrong|generic):\s*(.+)$")


def section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return match.group(1) if match else ""


def read(path: Path) -> dict:
    text = read_block(path, "skills") or ""
    header = text.split("\n## ", 1)[0]  # fields live above the first section
    field = dict(re.findall(r"^(id|language|reviewed): *(.*)$", header, re.M))
    verdicts = Counter()
    for line in section(text, "Skills the model listed").splitlines():
        found = _VERDICT_LINE.match(line.strip())
        if found:
            verdicts[found.group(1)] += 1
    missed = [
        line
        for line in section(text, "Skills the model missed").splitlines()
        if line.strip().startswith("- ") and line.strip()[2:].strip()
    ]
    return {
        "file": path.name,
        "language": field.get("language", "?"),
        "reviewed": field.get("reviewed", "no").strip().lower() == "yes",
        "verdicts": verdicts,
        "missed": len(missed),
    }


def report(rows: list[dict], heading: str) -> None:
    print(f"\n{heading}")
    print("-" * len(heading))
    if not rows:
        print("  none yet")
        return
    for language in sorted({r["language"] for r in rows}) + ["all"]:
        group = [r for r in rows if language in ("all", r["language"])]
        v = sum((r["verdicts"] for r in group), Counter())
        missed = sum(r["missed"] for r in group)
        listed = sum(v[k] for k in VERDICTS)
        real = v["ok"] + v["translated"]
        unjudged = v["?"]
        line = f"  {language:<4} {len(group):>3} postings  "
        if listed:
            line += f"precision {100 * real / listed:5.1f}%  "
        if real + missed:
            line += f"recall {100 * real / (real + missed):5.1f}%  "
        if real:
            line += f"translated {100 * v['translated'] / real:5.1f}%  "
        if listed + v["generic"]:
            line += f"generic {100 * v['generic'] / (listed + v['generic']):5.1f}%  "
        line += f"({listed} judged, {missed} missed"
        line += f", {unjudged} not judged yet)" if unjudged else ")"
        print(line)


def main() -> None:
    rows = [read(p) for p in with_block(JOBS, "skills")]
    if not rows:
        print(f"No skills blocks in {JOBS}. Run checks/tools/skills/sample.py first.")
        return
    report([r for r in rows if r["reviewed"]], "REVIEWED (the real result)")
    report(
        [r for r in rows if not r["reviewed"]],
        "NOT REVIEWED YET (drafts - do not quote)",
    )


if __name__ == "__main__":
    main()
