#!/usr/bin/env python
"""Unified post-processor using the unified LLM approach.

Replaces separate classify_existing_jobs.py, tag_job_values.py, and tag_job_skills.py
with a single unified processor that extracts all data in one LLM call.

Work values are not read from postings: a job's values are its employer's
(organizations.values_list, from the organization assessment).

Usage:
    python unified_post_processor.py [--task sse|summary|all] [--page-limit N]
        [--staging] [--prod|--publish] [--job-id ID ...] [--dry-run] [--verbose]

    Targets local DB by default. Use --staging for .env.staging or --prod/--publish
    for the production database.
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal

from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

# Load env before any DB import. We can't rely on dotenv-cli at the npm layer
# because it is first-wins (won't override .env values from .env.production).
# Mirror scrape.py: always load .env; --staging loads .env.staging overrides.
from settings import (  # noqa: E402
    ensure_env_loaded,
)

ensure_env_loaded()
from utils.prod_env import (  # noqa: E402
    bootstrap_prod_from_argv,
    bootstrap_staging_from_argv,
    confirm_prod_run,
)

bootstrap_staging_from_argv(sys.argv, Path(__file__))


def _has_prod_target(argv: list[str]) -> bool:
    if "--prod" in argv or "--publish" in argv:
        return True
    if "--env" not in argv:
        return False

    try:
        env_index = argv.index("--env")
    except ValueError:
        return False

    if env_index + 1 >= len(argv):
        return False
    return argv[env_index + 1] in {"prod", "publish"}


def _bootstrap_prod_mode(argv: list[str] | None = None) -> None:
    if argv is None:
        argv = sys.argv
    if _has_prod_target(argv):
        confirm_prod_run(full_prod="--prod" in argv or any(arg == "prod" for arg in argv))
        bootstrap_prod_from_argv(argv, Path(__file__))

_bootstrap_prod_mode(sys.argv)

# Deferred imports: `utils.db`, `llm.factory`, and `utils.log` transitively load clients
# that read `os.environ` (Supabase URL/keys, LLM provider config). Import them only after
# the `--staging` bootstrap above so the right DB target and keys are set.
# noqa: E402 — imports intentionally follow executable env setup; silences ruff/flake8.
from llm.cooldown import DailyQuotaExhaustedError  # noqa: E402
from llm.factory import get_unified_processor  # noqa: E402
from llm.unified_provider import TERMS_MAX_DESC_CHARS, UNIFIED_MAX_DESC_CHARS  # noqa: E402
from utils.db import supabase  # noqa: E402
from utils.job_quality import MIN_POSTING_CHARS, description_text, posting_text  # noqa: E402
from utils.log import scraper_log  # noqa: E402
from utils.posting_language import detect_posting_language, language_requirements  # noqa: E402
from utils.skill_quotes import checked_skills, skill_labels  # noqa: E402
from utils.skill_review import unverified, write_review_file  # noqa: E402

VALID_LANGUAGES = frozenset({"en", "fr", "bilingual"})

TaskType = Literal["all", "summary", "sse", "language", "skills", "terms"]


@dataclass
class ProcessingOptions:
    """Options that control how process_jobs_unified fetches and filters jobs."""
    task: TaskType = "all"
    page_limit: int | None = 100
    job_ids: List[str] = field(default_factory=list)
    dry_run: bool = False
    verbose: bool = False
    since_days: int | None = None
    # Only meaningful when task="language": skips the already-tagged check and
    # re-processes every fetched job regardless of its current language value.
    force_language_reprocess: bool = False
    # Re-extract skills_raw when the existing phrase list is shorter than this.
    # None = only process jobs where skills_raw is NULL (unless force).
    # An empty list [] means "extracted, no skills" and is not re-processed.
    reextract_skills_below: int | None = None
    # Re-extract skills_raw for every fetched job that has a description,
    # ignoring existing phrase lists (used after prompt quality changes).
    force_reextract_skills: bool = False


def _skills_raw_count(job: Dict[str, Any]) -> int:
    return len(skill_labels(job.get("skills_raw")))


def _needs_skills_reextract(job: Dict[str, Any], opts: ProcessingOptions) -> bool:
    """True when this job should get a fresh skills_raw extraction.

    ``skills_raw is None`` (never extracted) needs work. ``[]`` means the LLM
    already decided the posting has no transferable skills — do not re-run
    unless force / reextract-below.
    """
    if not (job.get("description") or "").strip():
        # No posting text: re-extract only to clear skills stored earlier
        # (made up from the title), which then become [].
        return bool(opts.force_reextract_skills and job.get("skills_raw"))
    if opts.force_reextract_skills:
        return True
    raw = job.get("skills_raw")
    if raw is None or not isinstance(raw, list):
        return True
    if opts.reextract_skills_below is not None:
        return _skills_raw_count(job) < opts.reextract_skills_below
    return False


def _needs_processing(job: Dict[str, Any], opts: ProcessingOptions) -> bool:
    """Return True if a job requires processing for the given task."""
    if opts.task == "all":
        return (
            not (job.get("summary") or "").strip()
            # Only include skills_raw extraction in "all" when explicitly requested
            # via --reextract-skills-below or --force-reextract-skills. Without this
            # gate the first "all" run after deploy would silently queue every
            # historical job (skills_raw IS NULL) and blow the daily LLM quota.
            or (
                (opts.reextract_skills_below is not None or opts.force_reextract_skills)
                and _needs_skills_reextract(job, opts)
            )
            or job.get("is_sse") is None
            or job.get("language") not in VALID_LANGUAGES
        )
    if opts.task == "sse":
        return job.get("is_sse") is None
    if opts.task == "skills":
        return _needs_skills_reextract(job, opts)
    if opts.task == "summary":
        return not job.get("summary")
    if opts.task == "language":
        # Not language_required IS NULL: that is every job after the migration,
        # and this task sends each through the full prompt. Fill that column
        # with scripts/backfill_language_required.py (one short call per ~20).
        return opts.force_language_reprocess or job.get("language") not in VALID_LANGUAGES
    if opts.task == "terms":
        # Benefits and qualifications are new columns. A job that already has
        # a summary still needs this pass until both have been written
        # (an empty list counts as written: the posting stated none).
        if job.get("is_sse") is not True:
            return False
        description = (job.get("description") or "").strip()
        if not description:
            return False
        if len(description_text(description)) > TERMS_MAX_DESC_CHARS:
            # Cannot be read whole: leave NULL (unknown) rather than record "none".
            return False
        return job.get("benefits") is None or job.get("qualifications") is None
    raise ValueError(f"Unknown task: {opts.task!r}")


def _fetch_jobs(
    job_ids: List[str] | None,
    since_days: int | None,
    page_limit: int | None,
    before_scraped_at: str | None = None,
) -> List[Dict[str, Any]]:
    """Fetch jobs from the database.

    When job_ids are provided, fetches exactly those jobs (page_limit ignored).
    Otherwise fetches the most-recently-scraped jobs, optionally filtered by
    scraped_at age, up to `page_limit` rows per page. Pass page_limit=None to fetch all
    rows in a single page. Uses cursor-based pagination via before_scraped_at.
    """
    query = supabase.table("jobs").select(
        "id, description, summary, is_sse, sse_details, language, language_required, skills_raw, "
        "benefits, qualifications, scraped_at, "
        "organization, organization_id, job_title, listing_url, location, employment_type, wage, "
        "organizations(is_sse)"
    )

    if job_ids:
        query = query.in_("id", job_ids)
    else:
        if since_days:
            cutoff = datetime.now(timezone.utc) - timedelta(days=since_days)
            query = query.gte("scraped_at", cutoff.isoformat())

        if before_scraped_at:
            query = query.lt("scraped_at", before_scraped_at)

        query = query.order("scraped_at", desc=True)

        if page_limit is not None:
            query = query.limit(page_limit)

    return query.execute().data


def _merge_fallback_notes(dest: list, items) -> None:
    """Append unique {provider, reason} notes onto dest."""
    for item in items or []:
        if isinstance(item, dict) and item not in dest:
            dest.append(item)


def process_jobs_unified(opts: ProcessingOptions | None = None) -> Dict[str, Any]:
    """Process jobs using unified LLM approach.

    Args:
        opts: Processing options. Defaults to ProcessingOptions() if not provided.

    Returns:
        Processing counts and results
    """
    if opts is None:
        opts = ProcessingOptions()

    counts = {
        "processed": 0,
        "updated": {"sse": 0, "summary": 0, "language": 0, "skills_raw": 0},
        # Skills kept but not verified (quote not found), for the review file.
        "unverified_skills": [],
        "skipped": 0,
        "errors": 0,
        "provider_used": None,
        "fallbacks": [],
    }

    print("=" * 70)
    print("UNIFIED POST-PROCESSOR")
    if opts.task == "all":
        print("Task: all (summary + sse + language + skills_raw)")
    else:
        print(f"Task: {opts.task}")
    print(f"Dry run: {opts.dry_run}")
    if opts.reextract_skills_below is not None:
        print(f"Re-extract skills_raw below: {opts.reextract_skills_below} phrases")
    if opts.force_reextract_skills:
        print("Force re-extract skills_raw: yes (all fetched jobs with a description)")
    print("=" * 70)

    task_descriptions = {
        "summary": "Job summarization (1 sentence)",
        "skills": "Skills extraction (raw phrases)",
        "sse": "SSE classification (with Google Search)",
        "language": "Language tagging (en, fr, or bilingual)",
    }

    if opts.task == "all":
        print("✓ Tasks to perform:")
        for t in ["summary", "skills", "sse", "language"]:
            print(f"  - {task_descriptions[t]}")
    else:
        print(f"✓ Task to perform: {task_descriptions.get(opts.task, opts.task)}")
    print()

    try:
        processor = get_unified_processor()
        # The terms pass reads whole postings; other tasks keep the usual cut.
        processor.max_desc_chars = TERMS_MAX_DESC_CHARS if opts.task == "terms" else UNIFIED_MAX_DESC_CHARS
        print("✓ Unified processor initialized")
    except Exception as e:
        scraper_log(f"✗ Failed to initialize unified processor: {e}")
        counts["errors"] += 1
        return counts

    # Fetch and filter jobs (paginated)
    cursor: str | None = None
    page = 0
    all_eligible: list = []

    while True:
        page += 1
        try:
            jobs = _fetch_jobs(
                opts.job_ids or None, opts.since_days, opts.page_limit, before_scraped_at=cursor
            )
        except Exception as e:
            scraper_log(f"✗ Failed to fetch jobs: {e}")
            counts["errors"] += 1
            return counts

        if not jobs:
            if page == 1:
                print("✓ No jobs found.")
            break

        eligible = [job for job in jobs if _needs_processing(job, opts)]
        counts["skipped"] += len(jobs) - len(eligible)
        all_eligible.extend(eligible)
        print(f"✓ Fetched {len(jobs)} jobs (page {page}), {len(eligible)} eligible")

        if opts.page_limit and len(jobs) == opts.page_limit:
            cursor = jobs[-1]["scraped_at"]
        else:
            break

        if opts.job_ids:
            break

    if not all_eligible:
        print("No eligible jobs to process.")
        return counts

    print(f"✓ Total: {len(all_eligible)} eligible across {page} page(s)")

    # Process in batches
    batch_size = 10
    processed_count = 0
    result: dict = {}
    for i in range(0, len(all_eligible), batch_size):
        batch = all_eligible[i:i + batch_size]
        total_batches = (len(all_eligible) + batch_size - 1) // batch_size
        print(f"  Processing batch {i//batch_size + 1}/{total_batches} ({len(batch)} jobs)")

        try:
            result = processor.process_jobs(batch)
        except DailyQuotaExhaustedError as exc:
            # All API backends burned for the day — abort remaining batches.
            # Attach what this call already wrote so catch-up can explain the gap.
            _merge_fallback_notes(counts["fallbacks"], getattr(exc, "fallbacks", None))
            counts["processed"] = processed_count
            exc.partial = {
                "processed": processed_count,
                "errors": counts["errors"],
                "fallbacks": list(counts["fallbacks"]),
                "provider_used": counts["provider_used"],
                "deferred": len(all_eligible) - i,
            }
            # The skills saved before the quota ran out still get their review file.
            _write_skills_review(counts["unverified_skills"])
            raise
        except Exception as e:
            scraper_log(f"✗ Batch processing failed: {e}")
            counts["errors"] += len(batch)
            continue

        if isinstance(result, dict):
            _merge_fallback_notes(counts["fallbacks"], result.get("fallbacks"))
            if result.get("provider"):
                counts["provider_used"] = result.get("provider")

        if result is None:
            scraper_log("✗ Processing failed: processor returned None")
            counts["errors"] += len(batch)
            continue

        if result.get("error"):
            scraper_log(f"✗ Processing failed: {result['error']}")
            counts["errors"] += len(batch)
            continue

        results_list = result.get("results", [])
        if len(results_list) != len(batch):
            scraper_log(
                f"✗ Result count mismatch: expected {len(batch)}, got {len(results_list)}"
            )
            counts["errors"] += len(batch)
            continue

        providers = result.get("providers") or [result.get("provider")] * len(results_list)
        for job, job_result, job_provider in zip(batch, results_list, providers, strict=True):
            if not isinstance(job_result, dict) or not job_result:
                scraper_log(f"✗ Invalid or empty result for job {job['id']}")
                counts["errors"] += 1
                continue

            if not opts.dry_run:
                update_data = _build_update_data(opts.task, job_result, job, job_provider)
                if update_data:
                    try:
                        _try_db_write(job, update_data, supabase)
                        # Match / embedding index is SSE-only (same for web + API sources).
                        if _touches_match_relevant(update_data) and _job_is_sse_for_match(
                            job, update_data
                        ):
                            _enqueue_job_match_recalc(job["id"], supabase)
                        if "summary" in update_data:
                            counts["updated"]["summary"] += 1
                        if "is_sse" in update_data:
                            counts["updated"]["sse"] += 1
                        if "language" in update_data:
                            counts["updated"]["language"] += 1
                        if "skills_raw" in update_data:
                            counts["updated"]["skills_raw"] += 1
                            counts["unverified_skills"].extend(
                                unverified(job, update_data["skills_raw"])
                            )
                        processed_count += 1
                    except Exception as e:
                        scraper_log(f"✗ DB write permanently failed for job {job['id']}: {e}")
                        counts["errors"] += 1
            else:
                processed_count += 1

            if opts.verbose:
                actions = [k for k in ("summary", "language", "skills_raw") if k in job_result]
                if "is_sse" in job_result:
                    actions.append("SSE")
                print(f"  ✓ Processed job {job['id'][:8]}... ({', '.join(actions) or 'no actions'})")

    counts["processed"] = processed_count
    _write_skills_review(counts["unverified_skills"])
    if result and result.get("provider"):
        counts["provider_used"] = result.get("provider")
    if counts["provider_used"]:
        print(f"✓ Processing complete using {counts['provider_used']}")
    else:
        print("✓ Processing complete (no provider results)")

    return counts


def _grounded_mentions(items, description: str, kinds: set[str] | None = None) -> list | None:
    """Keep only items whose quote actually appears in the posting.

    A label without a quote that is in the text is dropped. That is what stops
    a benefit or a degree the model invented from being stored.
    """
    if not isinstance(items, list):
        return None
    haystack = " ".join(str(description).lower().split())
    kept = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        quote = str(item.get("quote") or "").strip()
        folded = " ".join(quote.lower().split())
        # Short quotes ("RRSP", "MBA", "Dental") count, but only as whole
        # words, so "PTO" cannot match inside an unrelated word.
        if not label or not folded:
            continue
        if not re.search(rf"(?<!\w){re.escape(folded)}(?!\w)", haystack):
            continue
        entry = {"label": label, "quote": quote}
        if kinds is not None:
            kind = str(item.get("kind") or "").strip().lower()
            if kind not in kinds:
                continue
            entry["kind"] = kind
        kept.append(entry)
    return kept


def _add_new_credentials(stored, credentials: list) -> list | None:
    """Add credentials to the stored qualifications without removing any.

    Labels are compared ignoring case and spacing, so "Class 5  licence" and
    "class 5 licence" count as one. Returns None when nothing new was found,
    so the column is left alone.
    """

    def key(label) -> str:
        return " ".join(str(label or "").lower().split())

    current = list(stored) if isinstance(stored, list) else []
    seen = {key(q.get("label")) for q in current if isinstance(q, dict)}
    added = []
    for credential in credentials:
        if key(credential["label"]) not in seen:
            seen.add(key(credential["label"]))
            added.append(credential)
    return current + added if added else None


def _write_skills_review(rows: list[dict]) -> None:
    """Write the run's review file of skills whose quote was not found."""
    try:
        review_file = write_review_file(rows)
    except OSError as e:
        # The run's writes are done; a review list that can't be saved is
        # rebuilt from the database (scripts.apply_skill_review --list).
        scraper_log(f"✗ Could not write the skills review file: {e}")
        return
    if review_file:
        print(
            f"⚠ {len(rows)} skills kept but not found in their "
            f"posting: check them in {review_file}"
        )


def _build_update_data(task: TaskType, job_result: dict, job: dict | None = None, provider: str | None = None) -> dict:
    """Build the DB update payload from a single job's LLM result.

    ``job`` is the current persisted job record. When ``task`` is ``"all"``,
    the language field is only written when the stored value is missing or
    differs from the LLM result, preventing accidental overwrites of a
    previously validated tag.

    Job SSE is gated on the linked organization's ``is_sse``: a role cannot
    be SSE unless the employer is. See ``utils.job_sse``.
    """
    from utils.job_sse import (
        annotate_sse_details_flags,
        gated_sse_reasoning,
        job_sse_was_deferred,
        job_sse_was_gated,
        org_is_sse_from_job_row,
        resolve_job_is_sse,
    )

    update_data: dict = {}

    if task in ["all", "summary"] and job_result.get("summary"):
        update_data["summary"] = job_result["summary"]

    description = (job or {}).get("description") or ""
    # The model reads the plain text (tags removed, entities decoded), so its
    # quotes are checked against that, not the stored HTML.
    text = description_text(description)
    text_length = len(text)
    # Gemini receives the whole prompt; the Ollama and Groq fallbacks cut long
    # prompts to fit their context, so their answers may come from part of it.
    full_prompt = provider is None or "gemini" in provider.lower()
    seen_whole = full_prompt and text_length <= (
        TERMS_MAX_DESC_CHARS if task == "terms" else UNIFIED_MAX_DESC_CHARS
    )
    # A posting too long to read whole (or read by a fallback that cuts prompts)
    # leaves both columns for later: benefits are usually near the end.
    # A skills pass writes them too: licences and certifications left skills for
    # qualifications, so a skills re-extraction must not lose them.
    if task in ("all", "terms", "skills") and seen_whole:
        benefits = _grounded_mentions(job_result.get("benefits"), text)
        qualifications = _grounded_mentions(
            job_result.get("qualifications"), text, kinds={"education", "experience", "credential"}
        )
        # None = the model did not return the field: leave the column alone
        # (NULL stays NULL so a later terms pass retries it). An empty list is
        # written only where nothing is stored yet, so a rerun of "all" never
        # erases items an earlier run found.
        for column, items in (("benefits", benefits), ("qualifications", qualifications)):
            if items is None:
                continue
            if items or (job or {}).get(column) is None:
                update_data[column] = items
    elif task in ("all", "skills"):
        # A skills pass always replaces skills_raw, and the prompt moves
        # licences out of it into qualifications. When the model saw only part
        # of the posting, keep the licences it found by adding them to what is
        # stored, so they are not lost from both columns.
        credentials = _grounded_mentions(job_result.get("qualifications"), text, kinds={"credential"})
        merged = _add_new_credentials((job or {}).get("qualifications"), credentials or [])
        if merged is not None:
            update_data["qualifications"] = merged

    # A posting with almost no text of its own (only the board's details
    # block) asks for no skills: whatever the model listed (or left out) was
    # made up from the title.
    thin = job is not None and len(posting_text(description)) < MIN_POSTING_CHARS
    if task in ["all", "skills"] and thin:
        update_data["skills_raw"] = []
    elif task in ["all", "skills"] and "skills_raw" in job_result:
        # Persist intentional empty lists (thin teasers) so we do not re-extract forever.
        # A skill whose quote is not in the posting is kept, flagged unverified,
        # and listed in the run's review file for a person to check.
        raw = job_result["skills_raw"]
        if isinstance(raw, list):
            update_data["skills_raw"] = checked_skills(raw, text)

    if task in ["all", "sse"] and "is_sse" in job_result:
        proposed = job_result["is_sse"]
        if not isinstance(proposed, bool):
            proposed = bool(proposed) if proposed is not None else None
        resolved = resolve_job_is_sse(proposed, org_is_sse_from_job_row(job))
        # Defer writing when the org is not yet assessed and the model said yes —
        # leave is_sse null so catch-up retries after org assessment.
        if not job_sse_was_deferred(proposed, resolved):
            update_data["is_sse"] = resolved
            gated = job_sse_was_gated(proposed, resolved)
            flags = annotate_sse_details_flags(
                list(job_result.get("flags") or []),
                gated=gated,
            )
            if provider:
                flags.append(f"model:{provider}")
            sse_details = {
                "confidence": job_result.get("sse_confidence", 0.0),
                "reasoning": gated_sse_reasoning(
                    job_result.get("sse_details", "Generated by unified processor"),
                    gated=gated,
                ),
                "must_haves_met": job_result.get("must_haves_met", []),
                "nice_to_haves_met": job_result.get("nice_to_haves_met", []),
                "flags": flags,
                "classified_at": datetime.now(timezone.utc).isoformat(),
                "reviewed": False,
            }
            update_data["sse_details"] = json.dumps(sse_details)

    # jobs.language is the language the posting is WRITTEN in, read from the
    # text by code; the model's answer is used only when the text is too short
    # to tell. Single-field runs (summary, sse) leave it alone.
    if task in ("all", "language", "skills", "terms"):
        written = detect_posting_language(text)
        if written is None and task in ("all", "language"):
            model_language = job_result.get("language")
            written = model_language if model_language in ("en", "fr") else None
        if written is not None and written != (job or {}).get("language"):
            update_data["language"] = written

    # jobs.language_required: the languages the job asks for, each with the
    # posting's words. A whole read writes its answer, [] included. A partial
    # read (the language line may be in the part not read) only fills an empty
    # column with requirements it found, never "none stated".
    if task in ("all", "language", "skills", "terms"):
        required = language_requirements(job_result.get("language_required"), text)
        if required is not None and (
            seen_whole or (required and (job or {}).get("language_required") is None)
        ):
            update_data["language_required"] = required

    return update_data


_MATCH_RELEVANT_KEYS = frozenset({
    "skills",
    "work_type",
    "lat",
    "lng",
    "municipality",
    "province",
    "geocode_accuracy_type",
    # Enqueue when SSE flips even before DB trigger watches is_sse.
    "is_sse",
})


def _touches_match_relevant(update_data: dict) -> bool:
    """Return True if the update payload contains a field that affects scoring."""
    return any(k in _MATCH_RELEVANT_KEYS for k in update_data)


def _job_is_sse_for_match(job: dict | None, update_data: dict) -> bool:
    """Match recalc / vector index is only for SSE jobs.

    Prefer the value about to be written; fall back to the persisted row.
    """
    if "is_sse" in update_data:
        return update_data.get("is_sse") is True
    return bool(job) and job.get("is_sse") is True


def is_transient_db_error(e: Exception) -> bool:
    """Return True if the DB error is transient and should be retried."""
    code = getattr(e, "code", None)
    if code:
        code_str = str(code)
        # Postgres transient codes (53xxx, 08xxx) or specific PostgREST gateway errors
        if code_str.startswith("53") or code_str.startswith("08"):
            return True
        # 57014 = statement_timeout: often transient when a trigger/adjacent work
        # takes too long under load; retry the row mutation so a slow recalc does
        # not permanently lose scraper writes.
        if code_str in {"57014", "40P01", "502", "503", "504"}:
            return True

    err_name = type(e).__name__
    if err_name in ("TimeoutError", "ConnectionError", "ReadTimeout"):
        return True
    return False

@retry(
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=2),
    retry=retry_if_exception(is_transient_db_error)
)
def _try_db_write(job: dict, update_data: dict, db_client) -> None:
    """Attempt a single DB write, automatically retrying on transient failures.

    Raises an exception if it permanently fails after retries.
    """
    # An empty benefits/qualifications list means "the posting names none". It
    # only fills a column that is still NULL in the database, so it can never
    # replace items another run wrote after this job was fetched.
    empty_terms = [c for c in ("benefits", "qualifications") if update_data.get(c) == []]
    rest = {k: v for k, v in update_data.items() if k not in empty_terms}
    try:
        if rest:
            db_client.table("jobs").update(rest).eq("id", job["id"]).execute()
        for column in empty_terms:
            db_client.table("jobs").update({column: []}).eq("id", job["id"]).is_(column, "null").execute()
    except Exception as db_err:
        code = getattr(db_err, "code", None)
        pg_code = f" [PG:{code}]" if code else ""
        scraper_log(f"✗ DB write attempt failed for job {job['id']}{pg_code}: {db_err}")
        raise


def _enqueue_job_match_recalc(job_id: str, db_client) -> None:
    """Enqueue async match recalculation.

    The trigger also does this on score-relevant UPDATEs, but having the scraper
    enqueue explicitly keeps correctness on older DBs before the migration lands
    and makes the scraper the clear owner of the workflow.
    """
    try:
        db_client.rpc("enqueue_job_match_recalc", {"p_job_id": job_id}).execute()
    except Exception as e:
        scraper_log(
            f"  ! Could not enqueue job match recalc for {job_id[:8]} (non-fatal, "
            f"trigger/cron will back-fill): {e}"
        )


def main():
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Unified post-processor for jobs")
    parser.add_argument("--task", choices=["sse", "summary", "language", "skills", "terms", "all"],
                       default="all", help="What to process. terms = benefits and education/experience requirements only.")
    parser.add_argument("--since-days", type=int, help="Process jobs created since N days ago")
    parser.add_argument("--force-language-reprocess", action="store_true",
                        help="Force re-processing of language tags even if already present and valid.")
    parser.add_argument("--page-limit", "--limit", dest="page_limit", type=int, default=100,
                        help="Rows per page (default: 100). Supports legacy --limit. "
                             "Paginates automatically to process all eligible jobs.")
    parser.add_argument("--job-id", nargs="+", help="Specific job IDs to process")
    parser.add_argument("--dry-run", action="store_true", help="Don't save to database")
    parser.add_argument(
        "--env",
        choices=["local", "staging", "prod", "publish"],
        default="local",
        help="Target environment (default: local)",
    )
    parser.add_argument(
        "--staging",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--prod",
        action="store_true",
        help="Target the production database (requires confirmation)",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Target the production database using local LLMs/embeddings",
    )
    parser.add_argument("--verbose", action="store_true", help="Detailed logging")
    parser.add_argument(
        "--reextract-skills-below",
        type=int,
        default=None,
        metavar="N",
        help="Also re-extract skills_raw for jobs that already have fewer than N phrases",
    )
    parser.add_argument(
        "--force-reextract-skills",
        action="store_true",
        help="Re-extract skills_raw for every fetched job with a description (ignore existing phrases)",
    )

    args = parser.parse_args()

    # Process jobs
    try:
        result = process_jobs_unified(ProcessingOptions(
            task=args.task,
            page_limit=args.page_limit,
            job_ids=args.job_id or [],
            dry_run=args.dry_run,
            verbose=args.verbose,
            since_days=args.since_days,
            force_language_reprocess=args.force_language_reprocess,
            reextract_skills_below=args.reextract_skills_below,
            force_reextract_skills=args.force_reextract_skills,
        ))
    except DailyQuotaExhaustedError as e:
        print(
            f"\nAborted: all LLM backends exhausted daily/free-tier quota (429): {e}\n"
            "Swap GEMINI_API_KEY / GROQ_API_KEY or enable billing, then re-run — "
            "already-done jobs are skipped."
        )
        sys.exit(2)

    # Print summary
    print("\n" + "=" * 70)
    print("UNIFIED PROCESSING SUMMARY")
    print("=" * 70)
    print(f"Processed: {result['processed']}")
    print(f"Skipped: {result['skipped']}")
    print(f"Provider used: {result['provider_used']}")
    if result.get("fallbacks"):
        from llm.cooldown import format_fallback_chain

        print(
            "Fallback: "
            + format_fallback_chain(result["fallbacks"], result.get("provider_used"))
        )

    if result['updated'].get('summary', 0) > 0:
        print(f"Summaries updated: {result['updated']['summary']}")
    if result['updated'].get('sse', 0) > 0:
        print(f"SSE classifications updated: {result['updated']['sse']}")
    if result['updated'].get('language', 0) > 0:
        print(f"Language tags updated: {result['updated']['language']}")
    if result['updated'].get('skills_raw', 0) > 0:
        print(f"Raw skills extracted: {result['updated']['skills_raw']}")

    print(f"Errors: {result['errors']}")

    if result['errors'] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
