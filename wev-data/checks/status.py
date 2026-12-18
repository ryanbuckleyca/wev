"""Name every review file by its status and show what is left to review.

    .venv/bin/python wev-data/checks/status.py

Each review file gets a prefix from what it says, so a folder sorted by name
shows the work left at the top:

    todo_   not reviewed yet (verdicts already in the file are suggestions)
    half_   one of a file's two parts marked reviewed (field check)
    done_   every part marked "reviewed: yes"

You never rename a file yourself: mark "reviewed: yes" in it as before, then
run this. It also rewrites the progress table in checks/README.md.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from review_files import key_of, with_status  # noqa: E402

README = HERE / "README.md"
START, END = "<!-- status:start -->", "<!-- status:end -->"


@dataclass(frozen=True)
class Check:
    name: str  # as shown in the table
    folder: Path
    parts: tuple[str, ...]  # header lines that mark a part reviewed ("reviewed", ...)
    minutes: int  # rough minutes per file, for the time left


CHECKS = (
    Check("Skills", HERE / "skills" / "postings", ("reviewed",), 5),
    Check("Posting details", HERE / "details" / "postings", ("reviewed",), 3),
    Check("Fields", HERE / "fields" / "postings", ("reviewed", "employer reviewed"), 6),
    Check("Employers", HERE / "employers" / "orgs", ("reviewed",), 6),
    Check("Membership sample", HERE / "membership" / "orgs", ("reviewed",), 4),
)


def status(text: str, check: Check) -> str:
    """todo, half or done, from the file's own marks."""
    header = text.split("\n## ", 1)[0]
    # Exactly "reviewed: yes", the rule the report's accuracy figures use.
    done = [bool(re.search(rf"^{re.escape(p)}: yes$", header, re.M)) for p in check.parts]
    if all(done):
        return "done"
    if any(done):
        return "half"
    return "todo"


def sync(check: Check) -> dict[str, int]:
    """Rename each file to its status; count them."""
    counts = {"todo": 0, "half": 0, "done": 0}
    for path in sorted(check.folder.glob("*.md")) if check.folder.exists() else []:
        state = status(path.read_text(encoding="utf-8"), check)
        target = with_status(path, state)
        if target != path:
            if target.exists():
                raise SystemExit(f"Two files for {key_of(path)} in {check.folder}: {path.name}, {target.name}")
            path.rename(target)
        counts[state] += 1
    return counts


def membership() -> dict[str, int] | None:
    """The membership check is one list (review.md): count its rows."""
    review = HERE / "membership" / "review.md"
    if not review.exists():
        return None
    text = re.sub(r"```.*?```", "", review.read_text(encoding="utf-8"), flags=re.S)  # not the examples
    left = len(re.findall(r"^- \?: membership", text, re.M))
    judged = len(re.findall(r"^- (?:open|closed|unsure): membership", text, re.M))
    return {"todo": left, "half": 0, "done": judged}


def table(rows: list[tuple[str, dict[str, int], int]]) -> str:
    lines = [
        "| Check | To do | Half done | Done | Time left (about) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name, c, minutes in rows:
        left = c["todo"] * minutes + c["half"] * minutes // 2
        time_left = "–" if not left else (f"{left} min" if left < 90 else f"{left / 60:.1f} h")
        lines.append(f"| {name} | {c['todo']} | {c['half']} | {c['done']} | {time_left} |")
    return "\n".join(lines)


def main() -> int:
    rows = [(c.name, sync(c), c.minutes) for c in CHECKS]
    member = membership()
    if member is not None:
        rows.append(("Membership (assessor's list)", member, 3))
    text = table(rows)
    print(text)
    if README.exists():
        readme = README.read_text(encoding="utf-8")
        if START in readme and END in readme:
            before, rest = readme.split(START, 1)
            after = rest.split(END, 1)[1]
            README.write_text(f"{before}{START}\n{text}\n{END}{after}", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
