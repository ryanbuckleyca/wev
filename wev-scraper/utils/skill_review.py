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

_ITEM_RE = re.compile(r"^- (\?|keep|drop): (.+)$")
_QUOTE_RE = re.compile(r'^"(.*)"$|^\(no quote\)$')
_ID_RE = re.compile(r"^id: *(\S+)$")


def _one_line(value) -> str:
    """Each entry stays on one line: a quote can span lines in the posting."""
    return " ".join(str(value or "").split())


def _label_and_quote(item: str) -> tuple[str, str | None] | None:
    """Split 'label | "quote"' at the first " | " that leaves a whole quote, so
    a label or a quote may itself contain " | "."""
    start = 0
    while (cut := item.find(" | ", start)) >= 0:
        if match := _QUOTE_RE.match(item[cut + 3:]):
            return item[:cut].strip(), match.group(1)
        start = cut + 1
    return None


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
    # A new name each time: two runs in the same second must not share a file.
    for n in range(1, 1000):
        path = directory / f"{now:%Y-%m-%d_%H%M%S}{'' if n == 1 else f'_{n}'}.md"
        try:
            handle = path.open("x", encoding="utf-8")
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError(f"no free review-file name in {directory}")
    try:
        with handle:
            lines = [_HEADER.format(when=f"{now:%Y-%m-%d %H:%M} UTC", path=path)]
            by_job: dict[str, list[dict]] = {}
            for row in rows:
                by_job.setdefault(row["id"], []).append(row)
            for job_id, items in by_job.items():
                title, link = _one_line(items[0]["title"]), _one_line(items[0]["link"])
                lines.append(f"## {title}\n\nid: {job_id}\nlink: {link}\n")
                for item in items:
                    quote = f'"{_one_line(item["quote"])}"' if _one_line(item["quote"]) else "(no quote)"
                    lines.append(f"- ?: {_one_line(item['label'])} | {quote}")
                lines.append("")
            handle.write("\n".join(lines))
    except BaseException:
        path.unlink(missing_ok=True)  # no empty or half-written file left behind
        raise
    return path


def read_review_file(path: Path) -> dict[str, dict[str, dict]]:
    """{job id: {label: {"verdict", "quote"}}} for the items a person has
    decided; the quote is the one they saw (None for "(no quote)")."""
    decisions: dict[str, dict[str, dict]] = {}
    job_id = None
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if match := _ID_RE.match(line.strip()):
            job_id = match.group(1)
        elif (match := _ITEM_RE.match(line.strip())) and job_id:
            verdict, entry = match.group(1), _label_and_quote(match.group(2))
            if verdict in VERDICTS and entry:
                label, quote = entry
                decisions.setdefault(job_id, {})[label] = {"verdict": verdict, "quote": quote}
    return decisions


def apply_decisions(skills: list[dict], decisions: dict[str, dict]) -> list[dict]:
    """The job's skills with the person's keep/drop answers applied.

    An answer applies only to the entry that was reviewed: still unverified,
    with the same quote. After a re-extraction, an old file's "drop" must not
    remove a new skill that happens to share the label.
    """
    result = []
    for skill in skills:
        decision = decisions.get(_one_line(skill["label"])) or {}
        reviewed = (
            not skill.get("verified")
            and (_one_line(skill.get("quote")) or None) == (_one_line(decision.get("quote")) or None)
        )
        verdict = decision.get("verdict") if reviewed else None
        if verdict == "drop":
            continue
        result.append({**skill, "verified": True} if verdict == "keep" else skill)
    return result
