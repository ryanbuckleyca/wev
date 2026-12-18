"""How accurate the AI-filled fields are, from the hand-reviewed samples.

Two review folders feed this:

    checks/skills/postings   skills, judged one by one (ok, translated, wrong,
                           generic) plus the skills the model missed
    checks/fields/postings   every other AI-filled field (ok, wrong, unsure)

Only files a person marked "reviewed: yes" count. Drafts never do.

For skills, two numbers per language:

    precision   of the skills the model listed, the share that are real
                (ok or translated; generic ones are set aside)
    recall      of the real skills, the share the model found:
                real listed / (real listed + missed)

Both are given before and after the word check (scraper_checks.py), which
drops any skill that shares no word with its posting. The check can only
remove skills, so it can raise precision and lower recall, never the reverse.

Every share comes with a likely range: the Wilson 95% interval, which says
how far the true figure could be from what a small sample shows. Thirty
skills judged at 97% right is consistent with anything from about 84% to
99%; the range shrinks as more postings are reviewed.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from scraper_checks import grounded_skills

HERE = Path(__file__).resolve().parents[1]
SKILL_REVIEWS = HERE / "checks" / "skills" / "postings"
FIELD_REVIEWS = HERE / "checks" / "fields" / "postings"


@dataclass
class Share:
    hits: int
    total: int

    @property
    def pct(self) -> float:
        return 100 * self.hits / self.total if self.total else float("nan")

    def interval(self) -> tuple[float, float]:
        """Wilson 95% interval, in percent."""
        n, z = self.total, 1.96
        if not n:
            return float("nan"), float("nan")
        p = self.hits / n
        centre = (p + z * z / (2 * n)) / (1 + z * z / n)
        half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
        return 100 * max(0.0, centre - half), 100 * min(1.0, centre + half)

    def describe(self, unit: str) -> str:
        if not self.total:
            return "not measured yet"
        low, high = self.interval()
        return f"{self.pct:.0f}% ({self.hits} of {self.total} {unit}; likely {low:.0f}-{high:.0f}%)"


@dataclass
class SkillAccuracy:
    postings: int = 0
    precision_before: Share = field(default_factory=lambda: Share(0, 0))
    precision_after: Share = field(default_factory=lambda: Share(0, 0))
    recall_before: Share = field(default_factory=lambda: Share(0, 0))
    recall_after: Share = field(default_factory=lambda: Share(0, 0))
    translated: Share = field(
        default_factory=lambda: Share(0, 0)
    )  # real skills in the other language
    no_text: int = 0  # postings with no text to word-check; left out of the "after" shares


def _header(text: str) -> str:
    return text.split("\n## ", 1)[0]


def _section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return match.group(1) if match else ""


def _posting_text(text: str) -> str:
    """The posting text saved in the review file when it was sampled.

    The Posting section is the file's last and the text is saved verbatim, so
    a "## " line inside it is part of the posting: read to the last fence.
    """
    match = re.search(r"^## Posting\n.*?```text\n(.*)\n?```", text, re.S | re.M)
    return match.group(1).strip() if match else ""


def _reviewed(path: Path) -> bool:
    return re.search(r"^reviewed: yes$", _header(path.read_text()), re.M) is not None


def skill_accuracy(
    descriptions: dict[str, str],
    translations: Callable[[str], Iterable[str]] | None = None,
) -> dict[str, SkillAccuracy]:
    """Skill precision and recall by posting language, from reviewed postings.

    `descriptions` maps posting id to posting text, for the word check, and
    `translations` gives a skill's other-language wordings, as the report uses.
    """
    result: dict[str, SkillAccuracy] = defaultdict(SkillAccuracy)
    for path in sorted(SKILL_REVIEWS.glob("*.md")):
        if not _reviewed(path):
            continue
        text = path.read_text()
        header = _header(text)
        posting_id = re.search(r"^id: (.*)$", header, re.M)
        language = re.search(r"^language: (.*)$", header, re.M)
        if not posting_id or not language:
            continue
        verdicts = [
            (v, s)
            for v, s in re.findall(
                r"^- (ok|translated|wrong|generic):\s*(.+)$",
                _section(text, "Skills the model listed"),
                re.M,
            )
            if v != "generic"
        ]
        missed = sum(
            1
            for line in _section(text, "Skills the model missed").splitlines()
            if line.startswith("- ")
        )
        # The backup's text, else the text saved with the review. With neither,
        # the word check would keep every skill, so "after" is not measured.
        posting = (descriptions.get(posting_id.group(1)) or "").strip() or _posting_text(text)
        r = result[language.group(1)]
        r.postings += 1
        real = [s for v, s in verdicts if v != "wrong"]
        r.precision_before = Share(
            r.precision_before.hits + len(real),
            r.precision_before.total + len(verdicts),
        )
        r.recall_before = Share(
            r.recall_before.hits + len(real), r.recall_before.total + len(real) + missed
        )
        if posting:
            kept = {
                s.lower()
                for s in grounded_skills(
                    [s for _, s in verdicts], posting, alternatives=translations
                )
                or []
            }
            real_kept = [s for s in real if s.lower() in kept]
            r.precision_after = Share(
                r.precision_after.hits + len(real_kept),
                r.precision_after.total + sum(1 for _, s in verdicts if s.lower() in kept),
            )
            r.recall_after = Share(
                r.recall_after.hits + len(real_kept),
                r.recall_after.total + len(real) + missed,
            )
        else:
            r.no_text += 1
        r.translated = Share(
            r.translated.hits + sum(1 for v, _ in verdicts if v == "translated"),
            r.translated.total + len(real),
        )
    return dict(result)


def field_accuracy() -> tuple[int, int, dict[str, Counter]]:
    """Verdict counts per field from checks/fields postings a person confirmed.

    Each file has two parts, confirmed separately: fields judged from the
    posting ("reviewed: yes") and fields about the employer, judged from its
    website ("employer reviewed: yes"). Returns (postings with the posting part
    confirmed, postings with the employer part confirmed, field -> Counter).
    """
    tally: dict[str, Counter] = defaultdict(Counter)
    posting_done = employer_done = 0
    for path in sorted(FIELD_REVIEWS.glob("*.md")):
        text = path.read_text()
        header = _header(text)
        parts = {
            "From the posting": re.search(r"^reviewed: yes$", header, re.M),
            "About the employer": re.search(r"^employer reviewed: yes$", header, re.M),
        }
        posting_done += bool(parts["From the posting"])
        employer_done += bool(parts["About the employer"])
        for title, confirmed in parts.items():
            if not confirmed:
                continue
            for verdict, name in re.findall(
                r"^- (ok|wrong|unsure): ([^:]+):", _section(text, title), re.M
            ):
                tally[name.strip()][verdict] += 1
    return posting_done, employer_done, dict(tally)


def sample_size(folder: Path) -> tuple[int, int]:
    """(postings in a review folder, postings a person has reviewed)."""
    files = list(folder.glob("*.md"))
    return len(files), sum(1 for p in files if _reviewed(p))
