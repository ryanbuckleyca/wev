"""The review file a processing run writes for skills it could not verify.

A skill is unverified when its quote is not found in the posting: the model
re-worded the posting, or made the skill up. The run keeps it, flags it
(``verified: false``) and lists it here. A person marks each one ``keep`` or
``drop`` and ``scripts/apply_skill_review.py`` writes the answers back:
``keep`` sets ``verified`` to true, ``drop`` removes the skill.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path

REVIEW_DIR = Path(__file__).resolve().parent.parent / "reviews" / "skills"
VERDICTS = ("keep", "drop")

_HEADER = """# Skills to check: run of {when}

Each skill below was kept, but its quote was not found in the posting: the
model may have re-worded the posting, or made the skill up. Open the link,
replace each "?" with `keep` or `drop`, then run (from wev-scraper/):

    venv/bin/python -m scripts.apply_skill_review {path} [--prod]

`keep` marks the skill verified; `drop` removes it from the job.
"""

_ITEM_RE = re.compile(r"^- (\?|keep|drop): (.+?) \| (.*)$")
_ID_RE = re.compile(r"^id: *(\S+)$")


def unverified(job: dict, skills: list[dict]) -> list[dict]:
    """The rows a run lists for one job: its skills whose quote was not found."""
    return [
        {
            "id": job.get("id"),
            "title": job.get("job_title") or "",
            "link": job.get("listing_url") or "",
            "label": skill["label"],
            "quote": skill.get("quote"),
        }
        for skill in skills
        if not skill.get("verified")
    ]


def write_review_file(rows: list[dict], directory: Path | None = None) -> Path | None:
    """Write one review file for the run; None when there is nothing to check."""
    if not rows:
        return None
    directory = Path(os.environ.get("SKILL_REVIEW_DIR") or directory or REVIEW_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    path = directory / f"{now:%Y-%m-%d_%H%M%S}.md"
    lines = [_HEADER.format(when=f"{now:%Y-%m-%d %H:%M} UTC", path=path)]
    by_job: dict[str, list[dict]] = {}
    for row in rows:
        by_job.setdefault(row["id"], []).append(row)
    for job_id, items in by_job.items():
        lines.append(f"## {items[0]['title']}\n\nid: {job_id}\nlink: {items[0]['link']}\n")
        for item in items:
            quote = f'"{item["quote"]}"' if item["quote"] else "(no quote)"
            lines.append(f"- ?: {item['label']} | {quote}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def read_review_file(path: Path) -> dict[str, dict[str, str]]:
    """{job id: {label: verdict}} for the items a person has decided."""
    decisions: dict[str, dict[str, str]] = {}
    job_id = None
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if match := _ID_RE.match(line.strip()):
            job_id = match.group(1)
        elif (match := _ITEM_RE.match(line.strip())) and job_id:
            verdict, label = match.group(1), match.group(2).strip()
            if verdict in VERDICTS:
                decisions.setdefault(job_id, {})[label] = verdict
    return decisions


def apply_decisions(skills: list[dict], decisions: dict[str, str]) -> list[dict]:
    """The job's skills with the person's keep/drop answers applied."""
    result = []
    for skill in skills:
        verdict = decisions.get(skill["label"])
        if verdict == "drop":
            continue
        result.append({**skill, "verified": True} if verdict == "keep" else skill)
    return result
