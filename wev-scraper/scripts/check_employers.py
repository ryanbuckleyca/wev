#!/usr/bin/env python
"""Re-assess employers with the current code and check the answers, without saving anything.

Each employer is assessed the way production does it (flash, falling back to
flash-lite), from a fresh web search. Nothing is written to the database: the
answers go to the "check" block of each employer's file in
``wev-data/checks/orgs/``, for you to judge (``ok``, ``wrong`` or ``unsure`` per
field), next to what is stored now. Results and the summary are kept in
``wev-data/checks/tools/employers/``.

The sample is the employers of the jobs whose basics are in a review file
(your verdicts on the stored answers, the "stored" block, are shown too), then
the employers of the other jobs with a skills block.

    # production (reads only)
    venv/bin/python -m scripts.check_employers --prod --limit 15

    # after a prompt or code change: check everything again (verdicts are kept
    # where the answer did not change); repeat with the same date to resume
    venv/bin/python -m scripts.check_employers --prod --again 2026-12-16

    # only some employers, e.g. to test a rule on past mistakes
    venv/bin/python -m scripts.check_employers --prod --ids 10,36,423

    # rebuild summary.md and count your verdicts, no model calls
    venv/bin/python -m scripts.check_employers --score

Results are kept per employer in ``results.jsonl``; a later run skips the
employers already checked, so a run stopped by a quota limit picks up where it
left off. A file that is rebuilt keeps your verdict on every answer that did
not change, your "should be" corrections and your notes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "wev-scraper"))
sys.path.insert(0, str(ROOT / "wev-data" / "checks" / "tools"))

# The database is chosen from --prod alone, before any DB client loads.
DB_TARGET = "prod" if "--prod" in sys.argv[1:] else "local"

import review_files  # noqa: E402

from settings import ensure_env_loaded  # noqa: E402

ensure_env_loaded()
if DB_TARGET == "prod":
    from utils.prod_env import bootstrap_prod_from_argv  # noqa: E402

    bootstrap_prod_from_argv(["--prod"], Path(__file__))
os.environ["USE_PROD_DB"] = "1" if DB_TARGET == "prod" else "0"

DATA = ROOT / "wev-data"
OUT = DATA / "checks" / "tools" / "employers"
RESULTS = OUT / "results.jsonl"
SUMMARY = OUT / "summary.md"
# One review file per employer (and per job), with a block per check; this
# script fills the "check" block. See wev-data/checks/tools/review_files.py.
ORG_DIR = review_files.ORGS
JOB_DIR = review_files.JOBS
BLOCK = "check"

VALUE_FIELDS = ["values_raw", "values_list"]
# Fields with one right answer.
EXACT_FIELDS = ["is_sse", "sse_rating", "governance_subtype", "sector_id", "language", "website", *VALUE_FIELDS]
# Free text, shown in full with where it came from.
TEXT_FIELDS = ["description_en", "description_fr", "mission_statement_en", "mission_statement_fr"]
JUDGED_FIELDS = ["name", "is_sse", "governance_subtype", "sector_id", *TEXT_FIELDS, *VALUE_FIELDS]
VERDICTS = ("ok", "wrong", "unsure")

# Field-check fields whose stored answer you already judged, keyed to ours.
HUMAN_FIELDS = {
    "org name": "name",
    "org SSE": "is_sse",
    "sector": "sector_id",
    "governance": "governance_subtype",
    "mission": "mission_statement_en",
    "org description": "description_en",
    "values found": "values_raw",
}

LABELS = {
    "name": "name",
    "is_sse": "social economy",
    "sse_rating": "SSE rating",
    "governance_subtype": "governance",
    "sector_id": "sector",
    "language": "language",
    "website": "website",
    "description_en": "description (en)",
    "description_fr": "description (fr)",
    "mission_statement_en": "mission (en)",
    "mission_statement_fr": "mission (fr)",
    "values_raw": "values found",
    "values_list": "work values",
}

NEW, STORED = "new answer", "stored now"


def _sector_names() -> dict[str, str]:
    data = json.loads((ROOT / "shared" / "taxonomy" / "sectors.json").read_text(encoding="utf-8"))
    return {s["id"]: s.get("label_en") or s["id"] for s in data.get("sectors", [])}


def _org_path(org_id: int) -> Path:
    """The employer's review file, whatever its status prefix (a new one is 1-todo_)."""
    return review_files.path_for(ORG_DIR, str(org_id))


def _job_ids(block: str) -> list[str]:
    """Ids of the jobs whose review file has this block (file keys are "<language>-<id>")."""
    keys = (review_files.key_of(p) for p in review_files.with_block(JOB_DIR, block))
    return [k.split("-", 1)[1] for k in keys if "-" in k]


def _human_verdicts(org_id: int) -> dict[str, str]:
    """Your verdicts on the stored employer answers (the employer's "stored" block)."""
    text = review_files.read_block(review_files.find(ORG_DIR, str(org_id)), "stored") or ""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^- (ok|wrong|unsure|\?): ([a-zA-Z ]+?): ", line)
        if m and m.group(2) in HUMAN_FIELDS:
            out[HUMAN_FIELDS[m.group(2)]] = m.group(1)
    return out


def _sample(limit: int, done: set[int]) -> list[tuple[dict, dict[str, str]]]:
    from utils.db import supabase

    reviewed = _job_ids("basics")
    others = [j for j in _job_ids("skills") if j not in reviewed]
    jobs: dict[str, int] = {}
    ids = reviewed + others
    for i in range(0, len(ids), 50):
        rows = supabase.table("jobs").select("id,organization_id").in_("id", ids[i : i + 50]).execute().data
        jobs.update({r["id"]: r["organization_id"] for r in rows or [] if r.get("organization_id")})

    picked: list[tuple[int, dict[str, str]]] = []
    seen: set[int] = set()
    for job_id in ids:
        oid = jobs.get(job_id)
        if oid is None or oid in seen or oid in done:
            continue
        seen.add(oid)
        picked.append((oid, _human_verdicts(oid) if job_id in reviewed else {}))
        if len(picked) >= limit:
            break
    if not picked:
        return []
    rows = supabase.table("organizations").select("*").in_("id", [o for o, _ in picked]).execute().data or []
    by_id = {r["id"]: r for r in rows}
    return [(by_id[o], h) for o, h in picked if o in by_id and by_id[o].get("name")]


def _named_to_check(ids: list[int], done: set[int], again: str | None) -> list[int]:
    """The named employers to check. With --again a re-run resumes: those
    already checked since that date are skipped. Without it, every named
    employer is checked, so a rule can be tested again on the same ones."""
    return [i for i in ids if not (again and i in done)]


def _sample_ids(ids: list[int]) -> list[tuple[dict, dict[str, str]]]:
    from utils.db import supabase

    rows = supabase.table("organizations").select("*").in_("id", ids).execute().data or []
    by_id = {r["id"]: r for r in rows}
    return [(by_id[o], {}) for o in ids if o in by_id and by_id[o].get("name")]


_PROPOSED: dict[str, str | None] = {"name": None}


def _capture_names() -> None:
    """Record the name the model proposes (a re-assessment never renames, so
    the update itself keeps the stored name)."""
    import utils.organization_assessment as oa

    original = oa.keep_stored_membership

    def keep(result, org):
        _PROPOSED["name"] = (result or {}).get("canonical_name")
        return original(result, org)

    oa.keep_stored_membership = keep


def _assess(assessor, org: dict) -> tuple[dict | None, str]:
    """Return (answer, error)."""
    _PROPOSED["name"] = None
    try:
        update = assessor.assess_and_build_update(dict(org))
    except Exception as exc:  # one employer failing must not end the run
        return None, f"{type(exc).__name__}: {exc}"
    if update is None:
        return None, "no answer (assessment failed or quota ran out)"
    model = getattr(assessor.provider, "current_model", None)
    return {**_answer(update), "name": _PROPOSED["name"], "model": model}, ""


def _text_flags(details) -> list[str]:
    """The flags saying where a description or mission came from."""
    flags = details.get("flags") if isinstance(details, dict) else None
    return [f for f in flags or [] if isinstance(f, str) and f.startswith(("description", "mission"))]


def _answer(row: dict) -> dict:
    """The checked fields of an assessment (or a stored row), with their text flags."""
    details = row.get("sse_details") if isinstance(row.get("sse_details"), dict) else {}
    values = (details.get("evidence") or {}).get("values") or {}
    return {**{f: row.get(f) for f in EXACT_FIELDS + TEXT_FIELDS}, "text_flags": _text_flags(row.get("sse_details")),
            "values_described_as": details.get("values_described_as") or values.get("described_as")}


def _provenance(field: str, answer: dict) -> str | None:
    """Where a description or mission came from, from its flags; None if not recorded."""
    flags = answer.get("text_flags")
    if flags is None or not answer.get(field):
        return None
    base, lang = ("description" if field.startswith("description") else "mission"), field[-2:]
    kind = next((f.split("=", 1)[1] for f in flags if base == "mission" and f.startswith("mission_from=")), None)
    term = next((f.split("=", 1)[1] for f in flags if base == "mission" and f.startswith("mission_described_as=")), None)
    mandate = (" (its mandate: no mission published)" if kind == "mandate"
               else f' (described as "{term}")' if term else "")
    if f"{base}_translated={lang}" in flags:
        return "translated by the model" + mandate
    for prefix in (f"{base}_source_{lang}=", f"{base}_source="):
        url = next((f.split("=", 1)[1] for f in flags if f.startswith(prefix)), None)
        if url:
            return ("found in the search results" if url == "search" else f"found on {url}") + mandate
    return "no source recorded" + mandate


def _load_results() -> list[dict]:
    if not RESULTS.exists():
        return []
    return [json.loads(line) for line in RESULTS.read_text(encoding="utf-8").splitlines() if line.strip()]


def _save_results(records: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")


def _show(field: str, value, sectors: dict[str, str]) -> str:
    if isinstance(value, list):
        return "; ".join(str(v) for v in value) if value else "(none)"
    if value is None or value == "":
        return "(empty)"
    if field == "sector_id":
        return sectors.get(value, value)
    return str(value).replace("\n", " ")


def _described(field: str, answer: dict) -> str:
    """The employer's own term for a published list, when it used a synonym ("guiding principles")."""
    term = answer.get("values_described_as")
    return f' (described as "{term}")' if field == "values_raw" and answer.get(field) and term else ""


def _file_verdicts(text: str) -> dict[str, str]:
    """{field: verdict} from a review file, answered lines only."""
    out = {}
    for field in JUDGED_FIELDS:
        m = re.search(rf"^- (\w+): {re.escape(LABELS[field])}(?: \(unchanged\))?$", text, re.M)
        if m and m.group(1) in VERDICTS:
            out[field] = m.group(1)
    return out


_SHOULD_BE_RE = re.compile(r"^[ \t]*(?:[->][ \t]*)?should be\b", re.I)
# A generated answer line: a correction ends where the next answer starts.
_ANSWER_START_RE = re.compile(r"^(?:- )?(?:new answer|stored now)\b[^:\n]*:|^_.*_$")


def _section_key(heading: str) -> str:
    """A section heading without the "≠" added when the answer changed."""
    return heading.rstrip().removesuffix("≠").rstrip()


def _corrections(text: str) -> dict[str, list[str]]:
    """Your "should be" lines in each answer section ("### heading" → lines), up to the next heading."""
    out: dict[str, list[str]] = {}
    section, grab = None, False
    for line in text.split("\n"):
        if line.startswith(("### ", "## ")):
            section, grab = (_section_key(line) if line.startswith("### ") else None), False
            continue
        if _ANSWER_START_RE.match(line):
            grab = False
        if section and _SHOULD_BE_RE.match(line):
            grab = True
        if section and grab:
            out.setdefault(section, []).append(line)
    return {k: v for k, v in ((k, "\n".join(v).strip("\n").split("\n")) for k, v in out.items()) if any(v)}


def _with_corrections(text: str, corrections: dict[str, list[str]]) -> str:
    """*text* with each section's corrections put back at the end of that section."""
    out: list[str] = []
    section = None

    def flush() -> None:
        if section in corrections:
            while out and not out[-1].strip():
                out.pop()
            out.extend(["", *corrections[section], ""])

    for line in text.split("\n"):
        if line.startswith(("### ", "## ")):
            flush()
            section = _section_key(line) if line.startswith("### ") else None
        out.append(line)
    flush()
    return "\n".join(out)


def _notes(text: str) -> list[str]:
    return text.split("\n## Notes\n", 1)[1].strip("\n").split("\n") if "\n## Notes\n" in text else []


def _rebuilt(old_text: str, new_text: str, kept: dict[str, str], reset: list[str], note: str | None) -> str:
    """*new_text* with the *kept* verdicts, the old file's corrections and notes, and *note*."""
    new_text = _with_corrections(new_text, _corrections(old_text.split("\n## Notes\n", 1)[0]))
    lines = new_text.split("\n")
    for i, line in enumerate(lines):
        for f, verdict in kept.items():
            if re.match(rf"^- \?: {re.escape(LABELS[f])}(?: \(unchanged\))?$", line):
                lines[i] = line.replace("- ?:", f"- {verdict}:", 1)
    if re.search(r"^reviewed: yes", old_text, re.M) and set(kept) == set(JUDGED_FIELDS):
        lines = ["reviewed: yes" if line == "reviewed: no" else line for line in lines]
    notes = _notes(old_text)
    if reset:
        notes.append(f"- {note}: the answer changed, so these are back to ?: "
                     + ", ".join(LABELS[f] for f in reset) + ".")
    text = "\n".join(lines).rstrip("\n")
    if notes:
        text += "\n\n## Notes\n\n" + "\n".join(notes).strip("\n")
    return text + "\n"


def _org_text(rec: dict, sectors: dict[str, str], prev: dict | None) -> str:
    """The review file for one employer, without any verdicts."""
    stored, answer, human = rec["stored"], rec["answer"], rec.get("human") or {}
    before = (prev or {}).get("answer") or {}

    def changed(f: str) -> bool:
        return bool(before) and before.get(f) != answer.get(f)

    def marked(f: str) -> str:
        return f" (you marked it `{human[f]}`)" if f in human else ""

    lines = [
        f"# {rec['name']}",
        "",
        f"id: {rec['id']}",
        "reviewed: no",
        "",
        "```text",
        "Replace each \"?\" with one verdict on the new answer:",
        "  ok      right, checked against the employer's own website",
        "  wrong   wrong: add a line \"should be: …\" under that answer",
        "  unsure  you can't tell from what you can check",
        "Then set \"reviewed: yes\". \"≠\" marks an answer that changed since the last check.",
        "```",
        "",
        "## Your verdicts",
        "",
    ]
    lines += [f"- ?: {LABELS[f]}" + (" (unchanged)" if before and not changed(f) else "") for f in JUDGED_FIELDS]
    lines += ["", "## Answers", ""]
    for f in ["name", *[f for f in EXACT_FIELDS if f not in VALUE_FIELDS]]:
        stored_value = rec["name"] if f == "name" else stored.get(f)
        lines += [
            f"### {LABELS[f]}" + ("  ≠" if changed(f) else ""),
            "",
            f"- {NEW}: {_show(f, answer.get(f), sectors)}",
            f"- {STORED}: {_show(f, stored_value, sectors)}{marked(f)}",
            "",
        ]
    for f in TEXT_FIELDS:
        lines += [f"### {LABELS[f]}" + ("  ≠" if changed(f) else ""), ""]
        for title, ans in ((NEW, answer), (STORED + marked(f), stored)):
            lines += [f"{title}:", "", f"> {_show(f, ans.get(f), sectors)}", ""]
            source = _provenance(f, ans)
            if source:
                lines += [f"_{source}_", ""]
    for f in VALUE_FIELDS:
        lines += [
            f"### {LABELS[f]}" + ("  ≠" if changed(f) else ""),
            "",
            f"- {NEW}: {_show(f, answer.get(f), {})}{_described(f, answer)}",
            f"- {STORED}: {_show(f, stored.get(f), {})}{_described(f, stored)}{marked(f)}",
            "",
        ]
    return "\n".join(lines)


def _org_file(rec: dict, sectors: dict[str, str], prev: dict | None = None) -> None:
    """Write the employer's review file; an existing one is rebuilt, keeping what still applies."""
    path = _org_path(rec["id"])
    text = _org_text(rec, sectors, prev)
    old_text = review_files.read_block(path, BLOCK)
    if old_text is not None:
        before = (prev or {}).get("answer") or {}
        old = _file_verdicts(old_text)
        kept = {f: v for f, v in old.items() if prev and before.get(f) == rec["answer"].get(f)}
        reset = sorted(set(old) - set(kept), key=JUDGED_FIELDS.index)
        text = _rebuilt(old_text, text, kept, reset, f"checked again {rec['date']}")
    review_files.write_block(path, BLOCK, text)


def _read_verdicts() -> dict[int, dict[str, str]]:
    out: dict[int, dict[str, str]] = {}
    for path in review_files.with_block(ORG_DIR, BLOCK):
        text = review_files.read_block(path, BLOCK) or ""
        if re.search(r"^reviewed: yes", text, re.M):
            out[int(review_files.key_of(path))] = _file_verdicts(text)
    return out


def _summary(records: list[dict]) -> str:
    done = [r for r in records if r.get("answer")]
    lines = [
        "# Employer check",
        "",
        "Made by `wev-scraper/scripts/check_employers.py`.",
        "",
        f"{len(done)} employers re-assessed with the current code (flash, falling back to flash-lite,",
        "as in production). Nothing here was saved to the database.",
        "",
    ]
    verdicts = _read_verdicts()
    lines += ["## How often the new answer is right (employers you've reviewed)", ""]
    if not verdicts:
        lines.append("None reviewed yet: set `check reviewed: yes` in a file under `wev-data/checks/orgs/`.")
    else:
        lines += ["| Field | ok | wrong | unsure | right |", "| --- | --- | --- | --- | --- |"]
        for f in JUDGED_FIELDS:
            c = Counter(v.get(f) for v in verdicts.values() if v.get(f))
            judged = c["ok"] + c["wrong"]
            share = f"{c['ok'] / judged:.0%}" if judged else "–"
            lines.append(f"| {LABELS[f]} | {c['ok']} | {c['wrong']} | {c['unsure']} | {share} |")
        lines += ["", f"{len(verdicts)} employers reviewed. Small samples: read each share as ±20–30 points."]
    changed = [r for r in done if r.get("answer", {}).get("name") and r["answer"]["name"] != r["name"]]
    if changed:
        lines += ["", "## Names the model would give differently", "",
                  "| Stored | New answer |", "| --- | --- |"]
        lines += [f"| {r['name']} | {r['answer']['name']} |" for r in changed]
    failed = [r for r in records if not r.get("answer")]
    if failed:
        lines += ["", "## Not checked", ""]
        lines += [f"- {r['name']} (id {r['id']}): {r.get('error')}" for r in failed]
    return "\n".join(lines) + "\n"


def _complete(rec: dict) -> bool:
    """Answered, with values and text sources."""
    return bool(rec.get("answer")) and all(f in rec["answer"] for f in [*VALUE_FIELDS, "text_flags"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prod", action="store_true", help="read employers from production (nothing is written there)")
    ap.add_argument("--limit", type=int, default=15, help="employers to check this run (default 15)")
    ap.add_argument("--score", action="store_true", help="only rebuild summary.md from saved results and your verdicts")
    ap.add_argument("--ids", type=lambda s: [int(x) for x in s.split(",") if x.strip()],
                    help="check only these employers (organization ids, comma-separated), e.g. to test a rule")
    ap.add_argument("--again", metavar="YYYY-MM-DD",
                    help="check again the employers last checked before this date (after a code change); "
                         "use the same date on later days to pick up where a quota limit stopped it")
    args = ap.parse_args()

    sectors = _sector_names()
    records = _load_results()
    if args.score:
        OUT.mkdir(parents=True, exist_ok=True)
        SUMMARY.write_text(_summary(records), encoding="utf-8")
        print(f"Wrote {SUMMARY.relative_to(ROOT)}")
        return 0

    done = {r["id"] for r in records if _complete(r) and (not args.again or str(r.get("date") or "") >= args.again)}
    if args.ids:
        named = _named_to_check(args.ids, done, args.again)
        sample = _sample_ids(named) if named else []
    else:
        sample = _sample(args.limit, done)
    if not sample:
        print("Every employer in the sample is already checked. Use --score to rebuild the summary.")
        return 0
    print(f"Checking {len(sample)} employers ({'production' if DB_TARGET == 'prod' else 'local'} database, read only).")

    from utils.organization_assessment import OrganizationAssessor

    _capture_names()
    assessor = OrganizationAssessor()
    kept = list(records)
    earlier = {r["id"]: r for r in records if r.get("answer")}
    failures = 0
    for n, (org, human) in enumerate(sample, 1):
        print(f"[{n}/{len(sample)}] {org['name']}", flush=True)
        answer, error = _assess(assessor, org)
        prev = earlier.get(org["id"])
        if answer is None:
            print(f"  → not checked: {error}" + ("; keeping the earlier answer" if prev else ""), flush=True)
            failures += 1
            if failures >= 2:
                print("Two employers in a row failed (quota, network or a missing key: see above). "
                      "Stopping; re-run later to continue.")
                break
            if not prev:
                kept = [r for r in kept if r["id"] != org["id"]] + [
                    {"id": org["id"], "name": org["name"], "date": date.today().isoformat(), "error": error}]
                _save_results(kept)
            continue
        failures = 0
        rec = {
            "id": org["id"],
            "name": org["name"],
            "date": date.today().isoformat(),
            "stored": _answer(org),
            "human": {**((prev or {}).get("human") or {}), **human},
            "answer": answer,
        }
        kept = [r for r in kept if r["id"] != org["id"]] + [rec]
        _save_results(kept)
        _org_file(rec, sectors, prev)
        diffs = [LABELS[f] for f in JUDGED_FIELDS if prev and prev["answer"].get(f) != answer.get(f)]
        print(f"  → changed since last check: {', '.join(diffs)}" if diffs else "  → checked", flush=True)

    SUMMARY.write_text(_summary(kept), encoding="utf-8")
    print(f"\nDone. Judge the files in {ORG_DIR.relative_to(ROOT)}/, then see {SUMMARY.relative_to(ROOT)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
