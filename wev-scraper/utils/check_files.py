"""One review file per job and per employer, under wev-data/checks/.

A person opens the job (or the employer) and sees the link, the saved scrape,
and every question waiting on that record. Scripts add a block; they do not
write a separate list.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "wev-data" / "checks" / "tools"))

from review_files import (  # noqa: E402
    JOBS,
    ORGS,
    Doc,
    find,
    key_of,
    new_path,
    paired_folders,
    parse,
    path_for,
    place,
    render,
    review_paths,
    review_root,
)

_JSON = re.compile(r"```json\n(.*?)\n```", re.S)


def jobs_dir() -> Path:
    return Path(os.environ["SKILL_REVIEW_DIR"]) if os.environ.get("SKILL_REVIEW_DIR") else JOBS


def orgs_dir() -> Path:
    return Path(os.environ["ORG_REVIEW_DIR"]) if os.environ.get("ORG_REVIEW_DIR") else ORGS


def review_files_in(folder: Path) -> list[Path]:
    """Review files in *folder*, and in its fixes pair when *folder* is a real root."""
    found: list[Path] = []
    for root in paired_folders(folder):
        found.extend(review_paths(root))
    return found


def find_job(job_id: str, folder: Path | None = None) -> Path | None:
    """The job file whose header id is this job, whatever its status prefix."""
    folder = folder or jobs_dir()
    for path in review_files_in(folder):
        if parse(path.read_text(encoding="utf-8")).header.get("id") == job_id:
            return path
    return None


def job_path(job_id: str, language: str | None, folder: Path | None = None) -> Path:
    folder = folder or jobs_dir()
    found = find_job(job_id, folder)
    if found:
        return found
    lang = (language or "xx").strip() or "xx"
    return new_path(folder, f"{lang}-{job_id}")


def org_path(org_id: int | str, folder: Path | None = None) -> Path:
    return path_for(folder or orgs_dir(), str(org_id))


def payload_fence(data: dict) -> str:
    return "```json\n" + json.dumps(data, indent=2, ensure_ascii=False) + "\n```"


def payloads(block: str) -> list[dict]:
    return [json.loads(chunk) for chunk in _JSON.findall(block)]


def put_block(
    path: Path,
    name: str,
    body: str,
    *,
    title: str,
    header: dict[str, str],
    posting: str | None = None,
    reviewed: str = "no",
    replace: bool = False,
) -> Path:
    """Add this block to the file. An existing block is left alone unless replace."""
    path = find(review_root(path), key_of(path)) or path
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = parse(path.read_text(encoding="utf-8")) if path.exists() else Doc()
    doc.title = doc.title or title
    for key, value in header.items():
        doc.header.setdefault(key, value)
    if name in doc.blocks and not replace:
        if doc.posting is None and posting:
            doc.posting = posting
            path.write_text(render(doc), encoding="utf-8")
        return place(path)
    doc.blocks[name] = body.strip()
    doc.flags[name] = reviewed
    if doc.posting is None and posting is not None:
        doc.posting = posting
    path.write_text(render(doc), encoding="utf-8")
    return place(path)


def block_text(path: Path, name: str) -> str | None:
    if not path.exists():
        return None
    return parse(path.read_text(encoding="utf-8")).blocks.get(name)


def verdict(block: str, label: str) -> str | None:
    """The verdict on `- ok: label`, or None when the line is missing."""
    match = re.search(rf"^- (\S+): {re.escape(label)}\s*$", block, re.M)
    return match.group(1) if match else None
