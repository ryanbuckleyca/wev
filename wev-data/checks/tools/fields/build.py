"""Fill the "basics" block of each job file and the "stored" block of its employer's file.

Skills and details have their own blocks. This check covers the rest of what
the AI fills in for a posting and its organization:

    basics (checks/jobs)   language, summary, work type, SSE status
    stored (checks/orgs)   SSE status, sector, governance type, mission
                           statement, description, values: the answers as
                           stored, judged against what the model read

It uses the postings whose skills are reviewed, so the posting text is
familiar. Each file shows the AI's answer for every field, with a "?" to
replace by a verdict, and the evidence to judge it by: the posting text, and
the organization's description, website and the AI's own reasoning.

Never overwrites a block that already exists, so reviews are never lost.
--migrate rebuilds existing blocks in the current layout, carrying over every
verdict, correction, note and review flag.

    .venv/bin/python wev-data/checks/tools/fields/build.py [--migrate]
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))
from review_files import JOBS, ORGS, path_for, read_block, with_block, write_block  # noqa: E402

BACKUPS = REPO / "supabase" / "backups"
TAXONOMY = REPO / "shared" / "taxonomy"
POSTING_FIELDS = ("language", "summary", "work type", "posting SSE")

GUIDE = """```text
Replace each "?" with one verdict:
  ok      right, judged against the evidence below
  wrong   wrong: write the right answer under "Corrections"
  unsure  the evidence here is not enough to tell
See checks/README.md for what each field means.
```"""


def load_json(path: Path):
    with path.open() as f:
        return json.load(f)


def reviewed_ids() -> list[str]:
    """Postings whose skills block is reviewed."""
    ids = []
    for path in with_block(JOBS, "skills"):
        text = read_block(path, "skills") or ""
        if re.search(r"^reviewed: yes$", text, re.M):
            ids.append(re.search(r"^id: (.*)$", text, re.M).group(1))  # type: ignore[union-attr]
    return ids


def one_line(value) -> str:
    if value is None or value == "" or value == []:
        return "(empty)"
    return " ".join(str(value).split())


# Words that say where the work happens; sentences containing them are shown
# next to the work type so it can be judged without reading the whole posting.
_WHERE = re.compile(
    r"(?i)\b(remote\w*|hybrid|on-?site|in[- ]person|online|virtual\w*|zoom|"
    r"from home|home[- ]based|télétravail|distance|en ligne|présentiel|hybride|sur place)\b"
)


def where_evidence(description: str) -> list[str]:
    """Short excerpts of the posting around words that say where work happens."""
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", description)).split())
    spans: list[list[int]] = []
    for match in _WHERE.finditer(text):
        start, end = max(0, match.start() - 70), min(len(text), match.end() + 70)
        if spans and start <= spans[-1][1]:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    return [f"...{text[a:b].strip()}..." for a, b in spans[:6]]


# The organizations columns behind each employer verdict, as an assessment
# lists them in organization_assessment_evidence.fields_written.
FIELD_COLUMNS = {
    "org name": ("name",),
    "org SSE": ("is_sse", "sse_rating"),
    "sector": ("sector_id",),
    "governance": ("governance_subtype", "governance_category"),
    # Only the column the page shows: catch-up can fill a translation alone,
    # and that run did not write the text being judged.
    "mission": ("mission_statement",),
    "org description": ("description",),
    "work values": ("values_list", "values_raw"),
}


def evidence_by_org(rows: list[dict]) -> dict[int, list[dict]]:
    """organization_assessment_evidence rows per organization, oldest first."""
    out: dict[int, list[dict]] = {}
    for row in sorted(rows, key=lambda r: (r.get("created_at") or "", r.get("id") or 0)):
        out.setdefault(row["organization_id"], []).append(row)
    return out


def backing_rows(rows: list[dict]) -> dict[str, dict | None]:
    """For each employer field, the newest assessment that wrote it, if saved.

    Catch-up only fills empty fields, so the newest row overall may not be the
    one that wrote a given field: match on fields_written.
    """
    return {
        field: next(
            (r for r in reversed(rows) if set(columns) & set(r.get("fields_written") or [])),
            None,
        )
        for field, columns in FIELD_COLUMNS.items()
    }


def _short(text: str | None, limit: int = 90) -> str:
    """One line, at most *limit* characters (some page titles are whole posts)."""
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def evidence_section(rows: list[dict]) -> str:
    """Markdown showing what the model read for this employer's fields."""
    if not rows:
        return (
            "No saved evidence: this employer was assessed before the search\n"
            "results were kept (organization_assessment_evidence). Re-assessing it\n"
            "will save them; until then, check these fields on the website."
        )
    backing = backing_rows(rows)
    used = [r for r in rows if any(b is r for b in backing.values())]
    names = {id(r): chr(ord("A") + i) for i, r in enumerate(used)}
    lines = ["Which saved assessment wrote each field:", ""]
    for field, row in backing.items():
        where = (
            f"assessment {names[id(row)]}"
            if row
            else "no saved evidence (written before evidence was kept)"
        )
        lines.append(f"- {field}: {where}")
    for row in used:
        label = names[id(row)]
        sources = row.get("sources") or []
        lines += [
            "",
            f"### Assessment {label}: {(row.get('created_at') or '')[:10]}, "
            f"model {one_line(row.get('model'))}",
            "",
            f"Search: {one_line(row.get('search_query'))}",
        ]
        if row.get("prompt_truncated"):
            lines.append("The prompt was cut to fit, so the model may not have read all of this.")
        lines += ["", "Sources, in the order the model read them:", ""]
        lines += [
            f"{i}. {_short(s.get('title')) or '(no title)'}: {s.get('url')}"
            for i, s in enumerate(sources, 1)
        ] or ["(none: no search results)"]
        if row.get("search_text"):
            lines += ["", "```text", row["search_text"].strip(), "```"]
        values = row.get("values_evidence") or {}
        if values:
            lines += [
                "",
                f"Values step: {values.get('status')}"
                + (f" ({values['reason']})" if values.get("reason") else ""),
                f"Found on: {one_line(values.get('source_url'))}",
                f"Under the heading: {one_line(values.get('heading'))}",
            ]
            if values.get("dropped"):
                lines.append(
                    "Dropped (not on the page word for word): " + ", ".join(values["dropped"])
                )
            if values.get("page_excerpt"):
                lines += ["", "```text", values["page_excerpt"].strip(), "```"]
            statements = values.get("statements") or []
            if statements:
                lines += ["", "Found word for word on the employer's own pages:", ""]
                lines += [
                    f"- {st.get('kind')} ({st.get('url')}): {one_line(st.get('text'))}"
                    for st in statements
                ]
    return "\n".join(lines)


def review_file(
    job: dict,
    org: dict | None,
    sectors: dict,
    governance: dict,
    values: dict,
    evidence: list[dict] | None = None,
) -> str:
    org = org or {}
    sector = sectors.get(org.get("sector_id") or "", {})
    category = governance["categories"].get(org.get("governance_category") or "", {})
    subtype = governance["subtypes"].get(org.get("governance_subtype") or "", {})
    gov_label = " / ".join(
        x for x in (category.get("label_en"), subtype.get("label_en")) if x
    )
    # A job's work values are its employer's (from the employer's website).
    employer_values = org.get("values_list") or []
    description = (job.get("description") or "").strip()

    posting_verdicts = [
        f"- ?: language: {one_line(job.get('language'))}",
        f"- ?: summary: {one_line(job.get('summary'))}",
        f"- ?: work type: {one_line(job.get('work_type'))}",
        f"- ?: posting SSE: {one_line(job.get('is_sse'))}",
    ]
    employer_verdicts = [
        f"- ?: org name: {one_line(org.get('name'))}",
        f"- ?: org SSE: {one_line(org.get('is_sse'))}",
        f"- ?: sector: {one_line(sector.get('label_en') or org.get('sector_id'))}",
        f"- ?: governance: {one_line(gov_label or org.get('governance_category'))}",
        f"- ?: mission: {one_line(org.get('mission_statement'))}",
        f"- ?: org description: {one_line(org.get('description'))}",
        # One verdict on the published values as copied from the employer's
        # site (values_raw): did it catch them all? The work value lines below
        # judge the labels mapped from them; neither can show a value missed.
        f"- ?: values found: {'; '.join(org.get('values_raw') or []) or '(none)'}",
        *[f"- ?: work value: {v}" for v in employer_values],
    ]
    employer_definitions = [
        f"Value '{v}': {values[v]['definition']}" for v in employer_values if v in values
    ]
    if sector.get("definition_en"):
        employer_definitions.append(
            f"Sector '{sector['label_en']}': {sector['definition_en']}"
        )
    for entry in (category, subtype):
        if entry.get("scope_note_en"):
            employer_definitions.append(
                f"Governance '{entry['label_en']}': {entry['scope_note_en']}"
            )
    where = where_evidence(description) or ["(the posting never says)"]
    employer_evidence = [
        f"website on file: {one_line(org.get('website'))}",
        f"governance reasoning (AI): {one_line(org.get('governance_reasoning'))}",
    ]
    return f"""# {job["job_title"]}

id: {job["id"]}
organization: {one_line(org.get("name"))}
reviewed: no
employer reviewed: no

{GUIDE}

## From the posting

Everything here can be judged from the posting text at the bottom. When done,
set "reviewed: yes" at the top.

{chr(10).join(posting_verdicts)}

Where the work happens, as the posting says it:

```text
{chr(10).join(where)}
```

## About the employer

These come from a web search about the employer and its own website, not
from the posting. The work values are the employer's: every job at this
employer shows them. Judge each one against "What the model read" below: a
field that the evidence there does not support is "wrong", even if it sounds
right. Where nothing was saved, check the website, or leave it for later. When
done, set "employer reviewed: yes" at the top.

{chr(10).join(employer_verdicts)}

```text
{chr(10).join(employer_evidence + employer_definitions)}
```

### What the model read

{evidence_section(evidence or [])}

## Corrections

One per line, as "- field: right answer".

## Notes

## Posting

```text
{description}
```
"""


def _section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return match.group(1).strip() if match else ""


def migrate(old: str, new: str) -> str:
    """Carry verdicts, corrections, notes and review flags from an old file."""
    verdicts = {
        rest: verdict
        for verdict, rest in re.findall(r"^- (ok|wrong|unsure): (.+)$", old, re.M)
    }
    lines = []
    for line in new.splitlines():
        if line.startswith("- ?: ") and line[5:] in verdicts:
            line = f"- {verdicts[line[5:]]}: {line[5:]}"
        lines.append(line)
    out = "\n".join(lines) + "\n"
    for title in ("Corrections", "Notes"):
        body = _section(old, title)
        if body:
            empty = _section(out, title)
            head = f"## {title}\n\n{empty}\n\n" if empty else f"## {title}\n\n"
            out = out.replace(head, f"## {title}\n\n{body}\n\n", 1)
    # A part stays confirmed only if every answer in it kept its verdict: a
    # changed answer or a new line comes back as "?" and needs a person again.
    title = "From the posting" if "\n## From the posting\n" in out else "About the employer"
    settled = not re.search(r"^- \?: ", _section(out, title), re.M)
    if settled and re.search(r"^reviewed: yes$", old, re.M):
        out = out.replace("\nreviewed: no\n", "\nreviewed: yes\n", 1)
    return out


def _is_posting_line(line: str) -> bool:
    text = line.lstrip("- ").lower()
    return any(text.startswith(label.lower()) for label in POSTING_FIELDS)


def _split_lines(body: str) -> tuple[str, str]:
    """Corrections or notes -> (about the posting, about the employer).

    A line naming a posting field goes with the posting; "drafted:" lines and
    fences go with both; every other line goes with the employer.
    """
    posting, employer = [], []
    for line in body.splitlines():
        if line.startswith("```") or line.startswith("drafted:") or not line.strip():
            posting.append(line)
            employer.append(line)
        elif _is_posting_line(line):
            posting.append(line)
        else:
            employer.append(line)

    def tidy(lines: list[str]) -> str:
        text = re.sub(r"```text\n```\n?", "", "\n".join(lines))  # an emptied fence
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    return tidy(posting), tidy(employer)


def split_parts(text: str, org_title: str, org_id) -> tuple[str, str]:
    """A whole field-check file -> (the job's basics, the employer's stored profile).

    Each comes back as a file of its own, with its own "reviewed:" line (the
    employer's from "employer reviewed:"), for ``write_block``.
    """
    header = text.split("\n## ", 1)[0]
    title = text.splitlines()[0]
    ids = "\n".join(re.findall(r"^(?:id|organization): .*$", header, re.M))
    flag = re.search(r"^reviewed: (.*)$", header, re.M)
    employer_flag = re.search(r"^employer reviewed: (.*)$", header, re.M)
    job_id = re.search(r"^id: (.*)$", header, re.M)
    corrections = _split_lines(_section(text, "Corrections").replace('One per line, as "- field: right answer".', ""))
    notes = _split_lines(_section(text, "Notes"))
    posting = re.search(r"\n## Posting\n.*\Z", text, re.S)
    about = re.search(r"^## About the employer\n.*?(?=^## Corrections\n)", text, re.S | re.M)
    basics = f"""{title}

{ids}
reviewed: {flag.group(1) if flag else "no"}

{GUIDE}

## From the posting

{_section(text, "From the posting")}

## Corrections

One per line, as "- field: right answer".

{corrections[0]}

## Notes

{notes[0]}
{posting.group(0) if posting else ""}"""
    stored = f"""# {org_title}

id: {org_id}
reviewed: {employer_flag.group(1) if employer_flag else "no"}
read with posting: {job_id.group(1) if job_id else "?"}

{GUIDE}

{about.group(0).strip() if about else "## About the employer"}

## Corrections

One per line, as "- field: right answer".

{corrections[1]}

## Notes

{notes[1]}
"""
    tidy = lambda s: re.sub(r"\n{3,}", "\n\n", s)  # noqa: E731
    return tidy(basics), tidy(stored)


# Supabase's local Postgres (supabase start); override with LOCAL_DB_URL.
LOCAL_DB_URL = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"


def load_local(job_ids: list[str]) -> tuple[list[dict], list[dict], list[dict]]:
    """Jobs, their organizations and those organizations' evidence, from the
    local database instead of the production backups (read only)."""
    import os

    import psycopg
    from psycopg.rows import dict_row

    url = os.environ.get("LOCAL_DB_URL", LOCAL_DB_URL)
    with psycopg.connect(url) as conn:
        conn.read_only = True
        cur = conn.cursor(row_factory=dict_row)
        jobs = cur.execute(
            "select * from public.jobs where id = any(%s::uuid[])", (job_ids,)
        ).fetchall()
        org_ids = sorted({j["organization_id"] for j in jobs if j["organization_id"]})
        orgs = cur.execute(
            "select * from public.organizations where id = any(%s)", (org_ids,)
        ).fetchall()
        evidence = cur.execute(
            "select * from public.organization_assessment_evidence"
            " where organization_id = any(%s)",
            (org_ids,),
        ).fetchall()
    for row in [*jobs, *evidence]:  # uuid / timestamps as the JSON backups have them
        for key, value in row.items():
            if value is not None and not isinstance(value, (str, int, float, bool, list, dict)):
                row[key] = value.isoformat() if hasattr(value, "isoformat") else str(value)
    return jobs, orgs, evidence


def main() -> None:
    if "--local" in sys.argv:
        local_jobs, local_orgs, local_evidence = load_local(reviewed_ids())
        jobs = {j["id"]: j for j in local_jobs}
        orgs: dict = {o["id"]: o for o in local_orgs}
        print(f"Reading the local database: {len(jobs)} postings, {len(local_evidence)} evidence rows.")
    else:
        jobs = {j["id"]: j for j in load_json(BACKUPS / "backup_public_jobs.json")}
        orgs: dict = {o["id"]: o for o in load_json(BACKUPS / "backup_public_organizations.json")}
    sectors = {s["id"]: s for s in load_json(TAXONOMY / "sectors.json")["sectors"]}
    governance = load_json(TAXONOMY / "governance.json")
    values = {v["label"]: v for v in load_json(TAXONOMY / "work_values.json")}
    if "--local" in sys.argv:
        evidence: dict = evidence_by_org(local_evidence)
    else:
        evidence_path = BACKUPS / "backup_public_organization_assessment_evidence.json"
        evidence: dict = evidence_by_org(load_json(evidence_path) if evidence_path.exists() else [])
    written = kept = 0
    for job_id in reviewed_ids():
        job = jobs[job_id]
        org_id = job.get("organization_id")
        org = orgs.get(org_id) or {}
        job_path = path_for(JOBS, f"{job.get('language') or 'xx'}-{job_id}")
        org_path = path_for(ORGS, str(org_id)) if org_id else None
        text = review_file(
            job,
            orgs.get(job.get("organization_id")),
            sectors,
            governance,
            values,
            evidence.get(job.get("organization_id")),
        )
        basics, stored = split_parts(text, org.get("name") or "?", org_id)
        for path, block, part in ((job_path, "basics", basics), (org_path, "stored", stored)):
            if path is None:
                continue
            old = read_block(path, block)
            if old is not None:
                if "--migrate" not in sys.argv:
                    kept += 1
                    continue
                part = migrate(old, part)
            write_block(path, block, part)
            written += 1
    print(f"Wrote {written} blocks to {JOBS} and {ORGS} ({kept} already there, left untouched).")


if __name__ == "__main__":
    main()
