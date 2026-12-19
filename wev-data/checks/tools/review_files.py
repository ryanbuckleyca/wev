"""Review files: one per job (checks/jobs) and one per employer (checks/orgs).

A file holds a block for each check that covers that job or employer, so the
posting (or the website) is read once and judged for everything together:

    # Cook – Coop La Mauve                    title
    id: …  language: fr  link: …              about the job (shared)
    basics reviewed: yes                      one line per block: is it done?
    skills reviewed: no
    <!-- block: basics -->  # Basics …        each check's own part
    <!-- block: skills -->  # Skills …
    <!-- posting -->        # Posting …       the text, once, at the end

Each check's scripts work on their block only, through ``read_block`` (the
block as a file of its own: title, header, "reviewed:" line, sections and
posting) and ``write_block`` (the same shape back). So a check reads and writes
exactly what it did when it had a folder of its own, and never touches the
other checks' blocks.

File names start with the file's status, set by ``checks/tools/status.py``
from the "reviewed" lines: 1-todo_ (none), 2-half_ (some), 3-done_ (all),
numbered so a folder sorted by name lists the work left first. Scripts find a
file by its key whatever the prefix (the older todo_/half_/done_ too).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

CHECKS = Path(__file__).resolve().parents[1]
JOBS = CHECKS / "jobs"
ORGS = CHECKS / "orgs"

STATUSES = ("todo", "half", "done")
# The number keeps the order by name: work left first, finished last.
PREFIXES = {"todo": "1-todo_", "half": "2-half_", "done": "3-done_"}
# Also the older names without the number, so they are still found.
_PREFIX = re.compile(r"^(?:[123]-)?(?:todo|half|done)_")


@dataclass(frozen=True)
class Block:
    heading: str  # shown in the file
    label: str  # shown in the progress table
    minutes: int  # rough minutes per file, for the time left


# In the order they appear in a file.
JOB_BLOCKS = {
    "basics": Block("Basics: language, summary, work type, SSE", "Jobs: basics", 2),
    "details": Block("Details: qualifications, benefits, type, place, languages", "Jobs: details", 3),
    "skills": Block("Skills", "Jobs: skills", 5),
}
ORG_BLOCKS = {
    "stored": Block("Profile as stored, judged from what the model read", "Employers: profile as stored", 4),
    "check": Block("Profile re-read by the current code, judged from the website", "Employers: profile re-read", 6),
    "membership": Block("Membership: can people beyond the board join and vote?", "Employers: membership", 4),
}
BLOCKS = {**JOB_BLOCKS, **ORG_BLOCKS}


# --- names -----------------------------------------------------------------


def key_of(path: Path) -> str:
    """'3-done_fr-19c2....md' -> 'fr-19c2...'; a file with no prefix keeps its name."""
    return _PREFIX.sub("", path.stem)


def find(folder: Path, key: str) -> Path | None:
    """The review file for this key, whatever its status prefix."""
    for status in ("", *PREFIXES.values(), *(f"{s}_" for s in STATUSES)):
        path = folder / f"{status}{key}.md"
        if path.exists():
            return path
    return None


def new_path(folder: Path, key: str) -> Path:
    """Where a new review file goes: not started yet."""
    return folder / f"{PREFIXES['todo']}{key}.md"


def path_for(folder: Path, key: str) -> Path:
    """The file for this key: the existing one, else a new 1-todo_ one."""
    return find(folder, key) or new_path(folder, key)


def with_status(path: Path, status: str) -> Path:
    """The same file's name under another status."""
    return path.with_name(f"{PREFIXES[status]}{key_of(path)}.md")


# --- one file ----------------------------------------------------------------

_BLOCK = re.compile(r"^<!-- block: (\w+) -->\n", re.M)
_POSTING = "\n<!-- posting -->\n"
_KV = re.compile(r"^([a-z][a-z ]*?): ?(.*)$")
_FLAG = re.compile(r"^(\w+) reviewed: ?(.*)$")


@dataclass
class Doc:
    title: str = ""
    header: dict[str, str] = field(default_factory=dict)  # id, language, link, …
    flags: dict[str, str] = field(default_factory=dict)  # block -> "yes" / "no"
    blocks: dict[str, str] = field(default_factory=dict)  # block -> body
    posting: str | None = None


def parse(text: str) -> Doc:
    doc = Doc()
    head_and_blocks, _, posting = text.partition(_POSTING)
    if posting:
        found = re.search(r"```text\n(.*?)\n?```\s*\Z", posting, re.S)
        doc.posting = found.group(1) if found else ""
    parts = _BLOCK.split(head_and_blocks)
    for line in parts[0].splitlines():
        if line.startswith("# ") and not doc.title:
            doc.title = line[2:].strip()
        elif flag := _FLAG.match(line):
            doc.flags[flag.group(1)] = flag.group(2).strip()
        elif kv := _KV.match(line):
            doc.header[kv.group(1)] = kv.group(2)
    for name, chunk in zip(parts[1::2], parts[2::2], strict=True):
        # Drop the block's own "# heading" line; the body is the rest. (The
        # Markdown formatter puts a blank line after the marker.)
        chunk = chunk.lstrip("\n")
        doc.blocks[name] = chunk.split("\n", 1)[1].strip() if chunk.startswith("# ") else chunk.strip()
    return doc


def render(doc: Doc) -> str:
    order = [n for n in BLOCKS if n in doc.blocks] + [n for n in doc.blocks if n not in BLOCKS]
    out = [f"# {doc.title}", ""]
    out += [f"{k}: {v}" for k, v in doc.header.items()]
    out += [""] + [f"{n} reviewed: {doc.flags.get(n, 'no')}" for n in order] + [""]
    for name in order:
        heading = BLOCKS[name].heading if name in BLOCKS else name
        out += [f"<!-- block: {name} -->", "", f"# {heading}", "", doc.blocks[name], ""]
    if doc.posting is not None:
        out += ["<!-- posting -->", "", "# Posting", "", "```text", doc.posting, "```"]
    return "\n".join(out).rstrip("\n") + "\n"


def status_of(doc: Doc) -> str:
    """todo, half or done, from the "<block> reviewed: yes" lines.

    Exactly "yes", the rule every score uses, so a file named 3-done_ is one
    every score counts.
    """
    done = [doc.flags.get(n) == "yes" for n in doc.blocks]
    if done and all(done):
        return "done"
    return "half" if any(done) else "todo"


# --- a check's block, in the shape of a file of its own ------------------------


def read_block(path: Path | None, name: str) -> str | None:
    """This check's block as a review file of its own, or None if there is none.

    Shape: "# title", the header lines, "reviewed: yes|no", the block's
    sections, and the "## Posting" section with the text, if the file has one.
    """
    if path is None or not path.exists():
        return None
    doc = parse(path.read_text(encoding="utf-8"))
    if name not in doc.blocks:
        return None
    out = [f"# {doc.title}", ""]
    out += [f"{k}: {v}" for k, v in doc.header.items()]
    out += [f"reviewed: {doc.flags.get(name, 'no')}", "", doc.blocks[name], ""]
    if doc.posting is not None:
        out += ["## Posting", "", "```text", doc.posting, "```", ""]
    return "\n".join(out)


def split_own_file(text: str) -> tuple[Doc, str]:
    """A check's own-file text -> (title, header, reviewed flag, posting) and its body."""
    doc = Doc()
    posting = re.search(r"\n## Posting\n\n```text\n(.*?)\n?```\s*\Z", text, re.S)
    if posting:
        doc.posting = posting.group(1)
        text = text[: posting.start()]
    head, sep, rest = text.partition("\n## ")
    body: list[str] = []
    in_fence = False
    for i, line in enumerate(head.splitlines()):
        if i == 0 and line.startswith("# "):
            doc.title = line[2:].strip()
            continue
        if not line.strip() and not body:
            continue
        if line.startswith("```"):
            in_fence = not in_fence
        if not in_fence and not line.startswith("```"):
            if m := re.match(r"^reviewed: ?(.*)$", line):
                doc.flags["_"] = m.group(1).strip()
                continue
            if (kv := _KV.match(line)) and not body:
                doc.header[kv.group(1)] = kv.group(2)
                continue
        body.append(line)
    own = "\n".join(body).strip()
    if sep:
        own = f"{own}\n\n## {rest}".strip()
    return doc, own


def write_block(path: Path, name: str, text: str) -> Path:
    """Put a check's own-file text into its block of the review file.

    The other blocks are kept as they are. Header lines are added (or
    updated) from the text; the posting is written only if the file has none.
    Returns the file's path (it keeps its status prefix).
    """
    doc = parse(path.read_text(encoding="utf-8")) if path.exists() else Doc()
    own, body = split_own_file(text)
    doc.title = doc.title or own.title
    doc.header.update(own.header)
    doc.flags[name] = own.flags.get("_", doc.flags.get(name, "no"))
    # A check's own guide says 'set "reviewed: yes"'; here the line is named.
    doc.blocks[name] = re.sub(r'"(?:employer )?reviewed: yes"', f'"{name} reviewed: yes"', body)
    if doc.posting is None and own.posting is not None:
        doc.posting = own.posting
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(doc), encoding="utf-8")
    return path


def with_block(folder: Path, name: str) -> list[Path]:
    """The files in a folder that have this check's block, sorted by key."""
    paths = folder.glob("*.md") if folder.exists() else []
    return sorted((p for p in paths if f"<!-- block: {name} -->" in p.read_text(encoding="utf-8")), key=key_of)


def reviewed(path: Path, name: str) -> bool:
    return parse(path.read_text(encoding="utf-8")).flags.get(name) == "yes"
