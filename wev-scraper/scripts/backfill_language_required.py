#!/usr/bin/env python3
"""Fill jobs.language_required (and correct jobs.language) for postings already processed.

jobs.language is the language a posting is WRITTEN in; jobs.language_required
is what the job asks the person to speak or write (see
supabase/migrations/20261217120000_jobs_language_required.sql). Postings
processed before that change have language_required NULL, and some have a
language that was really a requirement ("bilingual" for a French posting
asking for English).

For each posting:

* jobs.language is read from the text by code (no model call).
* A posting whose text never names a language gets language_required = []
  (none stated), with no model call.
* The others are sent to Gemini flash-lite about 20 at a time, each as just
  the lines that name a language. Every item the model returns is checked:
  its quote must be in the posting.

A batch the model fails on is left NULL, so a later run picks it up. Three
failed batches in a row stop the run (quota spent or Gemini down).

Usage (from wev-scraper/):
    venv/bin/python -m scripts.backfill_language_required --dry-run --limit 40   # local, shows answers
    venv/bin/python -m scripts.backfill_language_required --prod                 # SSE postings
    venv/bin/python -m scripts.backfill_language_required --prod --all-jobs      # every posting
    venv/bin/python -m scripts.backfill_language_required --prod --job-ids ID ...
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from settings import ensure_env_loaded

ensure_env_loaded()

from utils.env import is_truthy_env  # noqa: E402
from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run  # noqa: E402

# Ask before writing to production however it was chosen: --prod, or
# USE_PROD_DB=1 already set in the environment. A dry run writes nothing.
_argv = sys.argv[1:]
if "--dry-run" not in _argv and ("--prod" in _argv or is_truthy_env("USE_PROD_DB")):
    confirm_prod_run(full_prod=True)
if "--prod" in _argv:
    bootstrap_prod_from_argv(sys.argv, Path(__file__))

from llm.factory import get_provider  # noqa: E402
from llm.prompts import LANGUAGE_REQUIRED_RULES  # noqa: E402
from utils.db import supabase  # noqa: E402
from utils.job_quality import description_text  # noqa: E402
from utils.posting_language import detect_posting_language, language_requirements  # noqa: E402

MODEL = "gemini-3.5-flash-lite"
PAGE = 500
BATCH = 20
MAX_LINES_CHARS = 1200  # per posting; requirement pieces come first
STOP_AFTER_FAILED_BATCHES = 3

# Words that name a language or a language requirement, as whole words (so
# "screening" is not Cree and "consignes" is not sign language). A posting with
# none of them states no language.
_LANGUAGE_WORDS = re.compile(
    r"\b(?:fran[cç]ais\w*|french|anglais\w*|english|bilingu\w*|langu\w*|"
    r"espagnol|spanish|espa[ñn]ol|arabe|arabic|mandarin|cantonese|cantonais|cree|cri|"
    r"inuktitut|ojibw\w*|anishinaabemowin|portugais|portuguese|italien|italian|"
    r"allemand|german|punjabi|tagalog|hindi|urdu|cr[ée]ole|creole|chinese|chinois|"
    r"vietnam\w*|russian|russe|ukrain\w*|farsi|persian|persan|somali|tamil|"
    r"korean|cor[ée]en|japanese|japonais|ASL|LSQ|signes|sign language)\b",
    re.IGNORECASE,
)
# Words that make a mention look like a requirement. Those pieces go first, so
# the length cap never cuts a requirement off in favour of a passing mention.
_REQUIREMENT_WORDS = re.compile(
    r"bilingu|fluen|proficien|ma[iî]tris|\boral|[ée]crit|written|spoken|required|requis|"
    r"exig|atout|asset|prefer|pr[ée]f[ée]r|connaissance|knowledge|parl[ée]|speak|niveau|level",
    re.IGNORECASE,
)

WINDOW = 150  # characters kept on each side of a language word in a long line


def language_lines(text: str) -> str:
    """The posting's words around each mention of a language.

    A short line is kept whole. A long one (a posting whose bullets were run
    together) keeps WINDOW characters on each side of each language word,
    with overlapping windows joined. Pieces that look like a requirement come
    first, so the length cap drops passing mentions before requirements. Every
    piece is the posting's own text, so a quote taken
    from it is still found in the posting.
    """
    pieces: list[str] = []
    for line in re.split(r"\n+", text or ""):
        line = line.strip()
        if not line or not _LANGUAGE_WORDS.search(line):
            continue
        if len(line) <= 2 * WINDOW:
            pieces.append(line)
            continue
        spans: list[list[int]] = []
        for match in _LANGUAGE_WORDS.finditer(line):
            start, end = max(0, match.start() - WINDOW), min(len(line), match.end() + WINDOW)
            # Join overlapping windows, but keep each piece short so a
            # requirement is its own piece and can be put first.
            if spans and start <= spans[-1][1] and end - spans[-1][0] <= 3 * WINDOW:
                spans[-1][1] = end
            else:
                spans.append([start, end])
        pieces += [line[a:b].strip() for a, b in spans]
    # Requirement-like pieces first (stable sort keeps the posting's order).
    pieces.sort(key=lambda piece: not _REQUIREMENT_WORDS.search(piece))
    return "\n".join(pieces)[:MAX_LINES_CHARS]


def build_prompt(batch: list[tuple[int, str]]) -> str:
    parts = [
        "For each job below you get only the lines of its posting that mention a "
        "language. Return a JSON array with one object per job: "
        '{"index": the job\'s number, "language_required": ...}, where '
        f"language_required is the {LANGUAGE_REQUIRED_RULES} "
        "A line that only names a language without asking for it (a French "
        "class the job teaches, 'la version française suit', a newcomer program) "
        "is not a requirement. Quotes must be copied from these lines exactly.",
    ]
    for index, lines in batch:
        parts.append(f"\n\nJOB {index}:\n{lines}")
    return "".join(parts)


def parse_answer(text: str) -> dict[int, list]:
    """{index: language_required list} from the model's JSON; {} if unreadable."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        match = re.search(r"\[.*\]", text or "", re.DOTALL)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
    answers: dict[int, list] = {}
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if isinstance(item.get("language_required"), list):
            answers[index] = item["language_required"]
    return answers


def fetch_jobs(args) -> list[dict]:
    rows: list[dict] = []
    if args.job_ids:
        for i in range(0, len(args.job_ids), 100):
            rows += (
                supabase.table("jobs")
                .select("id, description, language, language_required, is_sse")
                .in_("id", args.job_ids[i : i + 100])
                .execute()
                .data
                or []
            )
        return rows[: args.limit] if args.limit else rows
    last_id = ""
    while True:
        query = supabase.table("jobs").select("id, description, language, language_required, is_sse")
        if not args.redo:
            query = query.is_("language_required", "null")
        if not args.all_jobs:
            query = query.eq("is_sse", True)
        if last_id:
            query = query.gt("id", last_id)
        page = query.order("id").limit(PAGE).execute().data or []
        rows += page
        if len(page) < PAGE or (args.limit and len(rows) >= args.limit):
            break
        last_id = page[-1]["id"]
    return rows[: args.limit] if args.limit else rows


def write(job: dict, update: dict, args, tally: Counter) -> None:
    if not update:
        return
    if args.dry_run:
        print(f"  {job['id']}: {json.dumps(update, ensure_ascii=False)}")
        return
    try:
        query = supabase.table("jobs").update(update).eq("id", job["id"])
        if not args.redo and not args.job_ids:
            # Leave a posting alone if processing filled it in the meantime.
            query = query.is_("language_required", "null")
        query.execute()
        tally["written"] += 1
    except Exception as exc:  # one bad row must not stop the run
        print(f"  could not write {job['id']}: {exc}")
        tally["write failed"] += 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    parser.add_argument("--prod", action="store_true", help="Production database")
    parser.add_argument("--dry-run", action="store_true", help="Print what would be written; write nothing")
    parser.add_argument("--all-jobs", action="store_true", help="Every posting, not only SSE ones")
    parser.add_argument("--redo", action="store_true", help="Also postings that already have language_required")
    parser.add_argument("--job-ids", nargs="+", metavar="ID", help="Only these postings")
    parser.add_argument("--limit", type=int, help="At most this many postings")
    args = parser.parse_args()

    jobs = fetch_jobs(args)
    print(f"{len(jobs)} postings to read")
    tally: Counter = Counter()
    pending: list[tuple[dict, str, str]] = []  # (job, full text, language lines)

    for job in jobs:
        text = description_text(job.get("description") or "")
        update: dict = {}
        written = detect_posting_language(text)
        if written and written != job.get("language"):
            update["language"] = written
            tally[f"language {job.get('language')} -> {written}"] += 1
        lines = language_lines(text)
        if lines:
            pending.append((job, text, lines))
            if update:
                write(job, update, args, tally)  # language now; requirements after the model
        else:
            update["language_required"] = []
            tally["no language named (no model call)"] += 1
            write(job, update, args, tally)

    provider = get_provider("gemini", model=MODEL) if pending else None
    failed_in_a_row = 0
    for start in range(0, len(pending), BATCH):
        batch = pending[start : start + BATCH]
        prompt = build_prompt([(i, lines) for i, (_, _, lines) in enumerate(batch)])
        answers: dict[int, list] = {}
        for _attempt in range(2):  # one retry: a reply is sometimes not valid JSON
            try:
                answer = provider.complete(prompt, model=MODEL, json_mode=True)  # type: ignore[union-attr]
                answers = parse_answer(answer)
            except Exception as exc:  # quota, 503, network: leave these NULL for a later run
                print(f"  batch {start // BATCH + 1}: model failed ({exc})")
            tally["model calls"] += 1
            if answers:
                break
        failed_in_a_row = 0 if answers else failed_in_a_row + 1
        for i, (job, text, _) in enumerate(batch):
            required = language_requirements(answers.get(i), text)
            if required is None:
                tally["no answer (left for a later run)"] += 1
                continue
            tally["stated a language" if required else "named a language, asked for none"] += 1
            write(job, {"language_required": required}, args, tally)
        print(f"  {min(start + BATCH, len(pending))}/{len(pending)} postings that name a language")
        if failed_in_a_row >= STOP_AFTER_FAILED_BATCHES:
            print("  Three batches in a row got no answer; stopping early.")
            break

    print("\n" + "\n".join(f"{k}: {v}" for k, v in sorted(tally.items())))
    if args.dry_run:
        print("Dry run: nothing written.")
    answered = sum(tally[k] for k in ("stated a language", "named a language, asked for none", "no answer (left for a later run)"))
    left = tally["no answer (left for a later run)"] + (len(pending) - answered)
    if left or tally["write failed"]:
        print(
            f"WARNING: {left} postings got no answer and {tally['write failed']} writes failed; "
            "those postings still have no language_required. Run again later."
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
