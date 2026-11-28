"""Tests for scrape completeness helpers and batch health signals."""

from utils.job_quality import (
    assess_scraped_jobs,
    insert_completeness_issues,
    is_usable_description,
    is_usable_job_title,
    preserve_core_fields_on_empty_scrape,
    quality_warning_for_batch,
)


def test_usable_title_rejects_placeholders():
    assert is_usable_job_title("Program Manager")
    assert not is_usable_job_title("")
    assert not is_usable_job_title("  ")
    assert not is_usable_job_title("Unknown")
    assert not is_usable_job_title("unknown")
    assert not is_usable_job_title("N/A")


def test_usable_description_requires_non_whitespace():
    assert is_usable_description("<p>Full role details here.</p>")
    assert not is_usable_description("")
    assert not is_usable_description(None)
    assert not is_usable_description("   ")


def test_insert_completeness_issues():
    assert insert_completeness_issues(
        {"job_title": "Role", "description": "Body text"}
    ) == []
    assert insert_completeness_issues(
        {"job_title": "Unknown", "description": "Body"}
    ) == ["job_title"]
    assert insert_completeness_issues(
        {"job_title": "Role", "description": ""}
    ) == ["description"]
    assert set(
        insert_completeness_issues({"job_title": "Unknown", "description": ""})
    ) == {"job_title", "description"}


def test_preserve_core_fields_on_empty_scrape():
    existing = {
        "job_title": "Kept Title",
        "description": "Kept description body",
    }
    row = {"job_title": "Unknown", "description": ""}
    out = preserve_core_fields_on_empty_scrape(row, existing)
    assert out["job_title"] == "Kept Title"
    assert out["description"] == "Kept description body"


def test_preserve_does_not_block_real_updates():
    existing = {"job_title": "Old", "description": "Old body"}
    row = {"job_title": "New Title", "description": "New body text"}
    out = preserve_core_fields_on_empty_scrape(row, existing)
    assert out["job_title"] == "New Title"
    assert out["description"] == "New body text"


def test_assess_and_quality_warning():
    jobs = [
        {"job_title": "A", "description": "desc"},
        {"job_title": "Unknown", "description": ""},
        {"job_title": "B", "description": ""},
        {"job_title": "C", "description": "ok"},
    ]
    stats = assess_scraped_jobs(jobs)
    assert stats["total"] == 4
    assert stats["incomplete"] == 2
    assert stats["empty_description"] == 2
    assert stats["unusable_title"] == 1
    warning = quality_warning_for_batch(jobs)
    assert warning is not None
    assert "High incomplete scrape rate" in warning


def test_quality_warning_skips_small_batches():
    jobs = [
        {"job_title": "Unknown", "description": ""},
        {"job_title": "Unknown", "description": ""},
    ]
    assert quality_warning_for_batch(jobs) is None
