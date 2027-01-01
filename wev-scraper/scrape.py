import os
import signal
import subprocess
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Set

from settings import ensure_env_loaded, load_env_file
from utils.prod_env import (
    refuse_prod,
    resolve_staging_env_path,
)

# Ensure CI sees output immediately
if hasattr(sys.stdout, "reconfigure"):
    import io
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)

# Note: Import database and scraper classes AFTER environment might have been modified by CLI args
from scrapers.headcount import HeadcountLabsScraper
from scrapers.registry import (
    EXPLICIT_ONLY_SOURCE_SLUGS,
    get_scraper_class,
    is_explicit_only_source,
    source_canonical_slug,
    source_matches_slug,
)
from utils.db import fetch_all_rows, get_supabase_url, log_scrape_run, save_job, supabase
from utils.env import is_truthy_env
from utils.human_check import HumanCheckBrowser
from utils.job_quality import (
    HOLD_BEHIND_HUMAN_CHECK,
    HOLD_CUT_OFF_POSTING,
    HOLD_NOT_SHOWN_OPEN_TO_CANADA,
    HOLD_THIN_POSTING,
    HOLD_US_WORK_AUTHORIZATION,
    review_hold_reason,
)
from utils.log import scraper_log as _log
from utils.org_values import person_reads_checks
from utils.url import add_url_dedup_variants, listings_base_for_log, normalize_listing_url

os.environ['PLAYWRIGHT_SYNC_MODE'] = '1'

# Constants for reporting
# What a person needs to know about each held posting.
_HOLD_EXPLAINED = {
    HOLD_THIN_POSTING: (
        "Too little posting text to use (an empty page, a file name, or only the "
        "board's details block). It may be in an attached file, or missing."
    ),
    HOLD_CUT_OFF_POSTING: (
        "The board shows only the opening lines, and the full posting was not found."
    ),
    HOLD_BEHIND_HUMAN_CHECK: (
        "The board shows only the opening lines, and the full posting's site asks for a "
        "human check that was not completed. Scrape with --vpn in a terminal to complete it."
    ),
    HOLD_NOT_SHOWN_OPEN_TO_CANADA: (
        "The full posting does not show the job is open to people in Canada."
    ),
    HOLD_US_WORK_AUTHORIZATION: "Applicants need the right to work in the United States.",
}

COMPARE_FIELDS = ["job_title", "organization", "location", "wage", "employment_type", "date_posted"]


def list_sources() -> None:
    """List sources from the active Supabase project (respects --staging)."""
    _log(f"Listing sources from {get_supabase_url()}")
    response = supabase.table("sources").select("name,slug").order("slug").execute()
    if not response.data:
        print("No sources found.")
        return
    print("Available source slugs:")
    for s in response.data:
        slug = s.get("slug")
        name = s.get("name", "Unknown Source")
        opt_in = " [explicit --source only]" if is_explicit_only_source(s) else ""
        if slug:
            print(f"  - {slug} ({name}){opt_in}")
        else:
            print(f"  - <missing slug> ({name}){opt_in}")
    explicit = ", ".join(sorted(EXPLICIT_ONLY_SOURCE_SLUGS))
    print(
        f"\nAPI sources skipped unless named: {explicit}\n"
        "One API:  npm run scrape:local -- --source serpapi\n"
        "All APIs: npm run scrape:local -- --apis"
    )


# Cost-waterfall order when running all opt-in APIs via --apis.
API_SOURCE_RUN_ORDER: tuple[str, ...] = (
    "headcount",
    "serpapi",
    "apify",
    "thejobsapi",
    "theirstack",
)


@dataclass
class ScraperResults:
    """Aggregated results of a scraping session."""
    summary: List[Dict[str, Any]] = field(default_factory=list)
    all_job_ids: List[str] = field(default_factory=list)
    is_dry_run: bool = False
    is_compare_only: bool = False
    catch_up: Dict[str, int] = field(default_factory=dict)


class ScraperOrchestrator:
    """Manages the lifecycle of a scraping session."""

    def __init__(
        self,
        dry_run: bool = False,
        compare_only: bool = False,
        source_slug: str | None = None,
        *,
        api_sources: bool = False,
    ):
        """Configure a scrape run (dry-run / compare / single source / ``--apis``)."""
        self.dry_run = dry_run
        self.compare_only = compare_only
        self.source_slug = source_slug.strip() if source_slug else None
        self.api_sources = api_sources
        self.results = ScraperResults(is_dry_run=dry_run, is_compare_only=compare_only)
        self.existing_urls: Set[str] = set()
        self.source_attempts: Dict[str, int] = {}
        self.human_check = HumanCheckBrowser()
        self.post_scrape_errors = 0
        self.resolver = None  # Initialized in run() to ensure env is loaded first

    def had_failures(self) -> bool:
        """True when any source scrape or post-scrape step failed.

        Fetch warnings (partial pagination / truncated APIs) count as failures
        even when earlier pages still saved jobs.
        """
        if self.post_scrape_errors > 0:
            return True
        if self.results.catch_up.get("orgs_errors", 0) > 0:
            return True
        if self.results.catch_up.get("jobs_errors", 0) > 0:
            return True
        return any(
            ("error" in entry) or bool(entry.get("warnings"))
            for entry in self.results.summary
        )

    def run(self):
        """Execute the full scraping lifecycle."""
        try:
            # Propagate compare_only to API scrapers even when invoked without CLI
            # (they read COMPARE_ONLY rather than orchestrator state).
            if self.compare_only:
                os.environ["COMPARE_ONLY"] = "1"

            self._log_environment_status()

            # 1. Setup
            sources = self._fetch_sources()
            self.existing_urls = self._fetch_existing_job_urls()
            from utils.organization_resolver import create_resolver
            self.resolver = create_resolver()

            # 2. Main Loop
            queue = sources.copy()
            try:
                while queue:
                    source = queue.pop(0)
                    retry_requested = self._process_single_source(source)
                    if retry_requested:
                        queue.append(source)
                        _log(f"🔄 Re-queued {source.get('name')} to the end.")
            finally:
                self.human_check.close()

            # 3. Post-Processing (new jobs from this run)
            if self.results.all_job_ids:
                self._run_post_scrape_tasks()

            # 4. Catch up on any unprocessed orgs/jobs left in the backlog
            if not self.dry_run:
                self._run_catch_up()
            else:
                _log("DRY RUN — skipping unprocessed catch-up (no DB writes).")

            # 5. Reporting
            self._print_final_summary()

        except Exception as e:
            self._handle_fatal_error(e)

    def _run_catch_up(self):
        """Find and process any previously-unprocessed orgs/jobs."""
        _log("\n" + "-" * 40)
        _log("CATCH-UP PASS: processing unprocessed orgs/jobs after scraping")
        _log("-" * 40)

        from utils.catch_up import catch_up_unprocessed
        try:
            report = catch_up_unprocessed()
        except Exception as e:
            _log(f"❌ Catch-up pass failed (non-fatal): {e}")
            traceback.print_exc()
            self.results.catch_up = {
                "orgs_total": 0, "orgs_processed": 0, "orgs_parked": 0, "orgs_errors": 0,
                "jobs_total": 0, "jobs_processed": 0, "jobs_errors": 1,
            }
            _log("Continuing to main scraping work despite catch-up failure.")
            return

        self.results.catch_up = report

        if report["orgs_total"] or report["jobs_total"]:
            _log("Catch-up pass complete.")
        else:
            _log("Nothing to catch up on.")

    def _log_environment_status(self):
        _log("--- Environment Status ---")
        self._log_feature_status("SHOULD_OVERRIDE_EXISTING", "Overriding existing entries")
        self._log_tagging_status("SHOULD_TAG_SKILLS", "Skills tagging", "SHOULD_RE_TAG_SKILLS")
        if self.dry_run:
            mode = " (COMPARE ONLY)" if self.compare_only else ""
            _log(f"MODE: DRY RUN{mode}")

    def _log_feature_status(self, env_var: str, label: str):
        status = "enabled" if is_truthy_env(env_var) else "disabled"
        _log(f"{label}: {status}")

    def _log_tagging_status(self, env_var: str, label: str, retag_env_var: str):
        if is_truthy_env(env_var):
            suffix = ", retagging existing" if is_truthy_env(retag_env_var) else ""
            _log(f"{label}: enabled{suffix}")
        else:
            _log(f"{label}: disabled")

    def _fetch_sources(self) -> List[Dict[str, Any]]:
        _log("Fetching sources from Supabase...")
        response = supabase.table("sources").select("*").execute()
        if not response.data:
            raise RuntimeError(f"Could not fetch sources: {response}")
        sources = response.data
        if self.source_slug and self.api_sources:
            raise RuntimeError("Use either --source <slug> or --apis, not both.")
        if self.source_slug:
            sources = [
                s for s in sources if source_matches_slug(s, self.source_slug)
            ]
            if not sources:
                raise RuntimeError(
                    f"No source found with slug '{self.source_slug}'. "
                    "Use npm run scrape:list-sources to see available slugs."
                )
            if len(sources) > 1:
                slugs = ", ".join(s.get("slug", "?") for s in sources)
                raise RuntimeError(
                    f"Multiple sources match slug '{self.source_slug}': {slugs}"
                )
        elif self.api_sources:
            # Opt-in paid APIs only, in cost-waterfall order.
            # Stable sort keeps duplicate / null-slug rows; legacy ``jobbank``
            # ranks with canonical ``apify`` via source_canonical_slug.
            order_index = {slug: i for i, slug in enumerate(API_SOURCE_RUN_ORDER)}
            fallback = len(API_SOURCE_RUN_ORDER)

            def _api_run_sort_key(source: Dict[str, Any]) -> tuple:
                canon = source_canonical_slug(source) or ""
                return (
                    order_index.get(canon, fallback),
                    canon,
                    source.get("slug") or "",
                    str(source.get("id") or ""),
                )

            sources = sorted(
                (s for s in sources if is_explicit_only_source(s)),
                key=_api_run_sort_key,
            )
            if not sources:
                raise RuntimeError(
                    "No API sources found in the database. "
                    f"Expected slugs: {', '.join(API_SOURCE_RUN_ORDER)}"
                )
            _log(
                "Running API sources only: "
                + ", ".join(s.get("slug") or "?" for s in sources)
            )
        else:
            # Default scrape = niche/web boards only. Paid API sources
            # (headcount, serpapi, apify, thejobsapi, theirstack) need
            # --source or --apis.
            skipped = [s for s in sources if is_explicit_only_source(s)]
            sources = [s for s in sources if not is_explicit_only_source(s)]
            if skipped:
                names = ", ".join(
                    sorted({(s.get("slug") or s.get("name") or "?") for s in skipped})
                )
                _log(
                    f"Skipping {len(skipped)} API source(s) unless --source/--apis: {names}"
                )
        sources = self._filter_unconfigured_sources(sources)
        _log(f"Found {len(sources)} source(s).")
        return sources

    def _filter_unconfigured_sources(
        self, sources: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Drop sources that cannot run with the current env (e.g. Headcount sans key)."""
        kept: List[Dict[str, Any]] = []
        for source in sources:
            if source_canonical_slug(source) != "headcount":
                kept.append(source)
                continue
            if HeadcountLabsScraper.is_configured():
                kept.append(source)
                continue
            if self.source_slug:
                raise RuntimeError(
                    "Headcount Labs requires HEADCOUNTLABS_API_KEY "
                    "(or HEADCOUNTLABS_SAMPLE_PATH for offline samples)."
                )
            _log(
                "Skipping Headcount Labs: HEADCOUNTLABS_API_KEY not set "
                "(set key or HEADCOUNTLABS_SAMPLE_PATH to enable)."
            )
        return kept

    def _fetch_existing_job_urls(self) -> Set[str]:
        _log("Fetching existing jobs for duplicate checking...")
        urls: Set[str] = set()
        try:
            rows = fetch_all_rows("jobs", "listing_url")
            for job in rows:
                add_url_dedup_variants(job.get("listing_url"), urls)
            _log(f"Found {len(urls)} existing URLs in database.")
        except Exception as e:
            _log(f"Warning: Error fetching existing jobs: {e}")
        # Older links of jobs we have (the row moved to a newer link or board):
        # known too, so their pages aren't fetched again.
        try:
            for sighting in fetch_all_rows("job_sightings", "listing_url"):
                add_url_dedup_variants(sighting.get("listing_url"), urls)
        except Exception as e:
            _log(f"Warning: Error fetching job_sightings links: {e}")
        return urls

    _TRANSIENT_ERROR_SIGNALS = (
        "err_connection_closed",
        "err_timed_out",
        "err_connection_reset",
        "err_connection_refused",
        "err_name_not_resolved",
        "net::err_",
        "timeout",
        "connection reset",
        "connection closed",
        "read timeout",
        "ssl",
        "eof occurred",
    )

    @classmethod
    def _is_transient_error(cls, e: Exception) -> bool:
        msg = str(e).lower()
        # Never retry explicit blocks — they'll just fail again
        if "403" in msg or "forbidden" in msg or "ip blocked" in msg:
            return False
        return any(signal in msg for signal in cls._TRANSIENT_ERROR_SIGNALS)

    def _process_single_source(self, source: Dict[str, Any], max_source_retries: int = 2) -> bool:
        source_name = source.get("name", "Unknown Source")
        scraper_class = get_scraper_class(source)

        if not scraper_class:
            _log(f"Skipping {source_name}: No scraper implementation registered.")
            return False

        source_id = source["id"]
        attempt = self.source_attempts.get(source_id, 0) + 1
        self.source_attempts[source_id] = attempt

        _log(f"\n{'#' * 30}\n# {source_name} (Attempt {attempt}/{max_source_retries + 1})\n{'#' * 30}")

        scraper = None
        try:
            scraper = scraper_class(source)
            scraper.existing_urls = self.existing_urls

            with person_reads_checks(self.human_check.read):
                try:
                    jobs = scraper.fetch_jobs()
                except Exception:
                    if not getattr(scraper, "needs_visible_browser", False):
                        raise
                    _log(f"🧑 {source_name} shows a human check. Reading it again in a visible browser.")
                    self._cleanup_scraper(scraper)
                    already_read = scraper.jobs
                    scraper = scraper_class(source)
                    scraper.force_headed_on_vpn = True
                    # Kept even if the person skips the check, and not opened again.
                    scraper.jobs = already_read
                    scraper.existing_urls = self.existing_urls | {job["listing_url"] for job in already_read}
                    try:
                        jobs = scraper.fetch_jobs()
                    except Exception as e:
                        if not scraper.jobs:
                            raise
                        # E.g. Enter pressed while the check was still showing.
                        jobs = scraper.jobs
                        stopped = f"Stopped early, keeping {len(jobs)} job(s) already read: {e}"
                        _log(f"⚠️  {source_name}: {stopped}")
                        scraper.fetch_warnings = [*(getattr(scraper, "fetch_warnings", None) or []), stopped]
            _log(
                f"Found {len(jobs)} jobs on "
                f"{listings_base_for_log(source.get('url'))}"
            )

            source_summary = self._save_or_compare_jobs(jobs, source)
            warnings = list(getattr(scraper, "fetch_warnings", None) or [])
            from utils.job_quality import quality_warning_for_batch
            quality_warning = quality_warning_for_batch(jobs)
            if quality_warning:
                _log(f"  ⚠️  {quality_warning}")
                warnings.append(quality_warning)
            if warnings:
                source_summary["warnings"] = warnings
            self.results.summary.append(source_summary)

            if "job_ids" in source_summary:
                self.results.all_job_ids.extend(source_summary["job_ids"])

            return False  # success — no retry needed

        except Exception as e:
            is_last_attempt = attempt > max_source_retries
            if not is_last_attempt and self._is_transient_error(e):
                _log(f"⚠️  Transient error on {source_name}: {e}")
                return True  # request re-queue
            self._handle_source_error(e, scraper, source_name)
            return False
        finally:
            self._cleanup_scraper(scraper)

    def _save_or_compare_jobs(self, jobs: List[Dict[str, Any]], source: Dict[str, Any]) -> Dict[str, Any]:
        if self.dry_run:
            if self.compare_only:
                return self._run_compare_dry_run(jobs, source)
            return self._run_simple_dry_run(jobs, source)

        results = []
        job_ids = []
        held = []
        for job in jobs:
            try:
                result, job_id = save_job(job, source["id"], resolver=self.resolver)
                results.append(result)
                if result == "held":
                    held.append({
                        "url": job.get("listing_url"),
                        "title": job.get("job_title"),
                        "organization": job.get("organization"),
                        "attachments": (job.get("extra") or {}).get("attachments") or [],
                        "reason": review_hold_reason(job),
                        "original": (job.get("extra") or {}).get("original_link"),
                    })
                if result not in ["skipped", "held", "error"]:
                    add_url_dedup_variants(job.get("listing_url"), self.existing_urls)
                    if job_id:
                        job_ids.append(job_id)
            except Exception as e:
                _log(f"  Error saving job: {e}")
                results.append("error")

        added = sum(1 for r in results if r == "added")
        updated = sum(1 for r in results if r == "updated")
        reposted = sum(1 for r in results if r == "reposted")
        log_scrape_run(source["id"], len(jobs), added)

        return {
            "source": source["name"],
            "jobs_found": len(jobs),
            "jobs_added": added,
            "jobs_updated": updated,
            "jobs_reposted": reposted,
            "job_ids": job_ids,
            "held": held,
        }

    def _run_simple_dry_run(self, jobs: List[Dict[str, Any]], source: Dict[str, Any]) -> Dict[str, Any]:
        for i, job in enumerate(jobs):
            self._log_job_minimal(i, job)
        return {"source": source["name"], "jobs_found": len(jobs), "status": "dry-run"}

    def _run_compare_dry_run(self, jobs: List[Dict[str, Any]], source: Dict[str, Any]) -> Dict[str, Any]:
        # Logic for comparing against DB
        _log("Comparing scraped data with database...")
        db_jobs = self._fetch_db_jobs_for_source(source["id"])

        new_count = 0
        job_diffs = []
        for i, job in enumerate(jobs):
            norm_url = normalize_listing_url(job.get("listing_url", ""))
            is_new = norm_url not in db_jobs
            new_count += is_new
            self._log_job_minimal(i, job, "NEW" if is_new else "EXISTING")

            if not is_new:
                diffs = self._compare_fields(job, db_jobs[norm_url])
                if diffs:
                    job_diffs.append({"title": job.get("job_title"), "diffs": diffs})

        return {
            "source": source["name"],
            "jobs_found": len(jobs),
            "new": new_count,
            "diffs": job_diffs,
            "status": "compare-only"
        }

    def _log_job_minimal(self, index: int, job: Dict[str, Any], prefix: str = ""):
        title = job.get("job_title", "?")
        org = job.get("organization", "?")
        status = f"[{prefix}] " if prefix else ""
        _log(f"  {index+1}. {status}{title} | {org}")

    def _fetch_db_jobs_for_source(self, source_id: str) -> Dict[str, Dict]:
        try:
            resp = supabase.table("jobs").select(",".join(COMPARE_FIELDS + ["listing_url"])).eq("source_id", source_id).execute()
            return {normalize_listing_url(r["listing_url"]): r for r in (resp.data or []) if r.get("listing_url")}
        except Exception as e:
            _log(f"  Warning: Could not fetch DB jobs for comparison: {e}")
            return {}

    def _compare_fields(self, job: Dict[str, Any], db_row: Dict[str, Any]) -> Dict[str, Dict]:
        diffs = {}
        for f in COMPARE_FIELDS:
            scraped = str(job.get(f, "")).strip()
            stored = str(db_row.get(f, "")).strip()
            if scraped and stored and scraped != stored:
                diffs[f] = {"stored": stored, "scraped": scraped}
        return diffs

    def _run_post_scrape_tasks(self):
        _log(f"\nRunning post-scrape tasks for {len(self.results.all_job_ids)} jobs...")

        # Unified Post-Processor (Classifier, Summary). Work values are not
        # tagged per job: a job's values are its employer's.
        if any(is_truthy_env(f) for f in ["SHOULD_CLASSIFY", "SHOULD_SUMMARIZE"]):
            try:
                from scripts.unified_post_processor import ProcessingOptions, process_jobs_unified
                result = process_jobs_unified(ProcessingOptions(job_ids=self.results.all_job_ids))
                self.post_scrape_errors = result.get("errors", 0)
                if self.post_scrape_errors:
                    _log(
                        f"❌ Unified post-processing finished with "
                        f"{self.post_scrape_errors} error(s)"
                    )
            except Exception as e:
                _log(f"❌ Error in unified post-processing: {e}")
                self.post_scrape_errors += 1

        # ESCO Skill Tagging
        if is_truthy_env("SHOULD_TAG_SKILLS"):
            try:
                from scripts.tag_esco_skills_vector import tag_esco_skills_vector
                tag_esco_skills_vector(job_ids=self.results.all_job_ids)
            except Exception as e:
                _log(f"❌ Error in ESCO tagging: {e}")
                self.post_scrape_errors += 1

    def _print_final_summary(self):
        _log("\n" + "="*40)
        _log("FINAL SUMMARY")
        _log("="*40)
        cu = self.results.catch_up or {}
        if (
            cu.get("org_lines")
            or cu.get("job_lines")
            or cu.get("review_lines")
            or cu.get("orgs_total")
            or cu.get("jobs_total")
        ):
            _log("Catch-up pass (after scraping):")
            if cu.get("org_lines"):
                for line in cu["org_lines"]:
                    _log(f"  {line}")
            elif cu.get("orgs_total"):
                o_ok = cu.get("orgs_processed", 0)
                o_err = cu.get("orgs_errors", 0)
                o_parked = cu.get("orgs_parked", 0)
                _log(
                    f"  Organizations: {o_ok}/{cu['orgs_total']} completed, "
                    f"{o_parked} parked, {o_err} errors"
                )
            if cu.get("review_lines"):
                for line in cu["review_lines"]:
                    _log(f"  {line}")
            if cu.get("job_lines"):
                for line in cu["job_lines"]:
                    _log(f"  {line}")
            elif cu.get("jobs_total"):
                j_ok = cu.get("jobs_processed", 0)
                j_err = cu.get("jobs_errors", 0)
                j_still = cu.get("jobs_still", 0)
                _log(
                    f"  Jobs:          {j_ok}/{cu['jobs_total']} fully processed, "
                    f"{j_still} still unprocessed, {j_err} errors"
                )
            _log("-" * 40)
        for s in self.results.summary:
            source = s["source"]
            warnings = s.get("warnings") or []
            warn_suffix = ""
            if warnings:
                warn_suffix = f" ⚠️ {len(warnings)} warning(s): " + "; ".join(
                    str(w) for w in warnings
                )
            if "error" in s:
                _log(f"- {source}: ❌ FAILED ({s['error']}){warn_suffix}")
            elif self.dry_run or "jobs_added" not in s:
                _log(
                    f"- {source}: Found {s.get('jobs_found', '?')} jobs (Dry Run)"
                    f"{warn_suffix}"
                )
            else:
                held_suffix = f", Held {len(s['held'])}" if s.get("held") else ""
                _log(
                    f"- {source}: Added {s['jobs_added']}, Updated {s['jobs_updated']}"
                    f"{held_suffix}{warn_suffix}"
                )
        held = [(s["source"], h) for s in self.results.summary for h in s.get("held") or []]
        if held:
            _log("-" * 40)
            _log(f"NEEDS MANUAL REVIEW: {len(held)} new posting(s) held, not saved")
            _log("  Check each link before adding the job.")
            for source, h in held:
                _log(f"  - [{source}] {h.get('title') or '?'} | {h.get('organization') or '?'}")
                _log(f"    {h.get('url')}")
                why = _HOLD_EXPLAINED.get(h.get("reason"))
                if why:
                    _log(f"    {why}")
                if h.get("original"):
                    _log(f"    original: {h['original']}")
                for a in h.get("attachments") or []:
                    where = a.get("r2") or a.get("local") or "not kept"
                    _log(f"    attachment ({a.get('status')}): {a.get('url')} -> {where}")

    def _handle_source_error(self, e: Exception, scraper, source_name: str):
        _log(f"❌ Error scraping {source_name}: {e}")
        traceback.print_exc()
        self.results.summary.append({"source": source_name, "error": str(e)})
        self._capture_error_screenshot(scraper, source_name, reason=str(e))

    def _capture_error_screenshot(self, scraper, source_name: str, reason: str | None = None):
        if not scraper:
            return
        page = getattr(scraper, "page", None) or getattr(scraper, "listings_page", None)
        if page:
            try:
                from utils.storage import capture_and_upload_error_screenshot
                capture_and_upload_error_screenshot(
                    page,
                    supabase,
                    get_supabase_url(),
                    source_name,
                    reason=reason,
                )
            except Exception as se:
                _log(f"  Warning: Could not capture screenshot: {se}")

    def _cleanup_scraper(self, scraper):
        if scraper:
            try:
                scraper.close_browser()
            except Exception as e:
                _log(f"⚠️ Warning: Failed to close browser cleanly: {e}")

    def _handle_fatal_error(self, e: Exception):
        _log(f"❌ FATAL ERROR: {e}")
        traceback.print_exc()
        sys.exit(1)


# Some sources failed but what the others saved is good. Any other non-zero
# status (a crash, a fatal error, bad options) means the run itself failed.
PARTIAL_FAILURE_EXIT = 3


def resolve_scrape_env(args) -> str:
    """Resolve target env from --env or legacy flags. Prod only gets published copies."""
    if args.prod or args.publish:
        refuse_prod()
    return "staging" if args.staging else args.env


def parse_args():
    import argparse
    parser = argparse.ArgumentParser(
        description="WEV Scraper Orchestrator",
        epilog=(
            "npm aliases: scrape:local, scrape:staging\n"
            "(each runs: npm run scrape -- --env <name>)\n"
            "List slugs:  npm run scrape:list-sources\n"
            "One source:  npm run scrape:local -- --source mac\n"
            "All APIs:    npm run scrape:local -- --apis\n"
            "One API:     npm run scrape:local -- --source serpapi"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        # scripts/scrape-prod.ts reads these options by their full names.
        allow_abbrev=False,
    )
    parser.add_argument(
        "--env",
        choices=["local", "staging"],
        default="local",
        help="Target environment (default: local)",
    )
    parser.add_argument(
        "--prod",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--staging", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--dry-run", "--dry", action="store_true", help="Skip database writes")
    parser.add_argument("--compare", action="store_true", help="Dry run + compare with DB")
    parser.add_argument("--provider", help="Force specific LLM provider")
    parser.add_argument("--max-jobs", type=int, help="Limit jobs per source")
    parser.add_argument("--headed", action="store_true", help="Show browser window (for debugging)")
    parser.add_argument("--vpn", action="store_true", help="Show every bot check in a visible browser, and wait while you complete it")
    parser.add_argument(
        "--slug",
        "--source",
        dest="slug",
        metavar="SLUG",
        help=(
            "Only run this source slug (e.g. mac, goodwork, serpapi). "
            "Mutually exclusive with --apis."
        ),
    )
    parser.add_argument(
        "--apis",
        action="store_true",
        help=(
            "Run all opt-in API sources only "
            f"({', '.join(API_SOURCE_RUN_ORDER)}), in cost-waterfall order"
        ),
    )
    parser.add_argument(
        "--list-sources",
        action="store_true",
        help="List source slugs via Supabase (slow — prefer: npm run scrape:list-sources)",
    )
    return parser.parse_args()


def initialize_runtime_env(env: str):
    """Predictable environment initialization based on --env target."""
    script_dir = Path(__file__).resolve().parent
    root_dir = script_dir.parent

    base_env = root_dir / ".env" if (root_dir / ".env").exists() else script_dir / ".env"
    if base_env.exists():
        load_env_file(base_env)

    if env == "staging":
        # Same search order as helper scripts (resolve_staging_env_path):
        # repo root → wev-scraper/ → repo parent.
        staging_env = resolve_staging_env_path(script_dir / "scrape.py")
        if staging_env.exists():
            _log(f"▶ Loading Staging Overrides from {staging_env.name}")
            load_env_file(staging_env)
        else:
            _log(f"⚠️ Warning: --env staging but {staging_env} not found.")


def run_headcount_canada_download() -> int:
    """Run the standalone Headcount Canada archive command.

    Kept as a subprocess so the downloader can also be run on its own, and
    so this call is easy to remove from scrape later.
    """
    # The root .env may hide wev-scraper/.env; the downloader reads both, so check both.
    ensure_env_loaded()
    if not (os.environ.get("HEADCOUNTLABS_API_KEY") or "").strip():
        _log("Skipping Headcount Canada archive download: HEADCOUNTLABS_API_KEY not set.")
        return 0
    script = Path(__file__).resolve().parent / "scripts" / "download_headcount_canada.py"
    _log("▶ Running Headcount Canada archive download...")
    completed = subprocess.run([sys.executable, str(script)], check=False)
    return completed.returncode


def _stop_now(_signum, _frame):
    """Ctrl-C: exit at once. Closing the browser after a KeyboardInterrupt never
    returns, which left a stopped scrape running in the background at full CPU."""
    try:
        # Not print(): it fails if Ctrl-C lands in the middle of another print.
        os.write(1, b"\nStopped. Jobs already saved are kept.\n")
    finally:
        os._exit(130)


def main():
    signal.signal(signal.SIGINT, _stop_now)
    args = parse_args()
    env = resolve_scrape_env(args)

    initialize_runtime_env(env)

    # 2. Environment Overrides from CLI
    if args.provider:
        os.environ["LLM_PROVIDER"] = args.provider
    if args.max_jobs:
        os.environ["MAX_JOBS_PER_SOURCE"] = str(args.max_jobs)
    if args.headed:
        os.environ["SCRAPER_HEADED"] = "1"
    if args.vpn:
        os.environ["SCRAPER_VPN_MODE"] = "1"
    if args.dry_run or args.compare:
        os.environ["DRY_RUN"] = "1"
        # Disable LLM expensive steps in dry run by default
        for flag in ["SHOULD_SUMMARIZE", "SHOULD_CLASSIFY", "SHOULD_TAG_SKILLS"]:
            if os.environ.get(flag) is None:
                os.environ[flag] = "0"
    if args.compare:
        # Scrapers read COMPARE_ONLY so existing URLs stay in the job list for
        # --compare (CLI flag alone never reached Headcount / base fetch loops).
        os.environ["COMPARE_ONLY"] = "1"

    if args.list_sources:
        list_sources()
        sys.exit(0)

    if args.slug and args.apis:
        print("Error: use either --source <slug> or --apis, not both.", file=sys.stderr)
        sys.exit(2)

    archive_failed = False
    full_scrape = not (args.slug or args.apis or args.dry_run or args.compare)
    if env == "local" and full_scrape:
        if args.max_jobs:
            # The archive pull has no per-run limit, so a quick capped run leaves it alone.
            _log("Skipping Headcount Canada archive download: --max-jobs limits this run.")
        else:
            archive_failed = run_headcount_canada_download() != 0

    # 3. Orchestrate
    orchestrator = ScraperOrchestrator(
        dry_run=args.dry_run or args.compare,
        compare_only=args.compare,
        source_slug=args.slug,
        api_sources=args.apis,
    )
    orchestrator.run()

    scrape_failed = orchestrator.had_failures()
    if archive_failed:
        # Name each part, so a failed archive pull is not read as a failed scrape.
        _log(
            "⚠️ Headcount Canada archive download failed (see its log above); "
            + (
                "the database scrape also had failures."
                if scrape_failed
                else "the database scrape itself finished without failures."
            )
        )
    if scrape_failed or archive_failed:
        # Not 1: a crash exits 1, and scrape:prod only carries on after this.
        sys.exit(PARTIAL_FAILURE_EXIT)


if __name__ == "__main__":
    main()
