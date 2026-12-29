from datetime import datetime, timezone
from functools import lru_cache

from supabase import Client, create_client

from lib.compensation import CONFIRMED_PREFIX, extract_and_guard, pay_to_save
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
        # NULL = not matched to ESCO yet. [] means matched with no hits, so a
        # new job saved as [] is never matched if its run stops early.
        "skills": job.get("skills") or None,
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
            # A guessed salary is held (no figures) until a person confirms it.
            extraction = pay_to_save(extract_and_guard(wage_text))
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
    "id, listing_url, job_title, description, summary, sse_rating, sse_details, is_sse, skills_raw,"
    " skills, wage, compensation_meta"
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
    "municipality, province, location, organization, organization_id, source_id, "
    "close_date, posting_rounds"
)
_NEAR_DUPE_CANDIDATE_PAGE = 100
# Bound employer scans so one insert cannot walk every historical row.
_NEAR_DUPE_CANDIDATE_MAX_PAGES = 5
# Align with utils.job_near_dupes.dates_within default.
_NEAR_DUPE_DATE_WINDOW_DAYS = 21


_REPOST_COLUMNS = (
    "id, job_title, listing_url, date_posted, description, employment_type, "
    "municipality, province, location, unit_text, min_value, max_value, source_id, "
    "close_date, posting_rounds, wage, location_municipalities, location_provinces"
)
_REPOST_MAX_PAGES = 3
# Text at least this alike is the same posting edited, not a different job.
SAME_JOB_ALIKE = 0.8
# Back more than this many days after its last posting: the employer is hiring
# again (a new round), not refreshing the same ad. Lightcast counts the same
# employer, title and place within 60 days as one posting.
NEW_ROUND_DAYS = 60
# Columns the post-processor fills from the posting text. NULL = not done yet,
# so a job whose text changed is read again (summary, skills, languages...).
# Not jobs.language (NOT NULL): the "all" pass picked by the empty summary
# reads it again from the new text. skills (the ESCO tags) NULL = not tagged
# yet, so catch-up and the tagger redo them; job_skills is replaced then.
_TEXT_DERIVED_COLUMNS = ("summary", "skills_raw", "skills", "language_required", "qualifications", "benefits")


def _find_same_job(job, *, organization_id=None):
    """Return (existing row, text_changed) for the job this posting is, or (None, False).

    The same job is the same employer and title, on any board, under another
    link, with: the same city (or neither has one), the same pay, no clash in
    hours or job type, and text that is identical or at least SAME_JOB_ALIKE
    alike. Anything less certain (another city, changed pay, very different
    text) is inserted as usual, and scripts/remove_reposts.py puts it in front
    of a person. Raises on DB errors.

    The city may be one of the job's extra offices (job_locations): then the
    returned row has "at_extra_office": True, and the caller refreshes that
    office (see _add_office) without touching the job's main place or link.
    """
    from utils.job_near_dupes import (
        cities_same,
        description_is_thin,
        description_normalized,
        description_ratio,
        job_city_key,
        material_role_conflict,
    )

    title = (job.get("job_title") or "").strip()
    if not title or description_is_thin(job):
        return None, False
    if organization_id is not None:
        employer = ("organization_id", organization_id)
    elif (job.get("organization") or "").strip():
        employer = ("organization", job["organization"].strip())
    else:
        return None, False

    # The same pay: the same wage text (whatever figures are stored: held,
    # confirmed or corrected by a person), or the same figures as read.
    # Two different held guesses ("$78-$80,000", "$90-$95,000") both store
    # no figures, so a held row matches on its wage text only.
    wage = " ".join((job.get("wage") or "").split())
    extraction = extract_and_guard(job["wage"]) if wage else None
    pay = (extraction.unit_text, extraction.min_value, extraction.max_value) if extraction else (None, None, None)
    text = description_normalized(job.get("description"))
    url = (job.get("listing_url") or "").strip().rstrip("/")

    def same_place(place):
        if job_city_key(job) or job_city_key(place):
            return cities_same(job, place)
        # No city on either: two known provinces are two openings.
        here, there = (str(x.get("province") or "").strip().upper() for x in (job, place))
        return not (here and there and here != there)

    def extra_offices(row):
        """The job's other places, as rows; the main one (listed first) is the row itself."""
        places = list(zip(row.get("location_municipalities") or [], row.get("location_provinces") or [], strict=False))
        if (row.get("municipality") or "").strip() or (row.get("province") or "").strip():
            places = places[1:]
        return [{"municipality": m, "province": p} for m, p in places]

    def compare(row):
        """None if not the same job, else (whether its text changed, the extra office it is at or None)."""
        if (row.get("listing_url") or "").strip().rstrip("/") == url:
            return None
        if same_place(row):
            at_extra_office = None
        else:
            at_extra_office = next((place for place in extra_offices(row) if same_place(place)), None)
            if at_extra_office is None:
                return None
        same_wage = bool(wage) and " ".join((row.get("wage") or "").split()) == wage
        if not same_wage and (row.get("unit_text"), row.get("min_value"), row.get("max_value")) != pay:
            return None
        if material_role_conflict(job, row):
            return None
        if description_normalized(row.get("description")) == text:
            return False, at_extra_office
        if description_ratio(row.get("description"), job.get("description")) >= SAME_JOB_ALIKE:
            return True, at_extra_office
        return None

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
        for row in rows:
            found = compare(row)
            if found is not None:
                changed, at_extra_office = found
                matches.append(({**row, "at_extra_office": at_extra_office} if at_extra_office else row, changed))
        if len(rows) < _NEAR_DUPE_CANDIDATE_PAGE or not rows[-1].get("id"):
            break
        cursor_id = rows[-1]["id"]
    # Several older copies (from before reposts were caught): update the newest.
    return max(matches, key=lambda m: m[0].get("date_posted") or "", default=(None, False))


def _link_seen(job):
    """The job_sightings row for this exact link, or None. Raises on DB errors."""
    url = (job.get("listing_url") or "").strip()
    resp = supabase.table("job_sightings").select("job_id").eq("listing_url", url).limit(1).execute()
    rows = resp.data if isinstance(getattr(resp, "data", None), list) else []
    return rows[0] if rows else None


def _add_sighting(existing, job, source_id):
    """Record a link that changed nothing on the row (the trigger records the rest)."""
    supabase.table("job_sightings").upsert(
        {
            "job_id": existing["id"],
            "source_id": source_id,
            "listing_url": job["listing_url"],
            "date_posted": (job.get("date_posted") or "").strip() or None,
        },
        on_conflict="listing_url",
        ignore_duplicates=True,
    ).execute()


def _new_round(old_date, new_date):
    from utils.job_near_dupes import parse_job_date

    old, new = parse_job_date(old_date), parse_job_date(new_date)
    return bool(old and new and (new - old).days > NEW_ROUND_DAYS)


class _RowMoved(Exception):
    """The row changed or went away between finding it and updating it."""


def _update_same_job(existing, job, source_id, *, text_changed):
    """Move the one row for this job to the newest posting. Returns the update made, or None.

    Only moves forward: an older copy turning up (a board's archive page, or
    the other board's older ad) changes nothing on the row; its link is still
    recorded as a sighting. The new link, board and date replace the old ones
    (the job_sightings trigger keeps the old link). A deadline only moves
    later. Changed text replaces the description and clears what was read
    from it, so the post-processor reads it again. updated_at is set by the
    database.
    """
    new_date = (job.get("date_posted") or "").strip() or None
    old_date = existing.get("date_posted")
    if old_date and (not new_date or new_date <= old_date):
        _add_sighting(existing, job, source_id)
        return None
    update = {"listing_url": job["listing_url"], "source_id": source_id, "date_posted": new_date}
    close_date = (job.get("close_date") or "").strip() or None
    old_close = existing.get("close_date")
    if close_date and (not old_close or close_date > str(old_close)):
        update["close_date"] = close_date
    if _new_round(old_date, new_date):
        update["posting_rounds"] = (existing.get("posting_rounds") or 1) + 1
    if text_changed:
        update["description"] = job.get("description")
        update.update(dict.fromkeys(_TEXT_DERIVED_COLUMNS))
    # Only if the row still has the date checked above: another scrape that
    # saved a newer posting meanwhile (or removed the row) is not undone.
    query = supabase.table("jobs").update(update).eq("id", existing["id"])
    query = query.eq("date_posted", old_date) if old_date else query.is_("date_posted", "null")
    resp = query.execute()
    if not (resp.data if isinstance(getattr(resp, "data", None), list) else []):
        raise _RowMoved(existing["id"])
    return update


def _find_confident_near_duplicate(job, *, organization_id=None, source_id=None, pair=None):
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

    pair = pair or is_confident_duplicate_pair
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
            if pair(probe, row):
                return row
        if len(rows) < _NEAR_DUPE_CANDIDATE_PAGE:
            return None
        cursor_id = rows[-1].get("id")
        if not cursor_id:
            return None
    return None


def _find_other_office(job, *, organization_id=None, source_id=None):
    """Return the job this posting is another office of: same role and text, another place."""
    from utils.job_near_dupes import is_other_office_pair

    return _find_confident_near_duplicate(
        job, organization_id=organization_id, source_id=source_id, pair=is_other_office_pair
    )


def _add_office(existing, job, source_id) -> bool:
    """Add this posting's place to the job it is another office of, and record its link.

    Raises if the place cannot be added. Once it is, nothing raises (that would
    insert a second row); returns False if the job's dates could not be
    refreshed, so the caller can report it. The link is then not recorded, so
    the next scrape tries again."""
    supabase.rpc(
        "add_job_location",
        {
            "p_job_id": existing["id"],
            "p_municipality": job.get("municipality"),
            "p_province": job.get("province"),
            "p_lat": job.get("lat"),
            "p_lng": job.get("lng"),
            "p_accuracy": job.get("geocode_accuracy_type"),
            "p_listing_url": job.get("listing_url"),
        },
    ).execute()
    # The place is in now, so nothing below may raise: that would insert a
    # second row. Dates go before the sighting, because a recorded sighting
    # makes the next scrape skip this link; a failed step is redone next time.
    if not _refresh_office_dates(existing, job):
        return False
    try:
        _add_sighting(existing, job, source_id)
    except Exception as e:
        scraper_log(f"Added a place to job {existing['id']} but could not record its link: {e}")
    return True


def _refresh_office_dates(existing, job) -> bool:
    """A newer posting at any office keeps the job's date (and a later deadline) current.

    Without this, a job reposted only at an extra city would age off the board
    while a fresh posting exists. The main link and text are left alone.
    """
    new_date = (job.get("date_posted") or "").strip() or None
    old_date = existing.get("date_posted")
    update = {}
    if new_date and (not old_date or new_date > str(old_date)):
        update["date_posted"] = new_date
        # Back long after its last posting, as on the main place: a new round.
        if _new_round(old_date, new_date):
            update["posting_rounds"] = (existing.get("posting_rounds") or 1) + 1
    close_date = (job.get("close_date") or "").strip() or None
    old_close = existing.get("close_date")
    if close_date and (not old_close or close_date > str(old_close)):
        update["close_date"] = close_date
    if not update:
        return True
    # Only if the row still has the date read above, so a newer save is not undone.
    query = supabase.table("jobs").update(update).eq("id", existing["id"])
    query = query.eq("date_posted", old_date) if old_date else query.is_("date_posted", "null")
    try:
        query.execute()
    except Exception as e:
        scraper_log(f"Added a place to job {existing['id']} but could not refresh its date: {e}")
        return False
    return True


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
    # Pay a person confirmed stays while the wage text is the same, and a
    # re-scrape that found no wage text keeps the stored wage and pay.
    notes = (existing_data.get("compensation_meta") or {}).get("notes") or ""
    same_wage = existing_data.get("wage") == row.get("wage")
    if (notes.startswith(CONFIRMED_PREFIX) and same_wage) or not (row.get("wage") or "").strip():
        for column in ("wage", "unit_text", "min_value", "max_value", "hours_per_week", "compensation_meta"):
            row.pop(column, None)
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
        row["skills"] = None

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
    """Insert a job, or update the one row we already have for it.

    A link we have saved (jobs.listing_url or an older link in job_sightings)
    is skipped; with SHOULD_OVERRIDE_EXISTING the exact-URL row is updated.
    The same job under another link, on any board (see _find_same_job),
    updates that row: newer link, board and date, and new text when it
    changed. A confident near-duplicate that falls short of that rule leaves
    the row as it is and only records the link. Each job is saved once;
    job_sightings keeps every link it was seen at.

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
    None if reposted/skipped/held/error). "reposted": the same job under
    another link, text unchanged; the existing row now points at the newest
    link and date. The same job with changed text returns "updated" with its
    id, so the scrape run reads it again.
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

    if not existing_data:
        # An older link of a job we have (the row now points at a newer one).
        try:
            seen = _link_seen(job)
        except Exception as e:
            scraper_log(f"Error checking job_sightings (proceeding): {e}")
            seen = None
        if seen:
            scraper_log(f"Link already seen for job {seen.get('job_id')}, skipping: {short_url}")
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

    # The same job again (reposted under a new link, edited, or on another
    # board): update the one row we have instead of adding a copy. Board ID
    # churn caught by the near-duplicate check is the same job too. Fail open:
    # a probe error inserts, and the copy is caught by scripts/remove_reposts.py.
    # Another office goes before the near-duplicate check: a posting with only
    # a province (Alberta) can pass that check against a job in a city
    # elsewhere (Vancouver, BC), and would then be a sighting, not a place.
    try:
        same, text_changed = _find_same_job(job, organization_id=organization_id)
        office = None if same else _find_other_office(
            job, organization_id=organization_id, source_id=source_id
        )
        near = None if same or office else _find_confident_near_duplicate(
            job, organization_id=organization_id, source_id=source_id
        )
    except Exception as e:
        scraper_log(f"Error checking for the same job (proceeding with insert): {e}")
        same, text_changed, near, office = None, False, None, None
    if same and same.get("at_extra_office"):
        # Reposted at one of the job's extra offices: refresh that office's
        # link and the job's dates; the main place, link and text stay. The
        # office matched (not this posting's own, possibly partial, place) is
        # the one refreshed, so "Edmonton, AB" without a city adds no "AB".
        matched = same["at_extra_office"]
        place = matched.get("municipality") or matched.get("province") or job.get("location")
        new_date = (job.get("date_posted") or "").strip() or None
        old_date = same.get("date_posted")
        try:
            if old_date and (not new_date or new_date <= str(old_date)):
                # An older copy: record its link, keep the office's newer one.
                _add_sighting(same, job, source_id)
                scraper_log(f"Same job as {same['id']} (older copy at its {place} office, link recorded): {short_url}")
                return "skipped", None
            has_city = bool((job.get("municipality") or "").strip())
            office_job = {
                **job,
                "municipality": matched.get("municipality"),
                "province": matched.get("province"),
                # This posting's coordinates only describe the office if it named the city.
                "lat": job.get("lat") if has_city else None,
                "lng": job.get("lng") if has_city else None,
                "geocode_accuracy_type": job.get("geocode_accuracy_type") if has_city else None,
            }
            if not _add_office(same, office_job, source_id):
                # Its link is not recorded, so the next scrape tries again.
                return "error", None
        except Exception as e:
            scraper_log(f"❌ Error refreshing {place} on job {same['id']} from its repost: {e}")
            return "error", None
        scraper_log(f"Same job as {same['id']}, reposted at its {place} office: {short_url}")
        return "reposted", None
    if same:
        try:
            update = _update_same_job(same, job, source_id, text_changed=text_changed)
        except _RowMoved:
            scraper_log(f"Job {same['id']} changed while saving its repost; left for the next run: {short_url}")
            return "error", None
        except Exception as e:
            scraper_log(f"❌ Error updating job {same['id']} from its repost: {e}")
            return "error", None
        if update is None:
            what = "older copy, link recorded"
        elif text_changed:
            what = "text changed, will be read again"
        else:
            what = "link and date moved forward"
        scraper_log(f"Same job as {same['id']} ({what}): {short_url}")
        if update is not None and text_changed:
            return "updated", same["id"]
        return "reposted", None

    # A near-duplicate that doesn't meet the same-job rule (pay changed, or
    # less alike than SAME_JOB_ALIKE): the row is left as it is, as before,
    # and only the link is recorded against it.
    if near:
        near_url = short_listing_url_for_log(near.get("listing_url"))
        try:
            _add_sighting(near, job, source_id)
        except Exception as e:
            scraper_log(
                f"Near-duplicate of existing job {near.get('id')} ({near_url}); "
                f"could not record the link {short_url}: {e}"
            )
        else:
            scraper_log(f"Near-duplicate of existing job {near.get('id')} ({near_url}), link recorded: {short_url}")
        return "skipped", None

    # The same posting at another office: one job with several places, not a
    # row per city. Fail open: if the place can't be added, the row is inserted.
    if office:
        place = job.get("municipality") or job.get("province") or job.get("location")
        try:
            _add_office(office, job, source_id)
        except Exception as e:
            scraper_log(f"Could not add {place} to job {office.get('id')} (inserting instead): {e}")
        else:
            scraper_log(f"Another office of job {office.get('id')}, added {place}: {short_url}")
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
