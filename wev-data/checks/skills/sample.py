"""Draw the postings for the skill-accuracy check, one review file each.

Picks SSE postings at random (fixed seed, so the same postings every time),
half English and half French, and writes one markdown file per posting into
checks/skills/postings/. Each file lists the skills the model extracted, for a
person to mark, and the posting text to check them against.

Never overwrites a file that already exists, so reviews are never lost.

    ../.venv/bin/python checks/skills/sample.py            # 25 English + 25 French
    ../.venv/bin/python checks/skills/sample.py --per-language 40
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from checks.review_files import find, new_path  # noqa: E402
from skill_shape import skill_names  # noqa: E402

JOBS = HERE.parents[2] / "supabase" / "backups" / "backup_public_jobs.json"
OUT = HERE / "postings"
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
    OUT.mkdir(exist_ok=True)
    written = kept = 0
    for language in ("en", "fr"):
        pool = sorted(
            (j for j in jobs if j.get("language") == language), key=lambda j: j["id"]
        )
        for job in rng.sample(pool, args.per_language):
            if find(OUT, f"{language}-{job['id']}"):
                kept += 1
                continue
            new_path(OUT, f"{language}-{job['id']}").write_text(review_file(job))
            written += 1
    print(
        f"Wrote {written} review files to {OUT} ({kept} already there, left untouched)."
    )


if __name__ == "__main__":
    main()
