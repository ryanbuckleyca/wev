"""Before Part 1: where each field comes from, and how accurate it is.

Several fields this report relies on are filled in by an AI model reading the
posting or the employer's website, not typed by the employer. This section
says which ones, how accurate each is, how that was measured, and which have
not been measured yet. The accuracy figures are recomputed on every run from
the hand-reviewed samples (measures/extraction_accuracy.py), so they follow
the reviews as they grow.
"""

from __future__ import annotations

import json
from pathlib import Path

from dataset import Dataset
from measures.extraction_accuracy import (
    FIELD_REVIEWS,
    SKILL_REVIEWS,
    Share,
    field_accuracy,
    sample_size,
    skill_accuracy,
)

# Fields this report uses, in the order the report uses them:
# (field, where the value comes from, checks/fields name or None)
SOURCES = [
    ("Skills", "AI model, reading the posting", None),
    ("Posting is in the SSE", "AI model, reading the posting", "posting SSE"),
    ("Posting language", "AI model, reading the posting", "language"),
    ("Employer's sector", "AI model, reading the employer's website", "sector"),
    (
        "Employer's governance type",
        "AI model, reading the employer's website",
        "governance",
    ),
    ("Employment type (volunteer, etc.)", "job board; else the word 'volunteer'", None),
    ("Pay", "job board's pay text, read by fixed rules", None),
    ("Job title", "job board, as the employer wrote it", None),
]


def _field_line(name: str | None, tally: dict) -> str:
    if name is None:
        return "not measured"
    counts = tally.get(name)
    if not counts or not counts["ok"] + counts["wrong"]:
        return "not measured yet"
    return Share(counts["ok"], counts["ok"] + counts["wrong"]).describe("checked")


# Which headings count as an employer's values or mission (shared with the scraper).
STATEMENT_TERMS = Path(__file__).resolve().parents[2] / "shared" / "taxonomy" / "statement_terms.json"
_STATUS = {"accepted": "accepted", "fallback": "only if nothing else, flagged", "not_accepted": "never"}


def _print_text_sources() -> None:
    """Where employers' descriptions, missions and published values come from.

    The report does not use these yet; this records the rules so any later use
    knows what the text is.
    """
    print("""WHERE EMPLOYER DESCRIPTIONS, MISSIONS AND VALUES COME FROM
(not used in this report yet)
Descriptions, missions and published values are the employer's own words,
copied from its own website and checked word for word against the page. When
the employer publishes a text in only one language, the other is an AI
translation and is flagged as one (description_translated / mission_translated).
Which headings count is set in shared/taxonomy/statement_terms.json (see
DECISIONS.md there). A heading that says what it is ("Our Values", "Our
Mission") needs nothing more; when the employer uses a synonym ("Guiding
Principles", "Raison d'être"), its own term is recorded with the text:""")
    try:
        terms = json.loads(STATEMENT_TERMS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("  (the list is not in this checkout yet)\n")
        return
    for field, label in (("mission", "Mission"), ("values", "Published values")):
        print(f"  {label}:")
        # Best first; a term that is never accepted last.
        for term in sorted(terms[field]["terms"], key=lambda t: t.get("rank", 0 if t["status"] != "not_accepted" else 99)):
            examples = ", ".join(f'"{e}"' for e in term.get("examples", [])[:3])
            recorded = "" if term.get("names_itself") else "  (term recorded)"
            print(f"    {term['kind']:<11} {_STATUS.get(term['status'], term['status']):<30} {examples}{recorded}")
    print()


def run(data: Dataset) -> None:
    descriptions = {j["id"]: j.get("description") or "" for j in data.all_jobs}
    skills = skill_accuracy(descriptions, data.translations)
    skill_drawn, skill_done = sample_size(SKILL_REVIEWS)
    field_drawn, _ = sample_size(FIELD_REVIEWS)
    posting_done, employer_done, tally = field_accuracy()

    print("\n\n" + "=" * 80)
    print("BEFORE YOU READ: WHERE THE DATA COMES FROM, AND HOW ACCURATE IT IS")
    print("=" * 80)
    print("""
Job postings are free text. To count skills, sectors or governance types, an
AI model (Google's Gemini Flash family) reads each posting, and each
employer's website, and fills in those fields. No person checks each one. So
every number in this report is partly a measure of the job market and partly
a measure of how well that model reads.

To find out how well it reads, we check a random sample by hand: a person
reads the posting, judges every answer the model gave, and notes what it
missed. (A second AI drafts those judgements to save time; a person confirms
or corrects each one, and unconfirmed drafts never count.) The figures below come from those checks and are recomputed every time this report
runs. Each comes with a likely range, because a small sample can only pin the
true figure down so far. A wide range means "we need to check more postings",
not "the model is bad".
""")

    print("WHAT EACH FIELD IS BASED ON")
    print("-" * 80)
    width = max(len(field) for field, _, _ in SOURCES)
    for field, source, _ in SOURCES:
        print(f"  {field:<{width}}  {source}")
    print("""
The database does not record, field by field, whether a value was copied from
the source or filled in by AI: that is known from which column it is in, as
listed above. Two pairs are worth keeping apart. An employer's published
values (values_raw) are copied from its own website and checked word for word;
the work values used for matching (values_list) are AI matches of those to a
standard list. A posting's skill wordings (skills_raw) are the AI's reading of
the posting; the standard skills (skills) are matches of those to a list.
For employers, organization_assessment_evidence keeps what the AI read for each
assessment (search, sources, model). For jobs, each skill keeps the words of
the posting it was read from (its quote) and whether those words were found
there; nothing else about how a posting was read is kept yet.
""")

    _print_text_sources()

    print(f"""
HOW ACCURATE ARE THE SKILLS?
{skill_done} postings from a random sample of {skill_drawn} have been checked by hand so far
(wev-data/checks/skills). Two questions matter:
  • Are the skills the model listed real? (precision)
  • Of the real skills in a posting, how many did it find? (recall)
""")
    labels = {"en": "English postings", "fr": "French postings"}
    for language in ("en", "fr"):
        result = skills.get(language)
        if result is None:
            print(f"  {labels[language]}: not measured yet\n")
            continue
        print(f"  {labels[language]} ({result.postings} checked)")
        if result.no_text:
            print(f"    ({result.no_text} with no posting text, left out of the word-check figures)")
        print(
            f"    Listed skills that are real:   {result.precision_after.describe('skills')}"
        )
        print(f"      (without the word check: {result.precision_before.pct:.0f}%)")
        print(
            f"    Real skills the model found:   {result.recall_after.describe('skills')}"
        )
        print(f"      (without the word check: {result.recall_before.pct:.0f}%)")
        if language == "fr":
            print(
                f"    Real skills written in English: {result.translated.describe('skills')}"
            )
        print()
    print(f"""What this means:
  • The model leaves skills out more often than it makes them up. Counts in
    this report are lower than true demand, for every skill.
  • In French postings it used to invent skills, often guessed from the job
    title. So the report drops any skill that shares no word with its posting
    (the "word check"; a skill written in English on a French posting passes
    if its French wording is there). That removed {data.unsupported_total:,} of {data.mentions_total:,} skill mentions,
    {data.unsupported_by_language["fr"]:,} of them from French postings.
  • French postings still lose more: the check removes real skills the model
    wrote in English when no French wording of them is known, and it cannot
    add back skills that were missed.
    Comparisons between English and French postings lean against French.
""")

    print("HOW ACCURATE ARE THE OTHER FIELDS?")
    print("-" * 80)
    print(f"""A hand check of {field_drawn} postings is under way (wev-data/checks/fields). It has
two parts: fields a person can judge from the posting itself, and fields about
the employer, which the model took from the employer's website and which a
person has to check on that website. Confirmed so far: {posting_done} postings for the
first part, {employer_done} for the second. Until a field is measured, treat it as
unverified.
""")
    for field, _, check_name in SOURCES[1:5]:
        print(f"  {field:<{width}}  {_field_line(check_name, tally)}")
    print("""
Employment type, pay and job title are not AI answers: they come from the job
board or from fixed rules. Their main weakness is missing values (many
postings state no pay), which Part 8 reports as such.

Sector and governance describe the EMPLOYER, so a posting matched to the wrong
employer gets the wrong ones. The hand check found one such mismatch. It came
from a scraper bug on one job board (Centre for Social Innovation), where most
postings were given another listing's employer; that is fixed for new postings,
and the existing ones still need repair.
""")
