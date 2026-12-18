"""Name every review file by its status and show what is left to review.

    .venv/bin/python wev-data/checks/tools/status.py

Each file in checks/jobs and checks/orgs gets a prefix from its "<block>
reviewed:" lines, so a folder sorted by name shows the work left at the top:

    1-todo_   no block marked reviewed yet (verdicts already in it are suggestions)
    2-half_   some blocks reviewed
    3-done_   every block marked "<block> reviewed: yes"

You never rename a file yourself: mark "<block> reviewed: yes" in it, then run
this. It also rewrites the progress table in checks/README.md.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from review_files import BLOCKS, CHECKS, JOBS, ORGS, key_of, parse, status_of, with_status  # noqa: E402

README = CHECKS / "README.md"
MEMBERSHIP_LIST = CHECKS / "membership_list.md"
START, END = "<!-- status:start -->", "<!-- status:end -->"


def sync(folder: Path) -> tuple[dict[str, int], dict[str, list[int]]]:
    """Rename each file to its status. Returns (files per status,
    block -> [files with it, of which reviewed])."""
    files = {"todo": 0, "half": 0, "done": 0}
    blocks: dict[str, list[int]] = {}
    for path in sorted(folder.glob("*.md")) if folder.exists() else []:
        doc = parse(path.read_text(encoding="utf-8"))
        state = status_of(doc)
        target = with_status(path, state)
        if target != path:
            if target.exists():
                raise SystemExit(f"Two files for {key_of(path)} in {folder}: {path.name}, {target.name}")
            path.rename(target)
        files[state] += 1
        for name in doc.blocks:
            count = blocks.setdefault(name, [0, 0])
            count[0] += 1
            count[1] += doc.flags.get(name) == "yes"
    return files, blocks


def membership_list() -> tuple[int, int] | None:
    """The assessor's list is one file: (rows left, rows judged)."""
    if not MEMBERSHIP_LIST.exists():
        return None
    text = re.sub(r"```.*?```", "", MEMBERSHIP_LIST.read_text(encoding="utf-8"), flags=re.S)  # not the examples
    left = len(re.findall(r"^- \?: membership", text, re.M))
    judged = len(re.findall(r"^- (?:open|closed|unsure): membership", text, re.M))
    return left, judged


def _time(minutes: int) -> str:
    return "–" if not minutes else (f"{minutes} min" if minutes < 90 else f"{minutes / 60:.1f} h")


def table(folders: dict[str, tuple[dict[str, int], dict[str, list[int]]]], member: tuple[int, int] | None) -> str:
    lines = [
        "| Files | To do | Half done | Done |",
        "| --- | --- | --- | --- |",
    ]
    for name, (files, _) in folders.items():
        lines.append(f"| {name} | {files['todo']} | {files['half']} | {files['done']} |")
    lines += [
        "",
        "| Check (block) | Left | Reviewed | Time left (about) |",
        "| --- | --- | --- | --- |",
    ]
    for _, blocks in folders.values():
        for name, block in BLOCKS.items():
            if name in blocks:
                have, done = blocks[name]
                lines.append(f"| {block.label} | {have - done} | {done} | {_time((have - done) * block.minutes)} |")
    if member is not None:
        left, judged = member
        lines.append(f"| Membership list (assessor's doubts) | {left} | {judged} | {_time(left * 3)} |")
    return "\n".join(lines)


def main() -> int:
    folders = {"Jobs (`jobs/`)": sync(JOBS), "Employers (`orgs/`)": sync(ORGS)}
    text = table(folders, membership_list())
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
