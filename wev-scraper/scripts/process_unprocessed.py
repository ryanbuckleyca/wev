#!/usr/bin/env python3
"""Process all unprocessed orgs and jobs in prod DB."""
import argparse
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
SCRAPER_DIR = SCRIPT_DIR.parent if SCRIPT_DIR.name == "scripts" else SCRIPT_DIR
REPO_ROOT = SCRAPER_DIR.parent
sys.path.insert(0, str(SCRAPER_DIR))

# ── Load dotenv files FIRST so they can't override mandatory prod settings ──
for env_file in [REPO_ROOT / ".env", REPO_ROOT / ".env.production"]:
    if env_file.exists():
        load_dotenv(env_file, override=True)

# ── Env setup: target PROD DB with confirmation bypass (set AFTER dotenv) ──
os.environ["USE_PROD_DB"] = "1"
os.environ["PROD_CONFIRMED"] = "1"
os.environ["CONFIRM_PROD_RUN"] = "YES"
os.environ["ENV_MODE"] = "prod"

from settings import get_supabase_settings  # noqa: E402
from utils.catch_up import (  # noqa: E402
    SKIP_REASON_EXCEPTION,
    VALID_LANGUAGES,
    _park_org,
    find_missing_org_fields,
    find_unprocessed_jobs,
    is_non_sse_org,
    job_catch_up_lines,
    job_needs_skills,
    maintain_organization_duplicates,
    org_batch_limit,
    persist_org_assessment_outcome,
    review_parked_organizations,
)
from utils.catch_up import (  # noqa: E402
    process_unprocessed_jobs as run_unprocessed_jobs,
)
from utils.db import supabase  # noqa: E402
from utils.log import scraper_log as _log  # noqa: E402

config = get_supabase_settings()
_log(f"DB URL: {config.url}")


def fetch_unprocessed_jobs():
    """Fetch all jobs that lack summary/sse/language/skills OR organization_id."""
    _log("Fetching jobs from DB...")
    all_jobs = []
    page = 0
    page_size = 1000

    while True:
        resp = (
            supabase.table("jobs")
            .select(
                "id, listing_url, summary, is_sse, language, "
                "organization_id, skills, skills_raw, description, job_title, organization, "
                "municipality, province, location, scraped_at"
            )
            .order("scraped_at", desc=False)
            .range(page * page_size, (page + 1) * page_size - 1)
            .execute()
        )

        batch = resp.data or []
        all_jobs.extend(batch)

        if len(batch) < page_size:
            break

        page += 1

    unprocessed = []

    for j in all_jobs:
        needs = []

        if not (j.get("summary") or "").strip():
            needs.append("summary")


        if j.get("is_sse") is None:
            needs.append("sse")

        if j.get("language") not in VALID_LANGUAGES:
            needs.append("language")

        # None = never extracted. [] = extracted empty (done). Non-empty phrases
        # with skills is None still need ESCO tagging; skills == [] means
        # tagged with zero ESCO hits (durable — do not re-queue).
        if job_needs_skills(j):
            needs.append("skills")

        if j.get("organization_id") is None:
            needs.append("organization_id")

        if needs:
            unprocessed.append((j, needs))

    return all_jobs, unprocessed


def fetch_unprocessed_orgs(include_parked=False):
    """Fetch orgs missing sector_id/governance_subtype/descriptions/language/values_list.

    Parked orgs (assessment_skip_reason set) are excluded unless *include_parked*,
    so a plain run never re-spends credits on rows a previous attempt gave up on.
    """
    _log("Fetching organizations from DB...")
    all_orgs = []
    page = 0
    page_size = 1000

    while True:
        try:
            resp = (
                supabase.table("organizations")
                .select("*")
                .order("id")
                .range(page * page_size, (page + 1) * page_size - 1)
                .execute()
            )
        except Exception as e:
            msg = str(e).lower()
            expected_failure = any(
                marker in msg
                for marker in ("column", "does not exist", "42703", "undefined")
            )

            if not expected_failure:
                raise

            resp = (
                supabase.table("organizations")
                .select(
                    "id,name,sector_id,governance_subtype,description,description_en,"
                    "description_fr,website,location,is_sse,sse_rating,"
                    "mission_statement,values_list,values_rated,language,"
                    "municipality,province,lat,lng,geocode_accuracy_type,created_at,"
                    "updated_at,assessment_skip_reason"
                )
                .order("id")
                .range(page * page_size, (page + 1) * page_size - 1)
                .execute()
            )

        batch = resp.data or []
        all_orgs.extend(batch)

        if len(batch) < page_size:
            break

        page += 1

    unprocessed = []
    parked = 0

    for o in all_orgs:
        # Non-SSE first: they are never reassessed, parked or not, so they are
        # not counted as parked rows that --include-parked would bring back.
        if is_non_sse_org(o):
            continue
        if not include_parked and o.get("assessment_skip_reason") is not None:
            parked += 1
            continue

        needs = _missing_org_fields(o)

        if needs:
            unprocessed.append((o, needs))

    if parked:
        _log(
            f"Skipping {parked} parked org(s) awaiting review "
            "(use --include-parked to reassess them)"
        )

    return all_orgs, unprocessed


def process_unprocessed_jobs(unprocessed, skip_esco=False):
    """Run catch-up job processing: org links, unified LLM fields, then ESCO."""
    if not unprocessed:
        _log("No unprocessed jobs — skipping job post-processing.")
        from utils.catch_up import JobCatchUpResult

        return JobCatchUpResult()

    return run_unprocessed_jobs(unprocessed, skip_esco=skip_esco)


def _missing_org_fields(org):
    """Return the required organization fields that are still missing.

    Delegates to catch_up so this script and the scraper cannot disagree about
    what "complete" means.
    """
    return find_missing_org_fields(org)


def process_unprocessed_orgs(unprocessed):
    """Re-assess incomplete organizations using OrganizationAssessor."""
    if not unprocessed:
        _log("No unprocessed organizations — skipping org assessment.")
        return 0, 0

    _log(f"Assessing {len(unprocessed)} organizations...")

    from llm.tavily_grounding import is_tavily_available
    from utils.organization_assessment import OrganizationAssessor

    if not is_tavily_available():
        _log(
            "⚠️  Tavily not available — org quality will be degraded "
            "but continuing anyway"
        )

    assessor = OrganizationAssessor()

    assessed = 0
    updated = 0
    completed = 0
    parked = 0
    errors = 0

    for i, (org, _initial_needs) in enumerate(unprocessed, 1):
        name = org.get("name") or "(unnamed)"
        municipality = org.get("municipality")
        province = org.get("province")
        website = org.get("website")

        try:
            existing_description = (
                org.get("description_en") or org.get("description")
            )

            outcome = assessor.assess_with_outcome(
                raw_name=name,
                municipality=municipality,
                province=province,
                job_title="",
                description="",
                known_website=website,
                existing_description=existing_description,
            )

            assessed += 1

            write = persist_org_assessment_outcome(org, outcome)
            filtered = write.filtered
            reason = write.reason

            if not write.applied:
                errors += 1
                _log(f"  ⚠️  Org [{name}] skipped: row changed since read")
                continue

            if filtered:
                updated += 1

            if reason is None:
                completed += 1
            else:
                parked += 1

                if outcome.result is None:
                    errors += 1

                missing = _missing_org_fields(org)

                _log(
                    f"  ⏸  Org [{name}] parked ({reason}) — "
                    f"still missing: {', '.join(missing) or 'nothing'}"
                )

        except Exception as e:
            missing = _missing_org_fields(org)

            _log(
                f"  Org [{name}] error: {e} — "
                f"missing: {', '.join(missing)}"
            )

            errors += 1
            parked += 1

            _park_org(org, SKIP_REASON_EXCEPTION)

        if i % 50 == 0 or i == 1:
            _log(
                f"  Orgs: {i}/{len(unprocessed)} | "
                f"assessed={assessed} | "
                f"updated={updated} | "
                f"completed={completed} | "
                f"parked={parked} | "
                f"errors={errors}"
            )

        # Gentle pace so Gemini free tier doesn't 429/503 us into a long cooldown.
        try:
            delay_s = float(
                os.environ.get("ORG_ASSESS_DELAY_SECONDS", "2.5")
            )
        except ValueError:
            delay_s = 2.5

        if delay_s > 0:
            time.sleep(delay_s)

    still_incomplete = len(unprocessed) - completed

    _log(
        f"Org assessment done: "
        f"assessed={assessed}, "
        f"updated={updated}, "
        f"completed={completed}, "
        f"parked={parked}, "
        f"still_incomplete={still_incomplete}, "
        f"errors={errors}"
    )

    if parked:
        _log(
            f"{parked} org(s) parked for review — see the Needs review filter "
            "on the admin organizations page."
        )

    return completed, errors


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Process unprocessed orgs and jobs in the prod DB.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=(
            "Max organizations to assess. Defaults to CATCH_UP_ORG_LIMIT "
            f"(currently {org_batch_limit()}). Use 0 for unlimited."
        ),
    )
    parser.add_argument(
        "--include-parked",
        action="store_true",
        help=(
            "Also reassess organizations parked with an assessment_skip_reason. "
            "This spends credits on rows a previous attempt gave up on."
        ),
    )
    parser.add_argument(
        "--review-only",
        action="store_true",
        help=(
            "Only the manual review at the end of catch-up: exact duplicate "
            "organizations, then each parked organization with the job posting "
            "it came from. Skips the batch organization and job passes; "
            "choosing retry or correct-place on a parked org can still assess "
            "that one organization and call the model. Organizations parked "
            "because the AI service failed are first assessed once more by "
            "themselves (at most CATCH_UP_ORG_LIMIT)."
        ),
    )
    return parser.parse_args(argv)


def _run_manual_review() -> None:
    """Exact-duplicate merges, then parked organizations with their source postings."""
    review_lines = ["Manual review"]
    try:
        review_lines.extend(maintain_organization_duplicates(interactive=sys.stdin.isatty()))
    except Exception as exc:
        _log(f"Organization duplicate check failed: {exc}")
    review_failed = False
    try:
        review_lines.extend(
            review_parked_organizations(interactive=sys.stdin.isatty())
        )
    except Exception as exc:
        review_failed = True
        review_lines.append(
            f"Could not list parked organizations ({exc}). They are still "
            "listed; run the review again."
        )
    if len(review_lines) == 1 and not review_failed:
        review_lines.append("Manual review: nothing waiting.")
    for line in review_lines:
        _log(line)


def main(argv=None):
    args = _parse_args(argv)
    if args.review_only:
        _log("=" * 70)
        _log("MANUAL REVIEW ONLY (PROD)")
        _log("=" * 70)
        _run_manual_review()
        return

    limit = org_batch_limit() if args.limit is None else args.limit

    _log("=" * 70)
    _log("PROCESSING UNPROCESSED ORGS + JOBS (PROD)")
    _log("=" * 70)

    _, unprocessed_jobs = fetch_unprocessed_jobs()
    _, unprocessed_orgs = fetch_unprocessed_orgs(include_parked=args.include_parked)

    if limit > 0 and len(unprocessed_orgs) > limit:
        _log(
            f"Limiting to first {limit} of {len(unprocessed_orgs)} eligible orgs "
            "(--limit 0 for unlimited)."
        )
        unprocessed_orgs = unprocessed_orgs[:limit]

    _log(
        f"Found {len(unprocessed_jobs)} unprocessed jobs, "
        f"{len(unprocessed_orgs)} orgs to assess."
    )

    if not unprocessed_jobs and not unprocessed_orgs:
        _log("✅ Nothing to process.")
        return

    # ── Process ORGS first (so jobs can resolve organization_id links) ────────
    org_ok, org_err = 0, 0

    if unprocessed_orgs:
        t0 = time.time()
        org_ok, org_err = process_unprocessed_orgs(unprocessed_orgs)

        _log(
            f"ORGS: {org_ok} completed, {org_err} errors  "
            f"({time.time() - t0:.1f}s)"
        )

    # ── Exact duplicate orgs, then pairs that still need a person ──────────
    _run_manual_review()

    # ── Process JOBS ─────────────────────────────────────────────────────────
    job_lines: list[str] = []

    if unprocessed_jobs:
        t0 = time.time()
        job_result = process_unprocessed_jobs(unprocessed_jobs)
        original_ids = {job["id"] for job, _needs in unprocessed_jobs}
        remaining = [
            (job, needs)
            for job, needs in find_unprocessed_jobs()
            if job["id"] in original_ids
        ]
        name_reviews: list[str] = []
        if job_result.unresolved_org_names:
            try:
                from scripts.merge_duplicate_organizations import review_lines_for_names

                name_reviews = review_lines_for_names(job_result.unresolved_org_names)
            except Exception as exc:
                _log(f"  Could not list near-duplicate organization names: {exc}")
        job_lines = job_catch_up_lines(
            len(unprocessed_jobs), job_result, remaining, name_reviews
        )
        job_lines[0] += f" ({time.time() - t0:.1f}s)"
        for line in job_lines:
            _log(line)

    _log("\n" + "=" * 70)
    _log("FINAL SUMMARY")
    _log("=" * 70)

    _log(
        f"Organizations: "
        f"{org_ok}/{len(unprocessed_orgs)} completed  "
        f"({org_err} errors)"
    )

    if job_lines:
        for line in job_lines:
            _log(line)
    else:
        _log("Jobs: 0 unprocessed")

    _log("=" * 70)


if __name__ == "__main__":
    main()
