"""Review file names: a status prefix, then the file's own key.

    todo_fr-19c26fc3-....md   not started
    half_fr-19c26fc3-....md   started (some verdicts in, or one of two parts done)
    done_fr-19c26fc3-....md   reviewed

The prefix is only a label for people browsing the folder: the scripts find a
file by its key whatever the prefix, and ``checks/status.py`` sets the prefix
from what the file says (its "reviewed: yes" lines and its verdicts).
"""

from __future__ import annotations

import re
from pathlib import Path

STATUSES = ("todo", "half", "done")
_PREFIX = re.compile(r"^(?:todo|half|done)_")


def key_of(path: Path) -> str:
    """'done_fr-19c2....md' -> 'fr-19c2...'; a file with no prefix keeps its name."""
    return _PREFIX.sub("", path.stem)


def find(folder: Path, key: str) -> Path | None:
    """The review file for this key, whatever its status prefix."""
    for status in ("", *(f"{s}_" for s in STATUSES)):
        path = folder / f"{status}{key}.md"
        if path.exists():
            return path
    return None


def new_path(folder: Path, key: str) -> Path:
    """Where a new review file goes: not started yet."""
    return folder / f"todo_{key}.md"


def with_status(path: Path, status: str) -> Path:
    """The same file's name under another status."""
    return path.with_name(f"{status}_{key_of(path)}.md")
