"""Re-run skill extraction on the sample postings, without touching the database.

Sends the sample postings to the same model, with the same prompt and the
same batches of 10 the scraper uses, once per prompt variant, and saves what
comes back to checks/tools/skills/runs/<variant>.json. For each posting it keeps both
the model's raw answer and the skills that survive the scraper's checks
(utils/skill_grounding.py), so you can see what the quote check threw out.

Costs a few model calls per variant (50 postings / 10 per call). Run it with
the scraper's Python, since it uses the scraper's model code:

    wev-scraper/venv/bin/python wev-data/checks/tools/skills/run_extraction.py v5 v6

To try a branch's prompt before it is merged, point at that checkout and
name the run: WEV_SCRAPER=/path/to/checkout/wev-scraper ... v6 --name v6-complete
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, os.environ.get("WEV_SCRAPER") or str(REPO / "wev-scraper"))
# wev-data after the scraper, so the scraper's own modules (settings) win.
sys.path.insert(1, str(HERE.parents[2]))
sys.path.insert(1, str(HERE.parent))

from llm.cooldown import DailyQuotaExhaustedError  # noqa: E402
from llm.factory import get_unified_processor  # noqa: E402
from review_files import JOBS as POSTINGS  # noqa: E402
from review_files import key_of, read_block, with_block  # noqa: E402
from skill_shape import skill_items, skill_names  # noqa: E402



def _optional(module: str, name: str):
    """*name* from the scraper's *module*, or None on a branch without it."""
    try:
        return getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError):
        return None


# The quote check is not on every branch; thin postings store no skills
# (unified_post_processor) where job_quality has the limit.
_GROUNDED = _optional("utils.skill_grounding", "grounded_skills")
_POSTING_TEXT = _optional("utils.job_quality", "posting_text")
_MIN_CHARS = _optional("utils.job_quality", "MIN_POSTING_CHARS") or 0


def is_thin(description: str) -> bool:
    """Too short for the scraper to store skills, whatever the model says."""
    return bool(_POSTING_TEXT) and len(_POSTING_TEXT(description)) < _MIN_CHARS


def answered(raw, description: str) -> bool:
    """A usable skills_raw: a list, even an empty one. A missing or broken one
    is no answer, not "no skills", except on a thin posting, which keeps none
    either way."""
    return isinstance(raw, list) or is_thin(description)


def kept_skills(raw, description: str):
    """The skills the scraper would store for this answer."""
    if is_thin(description):
        return []
    return _GROUNDED(skill_items(raw), description) if _GROUNDED else skill_names(raw)

JOBS = REPO / "supabase" / "backups" / "backup_public_jobs.json"
RUNS = HERE / "runs"
BATCH = 10  # same as scripts/unified_post_processor.py


def sample_jobs() -> list[dict]:
    ids = []
    # By key, not file name: a status prefix (1-todo_/3-done_) must not change the batches.
    for path in sorted(with_block(POSTINGS, "skills"), key=key_of):
        found = re.search(r"^id: (.*)$", read_block(path, "skills") or "", re.M)
        if found:
            ids.append(found.group(1))
    with JOBS.open() as f:
        by_id = {j["id"]: j for j in json.load(f)}
    jobs = [by_id[i] for i in ids]
    # Mix English and French in each batch, as in production; same order every run.
    random.Random(7).shuffle(jobs)  # nosec B311 - batch order, not security
    return jobs


def run(variant: str, jobs: list[dict]) -> dict:
    os.environ["SKILLS_RAW_PROMPT_VARIANT"] = variant
    processor = get_unified_processor()
    out: dict = {}
    failed = 0
    for start in range(0, len(jobs), BATCH):
        batch = jobs[start : start + BATCH]
        print(
            f"  {variant}: batch {start // BATCH + 1} of {(len(jobs) + BATCH - 1) // BATCH}"
        )
        try:
            result = processor.process_jobs(batch)
        except DailyQuotaExhaustedError as exc:
            # Keep what was answered; the save step decides whether it may
            # replace a fuller saved run.
            left = len(jobs) - start
            print(f"    daily quota used up ({exc}); stopping with {left} postings not asked")
            failed += left
            break
        answers = result.get("results", [])
        if result.get("error") or len(answers) != len(batch):
            print(f"    failed: {result.get('error') or 'wrong number of answers'}")
            failed += len(batch)
            continue
        providers = result.get("providers") or [result.get("provider")] * len(batch)
        for job, answer, provider in zip(batch, answers, providers, strict=True):
            if not isinstance(answer, dict):
                # A failed call gives no answer; saving it would look like "no skills".
                failed += 1
                continue
            raw = answer.get("skills_raw")
            description = job.get("description") or ""
            if not answered(raw, description):
                # Counting it as "no skills" could let this run replace a fuller one.
                failed += 1
                continue
            out[job["id"]] = {
                "raw": raw,
                "kept": kept_skills(raw, description),
                "provider": provider,
            }
    if failed:
        print(f"    {failed} postings got no usable answer; they are left out")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variants", nargs="+", help="prompt variants, e.g. v5 v6")
    parser.add_argument("--name", help="save as runs/<name>.json (one variant only)")
    parser.add_argument("--replace", action="store_true", help="overwrite a saved run even with fewer answers")
    args = parser.parse_args()
    jobs = sample_jobs()
    RUNS.mkdir(exist_ok=True)
    for variant in args.variants:
        out = run(variant, jobs)
        path = RUNS / f"{args.name or variant}.json"
        if not out:
            print(f"Nothing to save for {variant}: every call failed. {path.name} is unchanged.")
            continue
        before = len(json.loads(path.read_text())) if path.exists() else 0
        if len(out) < before and not args.replace:
            partial = path.with_name(f"{path.stem}.partial.json")
            partial.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
            print(f"Only {len(out)} of {len(jobs)} answered, fewer than the {before} in {path.name}: "
                  f"kept it, saved this run as {partial.name} (--replace to overwrite).")
            continue
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
        print(f"Saved {len(out)} of {len(jobs)} postings to {path}")


if __name__ == "__main__":
    main()
