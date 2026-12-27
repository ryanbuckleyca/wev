"""One review file: a readable plan, with the apply payload in a JSON fence.

Older plans were a .json plus a .md. Apply still accepts a bare .json so a
plan made before this change can be written.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

_FENCE = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)

# One folder for every file a person reviews: the scored checks, and the
# confirm lists the scraper writes. The confirm lists stay on this computer.
REPO = Path(__file__).resolve().parents[2]
CHECKS = REPO / "wev-data" / "checks"
CONFIRM = CHECKS / "confirm"
SKILL_REVIEWS = CHECKS / "skills"


def from_scraper(path: Path) -> str:
    """The path to type from wev-scraper/."""
    return os.path.relpath(path, REPO / "wev-scraper")


def text_block(text: str | None) -> str:
    """A fenced block whose fence is longer than any run of backticks inside."""
    body = (text or "").strip() or "(no text saved)"
    fence = "```"
    while fence in body:
        fence += "`"
    return f"{fence}\n{body}\n{fence}"


def write_plan_file(path: Path, markdown: str, plan: dict) -> Path:
    """Write markdown, then the plan apply will read, as the last JSON fence."""
    payload = json.dumps(plan, indent=2, ensure_ascii=False)
    path.write_text(markdown.rstrip() + "\n\n## Apply payload\n\n```json\n" + payload + "\n```\n", encoding="utf-8")
    return path


def load_plan(path: Path) -> dict:
    """Read a plan from a .json file, or from the JSON fence inside a .md plan."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.loads(text)
    matches = list(_FENCE.finditer(text))
    if not matches:
        raise ValueError(f"{path} has no JSON apply payload")
    return json.loads(matches[-1].group(1))
