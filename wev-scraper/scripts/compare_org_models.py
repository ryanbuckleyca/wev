#!/usr/bin/env python
"""Compare two Gemini models on the same employers, without saving anything.

Each employer is assessed twice, once per model, from the same web search (the
search runs once and both models read the same results). Nothing is written to
the database: the answers go to ``wev-data/model_compare/``.

The sample is the employers of the postings in ``wev-data/field_check`` (you
reviewed those, so your verdicts on the stored answers are shown too), then the
employers of the other ``wev-data/skill_check`` postings.

    # production (reads only)
    venv/bin/python -m scripts.compare_org_models --prod --limit 15

    # after a prompt or code change: compare everything again (verdicts are kept
    # where the answers did not change); repeat with the same date to resume
    venv/bin/python -m scripts.compare_org_models --prod --again 2026-12-15

    # rebuild summary.md and count your verdicts, no model calls
    venv/bin/python -m scripts.compare_org_models --score

Results are kept per employer in ``results.jsonl``; a later run skips the
employers already compared, so a run stopped by a quota limit picks up where
it left off. Each employer also gets a file in ``orgs/`` to judge, and
``summary.md`` counts how often the models agree.

Each description and mission says where it came from: found on the employer's
own page (with the link), or translated by the model. Results from before that
was recorded are compared again on the next run; the file is rebuilt, keeping
your verdict on every answer that did not change and your notes.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "wev-scraper"))

# The database is chosen from --prod alone, before any DB client loads.
DB_TARGET = "prod" if "--prod" in sys.argv[1:] else "local"

from settings import ensure_env_loaded  # noqa: E402

ensure_env_loaded()
if DB_TARGET == "prod":
    from utils.prod_env import bootstrap_prod_from_argv  # noqa: E402

    bootstrap_prod_from_argv(["--prod"], Path(__file__))
os.environ["USE_PROD_DB"] = "1" if DB_TARGET == "prod" else "0"

DATA = ROOT / "wev-data"
OUT = DATA / "model_compare"
RESULTS = OUT / "results.jsonl"
ORG_DIR = OUT / "orgs"
SUMMARY = OUT / "summary.md"

FLASH = "gemini-3.6-flash"
LITE = "gemini-3.5-flash-lite"

# Fields compared exactly (the model's choice must match).
# Published values: the items copied from the employer's site, and the work
# values matched to them. The values step has its own model setting
# (ORG_VALUES_MODEL), switched with each run so it too is compared.
VALUE_FIELDS = ["values_raw", "values_list"]
EXACT_FIELDS = ["is_sse", "sse_rating", "governance_subtype", "sector_id", "language", "website", *VALUE_FIELDS]
# Free text: you judge which reads better.
TEXT_FIELDS = ["description_en", "description_fr", "mission_statement_en", "mission_statement_fr"]
JUDGED_FIELDS = ["is_sse", "governance_subtype", "sector_id", *TEXT_FIELDS, *VALUE_FIELDS]
VERDICTS = ("flash", "lite", "both", "neither", "unsure")

# Field-check fields whose stored answer you already judged, keyed to ours.
HUMAN_FIELDS = {
    "org SSE": "is_sse",
    "sector": "sector_id",
    "governance": "governance_subtype",
    "mission": "mission_statement_en",
    "org description": "description_en",
    "values found": "values_raw",
}

LABELS = {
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


def _sector_names() -> dict[str, str]:
    data = json.loads((ROOT / "shared" / "taxonomy" / "sectors.json").read_text(encoding="utf-8"))
    return {s["id"]: s.get("label_en") or s["id"] for s in data.get("sectors", [])}


def _job_ids(folder: Path) -> list[str]:
    return [p.stem.split("-", 1)[1] for p in sorted(folder.glob("*.md")) if "-" in p.stem]


def _human_verdicts(job_id: str) -> dict[str, str]:
    """Your verdicts on the stored employer answers, from the field-check file."""
    for path in (DATA / "field_check" / "postings").glob(f"*-{job_id}.md"):
        out: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^- (ok|wrong|unsure|\?): ([a-zA-Z ]+?): ", line)
            if m and m.group(2) in HUMAN_FIELDS:
                out[HUMAN_FIELDS[m.group(2)]] = m.group(1)
        return out
    return {}


def _sample(limit: int, done: set[int]) -> list[tuple[dict, dict[str, str]]]:
    from utils.db import supabase

    reviewed = _job_ids(DATA / "field_check" / "postings")
    others = [j for j in _job_ids(DATA / "skill_check" / "postings") if j not in reviewed]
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
        picked.append((oid, _human_verdicts(job_id) if job_id in reviewed else {}))
        if len(picked) >= limit:
            break
    if not picked:
        return []
    rows = supabase.table("organizations").select("*").in_("id", [o for o, _ in picked]).execute().data or []
    by_id = {r["id"]: r for r in rows}
    return [(by_id[o], h) for o, h in picked if o in by_id and by_id[o].get("name")]


def _share_search() -> None:
    """Run each web search once; the second model gets the same results."""
    import llm.gemini_fallback as gf

    original = gf.fetch_tavily_context
    cache: dict[tuple, tuple[str, list]] = {}

    def fetch(query, **kwargs):
        sink = kwargs.pop("sources_out", None)
        key = (str(query), json.dumps(kwargs, sort_keys=True, default=str))
        if key not in cache:
            sources: list = []
            cache[key] = (original(query, sources_out=sources, **kwargs), sources)
        text, sources = cache[key]
        if sink is not None:
            sink.extend(copy.deepcopy(sources))
        return text

    gf.fetch_tavily_context = fetch


def _assessor(model: str):
    """An assessor whose chain is this one model (no fallback to the other)."""
    os.environ["GEMINI_SSE_PRIMARY_MODEL"] = model
    os.environ["GEMINI_SSE_LITE_MODEL"] = model
    from utils.organization_assessment import OrganizationAssessor

    return OrganizationAssessor()


def _run_one(assessor, model: str, org: dict) -> tuple[dict | None, str]:
    """Return (answer, error). The answer is only kept if *model* gave it."""
    assessor.provider._last_successful = None
    os.environ["ORG_VALUES_MODEL"] = model
    try:
        update = assessor.assess_and_build_update(dict(org))
    except Exception as exc:  # one employer failing must not end the run
        return None, f"{type(exc).__name__}: {exc}"
    if update is None:
        return None, "no answer (assessment failed or quota ran out)"
    used = assessor.provider.current_model
    if used != model:
        return None, f"answered by {used}, not {model}"
    return _answer(update), ""


def _text_flags(details) -> list[str]:
    """The flags saying where a description or mission came from."""
    flags = details.get("flags") if isinstance(details, dict) else None
    return [f for f in flags or [] if isinstance(f, str) and f.startswith(("description", "mission"))]


def _answer(row: dict) -> dict:
    """The compared fields of an assessment (or a stored row), with their text flags."""
    details = row.get("sse_details") if isinstance(row.get("sse_details"), dict) else {}
    values = (details.get("evidence") or {}).get("values") or {}
    return {**{f: row.get(f) for f in EXACT_FIELDS + TEXT_FIELDS}, "text_flags": _text_flags(row.get("sse_details")),
            "values_described_as": details.get("values_described_as") or values.get("described_as")}


def _complete(rec: dict) -> bool:
    """Both models answered, with values and text sources (older records are redone)."""
    return all(rec.get(m) and all(f in rec[m] for f in [*VALUE_FIELDS, "text_flags"]) for m in ("flash", "lite"))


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


def _values_section(rec: dict) -> list[str]:
    flash, lite, stored, human = rec["flash"], rec["lite"], rec["stored"], rec.get("human") or {}
    lines = []
    for f in VALUE_FIELDS:
        mark = "" if flash.get(f) == lite.get(f) else "  ≠"
        lines += [
            f"### {LABELS[f]}{mark}",
            "",
            f"- flash: {_show(f, flash.get(f), {})}{_described(f, flash)}",
            f"- flash-lite: {_show(f, lite.get(f), {})}{_described(f, lite)}",
            f"- stored now: {_show(f, stored.get(f), {})}{_described(f, stored)}"
            + (f" (you marked it `{human[f]}`)" if f in human else ""),
            "",
        ]
    return lines


def _verdict_line(rec: dict, f: str) -> str:
    same = f not in TEXT_FIELDS and rec["flash"].get(f) == rec["lite"].get(f)
    return f"- ?: {LABELS[f]}" + (" (same answer)" if same else "")


def _file_verdicts(text: str) -> dict[str, str]:
    """{field: verdict} from a review file, answered lines only."""
    out = {}
    for field in JUDGED_FIELDS:
        m = re.search(rf"^- (\w+): {re.escape(LABELS[field])}(?: \(same answer\))?$", text, re.M)
        if m and m.group(1) in VERDICTS:
            out[field] = m.group(1)
    return out


_SHOULD_BE_RE = re.compile(r"^[ \t]*(?:[->][ \t]*)?should be\b", re.I)
# A generated answer line: a correction ends where the next model's answer starts.
_ANSWER_START_RE = re.compile(r"^(?:- )?(?:flash|flash-lite|stored now)\b[^:\n]*:")


def _section_key(heading: str) -> str:
    """A section heading without the "≠" added when the two models disagree."""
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
    lines = text.split("\n")
    out: list[str] = []
    section = None

    def flush() -> None:
        if section in corrections:
            while out and not out[-1].strip():
                out.pop()
            out.extend(["", *corrections[section], ""])

    for line in lines:
        if line.startswith(("### ", "## ")):
            flush()
            section = _section_key(line) if line.startswith("### ") else None
        out.append(line)
    flush()
    return "\n".join(out)


def _rebuilt(old_text: str, new_text: str, prev: dict | None, rec: dict) -> str:
    """The new file, with each verdict whose answers did not change, your
    "should be" corrections (always: they are the right answer) and the old notes."""
    new_text = _with_corrections(new_text, _corrections(old_text.split("\n## Notes\n", 1)[0]))
    kept = {f: v for f, v in _file_verdicts(old_text).items()
            if prev and all((prev.get(m) or {}).get(f) == rec[m].get(f) for m in ("flash", "lite"))}
    lines = new_text.split("\n")
    for i, line in enumerate(lines):
        for f, verdict in kept.items():
            if re.match(rf"^- \?: {re.escape(LABELS[f])}(?: \(same answer\))?$", line):
                lines[i] = line.replace("- ?:", f"- {verdict}:", 1)
    if re.search(r"^reviewed: yes", old_text, re.M) and set(kept) == set(JUDGED_FIELDS):
        lines = ["reviewed: yes" if line == "reviewed: no" else line for line in lines]
    notes = old_text.split("\n## Notes\n", 1)[1].strip("\n").split("\n") if "\n## Notes\n" in old_text else []
    reset = sorted(set(_file_verdicts(old_text)) - set(kept), key=JUDGED_FIELDS.index)
    if reset:
        notes.append(f"- compared again {rec['date']}: the answers changed, so these are back to ?: "
                     + ", ".join(LABELS[f] for f in reset) + ".")
    text = "\n".join(lines).rstrip("\n")
    if notes:
        text += "\n\n## Notes\n\n" + "\n".join(notes).strip("\n")
    return text + "\n"


def _org_file(rec: dict, sectors: dict[str, str], prev: dict | None = None) -> None:
    """Write the employer's review file; an existing one is rebuilt, keeping what still applies."""
    path = ORG_DIR / f"{rec['id']}.md"
    old_text = path.read_text(encoding="utf-8") if path.exists() else None
    stored, flash, lite, human = rec["stored"], rec["flash"], rec["lite"], rec.get("human") or {}
    lines = [
        f"# {rec['name']}",
        "",
        f"id: {rec['id']}",
        "reviewed: no",
        "",
        "```text",
        "Replace each \"?\" with which model got it right:",
        "  flash    only flash is right",
        "  lite     only flash-lite is right",
        "  both     both are right (or equally good)",
        "  neither  both are wrong",
        "  unsure   can't tell from what you can check",
        "Then set \"reviewed: yes\". Check against the employer's own website.",
        "```",
        "",
        "## Your verdicts",
        "",
    ]
    lines += [_verdict_line(rec, f) for f in JUDGED_FIELDS]
    lines += ["", "## Answers", ""]
    for f in EXACT_FIELDS:
        if f in VALUE_FIELDS:
            continue
        mark = "" if flash.get(f) == lite.get(f) else "  ≠"
        lines += [
            f"### {LABELS[f]}{mark}",
            "",
            f"- flash: {_show(f, flash.get(f), sectors)}",
            f"- flash-lite: {_show(f, lite.get(f), sectors)}",
            f"- stored now: {_show(f, stored.get(f), sectors)}"
            + (f" (you marked it `{human[f]}`)" if f in human else ""),
            "",
        ]
    for f in TEXT_FIELDS:
        lines += [f"### {LABELS[f]}", ""]
        for title, answer in (("flash", flash), ("flash-lite", lite), (
                "stored now" + (f" (you marked it `{human[f]}`)" if f in human else ""), stored)):
            lines += [f"{title}:", "", f"> {_show(f, answer.get(f), sectors)}", ""]
            source = _provenance(f, answer)
            if source:
                lines += [f"_{source}_", ""]
    lines += _values_section(rec)
    text = "\n".join(lines)
    if old_text is not None:
        text = _rebuilt(old_text, text, prev, rec)
    ORG_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _read_verdicts() -> dict[int, dict[str, str]]:
    out: dict[int, dict[str, str]] = {}
    for path in ORG_DIR.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        if re.search(r"^reviewed: yes", text, re.M):
            out[int(path.stem)] = _file_verdicts(text)
    return out


def _summary(records: list[dict]) -> str:
    done = [r for r in records if r.get("flash") and r.get("lite")]
    lines = [
        "# Flash vs flash-lite on the same employers",
        "",
        f"{len(done)} employers compared ({FLASH} and {LITE}, same web search for both).",
        "Nothing here was saved to the database.",
        "",
        "## How often they agree",
        "",
        "| Field | Same answer | Different |",
        "| --- | --- | --- |",
    ]
    for f in EXACT_FIELDS:
        same = sum(1 for r in done if r["flash"].get(f) == r["lite"].get(f))
        lines.append(f"| {LABELS[f]} | {same} | {len(done) - same} |")
    lines += ["", "Descriptions and missions are free text, so they always differ in wording: judge them in `orgs/`.", ""]

    verdicts = _read_verdicts()
    lines += ["## Which was right (employers you've reviewed)", ""]
    if not verdicts:
        lines.append("None reviewed yet: set `reviewed: yes` in a file under `orgs/`.")
    else:
        lines += ["| Field | flash only | flash-lite only | both | neither | unsure |", "| --- | --- | --- | --- | --- | --- |"]
        for f in JUDGED_FIELDS:
            c = Counter(v.get(f) for v in verdicts.values() if v.get(f))
            lines.append(f"| {LABELS[f]} | {c['flash']} | {c['lite']} | {c['both']} | {c['neither']} | {c['unsure']} |")
        right = Counter()
        for v in verdicts.values():
            for verdict in v.values():
                if verdict in ("flash", "both"):
                    right["flash"] += 1
                if verdict in ("lite", "both"):
                    right["lite"] += 1
                if verdict != "unsure":
                    right["judged"] += 1
        if right["judged"]:
            lines += [
                "",
                f"Across {len(verdicts)} employers and {right['judged']} judged answers: "
                f"flash right {right['flash']} times ({right['flash'] / right['judged']:.0%}), "
                f"flash-lite right {right['lite']} times ({right['lite'] / right['judged']:.0%}).",
            ]
    failed = [r for r in records if not (r.get("flash") and r.get("lite"))]
    if failed:
        lines += ["", "## Not compared", ""]
        lines += [f"- {r['name']} (id {r['id']}): {r.get('error')}" for r in failed]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prod", action="store_true", help="read employers from production (nothing is written there)")
    ap.add_argument("--limit", type=int, default=15, help="employers to compare this run (default 15)")
    ap.add_argument("--score", action="store_true", help="only rebuild summary.md from saved results and your verdicts")
    ap.add_argument("--again", metavar="YYYY-MM-DD",
                    help="compare again the employers last compared before this date (after a code change); "
                         "use the same date on later days to pick up where a quota limit stopped it")
    args = ap.parse_args()

    sectors = _sector_names()
    records = _load_results()
    if args.score:
        SUMMARY.write_text(_summary(records), encoding="utf-8")
        print(f"Wrote {SUMMARY.relative_to(ROOT)}")
        return 0

    done = {r["id"] for r in records if _complete(r) and (not args.again or str(r.get("date") or "") >= args.again)}
    sample = _sample(args.limit, done)
    if not sample:
        print("Every employer in the sample is already compared. Use --score to rebuild the summary.")
        return 0
    print(f"Comparing {len(sample)} employers ({'production' if DB_TARGET == 'prod' else 'local'} database, read only).")

    _share_search()
    flash, lite = _assessor(FLASH), _assessor(LITE)
    OUT.mkdir(parents=True, exist_ok=True)
    kept = list(records)
    earlier = {r["id"]: r for r in records if r.get("flash") and r.get("lite")}
    flash_failures = 0
    for n, (org, human) in enumerate(sample, 1):
        name = org["name"]
        print(f"[{n}/{len(sample)}] {name}", flush=True)
        # Flash first: its quota is the scarce one, so stop before spending lite on an org flash can't do.
        f_ans, f_err = _run_one(flash, FLASH, org)
        l_ans, l_err = (None, "skipped (flash failed)") if f_ans is None else _run_one(lite, LITE, org)
        rec = {
            "id": org["id"],
            "name": name,
            "date": date.today().isoformat(),
            "stored": _answer(org),
            "human": human,
            "flash": f_ans,
            "lite": l_ans,
            "error": f_err or l_err,
        }
        prev = earlier.get(org["id"])
        if prev and not (f_ans and l_ans):
            print(f"  → not compared again ({rec['error']}); keeping the earlier answers", flush=True)
            flash_failures += f_ans is None
            if flash_failures >= 2:
                print("Flash failed twice in a row, probably out of quota. Stopping; re-run later to continue.")
                break
            continue
        if prev:
            # Compared before text sources were recorded: these answers replace
            # the earlier ones; the file keeps your verdicts where they still apply.
            rec["human"] = {**(prev.get("human") or {}), **human}
        kept = [r for r in kept if r["id"] != org["id"]] + [rec]
        RESULTS.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in kept), encoding="utf-8")
        if f_ans and l_ans:
            _org_file(rec, sectors, prev)
            diffs = [LABELS[f] for f in EXACT_FIELDS if f_ans.get(f) != l_ans.get(f)]
            print(f"  → differ on: {', '.join(diffs)}" if diffs else "  → same choices", flush=True)
            flash_failures = 0
        else:
            print(f"  → not compared: {rec['error']}", flush=True)
            flash_failures += f_ans is None
            if flash_failures >= 2:
                print("Flash failed twice in a row, probably out of quota. Stopping; re-run later to continue.")
                break

    SUMMARY.write_text(_summary(kept), encoding="utf-8")
    print(f"\nDone. Judge the files in {ORG_DIR.relative_to(ROOT)}/, then see {SUMMARY.relative_to(ROOT)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
