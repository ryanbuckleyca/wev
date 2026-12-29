"""Tests that save_job returns (status, id) and that job_ids flow into post-processing."""
from unittest.mock import ANY, MagicMock, patch

# ── save_job return value contract ────────────────────────────────────────────

def _make_job():
    """Test helper for make job."""
    return {
        "job_title": "Test Job",
        "organization": "Test Org",
        "listing_url": "https://example.com/jobs/test-job",
        "description": (
            "The coordinator plans weekly youth programs, supervises volunteers, "
            "tracks the budget with the director, reports to funders each quarter "
            "and welcomes new families to the centre."
        ),
        "date_posted": "2026-03-01",
        "close_date": None,
        "location": "Montreal, QC",
        "employment_type": "full-time",
        "wage": None,
    }


def _mock_supabase(inserted_id="abc-123", existing=None):
    """Return a mock supabase client."""
    mock = MagicMock()
    # _find_existing_job path: .table().select().or_().execute()
    find_resp = MagicMock()
    find_resp.data = [existing] if existing else []
    mock.table.return_value.select.return_value.or_.return_value.execute.return_value = find_resp
    # insert path: .table().insert().execute()
    insert_resp = MagicMock()
    insert_resp.data = [{"id": inserted_id}]
    mock.table.return_value.insert.return_value.execute.return_value = insert_resp
    # update path
    mock.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()
    return mock


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_confident_near_duplicate", return_value=None)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_save_job_returns_tuple_on_insert(mock_sb, mock_row, mock_find, mock_near, mock_env):
    """Cover save job returns tuple on insert."""
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "new-uuid-123"}]
    )
    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id")
    assert status == "added"
    assert job_id == "new-uuid-123"


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_other_office", return_value=None)
@patch("utils.db._find_confident_near_duplicate")
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_save_job_records_a_near_duplicate_link_only(mock_sb, mock_row, mock_find, mock_near, mock_office, mock_env):
    """A near-duplicate short of the same-job rule: the row is left alone, only its link recorded."""
    job = _make_job()
    mock_near.return_value = {
        "id": "existing-near",
        "listing_url": "https://ecoworks.eco.ca/jobs/111",
        "date_posted": "2026-02-20",
        "description": job["description"],
    }
    tables = {}
    mock_sb.table.side_effect = lambda name: tables.setdefault(name, MagicMock(name=name))
    from utils.db import save_job

    status, job_id = save_job(job, "source-id")
    assert status == "skipped"
    assert job_id is None
    for table in tables.values():
        table.insert.assert_not_called()
        table.update.assert_not_called()
    upsert = tables["job_sightings"].upsert
    upsert.assert_called_once()
    row = upsert.call_args.args[0]
    assert row["job_id"] == "existing-near"
    assert row["listing_url"] == job["listing_url"]
    assert row["source_id"] == "source-id"
    assert upsert.call_args.kwargs["on_conflict"] == "listing_url"
    upsert.return_value.execute.assert_called_once()
    mock_near.assert_called_once_with(
        job, organization_id=ANY, source_id="source-id"
    )


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_other_office", return_value=None)
@patch("utils.db._find_confident_near_duplicate")
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_near_duplicate_link_is_logged_as_recorded_only_when_saved(mock_sb, mock_row, mock_find, mock_near, mock_office, mock_env):
    """A failed sighting write is logged as a failure, never as "link recorded"."""
    job = _make_job()
    mock_near.return_value = {"id": "existing-near", "listing_url": "https://ecoworks.eco.ca/jobs/111"}
    from utils.db import save_job

    for fails in (True, False):
        with patch("utils.db._add_sighting", side_effect=RuntimeError("db blip") if fails else None), \
             patch("utils.db.scraper_log") as log:
            assert save_job(job, "source-id") == ("skipped", None)
        lines = " ".join(c.args[0] for c in log.call_args_list)
        assert ("link recorded" in lines) is not fails
        assert ("could not record the link" in lines) is fails


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_other_office")
@patch("utils.db._find_confident_near_duplicate", return_value=None)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_another_office_adds_its_place_instead_of_a_row(mock_sb, mock_row, mock_find, mock_near, mock_office, mock_env):
    """The same posting in another city adds the city to the job and records the link."""
    job = {**_make_job(), "municipality": "Laval", "province": "QC", "lat": 45.6, "lng": -73.7}
    mock_office.return_value = {"id": "existing-office", "listing_url": "https://ecoworks.eco.ca/jobs/111"}
    tables = {}
    mock_sb.table.side_effect = lambda name: tables.setdefault(name, MagicMock(name=name))
    from utils.db import save_job

    assert save_job(job, "source-id") == ("skipped", None)
    name, args = mock_sb.rpc.call_args.args
    assert name == "add_job_location"
    assert args["p_job_id"] == "existing-office"
    assert (args["p_municipality"], args["p_province"], args["p_lat"]) == ("Laval", "QC", 45.6)
    assert args["p_listing_url"] == job["listing_url"]
    assert tables["job_sightings"].upsert.call_args.args[0]["job_id"] == "existing-office"
    for table in tables.values():
        table.insert.assert_not_called()


def test_newer_posting_at_another_office_moves_the_job_date_forward():
    """A repost at an extra city keeps the job on the board; an older one changes nothing."""
    from utils.db import _refresh_office_dates

    existing = {"id": "job-1", "date_posted": "2026-11-01", "close_date": "2026-12-01"}
    with patch("utils.db.supabase") as sb:
        _refresh_office_dates(existing, {"date_posted": "2026-12-20", "close_date": "2027-01-15"})
        update = sb.table.return_value.update.call_args.args[0]
        assert update == {"date_posted": "2026-12-20", "close_date": "2027-01-15"}
        sb.table.return_value.update.return_value.eq.return_value.eq.assert_called_with(
            "date_posted", "2026-11-01"
        )
    with patch("utils.db.supabase") as sb:
        _refresh_office_dates(existing, {"date_posted": "2026-10-01"})
        sb.table.assert_not_called()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_other_office", return_value={"id": "existing-office"})
@patch("utils.db._find_confident_near_duplicate", return_value=None)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_another_office_is_inserted_when_its_place_cannot_be_added(
    mock_sb, mock_row, mock_find, mock_near, mock_office, mock_env
):
    """Fail open: the posting is inserted if adding its place fails."""
    mock_sb.rpc.side_effect = RuntimeError("db blip")
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{"id": "inserted"}])
    from utils.db import save_job

    assert save_job(_make_job(), "source-id") == ("added", "inserted")


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_confident_near_duplicate", side_effect=RuntimeError("db blip"))
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_save_job_fail_opens_when_near_dupe_probe_errors(
    mock_sb, mock_row, mock_find, mock_near, mock_env
):
    """Cover save job fail opens when near dupe probe errors."""
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "inserted-despite-probe-error"}]
    )
    from utils.db import save_job

    status, job_id = save_job(_make_job(), "source-id")
    assert status == "added"
    assert job_id == "inserted-despite-probe-error"
    mock_sb.table.return_value.insert.assert_called_once()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_confident_near_duplicate", return_value=None)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_save_job_inserts_when_near_dupe_probe_finds_nothing(
    mock_sb, mock_row, mock_find, mock_near, mock_env
):
    """Empty-shell same-title candidates must not block insert (probe returns None)."""
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "new-despite-shell"}]
    )
    from utils.db import save_job

    status, job_id = save_job(_make_job(), "source-id")
    assert status == "added"
    assert job_id == "new-despite-shell"


@patch("utils.db.is_truthy_env", return_value=True)  # SHOULD_OVERRIDE_EXISTING=1
@patch("utils.db._find_existing_job", return_value={"id": "existing-uuid-456", "listing_url": "https://example.com/jobs/test-job"})
@patch("utils.db._build_update_row", return_value={})
@patch("utils.db.supabase")
def test_save_job_returns_tuple_on_update(mock_sb, mock_build, mock_find, mock_env):
    """Cover save job returns tuple on update."""
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()
    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id")
    assert status == "updated"
    assert job_id == "existing-uuid-456"


@patch("utils.db.is_truthy_env", return_value=False)  # SHOULD_OVERRIDE_EXISTING=0
@patch("utils.db._find_existing_job", return_value={"id": "existing-uuid-456", "listing_url": "https://example.com/jobs/test-job"})
@patch("utils.db.supabase")
def test_save_job_returns_none_id_on_skip(mock_sb, mock_find, mock_env):
    """Cover save job returns none id on skip."""
    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id")
    assert status == "skipped"
    assert job_id is None


@patch("utils.db.supabase")
def test_save_job_returns_none_id_on_missing_fields(mock_sb):
    """Cover save job returns none id on missing fields."""
    from utils.db import save_job
    status, job_id = save_job({"listing_url": "https://example.com/x"}, "source-id")
    assert status == "skipped"
    assert job_id is None


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db.supabase")
def test_save_job_skips_empty_description_on_insert(mock_sb, mock_find, mock_env):
    """New inserts with empty description must not land thin rows."""
    from utils.db import save_job

    job = _make_job()
    job["description"] = ""
    status, job_id = save_job(job, "source-id")
    assert status == "skipped"
    assert job_id is None
    mock_sb.table.return_value.insert.assert_not_called()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db.supabase")
def test_save_job_holds_thin_posting_on_insert(mock_sb, mock_find, mock_env):
    """A new posting that is only the board's details block is held, not saved."""
    from utils.db import save_job

    job = _make_job()
    job["description"] = (
        "Domaine: Santé et services sociaux 35h semaine heures / semaine "
        "Jour, Temps plein Emploi Permanent En présentiel"
    )
    status, job_id = save_job(job, "source-id")
    assert status == "held"
    assert job_id is None
    mock_sb.table.return_value.insert.assert_not_called()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db.supabase")
def test_save_job_skips_unknown_title_on_insert(mock_sb, mock_find, mock_env):
    """Placeholder titles like Unknown are treated as missing on insert."""
    from utils.db import save_job

    job = _make_job()
    job["job_title"] = "Unknown"
    status, job_id = save_job(job, "source-id")
    assert status == "skipped"
    assert job_id is None
    mock_sb.table.return_value.insert.assert_not_called()


def test_build_update_row_preserves_description_when_scrape_empty(monkeypatch):
    """Override must not wipe a stored description with empty scrape output."""
    monkeypatch.setenv("SHOULD_SUMMARIZE", "0")
    monkeypatch.setenv("SHOULD_CLASSIFY", "0")
    monkeypatch.setenv("SHOULD_GEOCODE", "0")
    monkeypatch.setenv("SHOULD_TAG_SKILLS", "0")
    from utils.db import _build_update_row

    job = _make_job()
    job["description"] = ""
    job["job_title"] = "Unknown"
    existing = {
        "id": "existing-uuid",
        "listing_url": job["listing_url"],
        "job_title": "Original Title",
        "description": "Original full description",
        "summary": None,
        "sse_rating": None,
        "sse_details": None,
        "is_sse": None,
    }
    row = _build_update_row(job, "source-id", existing)
    assert row["description"] == "Original full description"
    assert row["job_title"] == "Original Title"


@patch("utils.db.supabase")
def test_save_job_skips_us_location(mock_sb):
    """Cover save job skips us location."""
    from utils.db import save_job

    job = _make_job()
    job["location"] = "Boston, Massachusetts, United States"
    status, job_id = save_job(job, "source-id")
    assert status == "skipped"
    assert job_id is None
    mock_sb.table.assert_not_called()


# ── job_ids collection in _process_jobs_for_source ────────────────────────────

@patch("scrape.add_url_dedup_variants")
@patch("scrape.log_scrape_run")
@patch("scrape.save_job")
def test_job_ids_collected_from_save_job(mock_save, mock_log, mock_dedup):
    """job_ids in the summary must contain the ids returned by save_job."""
    mock_save.side_effect = [
        ("added", "id-001"),
        ("added", "id-002"),
        ("skipped", None),
    ]

    jobs = [
        {"job_title": "Job 1", "listing_url": "https://example.com/1"},
        {"job_title": "Job 2", "listing_url": "https://example.com/2"},
        {"job_title": "Job 3", "listing_url": "https://example.com/3"},
    ]
    source = {"id": "src-1", "name": "Test Source"}
    existing_urls = set()

    from scrape import ScraperOrchestrator
    orchestrator = ScraperOrchestrator(dry_run=False)
    orchestrator.existing_urls = existing_urls

    result = orchestrator._save_or_compare_jobs(jobs, source)

    assert result["job_ids"] == ["id-001", "id-002"]
    assert result["jobs_added"] == 2


@patch("scrape.add_url_dedup_variants")
@patch("scrape.log_scrape_run")
@patch("scrape.save_job")
def test_job_ids_empty_when_all_skipped(mock_save, mock_log, mock_dedup):
    """If all jobs are skipped, job_ids must be empty so post-processing is not triggered."""
    mock_save.return_value = ("skipped", None)

    jobs = [{"job_title": "Job", "listing_url": "https://example.com/1"}]
    source = {"id": "src-1", "name": "Test Source"}

    from scrape import ScraperOrchestrator
    orchestrator = ScraperOrchestrator(dry_run=False)
    result = orchestrator._save_or_compare_jobs(jobs, source)

    assert result["job_ids"] == []


# ── error return paths ────────────────────────────────────────────────────────

@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_save_job_returns_error_on_non_constraint_insert_failure(mock_sb, mock_row, mock_find, mock_env):
    """A generic insert failure (not a constraint error) returns ('error', None)."""
    mock_sb.table.return_value.insert.return_value.execute.side_effect = Exception("connection timeout")
    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id")
    assert status == "error"
    assert job_id is None


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._build_update_row", return_value={})
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_save_job_returns_error_when_recovery_update_also_fails(mock_sb, mock_row, mock_build, mock_env):
    """Insert fails with a constraint error, recovery lookup finds the row, but the update also fails — returns ('error', None).

    _find_existing_job is called twice: first as the initial existence check (returns None so we
    proceed to insert), then inside the insert error handler as the recovery lookup (returns a row).
    """
    # First call: initial existence check → no existing row, proceed to insert
    # Second call: recovery lookup after constraint error → finds the row
    recovery_row = {"id": "recovered-uuid", "listing_url": "https://example.com/jobs/test-job"}
    with patch("utils.db._find_existing_job", side_effect=[None, recovery_row]):
        mock_sb.table.return_value.insert.return_value.execute.side_effect = Exception("duplicate key value violates unique constraint")
        mock_sb.table.return_value.update.return_value.eq.return_value.execute.side_effect = Exception("update failed")
        from utils.db import save_job
        status, job_id = save_job(_make_job(), "source-id")
    assert status == "error"
    assert job_id is None


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_save_job_returns_error_when_constraint_error_but_no_recovery_row(mock_sb, mock_row, mock_find, mock_env):
    """Insert fails with a constraint error but recovery lookup finds nothing — returns ('error', None)."""
    mock_sb.table.return_value.insert.return_value.execute.side_effect = Exception("unique constraint violation")
    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id")
    assert status == "error"
    assert job_id is None


# ── organization_id integration ───────────────────────────────────────────────


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db.supabase")
def test_save_job_includes_organization_id_when_resolver_returns_id(mock_sb, mock_find, mock_env):
    """When resolver returns an org ID, the insert payload must contain it."""
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "new-uuid"}]
    )

    resolver = MagicMock()
    resolver.resolve.return_value = 77

    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id", resolver=resolver)

    assert status == "added"
    resolver.resolve.assert_called_once()
    insert_data = mock_sb.table.return_value.insert.call_args[0][0]
    assert insert_data.get("organization_id") == 77


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db.supabase")
def test_save_job_organization_id_is_none_when_resolver_returns_none(mock_sb, mock_find, mock_env):
    """When resolver returns None, the insert payload must have organization_id=None."""
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "new-uuid"}]
    )

    resolver = MagicMock()
    resolver.resolve.return_value = None

    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id", resolver=resolver)

    assert status == "added"
    resolver.resolve.assert_called_once()
    insert_data = mock_sb.table.return_value.insert.call_args[0][0]
    assert insert_data.get("organization_id") is None


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db.supabase")
def test_save_job_without_resolver_still_works(mock_sb, mock_find, mock_env):
    """Calling save_job without resolver= keyword works unchanged (backward compatibility)."""
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "new-uuid-456"}]
    )
    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id")
    assert status == "added"
    assert job_id == "new-uuid-456"
    insert_data = mock_sb.table.return_value.insert.call_args[0][0]
    assert insert_data.get("organization_id") is None


@patch("utils.db.is_truthy_env", return_value=True)  # SHOULD_OVERRIDE_EXISTING=1
@patch("utils.db._find_existing_job", return_value={"id": "existing-uuid-789", "listing_url": "https://example.com/jobs/test-job"})
@patch("utils.db._build_update_row", return_value={})
@patch("utils.db.supabase")
def test_save_job_update_includes_organization_id_when_resolver_returns_id(mock_sb, mock_build, mock_find, mock_env):
    """When resolver returns an org ID and the job exists, the update path must include it."""
    resolver = MagicMock()
    resolver.resolve.return_value = 77

    from utils.db import save_job
    status, job_id = save_job(_make_job(), "source-id", resolver=resolver)

    assert status == "updated"
    assert job_id == "existing-uuid-789"
    mock_build.assert_called_with(
        ANY, "source-id", ANY, organization_id=77
    )


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_other_office", return_value={"id": "existing-office", "date_posted": "2026-11-01"})
@patch("utils.db._find_confident_near_duplicate", return_value=None)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_office_save_failures_after_the_place_never_insert_a_row(mock_sb, mock_row, mock_find, mock_near, mock_office, mock_env):
    """A failed date refresh leaves the link unrecorded so it is retried; a failed
    sighting is logged. Neither inserts a second job."""
    job = {**_make_job(), "municipality": "Laval", "province": "QC", "date_posted": "2026-12-20"}
    from utils.db import save_job

    with patch("utils.db._refresh_office_dates", return_value=False), \
         patch("utils.db._add_sighting") as sighting:
        assert save_job(job, "source-id") == ("skipped", None)
    sighting.assert_not_called()

    with patch("utils.db._refresh_office_dates", return_value=True), \
         patch("utils.db._add_sighting", side_effect=RuntimeError("db blip")):
        assert save_job(job, "source-id") == ("skipped", None)
    mock_sb.table.return_value.insert.assert_not_called()
    mock_sb.table.return_value.upsert.assert_not_called()


def test_failed_office_date_refresh_reports_failure():
    from utils.db import _refresh_office_dates

    with patch("utils.db.supabase") as sb, patch("utils.db.scraper_log"):
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.side_effect = RuntimeError("down")
        assert _refresh_office_dates({"id": "j", "date_posted": "2026-11-01"}, {"date_posted": "2026-12-20"}) is False


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_same_job", return_value=(None, False))
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_a_province_wide_posting_is_another_office_not_a_sighting(mock_sb, mock_row, mock_find, mock_same, mock_env):
    """The same text at a Vancouver job and an Alberta-wide posting passes the
    near-duplicate check too; the place is added rather than only the link."""
    from utils import db
    from utils.job_near_dupes import is_confident_duplicate_pair, is_other_office_pair

    body = ("Design stormwater systems for municipal clients. " * 30).strip()
    vancouver = {"id": "vancouver", "job_title": "Civil Engineer", "listing_url": "https://ecoworks.eco.ca/jobs/101",
                 "date_posted": "2026-11-01", "municipality": "Vancouver", "province": "BC",
                 "location": "Vancouver, BC", "description": body}
    alberta = {"organization": "Eco", "job_title": "Civil Engineer", "listing_url": "https://ecoworks.eco.ca/jobs/103",
               "date_posted": "2026-11-02", "municipality": None, "province": "AB", "location": "Alberta",
               "description": body}
    assert is_confident_duplicate_pair(alberta, vancouver) and is_other_office_pair(alberta, vancouver)

    def candidates(job, *, organization_id=None, source_id=None, pair=None):
        pair = pair or is_confident_duplicate_pair
        return vancouver if pair({**job, "source_id": source_id}, vancouver) else None

    with patch.object(db, "_find_confident_near_duplicate", side_effect=candidates), \
         patch.object(db, "_add_office") as add_office, patch.object(db, "_add_sighting") as sighting:
        assert db.save_job(alberta, "source-id") == ("skipped", None)
    add_office.assert_called_once_with(vancouver, alberta, "source-id")
    sighting.assert_not_called()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_a_repost_at_an_extra_office_refreshes_that_office(mock_sb, mock_row, mock_find, mock_env):
    """Found through the job's extra offices: the office's link and the dates
    are refreshed; the main place, link and text are not touched."""
    from utils import db

    same = {"id": "vancouver", "date_posted": "2026-10-01",
            "at_extra_office": {"municipality": "Edmonton", "province": "AB"}}
    with patch.object(db, "_find_same_job", return_value=(same, True)), \
         patch.object(db, "_add_office") as add_office, \
         patch.object(db, "_update_same_job") as update_same, \
         patch.object(db, "_find_other_office") as other_office:
        assert db.save_job({**_make_job(), "date_posted": "2026-12-01"}, "source-id") == ("reposted", None)
    add_office.assert_called_once_with(same, ANY, "source-id")
    update_same.assert_not_called()
    other_office.assert_not_called()
    mock_sb.table.return_value.insert.assert_not_called()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_a_repost_at_an_extra_office_that_cannot_be_saved_is_not_inserted(mock_sb, mock_row, mock_find, mock_env):
    from utils import db

    same = {"id": "vancouver", "at_extra_office": {"municipality": "Edmonton", "province": "AB"}}
    with patch.object(db, "_find_same_job", return_value=(same, False)), \
         patch.object(db, "_add_office", side_effect=RuntimeError("db blip")):
        assert db.save_job(_make_job(), "source-id") == ("error", None)
    mock_sb.table.return_value.insert.assert_not_called()



@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_a_repost_with_only_location_text_refreshes_the_matched_office(mock_sb, mock_row, mock_find, mock_env):
    """"Edmonton, AB" with no city field refreshes Edmonton, not a new province-wide AB office."""
    from utils import db

    same = {"id": "vancouver", "date_posted": "2026-10-01",
            "at_extra_office": {"municipality": "Edmonton", "province": "AB"}}
    job = {**_make_job(), "location": "Edmonton, AB", "municipality": None, "province": "AB",
           "date_posted": "2026-12-20", "lat": 54.0, "lng": -115.0}
    with patch.object(db, "_find_same_job", return_value=(same, False)), \
         patch.object(db, "_add_office") as add_office:
        assert db.save_job(job, "source-id") == ("reposted", None)
    office_job = add_office.call_args.args[1]
    assert (office_job["municipality"], office_job["province"]) == ("Edmonton", "AB")
    assert office_job["lat"] is None  # a province-level point doesn't describe the office


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_an_older_repost_at_an_extra_office_only_records_its_link(mock_sb, mock_row, mock_find, mock_env):
    from utils import db

    same = {"id": "vancouver", "date_posted": "2026-12-20",
            "at_extra_office": {"municipality": "Edmonton", "province": "AB"}}
    job = {**_make_job(), "municipality": "Edmonton", "province": "AB", "date_posted": "2026-11-01"}
    with patch.object(db, "_find_same_job", return_value=(same, False)), \
         patch.object(db, "_add_office") as add_office, \
         patch.object(db, "_add_sighting") as sighting:
        assert db.save_job(job, "source-id") == ("skipped", None)
    add_office.assert_not_called()
    sighting.assert_called_once()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
@patch("utils.db._job_row", return_value={"job_title": "Test Job"})
@patch("utils.db.supabase")
def test_a_repost_at_an_extra_office_whose_dates_did_not_save_is_an_error(mock_sb, mock_row, mock_find, mock_env):
    """The place is saved but the dates are not: reported as an error, not a repost
    (its link is not recorded, so the next scrape tries again), and never inserted."""
    from utils import db

    same = {"id": "vancouver", "at_extra_office": {"municipality": "Edmonton", "province": "AB"}}
    with patch.object(db, "_find_same_job", return_value=(same, False)), \
         patch.object(db, "_refresh_office_dates", return_value=False), \
         patch.object(db, "_add_sighting") as sighting:
        assert db.save_job(_make_job(), "source-id") == ("error", None)
    mock_sb.rpc.assert_called_once()
    sighting.assert_not_called()
    mock_sb.table.return_value.insert.assert_not_called()


def test_add_office_reports_whether_it_finished():
    from utils import db

    with patch("utils.db.supabase"), patch.object(db, "_add_sighting"):
        with patch.object(db, "_refresh_office_dates", return_value=True):
            assert db._add_office({"id": "j"}, {"listing_url": "u"}, "s") is True
        with patch.object(db, "_refresh_office_dates", return_value=False):
            assert db._add_office({"id": "j"}, {"listing_url": "u"}, "s") is False


def test_an_office_reposted_long_after_its_last_posting_counts_a_new_round():
    """As on the main place: back more than NEW_ROUND_DAYS later is a new hiring round."""
    from utils.db import _refresh_office_dates

    existing = {"id": "job-1", "date_posted": "2026-08-01", "posting_rounds": 2}
    with patch("utils.db.supabase") as sb:
        assert _refresh_office_dates(existing, {"date_posted": "2026-12-20"}) is True
        assert sb.table.return_value.update.call_args.args[0] == {"date_posted": "2026-12-20", "posting_rounds": 3}
    with patch("utils.db.supabase") as sb:
        _refresh_office_dates(existing, {"date_posted": "2026-08-20"})
        assert sb.table.return_value.update.call_args.args[0] == {"date_posted": "2026-08-20"}
