"""Tests for compensation field wiring in _job_row (task 5.3)."""
from typing import TypedDict
from unittest.mock import patch

import pytest

from lib.compensation import CompensationExtraction


class _ExtractionDefaults(TypedDict, total=False):
    unit_text: str | None
    min_value: int | None
    max_value: int | None
    hours_per_week: int | None
    currency: str | None
    raw_note: str | None
    confidence: float


def _base_job(**overrides):
    job = {
        "job_title": "Software Engineer",
        "organization": "Acme Corp",
        "listing_url": "https://example.com/jobs/1",
        "description": "A great job.",
        "date_posted": "2026-01-01",
        "close_date": "2026-02-01",
        "location": "Montreal, QC",
        "employment_type": "FULL_TIME",
        "wage": "$60,000 / year",
    }
    job.update(overrides)
    return job


def _make_extraction(**overrides: object) -> CompensationExtraction:
    defaults: _ExtractionDefaults = {
        "unit_text": "YEAR",
        "min_value": 6000000,
        "max_value": 7500000,
        "hours_per_week": None,
        "currency": "CAD",
        "raw_note": None,
        "confidence": 0.95,
    }
    for key in overrides:
        if key not in defaults:
            raise TypeError(f"_make_extraction() got unexpected keyword argument '{key}'")
    defaults.update(overrides)  # type: ignore[typeddict-item]  # overrides validated above
    return CompensationExtraction(**defaults)


# ── wage present: structured fields populated ─────────────────────────────────

@patch("utils.db.extract_and_guard")
def test_job_row_populates_compensation_fields(mock_extract):
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row
    row = _job_row(_base_job(), "src-1")

    assert row["unit_text"] == "YEAR"
    assert row["min_value"] == 6000000
    assert row["max_value"] == 7500000
    assert row["hours_per_week"] is None
    assert row["compensation_meta"]["confidence"] == 0.95
    assert row["compensation_meta"]["raw"] == "$60,000 / year"
    assert row["compensation_meta"]["currency"] == "CAD"
    assert "notes" not in row["compensation_meta"]


@patch("utils.db.extract_and_guard")
def test_job_row_includes_notes_when_raw_note_present(mock_extract):
    mock_extract.return_value = _make_extraction(
        unit_text=None, min_value=None, max_value=None,
        currency="USD", raw_note="$50k USD", confidence=0.8,
    )
    from utils.db import _job_row
    row = _job_row(_base_job(wage="$50k USD"), "src-1")

    assert row["unit_text"] is None
    assert row["compensation_meta"]["notes"] == "$50k USD"


@patch("utils.db.extract_and_guard")
def test_job_row_preserves_raw_wage_unchanged(mock_extract):
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row
    row = _job_row(_base_job(wage="$60,000 / year"), "src-1")

    assert row["wage"] == "$60,000 / year"


# ── wage absent: all five fields are None ─────────────────────────────────────

@patch("utils.db.extract_and_guard")
def test_job_row_nulls_compensation_when_wage_is_none(mock_extract):
    from utils.db import _job_row
    row = _job_row(_base_job(wage=None), "src-1")

    mock_extract.assert_not_called()
    assert row["unit_text"] is None
    assert row["min_value"] is None
    assert row["max_value"] is None
    assert row["hours_per_week"] is None
    assert row["compensation_meta"] is None


@patch("utils.db.extract_and_guard")
def test_job_row_nulls_compensation_when_wage_is_empty_string(mock_extract):
    from utils.db import _job_row
    row = _job_row(_base_job(wage=""), "src-1")

    mock_extract.assert_not_called()
    assert row["unit_text"] is None
    assert row["compensation_meta"] is None


# ── extraction raises: graceful degradation ───────────────────────────────────

@patch("utils.db.extract_and_guard", side_effect=RuntimeError("LLM timeout"))
def test_job_row_graceful_degradation_on_extraction_error(mock_extract):
    from utils.db import _job_row
    row = _job_row(_base_job(), "src-1")

    assert row["unit_text"] is None
    assert row["min_value"] is None
    assert row["max_value"] is None
    assert row["hours_per_week"] is None
    assert row["compensation_meta"] is None
    # raw wage must still be preserved
    assert row["wage"] == "$60,000 / year"


# ── work_type: NOT NULL + Python .get(None) pitfall ─────────────────────────


@patch("utils.db.extract_and_guard")
def test_job_row_coerces_null_work_type(mock_extract):
    """dict.get('work_type', 'office') returns None when key exists with value None."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row

    j = _base_job()
    j["work_type"] = None
    row = _job_row(j, "src-1")
    assert row["work_type"] == "office"
    assert "is_remote" not in row


@patch("utils.db.extract_and_guard")
def test_job_row_preserves_valid_work_type(mock_extract):
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row

    j = _base_job()
    j["work_type"] = "hybrid"
    row = _job_row(j, "src-1")
    assert row["work_type"] == "hybrid"


@patch("utils.db.extract_and_guard")
def test_job_row_invalid_work_type_falls_back_to_office(mock_extract):
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row

    j = _base_job()
    j["work_type"] = "onsite"
    row = _job_row(j, "src-1")
    assert row["work_type"] == "office"


@patch("utils.db.extract_and_guard")
def test_job_row_includes_extra_when_present(mock_extract):
    """Cover job row includes extra when present."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row

    extra = {"source_dump": {"provider_id": "x", "via": "LinkedIn"}}
    row = _job_row(_base_job(extra=extra), "src-1")
    assert row["extra"] == extra


@patch("utils.db.extract_and_guard")
def test_job_row_omits_extra_when_absent(mock_extract):
    """Cover job row omits extra when absent."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row

    row = _job_row(_base_job(), "src-1")
    assert "extra" not in row


@patch("utils.db.extract_and_guard")
def test_job_row_omits_empty_dict_extra(mock_extract):
    """Empty dict extra must not be written onto the row."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row

    row = _job_row(_base_job(extra={}), "src-1")
    assert "extra" not in row


@patch("utils.db.extract_and_guard")
def test_job_row_omits_truthy_non_dict_extra(mock_extract):
    """Truthy non-dict extra values are ignored (not coerced)."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _job_row

    row = _job_row(_base_job(extra="not-a-dict"), "src-1")
    assert "extra" not in row
    row2 = _job_row(_base_job(extra=1), "src-1")
    assert "extra" not in row2


@patch("utils.db.extract_and_guard")
def test_build_update_row_omits_extra_when_no_new_dump(mock_extract):
    """Existing dump is preserved by omitting extra when the scrape has none."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _build_update_row

    existing = {
        "id": "job-1",
        "extra": {"source_dump": {"provider_id": "old"}},
        "job_title": "Software Engineer",
    }
    row = _build_update_row(_base_job(), "src-1", existing)
    assert "extra" not in row


@patch("utils.db.extract_and_guard")
def test_build_update_row_includes_new_extra_dump(mock_extract):
    """A new provider dump is written onto the update payload."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _build_update_row

    existing = {
        "id": "job-1",
        "extra": {"source_dump": {"provider_id": "old"}},
        "job_title": "Software Engineer",
    }
    new_extra = {"source_dump": {"provider_id": "new", "via": "LinkedIn"}}
    row = _build_update_row(_base_job(extra=new_extra), "src-1", existing)
    assert row.get("extra") == new_extra


_REAL_POSTING = ("Nous recherchons une personne pour animer des ateliers d'alphabétisation populaire, "
                 "accompagner les participants dans leurs démarches et participer à la vie associative.")


@patch("utils.db.extract_and_guard")
def test_a_thin_posting_that_gets_real_text_has_its_skills_extracted_again(mock_extract):
    mock_extract.return_value = _make_extraction()
    from utils.db import _build_update_row

    thin = {"id": "job-1", "description": "Domaine: Santé et services sociaux 35h semaine", "skills_raw": [], "skills": []}
    row = _build_update_row(_base_job(description=_REAL_POSTING), "src-1", thin)
    assert row["skills_raw"] is None
    assert row["skills"] is None
    # Not when it was already a real posting (an empty list there is the model's answer).
    real = {"id": "job-1", "description": _REAL_POSTING, "skills_raw": []}
    assert "skills_raw" not in _build_update_row(_base_job(description=_REAL_POSTING + " Bienvenue!"), "src-1", real)


@patch("utils.db.extract_and_guard")
@pytest.mark.parametrize("tag_skills", ["0", "1"])
def test_override_rescrape_keeps_matched_skills(mock_extract, monkeypatch, tag_skills):
    """The existing-row lookup loads skills so an override update does not blank them."""
    mock_extract.return_value = _make_extraction()
    monkeypatch.setenv("SHOULD_TAG_SKILLS", tag_skills)
    monkeypatch.setenv("SHOULD_RE_TAG_SKILLS", "0")
    from utils.db import _EXISTING_JOB_COLUMNS, _build_update_row

    assert "skills" in [column.strip() for column in _EXISTING_JOB_COLUMNS.split(",")]
    existing = {"id": "job-1", "description": _REAL_POSTING, "skills_raw": ["CRM"], "skills": ["uri-1"]}
    row = _build_update_row(_base_job(description=_REAL_POSTING), "src-1", existing)
    assert row["skills"] == ["uri-1"]


@patch("utils.db.extract_and_guard")
def test_a_rescrape_without_dates_keeps_the_stored_dates(mock_extract):
    mock_extract.return_value = _make_extraction()
    from utils.db import _build_update_row, _job_row

    assert _job_row(_base_job(date_posted="", close_date=" "), "src-1")["date_posted"] is None
    row = _build_update_row(_base_job(date_posted="", close_date=""), "src-1", {"id": "job-1"})
    assert "date_posted" not in row and "close_date" not in row
    assert _build_update_row(_base_job(), "src-1", {"id": "job-1"})["date_posted"] == "2026-01-01"


@patch("utils.db.extract_and_guard")
def test_new_posting_text_means_language_requirements_are_read_again(mock_extract):
    """Stored requirements quote the old text, so a re-scrape with new text clears them."""
    mock_extract.return_value = _make_extraction()
    from utils.db import _build_update_row

    same = _build_update_row(_base_job(), "src-1", {"id": "job-1", "description": "A great job."})
    assert "language_required" not in same
    changed = _build_update_row(
        _base_job(description="A great job. Bilingual French/English required."),
        "src-1",
        {"id": "job-1", "description": "A great job."},
    )
    assert changed["language_required"] is None


def test_job_row_holds_a_guessed_salary_until_confirmed():
    """A guess is saved with no figures, the wage text and the note kept."""
    from utils.db import _job_row
    row = _job_row(_base_job(wage="$78-$80,000"), "src-1")

    assert (row["unit_text"], row["min_value"], row["max_value"]) == (None, None, None)
    assert row["wage"] == "$78-$80,000"
    assert row["compensation_meta"]["notes"].startswith("to confirm: ")


def test_job_row_keeps_a_plainly_read_salary():
    from utils.db import _job_row
    row = _job_row(_base_job(wage="$45,000 - $55,000 per year"), "src-1")

    assert (row["unit_text"], row["min_value"], row["max_value"]) == ("YEAR", 4_500_000, 5_500_000)


def _confirmed(wage):
    return {
        "id": "job-1", "job_title": "Software Engineer", "wage": wage,
        "compensation_meta": {"notes": "confirmed by a person: read 78 as 78,000"},
    }


def test_rescrape_keeps_pay_a_person_confirmed():
    """Re-scraping the same wage text must not hold back a confirmed salary again."""
    from utils.db import _build_update_row
    row = _build_update_row(_base_job(wage="$78-$80,000"), "src-1", _confirmed("$78-$80,000"))
    for column in ("unit_text", "min_value", "max_value", "hours_per_week", "compensation_meta"):
        assert column not in row


def test_rescrape_rereads_pay_when_the_wage_text_changed():
    from utils.db import _build_update_row
    row = _build_update_row(_base_job(wage="$82,000 per year"), "src-1", _confirmed("$78-$80,000"))
    assert (row["unit_text"], row["min_value"]) == ("YEAR", 8_200_000)


def test_rescrape_without_wage_text_keeps_the_stored_pay():
    """A scrape that lost the wage text must not wipe pay (a confirmed salary above all)."""
    from utils.db import _build_update_row
    row = _build_update_row(_base_job(wage=None), "src-1", _confirmed("$78-$80,000"))
    for column in ("wage", "unit_text", "min_value", "max_value", "hours_per_week", "compensation_meta"):
        assert column not in row


def test_job_row_leaves_unmatched_skills_null():
    """[] means "matched, no hits"; a job saved that way was never matched later."""
    from utils.db import _job_row

    job = {
        "organization": "Org",
        "job_title": "Title",
        "location": "Toronto, ON",
        "listing_url": "https://example.com/1",
        "description": "Full posting.",
        "employment_type": "full-time",
        "wage": None,
    }
    assert _job_row(job, "source-1")["skills"] is None
    assert _job_row({**job, "skills": ["uri-1"]}, "source-1")["skills"] == ["uri-1"]
