"""Tests for scrape completeness helpers and batch health signals."""

from utils.job_quality import (
    HOLD_THIN_POSTING,
    assess_scraped_jobs,
    insert_completeness_issues,
    is_usable_description,
    is_usable_job_title,
    posting_text,
    preserve_core_fields_on_empty_scrape,
    quality_warning_for_batch,
    review_hold_reason,
)

# Real cases from production (Ma Communauté, Eco Canada).
_DETAILS_ONLY = (
    "Domaine: Santé et services sociaux 35h semaine heures / semaine "
    "Jour, Temps plein Emploi Permanent En présentiel"
)
_FILE_NAME_ONLY = (
    "DP_Adjoint _Administratif Domaine: Administration et gestion, Agriculture "
    "et agroalimentaire 32-40 heures / semaine Jour, Temps plein Emploi Permanent "
    "En présentiel"
)
_SHORT_REAL = (
    "LGL Limited is seeking a seasoned Intermediate Biologist to lead meaningful "
    "ecological projects, shape Canadian environmental research, deliver "
    "high-quality reports and mentor junior field staff across the region."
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


def test_posting_text_drops_board_details_block():
    assert posting_text(_DETAILS_ONLY) == ""
    assert posting_text(_FILE_NAME_ONLY) == "DP_Adjoint _Administratif"
    body = "Vous animerez les ateliers du soir. " * 6
    assert posting_text(body + _DETAILS_ONLY) == body.strip()


def test_posting_text_keeps_domaine_inside_long_text():
    """Only a short block at the very end is the board's details block."""
    text = "Domaine: le poste couvre " + "beaucoup de tâches variées. " * 30
    assert posting_text(text) == " ".join(text.split())


def test_posting_text_strips_tags():
    assert posting_text("<p>Job Description - Mining Engineer</p> <h1></h1>") == (
        "Job Description - Mining Engineer"
    )


def test_review_hold_reason_holds_thin_postings():
    assert review_hold_reason({"description": _DETAILS_ONLY}) == HOLD_THIN_POSTING
    assert review_hold_reason({"description": _FILE_NAME_ONLY}) == HOLD_THIN_POSTING
    assert (
        review_hold_reason({"description": "Appel à candidatures Occasionnel heures / semaine"})
        == HOLD_THIN_POSTING
    )


def test_review_hold_reason_keeps_short_real_postings():
    assert review_hold_reason({"description": _SHORT_REAL}) is None


def test_review_hold_reason_leaves_empty_to_completeness_check():
    assert review_hold_reason({"description": ""}) is None
    assert review_hold_reason({}) is None


def test_report_thin_postings_lists_only_thin_jobs():
    from scripts.report_thin_postings import thin_jobs

    jobs = [
        {"id": "a", "source_id": "s1", "job_title": "Intervenant(e)", "description": _DETAILS_ONLY},
        {"id": "b", "source_id": "s2", "job_title": "Biologist", "description": _SHORT_REAL},
        {"id": "c", "source_id": "s3", "job_title": "Empty", "description": ""},
    ]
    rows = thin_jobs(jobs, {"s1": "Ma Communauté", "s2": "Eco Canada"})
    assert [r["id"] for r in rows] == ["a", "c"]
    assert rows[0]["board"] == "Ma Communauté"
    assert rows[1]["board"] == "s3"
