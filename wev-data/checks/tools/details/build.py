"""Add a "details" block to the job file of every posting in the skills check.

The skills check covers the skills; this covers the rest of what the AI reads
from the posting text itself: the qualifications it asks for, the benefits it
offers, its employment type, its place and the languages the job needs. All
can be judged from the posting text, which is at the bottom of each job file.

    .venv/bin/python wev-data/checks/tools/details/build.py

Uses the postings that have a skills block (so you already know them) and the
local backup in supabase/backups. It never overwrites a block that exists.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from review_files import JOBS as OUT  # noqa: E402
from review_files import key_of, path_for, read_block, with_block, write_block  # noqa: E402

JOBS = HERE.parents[3] / "supabase" / "backups" / "backup_public_jobs.json"

GUIDE = """```text
Replace each "?" with one verdict:
  ok      right: the posting says this
  wrong   the posting does not say this (or says something else):
          write the right answer under "Corrections"
  unsure  the posting is not clear enough to tell
Add anything the posting asks for or offers that the model left out under
"... the model missed", one per line. Then set "reviewed: yes" at the top.
Where the model has not read the languages yet, write your own answer.
```"""


NOT_READ = """
## Languages the job needs

The model has not read this for this posting yet. Replace "?" with what the
posting asks: English, French, English and French, English or French, or not
stated. It is scored against the model's answer once there is one.

- your answer: ?
"""


def _quote(item: dict) -> str:
    quote = " ".join(str(item.get("quote") or "").split())
    return f' ("{quote[:160]}")' if quote else ""


def _place(job: dict) -> str:
    place = ", ".join(p for p in (job.get("municipality"), job.get("province")) if p)
    return place or "(none)"


def _languages(job: dict) -> str:
    required = job.get("language_required")
    if required is None:
        return "(not read yet)"
    if isinstance(required, (list, dict)):
        return json.dumps(required, ensure_ascii=False)
    return str(required)


def review_file(job: dict) -> str:
    """The review file for one posting."""
    languages = _languages(job)
    # Not read yet: no answer to judge, so you write the right one. It is the
    # answer key the model's answer is scored against once it reads it.
    not_read = languages == "(not read yet)"
    language_line = "" if not_read else f"\n- ?: languages the job needs: {languages}"
    language_key = NOT_READ if not_read else ""
    quals = [
        f"- ?: {q.get('label')} [{q.get('kind') or '?'}]{_quote(q)}"
        for q in job.get("qualifications") or []
        if isinstance(q, dict) and q.get("label")
    ]
    benefits = [
        f"- ?: {b.get('label')}{_quote(b)}"
        for b in job.get("benefits") or []
        if isinstance(b, dict) and b.get("label")
    ]
    return f"""# {job["job_title"]}

id: {job["id"]}
language: {job.get("language") or "?"}
employer: {job.get("organization") or "?"}
link: {job.get("listing_url") or "-"}
reviewed: no

{GUIDE}

## Job details

- ?: employment type: {job.get("employment_type") or "(none)"}
- ?: place: {_place(job)}{language_line}
{language_key}
## Qualifications the model listed

Kinds: education (a diploma or field of study), experience (years or kind of
work), credential (a licence, certificate, designation or check). A
qualification is something the person must have; skills are in the skills
check. A wrong kind is "wrong".

{chr(10).join(quals) or "(none listed)"}

## Qualifications the model missed

## Benefits the model listed

{chr(10).join(benefits) or "(none listed)"}

## Benefits the model missed

## Corrections

## Notes

## Posting

```text
{(job.get("description") or "").strip()}
```
"""


def sample_ids() -> list[str]:
    """The postings in the skills check, by id."""
    ids = []
    for path in with_block(OUT, "skills"):
        found = re.match(r"^[a-z]{2}-(.+)$", key_of(path))
        if found:
            ids.append(found.group(1))
    return ids


def main() -> int:
    with JOBS.open(encoding="utf-8") as f:
        jobs = {j["id"]: j for j in json.load(f)}
    written = kept = missing = 0
    for job_id in sample_ids():
        job = jobs.get(job_id)
        if not job:
            missing += 1
            continue
        key = f"{job.get('language') or 'xx'}-{job_id}"
        path = path_for(OUT, key)
        if read_block(path, "details") is not None:
            kept += 1
            continue
        write_block(path, "details", review_file(job))
        written += 1
    print(f"Wrote {written} review files to {OUT} ({kept} already there, {missing} not in the backup).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
