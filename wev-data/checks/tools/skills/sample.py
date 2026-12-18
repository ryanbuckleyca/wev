"""Draw the postings for the skill-accuracy check, one review file each.

Picks SSE postings at random (fixed seed, so the same postings every time),
half English and half French, and writes a "skills" block into each one's job
file in checks/jobs/. The block lists the skills the model extracted, for a
person to mark, against the posting text at the end of the file.

Only tops up: postings already in the check stay, and new ones are drawn only
for the places left in each language (the backup changes over time, so a
fresh draw would pick different postings). Never overwrites a block, so
reviews are never lost.

    ../.venv/bin/python checks/tools/skills/sample.py            # 25 English + 25 French
    ../.venv/bin/python checks/tools/skills/sample.py --per-language 40
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE.parent))

from review_files import JOBS as OUT  # noqa: E402
from review_files import key_of, path_for, read_block, with_block, write_block  # noqa: E402
from skill_shape import skill_names  # noqa: E402

JOBS = HERE.parents[3] / "supabase" / "backups" / "backup_public_jobs.json"
SEED = 20261211


def review_file(job: dict) -> str:
    skills = "\n".join(f"- ?: {phrase}" for phrase in skill_names(job["skills_raw"]))
    return f"""# {job["job_title"]}

id: {job["id"]}
language: {job["language"]}
link: {job.get("listing_url") or "-"}
reviewed: no

## Skills the model listed

```text
Replace each "?" with one verdict:
  ok          the posting really asks for this skill, in the posting's own language
  translated  a real skill, but written in the other language
  wrong       the posting does not ask for this (invented, too vague, not a skill)
  generic     a generic workplace skill such as communication or teamwork
See README.md for what counts as a skill.
```

{skills}

## Skills the model missed

One per line, as "- skill name". Leave empty if none.

## Notes

## Posting

```text
{(job.get("description") or "").strip()}
```
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-language", type=int, default=25)
    args = parser.parse_args()

    with JOBS.open() as f:
        jobs = [
            j
            for j in json.load(f)
            if j.get("is_sse") is True and j.get("skills_raw") and j.get("description")
        ]
    # Picks which postings to review; reproducibility matters here, not secrecy.
    rng = random.Random(SEED)  # nosec B311
    have = {key_of(p) for p in with_block(OUT, "skills")}
    written = 0
    for language in ("en", "fr"):
        kept = sum(1 for k in have if k.startswith(f"{language}-"))
        pool = sorted(
            (j for j in jobs if j.get("language") == language and f"{language}-{j['id']}" not in have),
            key=lambda j: j["id"],
        )
        for job in rng.sample(pool, max(0, min(args.per_language - kept, len(pool)))):
            if read_block(path_for(OUT, f"{language}-{job['id']}"), "skills") is None:
                write_block(path_for(OUT, f"{language}-{job['id']}"), "skills", review_file(job))
                written += 1
    print(f"Added {written} postings to {OUT} ({len(have)} already in the check, left untouched).")


if __name__ == "__main__":
    main()
