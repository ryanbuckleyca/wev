import os
from unittest.mock import MagicMock, patch

import pytest

from scrape import (
    ScraperOrchestrator,
    ScraperResults,
    initialize_runtime_env,
    main,
    run_headcount_canada_download,
)


@pytest.fixture(autouse=True)
def no_real_headcount_download():
    with patch("scrape.run_headcount_canada_download", return_value=0):
        yield


def test_scraper_results_init():
    results = ScraperResults(is_dry_run=True, is_compare_only=False)
    assert results.is_dry_run is True
    assert results.is_compare_only is False
    assert results.summary == []

class MockResponse:
    def __init__(self, data):
        self.data = data

@patch("scrape.supabase")
def test_fetch_sources(mock_supabase):
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse([{"id": "s1", "name": "Source 1"}])
    orchestrator = ScraperOrchestrator()
    sources = orchestrator._fetch_sources()
    assert len(sources) == 1
    assert sources[0]["id"] == "s1"


@patch("scrape.supabase")
def test_fetch_sources_skips_explicit_only_apis_by_default(mock_supabase, monkeypatch):
    """Cover fetch sources skips explicit only apis by default."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    monkeypatch.delenv("HEADCOUNTLABS_SAMPLE_PATH", raising=False)
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [
            {"id": "s1", "name": "GoodWork", "slug": "goodwork"},
            {"id": "s2", "name": "SerpApi Google Jobs", "slug": "serpapi"},
            {"id": "s3", "name": "Apify (Canada Job Bank)", "slug": "apify"},
            {"id": "s4", "name": "The Jobs API", "slug": "thejobsapi"},
            {"id": "s5", "name": "TheirStack", "slug": "theirstack"},
            {"id": "s6", "name": "Headcount Labs", "slug": "headcount"},
        ]
    )
    orchestrator = ScraperOrchestrator()
    sources = orchestrator._fetch_sources()
    assert [s["slug"] for s in sources] == ["goodwork"]


@patch("scrape.supabase")
def test_fetch_sources_skips_headcount_without_api_key(mock_supabase, monkeypatch):
    """Cover fetch sources skips headcount without api key on --apis."""
    monkeypatch.delenv("HEADCOUNTLABS_API_KEY", raising=False)
    monkeypatch.delenv("HEADCOUNTLABS_SAMPLE_PATH", raising=False)
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [
            {"id": "s1", "name": "SerpApi Google Jobs", "slug": "serpapi"},
            {"id": "s2", "name": "Headcount Labs", "slug": "headcount"},
        ]
    )
    orchestrator = ScraperOrchestrator(api_sources=True)
    sources = orchestrator._fetch_sources()
    assert [s["slug"] for s in sources] == ["serpapi"]


@patch("scrape.supabase")
def test_fetch_sources_headcount_explicit_without_key_raises(mock_supabase, monkeypatch):
    """Cover fetch sources headcount explicit without key raises."""
    monkeypatch.delenv("HEADCOUNTLABS_API_KEY", raising=False)
    monkeypatch.delenv("HEADCOUNTLABS_SAMPLE_PATH", raising=False)
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [{"id": "s2", "name": "Headcount Labs", "slug": "headcount"}]
    )
    orchestrator = ScraperOrchestrator(source_slug="headcount")
    with pytest.raises(RuntimeError, match="HEADCOUNTLABS_API_KEY"):
        orchestrator._fetch_sources()


@patch("scrape.supabase")
def test_fetch_sources_explicit_api_slug_still_runs(mock_supabase):
    """Cover fetch sources explicit api slug still runs."""
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [
            {"id": "s1", "name": "GoodWork", "slug": "goodwork"},
            {"id": "s2", "name": "SerpApi Google Jobs", "slug": "serpapi"},
        ]
    )
    orchestrator = ScraperOrchestrator(source_slug="serpapi")
    sources = orchestrator._fetch_sources()
    assert len(sources) == 1
    assert sources[0]["slug"] == "serpapi"


@patch("scrape.supabase")
def test_fetch_sources_apis_flag_runs_all_api_sources_in_order(mock_supabase, monkeypatch):
    """Cover fetch sources apis flag runs all api sources in order."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    monkeypatch.delenv("HEADCOUNTLABS_SAMPLE_PATH", raising=False)
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [
            {"id": "s0", "name": "GoodWork", "slug": "goodwork"},
            {"id": "s3", "name": "The Jobs API", "slug": "thejobsapi"},
            {"id": "s1", "name": "SerpApi Google Jobs", "slug": "serpapi"},
            {"id": "s4", "name": "TheirStack", "slug": "theirstack"},
            {"id": "s2", "name": "Apify (Canada Job Bank)", "slug": "apify"},
            {"id": "s5", "name": "Headcount Labs", "slug": "headcount"},
        ]
    )
    orchestrator = ScraperOrchestrator(api_sources=True)
    sources = orchestrator._fetch_sources()
    assert [s["slug"] for s in sources] == [
        "headcount",
        "serpapi",
        "apify",
        "thejobsapi",
        "theirstack",
    ]


@patch("scrape.supabase")
def test_fetch_sources_rejects_source_and_apis_together(mock_supabase):
    """Cover fetch sources rejects source and apis together."""
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [{"id": "s1", "name": "SerpApi", "slug": "serpapi"}]
    )
    orchestrator = ScraperOrchestrator(source_slug="serpapi", api_sources=True)
    with pytest.raises(RuntimeError, match="either --source"):
        orchestrator._fetch_sources()


@patch("scrape.supabase")
def test_fetch_sources_exact_slug_match(mock_supabase):
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [
            {"id": "s1", "name": "GoodWork", "slug": "goodwork"},
            {"id": "s2", "name": "GoodWork Canada", "slug": "goodwork_canada"},
        ]
    )
    orchestrator = ScraperOrchestrator(source_slug="goodwork")
    sources = orchestrator._fetch_sources()
    assert len(sources) == 1
    assert sources[0]["id"] == "s1"


@patch("scrape.supabase")
def test_fetch_sources_no_partial_slug_match(mock_supabase):
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse(
        [{"id": "s2", "name": "GoodWork Canada", "slug": "goodwork_canada"}]
    )
    orchestrator = ScraperOrchestrator(source_slug="goodwork")
    with pytest.raises(RuntimeError, match="No source found with slug"):
        orchestrator._fetch_sources()

@patch("scrape.supabase")
def test_fetch_sources_empty(mock_supabase):
    mock_supabase.table.return_value.select.return_value.execute.return_value = MockResponse([])
    orchestrator = ScraperOrchestrator()
    with pytest.raises(RuntimeError, match="Could not fetch sources"):
        orchestrator._fetch_sources()

@patch("scrape.fetch_all_rows")
def test_fetch_existing_job_urls(mock_fetch):
    mock_fetch.return_value = [{"listing_url": "https://example.com/job1"}]
    orchestrator = ScraperOrchestrator()
    urls = orchestrator._fetch_existing_job_urls()
    assert "https://example.com/job1" in urls

@patch("scrape.get_scraper_class")
def test_process_single_source_no_class(mock_get_class):
    mock_get_class.return_value = None
    orchestrator = ScraperOrchestrator()
    orchestrator._process_single_source({"id": "s1", "name": "S1"})
    assert len(orchestrator.results.summary) == 0

@patch("scrape.get_scraper_class")
def test_process_single_source_success(mock_get_class):
    mock_scraper_class = MagicMock()
    mock_scraper = mock_scraper_class.return_value
    mock_scraper.fetch_jobs.return_value = [{"job_title": "Job 1", "description": "Body"}]
    mock_get_class.return_value = mock_scraper_class

    orchestrator = ScraperOrchestrator(dry_run=True)
    orchestrator._process_single_source({"id": "s1", "name": "S1"})

    assert len(orchestrator.results.summary) == 1
    assert orchestrator.results.summary[0]["source"] == "S1"
    assert orchestrator.results.summary[0]["jobs_found"] == 1


@patch("scrape.get_scraper_class")
def test_process_single_source_adds_quality_warning(mock_get_class):
    mock_scraper_class = MagicMock()
    mock_scraper = mock_scraper_class.return_value
    mock_scraper.fetch_warnings = []
    mock_scraper.fetch_jobs.return_value = [
        {"job_title": "Unknown", "description": ""},
        {"job_title": "Unknown", "description": ""},
        {"job_title": "Unknown", "description": ""},
    ]
    mock_get_class.return_value = mock_scraper_class

    orchestrator = ScraperOrchestrator(dry_run=True)
    orchestrator._process_single_source({"id": "s1", "name": "S1"})

    warnings = orchestrator.results.summary[0].get("warnings") or []
    assert any("High incomplete scrape rate" in str(w) for w in warnings)
    assert orchestrator.had_failures()

@patch("scrape.save_job")
@patch("scrape.log_scrape_run")
def test_save_or_compare_jobs_live(mock_log, mock_save):
    mock_save.return_value = ("added", "job-1")
    orchestrator = ScraperOrchestrator()
    source = {"id": "s1", "name": "S1"}
    jobs = [{"listing_url": "url1"}]

    res = orchestrator._save_or_compare_jobs(jobs, source)
    assert res["jobs_added"] == 1
    assert res["job_ids"] == ["job-1"]
    mock_log.assert_called_with("s1", 1, 1)

@patch("scrape.save_job")
@patch("scrape.log_scrape_run")
def test_save_or_compare_jobs_lists_held_postings(mock_log, mock_save):
    mock_save.side_effect = [("held", None), ("added", "job-2")]
    orchestrator = ScraperOrchestrator()
    source = {"id": "s1", "name": "S1"}
    jobs = [
        {"listing_url": "url1", "job_title": "Intervenant(e)", "organization": "Org A"},
        {"listing_url": "url2"},
    ]

    res = orchestrator._save_or_compare_jobs(jobs, source)
    assert res["jobs_added"] == 1
    assert res["job_ids"] == ["job-2"]
    assert res["held"] == [
        {"url": "url1", "title": "Intervenant(e)", "organization": "Org A", "attachments": [], "reason": None, "original": None}
    ]
    assert "url1" not in orchestrator.existing_urls


@patch("scrape._log")
def test_final_summary_lists_held_postings(mock_log):
    orchestrator = ScraperOrchestrator()
    orchestrator.results.summary = [{
        "source": "Ma Communauté",
        "jobs_found": 2,
        "jobs_added": 1,
        "jobs_updated": 0,
        "held": [{
            "url": "https://x/1", "title": "Intervenant(e)", "organization": "Org A",
            "attachments": [{"url": "https://x/a.jpg", "status": "kept", "r2": "b/k/a.jpg"}],
        }],
    }]
    orchestrator._print_final_summary()
    out = "\n".join(str(c.args[0]) for c in mock_log.call_args_list)
    assert "- Ma Communauté: Added 1, Updated 0, Held 1" in out
    assert "NEEDS MANUAL REVIEW: 1 new posting(s) held" in out
    assert "[Ma Communauté] Intervenant(e) | Org A" in out
    assert "https://x/1" in out
    assert "attachment (kept): https://x/a.jpg -> b/k/a.jpg" in out


def test_compare_fields():
    orchestrator = ScraperOrchestrator()
    job = {"job_title": "New Title", "location": "Montreal"}
    db_row = {"job_title": "Old Title", "location": "Montreal"}
    diffs = orchestrator._compare_fields(job, db_row)
    assert "job_title" in diffs
    assert diffs["job_title"]["scraped"] == "New Title"
    assert "location" not in diffs

def test_run_catch_up_after_post_scrape():
    """Catch-up drains the backlog after scraping and post-processing new jobs."""
    call_order: list[str] = []
    orchestrator = ScraperOrchestrator()

    with (
        patch.object(orchestrator, "_log_environment_status"),
        patch.object(orchestrator, "_fetch_sources", return_value=[]),
        patch.object(orchestrator, "_fetch_existing_job_urls", return_value=set()),
        patch("utils.organization_resolver.create_resolver"),
        patch.object(
            orchestrator,
            "_run_post_scrape_tasks",
            side_effect=lambda: call_order.append("post_scrape"),
        ),
        patch.object(
            orchestrator,
            "_run_catch_up",
            side_effect=lambda: call_order.append("catch_up"),
        ),
        patch.object(orchestrator, "_print_final_summary"),
    ):
        orchestrator.results.all_job_ids = ["j1"]
        orchestrator.run()

    assert call_order == ["post_scrape", "catch_up"]


@patch("scrape.is_truthy_env", return_value=True)
def test_run_post_scrape_tasks_records_errors(mock_env):

    orchestrator = ScraperOrchestrator()
    orchestrator.results.all_job_ids = ["j1", "j2"]

    with patch("scripts.unified_post_processor.process_jobs_unified") as mock_process:
        mock_process.return_value = {"errors": 2, "processed": 0, "updated": {}, "skipped": 0}
        orchestrator._run_post_scrape_tasks()
        assert orchestrator.post_scrape_errors == 2


@patch("scrape.is_truthy_env", return_value=True)
def test_run_post_scrape_tasks(mock_env):
    from scripts.unified_post_processor import ProcessingOptions

    orchestrator = ScraperOrchestrator()
    orchestrator.results.all_job_ids = ["j1", "j2"]

    with patch("scripts.unified_post_processor.process_jobs_unified") as mock_process:
        orchestrator._run_post_scrape_tasks()
        mock_process.assert_called_once()
        opts = mock_process.call_args[0][0]
        assert isinstance(opts, ProcessingOptions)
        assert opts.job_ids == ["j1", "j2"]

@patch("scrape.Path.exists", return_value=True)
def test_initialize_runtime_env_staging(mock_exists):
    with patch("scrape.load_env_file") as mock_load_file:
        initialize_runtime_env("staging")
        assert mock_load_file.called

@patch("scrape.supabase")
def test_fetch_db_jobs_for_source(mock_supabase):
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MockResponse([
        {"listing_url": "https://example.com/j1", "job_title": "Job 1"}
    ])
    orchestrator = ScraperOrchestrator()
    db_jobs = orchestrator._fetch_db_jobs_for_source("s1")
    assert "https://example.com/j1" in db_jobs
    assert db_jobs["https://example.com/j1"]["job_title"] == "Job 1"

@patch("scrape.supabase")
def test_fetch_db_jobs_for_source_empty(mock_supabase):
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = MockResponse([])
    orchestrator = ScraperOrchestrator()
    db_jobs = orchestrator._fetch_db_jobs_for_source("s1")
    assert db_jobs == {}

@patch("scrape.normalize_listing_url", side_effect=lambda x: x)
def test_run_compare_dry_run(mock_norm):
    orchestrator = ScraperOrchestrator(dry_run=True, compare_only=True)
    with patch.object(orchestrator, "_fetch_db_jobs_for_source") as mock_fetch_db:
        mock_fetch_db.return_value = {
            "url1": {"job_title": "Old Title", "listing_url": "url1"}
        }
        jobs = [
            {"job_title": "New Title", "listing_url": "url1"},
            {"job_title": "New Job", "listing_url": "url2"}
        ]
        res = orchestrator._run_compare_dry_run(jobs, {"id": "s1", "name": "S1"})
        assert res["jobs_found"] == 2
        assert res["new"] == 1
        assert res["source"] == "S1"

def test_handle_fatal_error():
    orchestrator = ScraperOrchestrator()
    with patch("scrape._log") as mock_log:
        with pytest.raises(SystemExit) as e:
            orchestrator._handle_fatal_error(Exception("Fatal!"))
        assert e.value.code == 1
        mock_log.assert_any_call("❌ FATAL ERROR: Fatal!")

def test_handle_source_error():
    orchestrator = ScraperOrchestrator()
    mock_scraper = MagicMock()
    with patch("scrape._log") as mock_log:
        orchestrator._handle_source_error(Exception("Source Error"), mock_scraper, "S1")
        mock_log.assert_any_call("❌ Error scraping S1: Source Error")
    assert orchestrator.had_failures()


def test_had_failures_false_when_no_errors():
    orchestrator = ScraperOrchestrator()
    orchestrator.results.summary.append({"source": "S1", "jobs_found": 1, "jobs_added": 1})
    assert not orchestrator.had_failures()

def test_cleanup_scraper():
    orchestrator = ScraperOrchestrator()
    mock_scraper = MagicMock()
    orchestrator._cleanup_scraper(mock_scraper)
    mock_scraper.close_browser.assert_called_once()

    # Should not crash if scraper is None
    orchestrator._cleanup_scraper(None)

@patch("scrape.is_truthy_env", return_value=False)
def test_log_tagging_status_disabled(mock_env):
    orchestrator = ScraperOrchestrator()
    with patch("scrape._log") as mock_log:
        orchestrator._log_tagging_status("VAR", "Label", "RE_VAR")
        mock_log.assert_called_with("Label: disabled")

@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
def test_main_flow(mock_orch_class, mock_init):
    mock_orch = mock_orch_class.return_value
    mock_orch.post_scrape_errors = 0
    mock_orch.had_failures.return_value = False
    with patch("scrape.parse_args") as mock_args:
        args = MagicMock()
        args.prod = False
        args.publish = False
        args.staging = False
        args.env = "local"
        args.dry_run = True
        args.compare = False
        args.provider = "groq"
        args.max_jobs = 5
        args.headed = True
        args.vpn = True
        args.list_sources = False
        args.slug = None
        args.apis = False
        mock_args.return_value = args

        main()

        assert os.environ["LLM_PROVIDER"] == "groq"
        assert os.environ["MAX_JOBS_PER_SOURCE"] == "5"
        assert os.environ["SCRAPER_HEADED"] == "1"
        assert os.environ["SCRAPER_VPN_MODE"] == "1"
        mock_orch_class.assert_called_once()
        kwargs = mock_orch_class.call_args.kwargs
        assert kwargs.get("api_sources") is False
        mock_orch.run.assert_called_once()


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
def test_main_exits_3_when_only_some_sources_failed(mock_orch_class, mock_init):
    """scrape:prod carries on after status 3 only; a crash exits 1."""
    mock_orch_class.return_value.had_failures.return_value = True
    with patch("sys.argv", ["scrape.py", "--env", "local"]), pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 3


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
def test_main_forwards_apis_flag(mock_orch_class, mock_init):
    """Cover main forwards apis flag."""
    mock_orch = mock_orch_class.return_value
    mock_orch.post_scrape_errors = 0
    mock_orch.had_failures.return_value = False
    with patch("scrape.parse_args") as mock_args:
        args = MagicMock()
        args.prod = False
        args.publish = False
        args.staging = False
        args.env = "local"
        args.dry_run = True
        args.compare = False
        args.provider = None
        args.max_jobs = None
        args.headed = False
        args.vpn = False
        args.list_sources = False
        args.slug = None
        args.apis = True
        mock_args.return_value = args

        main()

        mock_orch_class.assert_called_once()
        assert mock_orch_class.call_args.kwargs.get("api_sources") is True
        mock_orch.run.assert_called_once()


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
def test_main_vpn_does_not_force_headed_mode(mock_orch_class, mock_init, monkeypatch):
    monkeypatch.delenv("SCRAPER_HEADED", raising=False)
    mock_orch = mock_orch_class.return_value
    mock_orch.post_scrape_errors = 0
    mock_orch.had_failures.return_value = False
    with patch("scrape.parse_args") as mock_args:
        args = MagicMock()
        args.prod = False
        args.publish = False
        args.staging = False
        args.env = "local"
        args.dry_run = True
        args.compare = False
        args.provider = None
        args.max_jobs = None
        args.headed = False
        args.vpn = True
        args.list_sources = False
        args.slug = None
        args.apis = False
        mock_args.return_value = args

        main()

        assert "SCRAPER_HEADED" not in os.environ
        assert os.environ["SCRAPER_VPN_MODE"] == "1"
        mock_orch.run.assert_called_once()


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
@pytest.mark.parametrize("argv", [["--prod"], ["--publish"]])
def test_main_refuses_production(mock_orch_class, mock_init, monkeypatch, argv):
    monkeypatch.setenv("CONFIRM_PROD_RUN", "YES")
    with patch("sys.argv", ["scrape.py", *argv]), pytest.raises(SystemExit) as exc:
        main()
    assert "publish:prod" in str(exc.value.code)
    mock_orch_class.assert_not_called()


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
@pytest.mark.parametrize(
    ("argv", "downloads"),
    [
        ([], 1),
        (["--dry-run"], 0),
        (["--env", "staging"], 0),
        (["--source", "mac"], 0),
        (["--apis"], 0),
        # A capped test run leaves the archive alone: the pull has no limit of its own.
        (["--max-jobs", "5"], 0),
    ],
)
def test_main_updates_headcount_archive_on_local_scrapes(mock_orch_class, mock_init, monkeypatch, argv, downloads):
    mock_orch_class.return_value.had_failures.return_value = False
    with (
        patch.dict("os.environ"),
        patch("sys.argv", ["scrape.py", *argv]),
        patch("scrape.run_headcount_canada_download", return_value=0) as download,
    ):
        main()
    assert download.call_count == downloads


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
def test_main_without_headcount_key_skips_archive_and_succeeds(mock_orch_class, mock_init, monkeypatch):
    """A contributor without a Headcount key still gets a passing full local scrape."""
    monkeypatch.delenv("HEADCOUNTLABS_API_KEY", raising=False)
    mock_orch_class.return_value.had_failures.return_value = False
    with (
        patch.dict("os.environ"),
        # A developer's own .env must not bring the key back.
        patch("scrape.ensure_env_loaded"),
        patch("sys.argv", ["scrape.py"]),
        patch("scrape.run_headcount_canada_download", side_effect=run_headcount_canada_download) as download,
        patch("scrape.subprocess.run") as run,
    ):
        main()
    download.assert_called_once()
    run.assert_not_called()
    mock_orch_class.return_value.run.assert_called_once()


@pytest.mark.parametrize("argv", [["--dry-r"], ["--comp"], ["--list-sour"], ["--en=staging"], ["--stagin"]])
def test_options_must_be_spelled_out(argv):
    from scrape import parse_args

    with patch("sys.argv", ["scrape.py", *argv]), pytest.raises(SystemExit) as exc:
        parse_args()
    assert exc.value.code == 2


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
def test_main_reports_archive_failure_as_partial(mock_orch_class, mock_init):
    """A failed Headcount archive pull is a partial failure, not a crash."""
    from scrape import PARTIAL_FAILURE_EXIT

    mock_orch_class.return_value.had_failures.return_value = False
    with (
        patch.dict("os.environ"),
        patch("sys.argv", ["scrape.py"]),
        patch("scrape.run_headcount_canada_download", return_value=1),
        patch("scrape._log") as log,
        pytest.raises(SystemExit) as exc,
    ):
        main()
    assert exc.value.code == PARTIAL_FAILURE_EXIT
    mock_orch_class.return_value.run.assert_called_once()
    messages = " ".join(str(call.args[0]) for call in log.call_args_list)
    assert "archive download failed" in messages
    assert "database scrape itself finished without failures" in messages


@patch("scrape.initialize_runtime_env")
@patch("scrape.ScraperOrchestrator")
def test_main_names_both_failures_when_archive_and_scrape_fail(mock_orch_class, mock_init):
    """When both parts fail, the closing line says so instead of blaming only the archive."""
    from scrape import PARTIAL_FAILURE_EXIT

    mock_orch_class.return_value.had_failures.return_value = True
    with (
        patch.dict("os.environ"),
        patch("sys.argv", ["scrape.py"]),
        patch("scrape.run_headcount_canada_download", return_value=1),
        patch("scrape._log") as log,
        pytest.raises(SystemExit) as exc,
    ):
        main()
    assert exc.value.code == PARTIAL_FAILURE_EXIT
    messages = " ".join(str(call.args[0]) for call in log.call_args_list)
    assert "the database scrape also had failures" in messages


def test_ctrl_c_ends_a_scrape_that_is_using_the_browser(tmp_path):
    """Closing the browser after KeyboardInterrupt never returns: the scrape spun on
    at full CPU after its terminal had moved on."""
    import signal
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    script = tmp_path / "wait_in_browser.py"
    script.write_text(
        f"""
import signal, sys
sys.path.insert(0, {str(root)!r})
import scrape
from scrapers.base import BaseScraper

class Waiting(BaseScraper):
    def open_listings_page(self, page):
        print("ready", flush=True)
        page.wait_for_timeout(60_000)

    def upload_error_screenshot_from_page(self, *args, **kwargs):
        pass

signal.signal(signal.SIGINT, scrape._stop_now)
Waiting({{"name": "Test", "url": "https://example.org"}}).fetch_jobs()
""",
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [sys.executable, str(script)],
        cwd=root,
        # Hidden, whatever other tests set: CI has no screen.
        env={k: v for k, v in os.environ.items() if k not in ("SCRAPER_HEADED", "SCRAPER_VPN_MODE")},
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        assert any(line.strip() == "ready" for line in process.stdout)
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(timeout=10) == 130
    finally:
        if process.poll() is None:
            process.kill()


@patch("scrape.supabase")
def test_hidden_board_that_meets_a_check_is_read_again_in_a_visible_browser(_supabase):
    made = []

    class Board:
        force_headed_on_vpn = False
        needs_visible_browser = False

        def __init__(self, _source):
            made.append(self)
            self.jobs = []
            self.close_browser = MagicMock()

        def fetch_jobs(self):
            if self.force_headed_on_vpn:
                assert "https://example.org/a" in self.existing_urls
                return [*self.jobs, {"listing_url": "https://example.org/b"}]
            self.jobs.append({"listing_url": "https://example.org/a"})
            self.needs_visible_browser = True
            raise Exception("Cloudflare challenge page detected")

    orchestrator = ScraperOrchestrator(dry_run=True)
    with patch("scrape.get_scraper_class", return_value=Board), \
            patch.object(orchestrator, "_save_or_compare_jobs", return_value={}) as saved:
        assert orchestrator._process_single_source({"id": "s1", "name": "Board"}) is False
    assert len(made) == 2
    made[0].close_browser.assert_called_once()
    saved_urls = [job["listing_url"] for job in saved.call_args.args[0]]
    assert saved_urls == ["https://example.org/a", "https://example.org/b"]


@pytest.mark.parametrize("read, kept", [([{"listing_url": "https://example.org/a"}], True), ([], False)])
@patch("scrape.supabase")
def test_jobs_already_read_are_kept_when_the_check_is_not_cleared(_supabase, read, kept):
    class Board:
        force_headed_on_vpn = False
        needs_visible_browser = False

        def __init__(self, _source):
            self.jobs = []
            self.close_browser = MagicMock()

        def fetch_jobs(self):
            if not self.force_headed_on_vpn:
                self.jobs.extend(read)
                self.needs_visible_browser = True
            raise Exception("Cloudflare challenge page detected")

    orchestrator = ScraperOrchestrator(dry_run=True)
    with patch("scrape.get_scraper_class", return_value=Board), \
            patch.object(orchestrator, "_handle_source_error") as failed, \
            patch.object(orchestrator, "_save_or_compare_jobs", return_value={}) as saved:
        orchestrator._process_single_source({"id": "s1", "name": "Board"})
    assert saved.called is kept and failed.called is not kept
    if kept:
        assert saved.call_args.args[0] == read
        assert "Cloudflare" in orchestrator.results.summary[0]["warnings"][0]
