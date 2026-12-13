"""Re-run skill extraction on the sample postings, without touching the database.

Sends the sample postings to the same model, with the same prompt and the
same batches of 10 the scraper uses, once per prompt variant, and saves what
comes back to skill_check/runs/<variant>.json. For each posting it keeps both
the model's raw answer and the skills that survive the scraper's checks
(utils/skill_grounding.py), so you can see what the quote check threw out.

Costs a few model calls per variant (50 postings / 10 per call). Run it with
the scraper's Python, since it uses the scraper's model code:

    wev-scraper/venv/bin/python wev-data/skill_check/run_extraction.py v5 v12
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "wev-scraper"))

from llm.factory import get_unified_processor  # noqa: E402
from utils.skill_grounding import grounded_skills  # noqa: E402

JOBS = REPO / "supabase" / "backups" / "backup_public_jobs.json"
POSTINGS = HERE / "postings"
RUNS = HERE / "runs"
BATCH = 10  # same as scripts/unified_post_processor.py


def sample_jobs() -> list[dict]:
    ids = []
    for path in sorted(POSTINGS.glob("*.md")):
        found = re.search(r"^id: (.*)$", path.read_text(), re.M)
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
    for start in range(0, len(jobs), BATCH):
        batch = jobs[start : start + BATCH]
        print(
            f"  {variant}: batch {start // BATCH + 1} of {(len(jobs) + BATCH - 1) // BATCH}"
        )
        result = processor.process_jobs(batch)
        answers = result.get("results", [])
        if result.get("error") or len(answers) != len(batch):
            print(f"    failed: {result.get('error') or 'wrong number of answers'}")
            continue
        for job, answer in zip(batch, answers, strict=True):
            raw = answer.get("skills_raw") if isinstance(answer, dict) else None
            out[job["id"]] = {
                "raw": raw,
                "kept": grounded_skills(raw, job.get("description") or ""),
                "provider": result.get("provider"),
            }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variants", nargs="+", help="prompt variants, e.g. v5 v12")
    args = parser.parse_args()
    jobs = sample_jobs()
    RUNS.mkdir(exist_ok=True)
    for variant in args.variants:
        out = run(variant, jobs)
        path = RUNS / f"{variant}.json"
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
        print(f"Saved {len(out)} of {len(jobs)} postings to {path}")


if __name__ == "__main__":
    main()
