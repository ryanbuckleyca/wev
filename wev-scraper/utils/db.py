from datetime import datetime, timezone
from functools import lru_cache

from supabase import Client, create_client

from lib.compensation import extract_and_guard
from settings import get_supabase_settings
from utils.env import is_truthy_env
from utils.location_parser import looks_like_us_location
from utils.log import scraper_log
from utils.url import get_listing_url_variant, short_listing_url_for_log


@lru_cache(maxsize=1)
def get_supabase_client() -> Client:
    """Create the Supabase client lazily so imports stay side-effect free."""
    config = get_supabase_settings()
    return create_client(config.url, config.secret_key)


def get_supabase_url() -> str:
    """Return the active Supabase URL for the current runtime mode."""
    return get_supabase_settings().url


def reset_supabase_client_cache() -> None:
    """Clear the cached Supabase client for tests or controlled reinitialization."""
    get_supabase_client.cache_clear()


class _LazySupabaseClient:
    """Proxy that defers client creation until the first actual DB call."""

    def __getattr__(self, attr: str):
        return getattr(get_supabase_client(), attr)


supabase = _LazySupabaseClient()

PAGE_SIZE = 1000


def fetch_all_rows(
    table: str,
    columns: str,
    *,
    filters: dict | None = None,
    start_offset: int = 0,
    order_by: str = "id",
    desc: bool = False,
) -> list[dict]:
    """Fetch every row from a Supabase table, paginating in batches of PAGE_SIZE.

    Args:
        table: Table name (e.g. "jobs").
        columns: Comma-separated column list for .select().
        filters: Optional dict of {column: value} equality filters.
        start_offset: Number of rows to skip before fetching (pushed to the DB).
        order_by: Column for deterministic ordering (required for correct pagination).
            Default "id" works for jobs, profiles, etc.
        desc: If True, order descending.

    Returns a flat list of row dicts.
    """
    all_rows: list[dict] = []
    offset = start_offset
    while True:
        query = supabase.table(table).select(columns).order(order_by, desc=desc).range(offset, offset + PAGE_SIZE - 1)
        if filters:
            for col, val in filters.items():
                query = query.eq(col, val)
        resp = query.execute()
        batch = resp.data or []
        all_rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    return all_rows


def _job_row(job, source_id, *, organization_id=None):
    """Build the dict used for insert/update (shared fields)."""
    # `.get("work_type", "office")` is wrong when the key exists with value None
    # (common after JSON/DB merges) — that passes NULL to NOT NULL work_type.
    _wt = job.get("work_type")
    if _wt not in ("remote", "hybrid", "office"):
        _wt = "office"

    row = {
        "source_id": source_id,
        "organization": job["organization"],
        "job_title": job["job_title"],
        "location": job["location"],
        "municipality": job.get("municipality"),
        "province": job.get("province"),
        "lat": job.get("lat"),
        "lng": job.get("lng"),
        "geocode_accuracy_type": job.get("geocode_accuracy_type"),
        "work_type": _wt,
        # "" is not a date: the database rejects it, so no date is None.
        "date_posted": (job.get("date_posted") or "").strip() or None,
        "close_date": (job.get("close_date") or "").strip() or None,
        "listing_url": job["listing_url"],
        "description": job["description"],
        "summary": job.get("summary"),
        "employment_type": job["employment_type"],
        "wage": job["wage"],
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "sse_rating": job.get("sse_rating"),
        "sse_details": job.get("sse_details"),
        "is_sse": job.get("is_sse"),
        "skills": job.get("skills") or [],
        # The language the posting is written in, read from its text; the
        # board's default only when the text is too short to tell.
        "language": _posting_language(job),
        "organization_id": organization_id,
    }
    # Only set when present so web-scrape updates do not wipe a prior API dump.
    extra = job.get("extra")
    if isinstance(extra, dict) and extra:
        row["extra"] = extra

    # Populate structured compensation fields via LLM extraction
    wage_text = job.get("wage")
    if wage_text:
        try:
            extraction = extract_and_guard(wage_text)
            meta = {
                "confidence": extraction.confidence,
                "raw": wage_text,
                "currency": extraction.currency,
            }
            if extraction.raw_note is not None:
                meta["notes"] = extraction.raw_note
            row["unit_text"] = extraction.unit_text
            row["min_value"] = extraction.min_value
            row["max_value"] = extraction.max_value
            row["hours_per_week"] = extraction.hours_per_week
            row["compensation_meta"] = meta
        except Exception as e:
            scraper_log(f"Compensation extraction failed for wage={wage_text!r}: {e}")
            row["unit_text"] = None
            row["min_value"] = None
            row["max_value"] = None
            row["hours_per_week"] = None
            row["compensation_meta"] = None
    else:
        row["unit_text"] = None
        row["min_value"] = None
        row["max_value"] = None
        row["hours_per_week"] = None
        row["compensation_meta"] = None

    return row


def _extract_response_data(response):
    """Normalize Supabase response to a single dict or None."""
    data = None
    if response is None:
        return None
    elif isinstance(response, dict):
        data = response.get('data')
    elif hasattr(response, 'data'):
        data = response.data
    if isinstance(data, list) and len(data) > 0:
        data = data[0]
    return data if isinstance(data, dict) else None


# job_title/description are loaded so override updates can preserve them when
# a scrape returns empty or placeholder values (see preserve_core_fields_on_empty_scrape).
_EXISTING_JOB_COLUMNS = (
    "id, listing_url, job_title, description, summary, sse_rating, sse_details, is_sse, skills_raw"
)


def _find_existing_job(job):
    """Look up an existing job by listing_url (exact match, then trailing-slash variant).

    Raises on DB errors so callers fail closed rather than silently inserting duplicates.
    """
    url = (job.get("listing_url") or "").strip()
    if not url:
        return None

    resp = (
        supabase.table("jobs")
        .select(_EXISTING_JOB_COLUMNS)
        .eq("listing_url", url)
        .order("id")
        .limit(1)
        .execute()
    )
    found = _extract_response_data(resp)
    if found:
        return found

    variant = get_listing_url_variant(url)
    resp = (
        supabase.table("jobs")
        .select(_EXISTING_JOB_COLUMNS)
        .eq("listing_url", variant)
        .order("id")
        .limit(1)
        .execute()
    )
    found = _extract_response_data(resp)
    if found:
        return found

    return None


_NEAR_DUPE_CANDIDATE_COLUMNS = (
    "id, job_title, listing_url, date_posted, description, employment_type, "
    "municipality, province, location, organization, organization_id, source_id"
)
_NEAR_DUPE_CANDIDATE_PAGE = 100
# Bound employer scans so one insert cannot walk every historical row.
_NEAR_DUPE_CANDIDATE_MAX_PAGES = 5
# Align with utils.job_near_dupes.dates_within default.
_NEAR_DUPE_DATE_WINDOW_DAYS = 21


_REPOST_COLUMNS = (
    "id, job_title, listing_url, date_posted, description, employment_type, "
    "municipality, province, location, unit_text, min_value, max_value, source_id"
)
_REPOST_MAX_PAGES = 3


def _find_repost_of(job, *, organization_id=None, source_id=None):
    """Return the existing row this posting reposts, or None.

    Boards repost the same ad under a new listing id weeks later, past the
    near-duplicate date window. A repost is the same employer and title with,
    at any date: the same city (or neither has one), the same pay, the same
    hours and job type, and the same description word for word. Anything less
    certain is inserted as usual and left to scripts/remove_reposts.py, where a
    person confirms it. Same board only: the same ad on another board keeps its
    own row (the site names the board beside the link). Raises on DB errors.
    """
    from utils.job_near_dupes import (
        cities_same,
        description_is_thin,
        description_normalized,
        job_city_key,
        material_role_conflict,
    )

    title = (job.get("job_title") or "").strip()
    if not title or description_is_thin(job):
        return None
    if organization_id is not None:
        employer = ("organization_id", organization_id)
    elif (job.get("organization") or "").strip():
        employer = ("organization", job["organization"].strip())
    else:
        return None

    extraction = extract_and_guard(job["wage"]) if job.get("wage") else None
    pay = (
        (extraction.unit_text, extraction.min_value, extraction.max_value)
        if extraction
        else (None, None, None)
    )
    text = description_normalized(job.get("description"))
    url = (job.get("listing_url") or "").strip().rstrip("/")

    def same_ad(row):
        if (row.get("listing_url") or "").strip().rstrip("/") == url:
            return False
        if row.get("source_id") != source_id:
            return False
        if job_city_key(job) or job_city_key(row):
            if not cities_same(job, row):
                return False
        return (
            (row.get("unit_text"), row.get("min_value"), row.get("max_value")) == pay
            and not material_role_conflict(job, row)
            and description_normalized(row.get("description")) == text
        )

    cursor_id = None
    matches = []
    for _ in range(_REPOST_MAX_PAGES):
        query = (
            supabase.table("jobs")
            .select(_REPOST_COLUMNS)
            .eq("job_title", title)
            .eq(*employer)
            .order("id", desc=True)
            .limit(_NEAR_DUPE_CANDIDATE_PAGE)
        )
        if cursor_id is not None:
            query = query.lt("id", cursor_id)
        resp = query.execute()
        rows = resp.data if isinstance(getattr(resp, "data", None), list) else []
        matches.extend(row for row in rows if same_ad(row))
        if len(rows) < _NEAR_DUPE_CANDIDATE_PAGE or not rows[-1].get("id"):
            break
        cursor_id = rows[-1]["id"]
    # Several older copies (from before reposts were caught): refresh the newest.
    return max(matches, key=lambda row: row.get("date_posted") or "", default=None)


def _refresh_repost(existing, job):
    """Point the existing row at the repost's link and date. Returns the update made, or None.

    Only moves forward: an older copy turning up (a board's archive page)
    changes nothing. updated_at is set by the database.
    """
    new_date = (job.get("date_posted") or "").strip() or None
    old_date = existing.get("date_posted")
    if old_date and (not new_date or new_date <= old_date):
        return None
    update = {"listing_url": job["listing_url"], "date_posted": new_date}
    close_date = (job.get("close_date") or "").strip() or None
    if close_date:
        update["close_date"] = close_date
    supabase.table("jobs").update(update).eq("id", existing["id"]).execute()
    return update


def _find_confident_near_duplicate(job, *, organization_id=None, source_id=None):
    """Return an existing job that is a high-confidence content clone (different URL).

    Used to stop board-side ID churn (e.g. Eco Canada re-listing the same req
    under new numeric IDs) from inserting duplicate rows. Raises on DB errors.

    Pages employer candidates with a stable id keyset (newest ids first), an
    optional date window, and a hard page cap — not an unbounded offset walk.

    ``source_id`` is attached to the probe so cross-source evidence works when
    two APIs land on the same listing host (e.g. LinkedIn via SerpApi vs TheirStack).
    """
    from datetime import timedelta

    from utils.job_near_dupes import is_confident_duplicate_pair, parse_job_date

    title = (job.get("job_title") or "").strip()
    if not title or not (job.get("description") or "").strip():
        return None

    filters: dict = {}
    if organization_id is not None:
        filters["organization_id"] = organization_id
    else:
        org_name = (job.get("organization") or "").strip()
        if not org_name:
            return None
        filters["organization"] = org_name

    probe = {
        **job,
        "organization_id": organization_id if organization_id is not None else job.get("organization_id"),
        "source_id": source_id if source_id is not None else job.get("source_id"),
    }

    # jobs.date_posted is text. Established writer formats (see
    # try_parse_job_date_posted): YYYY-MM-DD and ISO datetimes. Lexicographic
    # bounds work for those; exclusive upper bound keeps same-day timestamps.
    # NULL dates must stay eligible (dates_within treats missing as a match).
    date_filter = None
    posted = parse_job_date(job.get("date_posted"))
    if posted is not None:
        date_lo = (posted - timedelta(days=_NEAR_DUPE_DATE_WINDOW_DAYS)).isoformat()
        date_hi_excl = (
            posted + timedelta(days=_NEAR_DUPE_DATE_WINDOW_DAYS + 1)
        ).isoformat()
        date_filter = (
            f"date_posted.is.null,"
            f"and(date_posted.gte.{date_lo},date_posted.lt.{date_hi_excl})"
        )

    cursor_id = None
    for _ in range(_NEAR_DUPE_CANDIDATE_MAX_PAGES):
        query = (
            supabase.table("jobs")
            .select(_NEAR_DUPE_CANDIDATE_COLUMNS)
            .eq("job_title", title)
            .order("id", desc=True)
            .limit(_NEAR_DUPE_CANDIDATE_PAGE)
        )
        for col, val in filters.items():
            query = query.eq(col, val)
        if date_filter is not None:
            query = query.or_(date_filter)
        if cursor_id is not None:
            query = query.lt("id", cursor_id)
        resp = query.execute()
        rows = resp.data if isinstance(getattr(resp, "data", None), list) else []
        for row in rows:
            if is_confident_duplicate_pair(probe, row):
                return row
        if len(rows) < _NEAR_DUPE_CANDIDATE_PAGE:
            return None
        cursor_id = rows[-1].get("id")
        if not cursor_id:
            return None
    return None


def _build_update_row(job, source_id, existing_data, *, organization_id=None):
    """Build an update payload that preserves existing fields unless explicitly overridden.

    Uses field_management module to determine which fields to preserve based on
    environment variables and processing flags.
    """
    row = _job_row(job, source_id, organization_id=organization_id)

    # Use field management to preserve appropriate fields
    from utils.field_management import build_update_row_with_field_preservation
    row = build_update_row_with_field_preservation(row, source_id, existing_data)

    # Core scrape fields are not in field_management groups — never wipe a good
    # title/description with empty or placeholder scrape output on override.
    from utils.job_quality import preserve_core_fields_on_empty_scrape
    row = preserve_core_fields_on_empty_scrape(row, existing_data)
    # A re-scrape that found no date keeps the stored one.
    for column in ("date_posted", "close_date"):
        if row.get(column) is None:
            row.pop(column, None)

    # A thin posting stored no skills ([] counts as done). When a re-scrape
    # brings real posting text, extract them again (NULL = not extracted yet).
    from utils.job_quality import MIN_POSTING_CHARS, posting_text
    if (existing_data.get("skills_raw") == []
            and len(posting_text(existing_data.get("description"))) < MIN_POSTING_CHARS
            and len(posting_text(row.get("description"))) >= MIN_POSTING_CHARS):
        row["skills_raw"] = None

    # New posting text: the stored language requirements quoted the old text,
    # so they are read again (NULL = not read yet).
    if (row.get("description")
            and posting_text(row.get("description")) != posting_text(existing_data.get("description"))):
        row["language_required"] = None

    # When resolution returned nothing, drop organization_id so existing
    # DB value is preserved rather than overwritten with NULL.
    if organization_id is None:
        row.pop("organization_id", None)
    return row


def _posting_language(job: dict) -> str:
    from utils.job_quality import description_text
    from utils.posting_language import detect_posting_language

    written = detect_posting_language(description_text(job.get("description") or ""))
    return written or job.get("language") or "en"


def save_job(job, source_id, *, resolver=None):
    """Insert job if not exists (deduplicate by listing_url, then confident content clones).

    If SHOULD_OVERRIDE_EXISTING is set, update the exact-URL row instead of skipping.
    Near-duplicates with a different URL are always skipped (never overwrite the other row).

    New inserts also require a usable title and non-empty description so a
    partial layout break cannot land thin rows. Overrides may still run with
    thin scrapes; empty title/description are preserved from the existing row.

    Args:
        job: Job dict from the scraper.
        source_id: Source UUID.
        resolver: Optional OrganizationResolver. When provided, organization_id
            is resolved and written to the row. Callers that omit resolver
            continue to work unchanged.

    New inserts whose posting text is too thin to use are not saved but
    "held" for a person to check (utils.job_quality.review_hold_reason).

    Returns a tuple (status, job_id) where status is "added", "updated",
    "reposted", "skipped", "held", or "error", and job_id is the DB uuid (or
    None if reposted/skipped/held/error). "reposted": the same ad under a new
    listing id; the existing row now points at the new link and date.
    """
    if not job.get("organization") or not job.get("job_title") or not job.get("listing_url"):
        listing = job.get("listing_url")
        scraper_log(
            "Skipping job due to missing required fields: "
            f"{short_listing_url_for_log(listing) if listing else 'no_url'}"
        )
        return "skipped", None

    # Canada-only board: drop explicit US locations regardless of source URL.
    # (Geocodio Canada-bias otherwise maps them to lookalikes like Boiestown NB.)
    if looks_like_us_location(job.get("location")):
        scraper_log(
            f"Skipping US job: {short_listing_url_for_log(job.get('listing_url'))} "
            f"(location={job.get('location')!r})"
        )
        return "skipped", None

    short_url = short_listing_url_for_log(job["listing_url"])
    scraper_log(f"Checking for existing job with URL: {short_url}")
    try:
        existing_data = _find_existing_job(job)
        if existing_data:
            scraper_log(f"Existing data found: {existing_data['id']}")
    except Exception as e:
        scraper_log(f"Error checking for existing job: {e}")
        return "skipped", None

    if existing_data:
        override_mode = is_truthy_env("SHOULD_OVERRIDE_EXISTING")
        if not override_mode:
            scraper_log(
                f"Job already exists, skipping (SHOULD_OVERRIDE_EXISTING=0): {short_url}"
            )
            return "skipped", None
    else:
        from utils.job_quality import insert_completeness_issues, review_hold_reason
        quality_issues = insert_completeness_issues(job)
        if quality_issues:
            scraper_log(
                f"Skipping incomplete job ({', '.join(quality_issues)}): {short_url}"
            )
            return "skipped", None
        hold = review_hold_reason(job)
        if hold:
            scraper_log(f"Holding job for manual review ({hold}): {short_url}")
            return "held", None

    # Resolve organization — we're about to write (insert or update)
    organization_id = None
    if resolver is not None:
        # Use existing DB id on update path (more useful for logging/slug seed)
        resolver_job_id = existing_data["id"] if existing_data else job.get("id")
        organization_id = resolver.resolve(
            raw_name=job.get("organization", ""),
            municipality=job.get("municipality"),
            province=job.get("province"),
            location=job.get("location"),
            website=job.get("website") or job.get("organization_website"),
            job_title=job.get("job_title", ""),
            description=job.get("description", ""),
            job_id=resolver_job_id,
        )

    if existing_data:
        scraper_log(
            f"Job already exists, overwriting (SHOULD_OVERRIDE_EXISTING=1): {short_url}"
        )
        try:
            row = _build_update_row(job, source_id, existing_data, organization_id=organization_id)
            supabase.table("jobs").update(row).eq("id", existing_data["id"]).execute()
            scraper_log(f"✅ Successfully overwrote existing job: {short_url}")
            return "updated", existing_data["id"]
        except Exception as e:
            scraper_log(f"❌ Error overwriting job: {e}")
            return "skipped", None

    # The same ad reposted under a new listing id, at any date: refresh the row
    # we have (link and date, so it lists as new) instead of adding a copy.
    # Fail open like the near-duplicate probe below.
    try:
        repost_of = _find_repost_of(job, organization_id=organization_id, source_id=source_id)
    except Exception as e:
        scraper_log(f"Error checking for a repost (proceeding): {e}")
        repost_of = None
    if repost_of:
        try:
            refreshed = _refresh_repost(repost_of, job)
        except Exception as e:
            scraper_log(f"❌ Error refreshing reposted job {repost_of['id']}: {e}")
            return "error", None
        what = "refreshed link and date" if refreshed else "older copy, nothing to change"
        scraper_log(f"Repost of existing job {repost_of['id']} ({what}): {short_url}")
        return "reposted", None

    # Different listing_url but same role + near-identical body (board ID churn).
    # Fail open on probe errors: skipping would drop a genuinely new job until the
    # next scrape; a duplicate insert is recoverable via unique constraints / later
    # near-dupe review.
    try:
        near = _find_confident_near_duplicate(
            job, organization_id=organization_id, source_id=source_id
        )
    except Exception as e:
        scraper_log(f"Error checking for near-duplicate job (proceeding with insert): {e}")
        near = None
    if near:
        near_url = short_listing_url_for_log(near.get("listing_url"))
        scraper_log(
            f"Near-duplicate of existing job {near.get('id')} "
            f"({near_url}), skipping insert: {short_url}"
        )
        return "skipped", None

    scraper_log(f"Inserting new job: {short_url}")
    try:
        resp = supabase.table("jobs").insert(_job_row(job, source_id, organization_id=organization_id)).execute()
        inserted_id = (resp.data or [{}])[0].get("id") if resp.data else None
        scraper_log(f"Successfully inserted new job: {short_url}")
        return "added", inserted_id
    except Exception as e:
        err_str = str(e)
        scraper_log(f"Insert failed, attempting recovery lookup: {err_str}")
        if "unique" in err_str.lower() or "duplicate" in err_str.lower() or "constraint" in err_str.lower():
            existing = _find_existing_job(job)
            if existing and existing.get("id"):
                scraper_log(f"Found existing row after failed insert, updating id={existing['id']}")
                try:
                    row = _build_update_row(job, source_id, existing, organization_id=organization_id)
                    supabase.table("jobs").update(row).eq("id", existing["id"]).execute()
                    scraper_log(f"Updated existing job after insert conflict: {short_url}")
                    return "updated", existing["id"]
                except Exception as e2:
                    scraper_log(f"Failed to update existing row after insert conflict: {e2}")
        return "error", None

def log_scrape_run(source_id, jobs_found, jobs_added, errors=None):
    """Record a scrape run"""
    supabase.table("scrape_runs").insert({
        "source_id": source_id,
        "jobs_found": jobs_found,
        "jobs_added": jobs_added,
        "errors": errors,
        "run_at": datetime.now(timezone.utc).isoformat()
    }).execute()
