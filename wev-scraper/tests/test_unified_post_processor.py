from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts.unified_post_processor import (
    ProcessingOptions,
    _build_update_data,
    _enqueue_job_match_recalc,
    _needs_processing,
    _needs_skills_reextract,
    _touches_match_relevant,
    _try_db_write,
    is_transient_db_error,
    main,
    process_jobs_unified,
)
from utils.prod_env import resolve_prod_env_path


def test_resolve_prod_env_path_finds_repo_root_env(tmp_path: Path):
    repo_root = tmp_path / "repo"
    script_path = repo_root / "wev-scraper" / "scripts" / "unified_post_processor.py"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    (repo_root / ".env.production").write_text("ENV=prod\n")

    assert resolve_prod_env_path(script_path) == repo_root / ".env.production"


def test_build_update_data():
    job_result = {
        "summary": "Job summary",
        "values": ["Ambition"],
        "values_rated": [{"value": "Ambition", "rank": 1}],
        "is_sse": True,
        "sse_confidence": 0.9,
        "sse_details": "Reasoning"
    }
    sse_org_job = {"organizations": {"is_sse": True}, "language": "en"}

    # Task all
    data = _build_update_data("all", job_result, sse_org_job)
    assert data["summary"] == "Job summary"
    # A job's values are its employer's: never written from the posting pass.
    assert "values" not in data and "values_rated" not in data
    assert data["is_sse"] is True
    assert "Reasoning" in data["sse_details"]

    # Task summary only
    data = _build_update_data("summary", job_result)
    assert "summary" in data
    assert "values" not in data

    # Task sse only
    data = _build_update_data("sse", job_result, sse_org_job)
    assert "is_sse" in data
    assert "summary" not in data

    # Task language
    job_result["language"] = "fr"
    data = _build_update_data("language", job_result)
    assert data["language"] == "fr"

    # Task all: Language is added when valid and differing
    data = _build_update_data("all", job_result, {"language": "en", "organizations": {"is_sse": True}})
    assert data["language"] == "fr"

    # Task all: Language clobbering prevention (invalid or None language)
    job_result["language"] = None
    data = _build_update_data("all", job_result, {"language": "en", "organizations": {"is_sse": True}})
    assert "language" not in data

    # Task all: Invalid language does not overwrite
    job_result["language"] = "de"
    data = _build_update_data("all", job_result, {"language": "en", "organizations": {"is_sse": True}})
    assert "language" not in data


def test_build_update_data_keeps_only_quoted_benefits_and_qualifications():
    description = (
        "We offer extended health and dental coverage. "
        "A bachelor's degree in social work is required, plus two years of case management."
    )
    job_result = {
        "benefits": [
            {"label": "extended health", "quote": "extended health and dental coverage"},
            {"label": "pension", "quote": "a defined-benefit pension"},
        ],
        "qualifications": [
            {"kind": "education", "label": "bachelor's degree", "quote": "A bachelor's degree in social work"},
            {"kind": "experience", "label": "five years", "quote": "five years of management experience"},
            {"kind": "license", "label": "driver's license", "quote": "A bachelor's degree in social work"},
        ],
    }
    data = _build_update_data("all", job_result, {"description": description, "language": "en", "organizations": {"is_sse": True}})
    assert data["benefits"] == [
        {"label": "extended health", "quote": "extended health and dental coverage"}
    ]
    assert data["qualifications"] == [
        {
            "kind": "education",
            "label": "bachelor's degree",
            "quote": "A bachelor's degree in social work",
        }
    ]


def test_build_update_data_gates_job_sse_on_org():
    job_result = {
        "is_sse": True,
        "sse_confidence": 0.9,
        "sse_details": "Mission-flavored role",
        "flags": [],
    }

    gated = _build_update_data("sse", job_result, {"organizations": {"is_sse": False}})
    assert gated["is_sse"] is False
    assert "gated_by_org_is_sse" in gated["sse_details"]
    assert "Gated: employer organization is not SSE." in gated["sse_details"]

    deferred = _build_update_data("sse", job_result, {"organizations": {"is_sse": None}})
    assert "is_sse" not in deferred
    assert "sse_details" not in deferred

    deferred_missing = _build_update_data("sse", job_result, {})
    assert "is_sse" not in deferred_missing

    allowed = _build_update_data("sse", job_result, {"org_is_sse": True})
    assert allowed["is_sse"] is True
    assert "gated_by_org_is_sse" not in allowed["sse_details"]

    no_claim = _build_update_data(
        "sse",
        {"is_sse": False, "sse_confidence": 0.2, "sse_details": "No"},
        {"organizations": {"is_sse": True}},
    )
    assert no_claim["is_sse"] is False


def test_build_update_data_persists_empty_skills_raw():
    """Thin teasers return [] — must write so we do not re-extract forever."""
    data = _build_update_data("skills", {"skills_raw": []})
    assert data["skills_raw"] == []

    data = _build_update_data("all", {"skills_raw": ["  CRM  ", "", "grant writing"]})
    assert [s["label"] for s in data["skills_raw"]] == ["CRM", "grant writing"]

    data = _build_update_data("skills", {"summary": "x"})
    assert "skills_raw" not in data


def test_needs_skills_reextract_treats_empty_list_as_done():
    opts = ProcessingOptions(task="skills")
    base = {"description": "Full posting with duties."}

    assert _needs_skills_reextract({**base, "skills_raw": None}, opts) is True
    assert _needs_skills_reextract(base, opts) is True  # key missing
    assert _needs_skills_reextract({**base, "skills_raw": []}, opts) is False
    assert _needs_skills_reextract({**base, "skills_raw": ["CRM"]}, opts) is False

    below = ProcessingOptions(task="skills", reextract_skills_below=3)
    assert _needs_skills_reextract({**base, "skills_raw": ["a"]}, below) is True
    assert _needs_skills_reextract({**base, "skills_raw": ["a", "b", "c"]}, below) is False

    force = ProcessingOptions(task="skills", force_reextract_skills=True)
    assert _needs_skills_reextract({**base, "skills_raw": []}, force) is True
    assert _needs_skills_reextract({"description": "", "skills_raw": None}, opts) is False


def test_is_transient_db_error():
    e = Exception("timeout")
    e.code = "53000"
    assert is_transient_db_error(e) is True

    e.code = "08001"
    assert is_transient_db_error(e) is True

    e.code = "503"
    assert is_transient_db_error(e) is True

    e.code = "57014"
    assert is_transient_db_error(e) is True

    e.code = "40P01"
    assert is_transient_db_error(e) is True

    e.code = "500"
    assert is_transient_db_error(e) is False

    e.code = "42703" # Not transient
    assert is_transient_db_error(e) is False

    assert is_transient_db_error(TimeoutError()) is True


def test_touches_match_relevant_recognises_only_match_columns():
    assert _touches_match_relevant({"summary": "S"}) is False
    assert _touches_match_relevant({"language": "en"}) is False
    assert _touches_match_relevant({"sse_details": "{}"}) is False
    # Job values are no longer read: they come from the employer.
    assert _touches_match_relevant({"values": ["Ambition"]}) is False
    assert _touches_match_relevant({"values_rated": []}) is False
    assert _touches_match_relevant({"skills": ["S1"]}) is True
    assert _touches_match_relevant({"work_type": "Remote"}) is True
    assert _touches_match_relevant({"lat": 45.5}) is True
    assert _touches_match_relevant({"lng": -73.5}) is True
    assert _touches_match_relevant({"municipality": "Montréal"}) is True
    assert _touches_match_relevant({"province": "QC"}) is True
    assert _touches_match_relevant({"geocode_accuracy_type": "rooftop"}) is True


def test_needs_processing_all_skips_complete_sse_false():
    job = {
        "summary": "Done",
        "values": ["V1"],
        "is_sse": False,
        "sse_details": "",
        "language": "en",
    }
    assert _needs_processing(job, ProcessingOptions(task="all")) is False


def test_needs_processing_all_requires_language():
    job = {
        "summary": "Done",
        "values": ["V1"],
        "is_sse": False,
        "language": "de",
    }
    assert _needs_processing(job, ProcessingOptions(task="all")) is True


def test_needs_processing_all_does_not_trigger_skills_without_explicit_opt_in():
    """Default 'all' run must not queue historical jobs (skills_raw IS NULL)."""
    job = {
        "summary": "Done",
        "values": ["V1"],
        "is_sse": False,
        "language": "en",
        "description": "A full posting with skills content.",
        "skills_raw": None,  # column just added — never extracted
    }
    # Without explicit opt-in, a NULL skills_raw must not trigger re-processing.
    assert _needs_processing(job, ProcessingOptions(task="all")) is False

    # With explicit opt-in, it should trigger.
    opts_force = ProcessingOptions(task="all", force_reextract_skills=True)
    assert _needs_processing(job, opts_force) is True

    opts_below = ProcessingOptions(task="all", reextract_skills_below=5)
    assert _needs_processing(job, opts_below) is True

@patch("scripts.unified_post_processor.supabase")
def test_try_db_write_success(mock_supabase):
    mock_table = mock_supabase.table.return_value

    _try_db_write({"id": "j1"}, {"summary": "S"}, mock_supabase)
    mock_table.update.assert_called_with({"summary": "S"})


@patch("scripts.unified_post_processor.supabase")
def test_try_db_write_retries_57014_then_succeeds(mock_supabase):
    """A transient 57014 statement_timeout on first attempt is retried and succeeds."""
    mock_table = mock_supabase.table.return_value
    call_count = 0

    def _fake_update_call(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            timeout_err = Exception("statement_timeout: canceling statement due to statement timeout")
            timeout_err.code = "57014"
            raise timeout_err
        return MagicMock()

    (mock_table.update.return_value.eq.return_value.execute.side_effect) = _fake_update_call

    _try_db_write({"id": "j1"}, {"summary": "S"}, mock_supabase)

    # Retry decorator should have triggered multiple execute() calls (1 fail + 1 success)
    assert call_count >= 2


@patch("scripts.unified_post_processor.supabase")
def test_enqueue_job_match_recalc_calls_rpc(mock_supabase):
    _enqueue_job_match_recalc("j1", mock_supabase)
    mock_supabase.rpc.assert_called_once_with(
        "enqueue_job_match_recalc", {"p_job_id": "j1"}
    )
    mock_supabase.rpc.return_value.execute.assert_called_once_with()


@patch("scripts.unified_post_processor.supabase")
def test_enqueue_job_match_recalc_swallows_missing_rpc(mock_supabase):
    mock_supabase.rpc.side_effect = Exception("function does not exist")
    _enqueue_job_match_recalc("j1", mock_supabase)

@patch("scripts.unified_post_processor.get_unified_processor")
@patch("scripts.unified_post_processor.supabase")
def test_process_jobs_unified_success(mock_supabase, mock_get_processor):
    mock_processor = mock_get_processor.return_value
    mock_processor.process_jobs.return_value = {
        "results": [{"summary": "S1", "values": ["V1"], "is_sse": True, "language": "en"}],
        "provider": "groq"
    }

    mock_jobs = [{"id": "j1", "summary": None, "values": None, "is_sse": None,
                  "sse_details": None, "language": None, "scraped_at": "2026-01-01T00:00:00"}]

    # _fetch_jobs without job_ids: .select().order().limit().execute()
    (mock_supabase.table.return_value
     .select.return_value
     .order.return_value
     .limit.return_value
     .execute.return_value.data) = mock_jobs

    res = process_jobs_unified(ProcessingOptions(task="all", page_limit=1))

    assert res["processed"] == 1
    assert res["updated"]["summary"] == 1
    assert res["provider_used"] == "groq"


@patch("scripts.unified_post_processor.get_unified_processor")
@patch("scripts.unified_post_processor.supabase")
def test_process_jobs_unified_skips_already_processed(mock_supabase, mock_get_processor):
    # Job already has all required fields filled
    mock_jobs = [{"id": "j1", "summary": "Done", "values": ["V1"], "is_sse": True,
                  "sse_details": "Done", "language": "en",
                  "scraped_at": "2026-01-01T00:00:00"}]

    (mock_supabase.table.return_value
     .select.return_value
     .order.return_value
     .limit.return_value
     .execute.return_value.data) = mock_jobs

    res = process_jobs_unified(ProcessingOptions(task="all"))
    assert res["processed"] == 0  # No jobs filtered for processing
    assert res["skipped"] == 1


@patch("scripts.unified_post_processor.get_unified_processor")
@patch("scripts.unified_post_processor.supabase")
def test_process_jobs_unified_batch_result_mismatch(mock_supabase, mock_get_processor):
    mock_processor = mock_get_processor.return_value
    mock_processor.process_jobs.return_value = {
        "results": [{"summary": "Only one"}],
        "provider": "groq",
    }

    mock_jobs = [
        {"id": "j1", "summary": None, "values": None, "is_sse": None, "language": None,
         "scraped_at": "2026-01-01T00:00:00"},
        {"id": "j2", "summary": None, "values": None, "is_sse": None, "language": None,
         "scraped_at": "2026-01-01T00:00:00"},
    ]

    (mock_supabase.table.return_value
     .select.return_value
     .order.return_value
     .limit.return_value
     .execute.return_value.data) = mock_jobs

    res = process_jobs_unified(ProcessingOptions(task="all", page_limit=2))

    assert res["processed"] == 0
    assert res["errors"] == 2


@patch("scripts.unified_post_processor._write_skills_review")
@patch("scripts.unified_post_processor.get_unified_processor")
@patch("scripts.unified_post_processor.supabase")
def test_process_jobs_unified_rethrows_daily_quota_exhausted(mock_supabase, mock_get_processor, mock_review):
    from llm.cooldown import DailyQuotaExhaustedError

    mock_processor = mock_get_processor.return_value
    mock_processor.process_jobs.side_effect = DailyQuotaExhaustedError(
        ["gemini", "groq"], cause=Exception("429 perday")
    )

    mock_jobs = [
        {"id": "j1", "summary": None, "values": None, "is_sse": None, "language": None,
         "scraped_at": "2026-01-01T00:00:00"},
        {"id": "j2", "summary": None, "values": None, "is_sse": None, "language": None,
         "scraped_at": "2026-01-01T00:00:00"},
    ]

    (mock_supabase.table.return_value
     .select.return_value
     .order.return_value
     .limit.return_value
     .execute.return_value.data) = mock_jobs

    with pytest.raises(DailyQuotaExhaustedError) as caught:
        process_jobs_unified(ProcessingOptions(task="all", page_limit=2))

    assert mock_processor.process_jobs.call_count == 1
    assert caught.value.partial["deferred"] == 2
    assert caught.value.partial["processed"] == 0
    # The skills saved before the quota ran out still get their review file.
    mock_review.assert_called_once()


@patch("scripts.unified_post_processor.get_unified_processor")
@patch("scripts.unified_post_processor.supabase")
def test_process_jobs_unified_records_model_fallback(mock_supabase, mock_get_processor):
    mock_processor = mock_get_processor.return_value
    mock_processor.process_jobs.return_value = {
        "results": [{"summary": "S1", "values": ["V1"], "is_sse": True, "language": "en"}],
        "provider": "gemini-3.5-flash-lite",
        "fallbacks": [{"provider": "gemini-3.6-flash", "reason": "free-tier daily quota"}],
    }
    mock_jobs = [{
        "id": "j1", "summary": None, "values": None, "is_sse": None,
        "sse_details": None, "language": None, "scraped_at": "2026-01-01T00:00:00",
    }]
    (mock_supabase.table.return_value
     .select.return_value
     .order.return_value
     .limit.return_value
     .execute.return_value.data) = mock_jobs

    res = process_jobs_unified(ProcessingOptions(task="all", page_limit=1))

    assert res["provider_used"] == "gemini-3.5-flash-lite"
    assert res["fallbacks"] == [{"provider": "gemini-3.6-flash", "reason": "free-tier daily quota"}]


@patch("scripts.unified_post_processor.process_jobs_unified")
def test_main_cli(mock_process):
    mock_process.return_value = {
        "processed": 5,
        "skipped": 0,
        "provider_used": "groq",
        "updated": {"summary": 0, "values": 0, "sse": 0, "language": 0, "skills_raw": 0},
        "errors": 0
    }
    with patch("sys.argv", ["unified_post_processor.py", "--task", "sse", "--page-limit", "5"]):
        with patch("scripts.unified_post_processor.argparse.ArgumentParser.parse_args") as mock_args:
            args = MagicMock()
            args.task = "sse"
            args.page_limit = 5
            args.job_id = None
            args.dry_run = False
            args.prod = False
            args.publish = False
            args.verbose = False
            args.since_days = None
            args.force_language_reprocess = False
            args.reextract_skills_below = None
            args.force_reextract_skills = False
            mock_args.return_value = args

            main()
            mock_process.assert_called_with(
                ProcessingOptions(
                    task="sse",
                    page_limit=5,
                    job_ids=[],
                    dry_run=False,
                    verbose=False,
                    since_days=None,
                    force_language_reprocess=False,
                    reextract_skills_below=None,
                    force_reextract_skills=False,
                )
            )


@patch("scripts.unified_post_processor.process_jobs_unified")
def test_main_cli_accepts_limit_alias(mock_process):
    mock_process.return_value = {
        "processed": 0,
        "skipped": 0,
        "provider_used": "groq",
        "updated": {"summary": 0, "values": 0, "sse": 0, "language": 0, "skills_raw": 0},
        "errors": 0,
    }

    with patch("sys.argv", ["unified_post_processor.py", "--task", "sse", "--limit", "5"]):
        main()

    mock_process.assert_called_once_with(
        ProcessingOptions(
            task="sse",
            page_limit=5,
            job_ids=[],
            dry_run=False,
            verbose=False,
            since_days=None,
            force_language_reprocess=False,
            reextract_skills_below=None,
            force_reextract_skills=False,
        )
    )


@patch("scripts.unified_post_processor.process_jobs_unified")
def test_main_cli_accepts_prod_flag(mock_process):
    mock_process.return_value = {
        "processed": 0,
        "skipped": 0,
        "provider_used": "groq",
        "updated": {"summary": 0, "values": 0, "sse": 0, "language": 0, "skills_raw": 0},
        "errors": 0,
    }

    with patch("sys.argv", ["unified_post_processor.py", "--task", "sse", "--prod", "--dry-run"]):
        main()

    mock_process.assert_called_once()


def test_terms_leaves_columns_null_when_model_omits_them():
    job = {"description": "We offer extended health and dental coverage.", "benefits": None, "qualifications": None}
    data = _build_update_data("terms", {"benefits": []}, job)
    assert data["benefits"] == []  # the model looked and found none
    assert "qualifications" not in data  # the model did not answer: retry later


def test_all_does_not_erase_stored_benefits_with_an_empty_result():
    stored = [{"label": "extended health", "quote": "extended health and dental coverage"}]
    job = {"description": "We offer extended health and dental coverage.", "language": "en",
           "benefits": stored, "qualifications": [], "organizations": {"is_sse": True}}
    result = {"benefits": [{"label": "pension", "quote": "a defined-benefit pension"}], "qualifications": []}
    data = _build_update_data("all", result, job)
    assert "benefits" not in data and "qualifications" not in data


def test_short_quotes_count_only_as_whole_words():
    from scripts.unified_post_processor import _grounded_mentions

    description = "Group RRSP matching. MBA preferred. Dental from day one. Apply via our portal."
    items = [
        {"label": "RRSP", "quote": "RRSP"},
        {"label": "Dental", "quote": "Dental"},
        {"label": "PTO", "quote": "rta"},  # inside "portal": not a word on its own
    ]
    assert [i["label"] for i in _grounded_mentions(items, description)] == ["RRSP", "Dental"]
    quals = [{"kind": "education", "label": "MBA", "quote": "MBA"}]
    assert _grounded_mentions(quals, description, kinds={"education", "experience"})[0]["label"] == "MBA"


def test_terms_are_written_only_from_a_posting_read_whole():
    from llm.unified_provider import UNIFIED_MAX_DESC_CHARS

    cut = "x " * UNIFIED_MAX_DESC_CHARS + "Benefits: dental coverage."
    job = {"description": cut, "language": "en", "benefits": None, "qualifications": None,
           "organizations": {"is_sse": True}}
    data = _build_update_data("all", {"benefits": [], "qualifications": []}, job)
    assert "benefits" not in data and "qualifications" not in data
    # A long posting that fits (60,000 characters of text, not 8,000) is read whole.
    whole = {**job, "description": "<p>" + "x " * 20000 + "</p><p>Benefits: dental coverage.</p>"}
    data = _build_update_data("all", {"benefits": [{"label": "dental", "quote": "dental coverage"}],
                                      "qualifications": []}, whole)
    assert data["benefits"] == [{"label": "dental", "quote": "dental coverage"}]


def test_terms_skips_postings_too_long_to_read_whole():
    from llm.unified_provider import TERMS_MAX_DESC_CHARS
    from scripts.unified_post_processor import ProcessingOptions, _needs_processing

    opts = ProcessingOptions(task="terms")
    job = {"is_sse": True, "benefits": None, "qualifications": None}
    assert _needs_processing({**job, "description": "Dental."}, opts) is True
    assert _needs_processing({**job, "description": "x" * (TERMS_MAX_DESC_CHARS + 1)}, opts) is False


def test_empty_terms_from_a_fallback_that_cuts_prompts_are_not_saved():
    job = {"description": "We offer dental coverage.", "language": "en", "benefits": None, "qualifications": None,
           "organizations": {"is_sse": True}}
    result = {"benefits": [], "qualifications": []}
    assert "benefits" not in _build_update_data("terms", result, job, provider="ollama")
    assert _build_update_data("terms", result, job, provider="gemini-3.6-flash")["benefits"] == []


def test_empty_terms_only_fill_columns_still_null_in_the_database():
    from scripts.unified_post_processor import _try_db_write

    calls = []

    class Q:
        def __init__(self, payload):
            self.payload, self.filters = payload, []

        def eq(self, col, val):
            self.filters.append(("eq", col))
            return self

        def is_(self, col, val):
            self.filters.append(("is", col))
            return self

        def execute(self):
            calls.append((self.payload, self.filters))

    db = type("DB", (), {"table": lambda self, _: type("T", (), {"update": lambda self, p: Q(p)})()})()
    _try_db_write({"id": "j1"}, {"summary": "s", "benefits": [], "qualifications": [{"kind": "education"}]}, db)
    assert calls[0] == ({"summary": "s", "qualifications": [{"kind": "education"}]}, [("eq", "id")])
    assert calls[1] == ({"benefits": []}, [("eq", "id"), ("is", "benefits")])


def test_unified_prompt_does_not_ask_for_work_values():
    """A job's values are its employer's, so the posting prompt never asks for them."""
    from llm.prompts import get_unified_prompt_instructions, get_unified_system_prompt
    from llm.unified_provider import UnifiedJobProcessor

    proc = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    proc.max_desc_chars = 1000
    prompt = proc._build_unified_prompt([{"job_title": "Cook", "description": "Cook meals."}])
    for text in (prompt, get_unified_system_prompt(True), get_unified_prompt_instructions(True)):
        assert "values" not in text.lower()


def test_parser_discards_values_the_model_volunteers():
    from llm.unified_provider import UnifiedJobProcessor

    proc = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    response = '[{"index": 1, "summary": "S", "language": "en", "values": ["Ambition"]}]'
    parsed = proc._parse_unified_response(response, expected_jobs=1)
    items = parsed.get("results") or parsed.get("items") or parsed
    assert "Ambition" not in str(items)



def test_a_posting_with_only_the_boards_details_block_gets_no_skills():
    thin = {"description": "Domaine: Santé et services sociaux 35h semaine heures / semaine Jour, "
                           "Temps plein Emploi Permanent En présentiel"}
    data = _build_update_data("skills", {"skills_raw": ["intervention psychosociale"]}, thin)
    assert data["skills_raw"] == []
    full = {"description": "Nous recherchons une personne pour animer des ateliers d'alphabétisation "
                           "populaire, accompagner les participants dans leurs démarches et participer "
                           "à la vie associative de l'organisme. Excellente connaissance du français."}
    data = _build_update_data(
        "skills", {"skills_raw": [{"label": "alphabétisation populaire", "quote": "alphabétisation populaire"}]}, full
    )
    assert data["skills_raw"] == [
        {"label": "alphabétisation populaire", "quote": "alphabétisation populaire", "verified": True}
    ]


def test_a_thin_posting_gets_no_skills_even_when_the_model_leaves_them_out():
    thin = {"description": "Domaine: Santé et services sociaux 35h semaine Emploi Permanent En présentiel"}
    assert _build_update_data("skills", {"summary": "x"}, thin)["skills_raw"] == []


def test_an_empty_posting_with_made_up_skills_is_picked_up_to_clear_them():
    from scripts.unified_post_processor import ProcessingOptions, _needs_skills_reextract

    force = ProcessingOptions(task="skills", force_reextract_skills=True)
    assert _needs_skills_reextract({"description": "", "skills_raw": ["club de lecture"]}, force)
    assert not _needs_skills_reextract({"description": "", "skills_raw": []}, force)
    assert not _needs_skills_reextract({"description": "", "skills_raw": ["x"]}, ProcessingOptions(task="skills"))
    assert _build_update_data("skills", {"skills_raw": ["club de lecture"]}, {"description": ""})["skills_raw"] == []


_POSTING = {
    "id": "job-1",
    "job_title": "Kitchen Lead",
    "listing_url": "https://example.org/job",
    "description": "You will provide coaching, mentorship and training to front-line staff. "
    "A valid Food Handler Certificate is required. You listen carefully. You will plan weekly "
    "menus for two community kitchens and lead the Monday meal service with volunteers.",
}


def test_each_skill_keeps_its_quote_and_whether_it_was_found():
    answer = {"skills_raw": [
        {"label": "staff coaching", "quote": "provide coaching, mentorship and training"},
        {"label": "active listening", "quote": "You listen carefully"},
        {"label": "budget management", "quote": "manage the kitchen budget"},
    ]}
    skills = _build_update_data("skills", answer, _POSTING)["skills_raw"]
    assert [(s["label"], s["verified"]) for s in skills] == [
        ("staff coaching", True), ("active listening", True), ("budget management", False)
    ]


def test_an_unverified_skill_is_listed_for_review():
    from utils.skill_review import unverified

    skills = [{"label": "a", "quote": "x", "verified": True}, {"label": "b", "quote": None, "verified": False}]
    rows = unverified(_POSTING, skills)
    assert [(r["label"], r["id"], r["link"]) for r in rows] == [("b", "job-1", "https://example.org/job")]


def test_a_credential_is_stored_as_a_qualification():
    answer = {"qualifications": [
        {"kind": "credential", "label": "Food Handler Certificate", "quote": "Food Handler Certificate"},
    ]}
    data = _build_update_data("terms", answer, _POSTING, "gemini")
    assert data["qualifications"] == [
        {"label": "Food Handler Certificate", "quote": "Food Handler Certificate", "kind": "credential"}
    ]


def test_a_skills_pass_keeps_the_credentials_it_moved_to_qualifications():
    answer = {
        "skills_raw": [{"label": "staff coaching", "quote": "provide coaching"}],
        "qualifications": [
            {"kind": "credential", "label": "Food Handler Certificate", "quote": "Food Handler Certificate"}
        ],
    }
    data = _build_update_data("skills", answer, _POSTING, "gemini")
    assert [q["kind"] for q in data["qualifications"]] == ["credential"]


_STORED_QUALIFICATIONS = [
    {"kind": "education", "label": "culinary diploma", "quote": "culinary diploma"},
    {"kind": "credential", "label": "first aid", "quote": "first aid"},
]


def test_a_fallback_skills_pass_adds_its_licence_to_stored_qualifications():
    job = {**_POSTING, "qualifications": _STORED_QUALIFICATIONS, "benefits": None}
    answer = {
        "skills_raw": [{"label": "staff coaching", "quote": "provide coaching"}],
        "qualifications": [
            {"kind": "credential", "label": "Food Handler Certificate", "quote": "Food Handler Certificate"},
            # Already stored (case and spacing differ): not added twice.
            {"kind": "credential", "label": "First  Aid", "quote": "coaching"},
            # Education and experience still wait for a whole read.
            {"kind": "experience", "label": "kitchen work", "quote": "community kitchens"},
        ],
        "benefits": [{"label": "meals", "quote": "meal service"}],
    }
    for provider in ("groq", "ollama"):
        data = _build_update_data("skills", answer, job, provider)
        assert data["qualifications"] == _STORED_QUALIFICATIONS + [
            {"label": "Food Handler Certificate", "quote": "Food Handler Certificate", "kind": "credential"}
        ]
        assert "benefits" not in data


def test_a_partial_read_without_credentials_leaves_qualifications_alone():
    answer = {"skills_raw": [{"label": "staff coaching", "quote": "provide coaching"}], "qualifications": []}
    for stored in (None, [], _STORED_QUALIFICATIONS):
        job = {**_POSTING, "qualifications": stored}
        assert "qualifications" not in _build_update_data("skills", answer, job, "groq")
    # A licence the posting does not mention is not added either.
    made_up = {"qualifications": [{"kind": "credential", "label": "CPR", "quote": "CPR level C"}]}
    assert "qualifications" not in _build_update_data("all", made_up, {**_POSTING, "qualifications": None}, "ollama")


def test_a_long_posting_keeps_its_licence_even_with_gemini():
    from llm.unified_provider import UNIFIED_MAX_DESC_CHARS

    job = {**_POSTING, "description": _POSTING["description"] + " x" * UNIFIED_MAX_DESC_CHARS,
           "qualifications": None}
    answer = {"qualifications": [
        {"kind": "credential", "label": "Food Handler Certificate", "quote": "Food Handler Certificate"},
    ]}
    data = _build_update_data("skills", answer, job, "gemini")
    assert [q["label"] for q in data["qualifications"]] == ["Food Handler Certificate"]


def test_a_whole_gemini_read_still_replaces_qualifications():
    job = {**_POSTING, "qualifications": _STORED_QUALIFICATIONS}
    answer = {"qualifications": [
        {"kind": "credential", "label": "Food Handler Certificate", "quote": "Food Handler Certificate"},
    ]}
    data = _build_update_data("skills", answer, job, "gemini")
    assert data["qualifications"] == [
        {"label": "Food Handler Certificate", "quote": "Food Handler Certificate", "kind": "credential"}
    ]


def test_the_model_reads_posting_text_not_markup():
    from utils.job_quality import description_text
    from utils.job_values_prompts import format_job_chunks

    html_posting = (
        '<p><img src="data:image/jpeg;base64,' + "A" * 20000 + '"></p>'
        "<h2>Qualifications</h2><ul><li>Advanced program management skills</li>"
        "<li>Proficiency with Microsoft 365</li></ul><script>track()</script>"
    )
    assert description_text(html_posting) == (
        "Qualifications\nAdvanced program management skills\nProficiency with Microsoft 365"
    )
    chunk = format_job_chunks([{"description": html_posting}], max_desc_chars=8000)[0]
    assert "Microsoft 365" in chunk and "base64" not in chunk


def test_a_long_posting_is_read_to_the_end():
    from llm.unified_provider import UNIFIED_MAX_DESC_CHARS

    assert UNIFIED_MAX_DESC_CHARS >= 60000
