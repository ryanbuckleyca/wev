"""Compare extraction runs on the sample postings.

Reads checks/tools/skills/runs/*.json (from run_extraction.py), plus the skills
currently stored for each posting, and reports for each. The stored skills
appear twice: "stored" as production saved them (unsupported labels kept,
marked unverified) and "stored-wc" after the same word check the saved runs
get, so the runs are compared with a baseline measured the same way:

    skills per posting   how many skills a posting gets on average
    empty postings       postings left with no skills (fine for thin ads)
    in the text          share of skills whose every word appears in the
                         posting; a rough sign of invention
    English in French    share of skills on French postings written in English
    known-wrong back     of the skills a reviewer marked wrong, how many the
                         run still produces
    reviewed found       of the skills a reviewer confirmed (listed as real or
                         added as missed), the share the run finds; matched
                         loosely on shared words, so read it as approximate

It also writes runs/comparison.md: every reviewed posting with each run's
skills side by side, to check by eye.

    .venv/bin/python wev-data/checks/tools/skills/compare.py
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE.parent))

from skill_canon import PhraseLanguageDetector  # noqa: E402
from skill_shape import skill_items, skill_names  # noqa: E402

# The scraper's skill check is re-applied to the saved answers here, so
# changing the check never needs new model calls.
from scraper_checks import grounded_skills  # noqa: E402
from review_files import JOBS as POSTINGS  # noqa: E402
from review_files import read_block, with_block  # noqa: E402

JOBS = HERE.parents[3] / "supabase" / "backups" / "backup_public_jobs.json"
RUNS = HERE / "runs"
_FILLER = {
    "and",
    "the",
    "for",
    "with",
    "des",
    "les",
    "une",
    "aux",
    "par",
    "sur",
    "pour",
    "avec",
    "dans",
}


def fold(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text))
    plain = unicodedata.normalize("NFKD", text.lower())
    return " ".join("".join(c for c in plain if not unicodedata.combining(c)).split())


def stems(text: str) -> set[str]:
    return {
        w[:5]
        for w in re.findall(r"\w+", fold(text))
        if len(w) >= 3 and w not in _FILLER
    }


def in_text(skill: str, text_stems: set[str]) -> bool:
    words = stems(skill)
    return bool(words) and all(
        any(t.startswith(w) or w.startswith(t) for t in text_stems) for w in words
    )


def similar(a: str, b: str) -> bool:
    sa, sb = stems(a), stems(b)
    return bool(sa & sb) or fold(a) == fold(b)


def read_review(path: Path) -> dict:
    text = read_block(path, "skills") or ""
    header = text.split("\n## ", 1)[0]
    field = dict(re.findall(r"^(id|language|reviewed): *(.*)$", header, re.M))
    listed = section(text, "Skills the model listed")
    missed = section(text, "Skills the model missed")
    verdicts = re.findall(r"^- (\?|ok|translated|wrong|generic):\s*(.+)$", listed, re.M)
    return {
        "id": field["id"],
        "file": path.name,
        "title": text.splitlines()[0].lstrip("# "),
        "language": field.get("language", "?"),
        "reviewed": field.get("reviewed", "no").strip() == "yes",
        "real": [s for v, s in verdicts if v in ("ok", "translated")]
        + [line[2:].strip() for line in missed.splitlines() if line.startswith("- ")],
        "wrong": [s for v, s in verdicts if v == "wrong"],
    }


def section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return match.group(1) if match else ""


def main() -> None:
    with JOBS.open() as f:
        jobs = {j["id"]: j for j in json.load(f)}
    reviews = [read_review(p) for p in with_block(POSTINGS, "skills")]
    sample = [r["id"] for r in reviews]
    detector = PhraseLanguageDetector(
        [jobs[i].get("description") or "" for i in sample],
        [jobs[i].get("language") for i in sample],
    )

    def checked(raw, i):
        return grounded_skills(skill_items(raw), jobs[i].get("description") or "") or []

    runs = {
        "stored": {i: skill_names(jobs[i].get("skills_raw")) for i in sample},
        "stored-wc": {i: checked(jobs[i].get("skills_raw"), i) for i in sample},
    }
    for path in sorted(RUNS.glob("*.json")):
        saved = json.loads(path.read_text())
        runs[path.stem] = {
            i: checked(e.get("raw"), i) for i, e in saved.items()
        }

    print(
        f"{'run':<16} {'postings':>8} {'skills/post':>11} {'empty':>6} {'in text':>8} "
        f"{'EN in FR':>9} {'wrong back':>11} {'reviewed found':>15}"
    )
    for name, skills_by_id in runs.items():
        ids = [i for i in sample if i in skills_by_id]
        total = sum(len(skills_by_id[i]) for i in ids)
        empty = sum(1 for i in ids if not skills_by_id[i])
        grounded = sum(
            in_text(s, stems(jobs[i].get("description") or ""))
            for i in ids
            for s in skills_by_id[i]
        )
        fr_skills = [
            s for i in ids if jobs[i].get("language") == "fr" for s in skills_by_id[i]
        ]
        english = sum(detector.detect(s) == "en" for s in fr_skills)
        reviewed = [r for r in reviews if r["reviewed"] and r["id"] in skills_by_id]
        wrong = [w for r in reviewed for w in r["wrong"]]
        wrong_back = sum(
            any(fold(w) == fold(s) for s in skills_by_id[r["id"]])
            for r in reviewed
            for w in r["wrong"]
        )
        real = [(r, s) for r in reviewed for s in r["real"]]
        found = sum(any(similar(s, k) for k in skills_by_id[r["id"]]) for r, s in real)
        print(
            f"{name:<16} {len(ids):>8} {total / max(len(ids), 1):>11.1f} {empty:>6} "
            f"{100 * grounded / max(total, 1):>7.0f}% {100 * english / max(len(fr_skills), 1):>8.0f}% "
            f"{wrong_back:>5} of {len(wrong):<4} {100 * found / max(len(real), 1):>14.0f}%"
        )

    lines = ["# Extraction runs side by side (reviewed postings)", ""]
    for r in [r for r in reviews if r["reviewed"]]:
        lines += [f"## {r['title']} ({r['language']}) - {r['file']}", ""]
        lines += [f"- **reviewer: real** - {', '.join(r['real']) or '(none)'}"]
        if r["wrong"]:
            lines += [f"- **reviewer: wrong** - {', '.join(r['wrong'])}"]
        for name, skills_by_id in runs.items():
            got = skills_by_id.get(r["id"])
            lines += [
                f"- {name} - {', '.join(got) if got else '(none)'}"
                if got is not None
                else f"- {name} - (not run)"
            ]
        lines.append("")
    (RUNS / "comparison.md").write_text("\n".join(lines))
    print(f"\nSide by side: {RUNS / 'comparison.md'}")


if __name__ == "__main__":
    main()
