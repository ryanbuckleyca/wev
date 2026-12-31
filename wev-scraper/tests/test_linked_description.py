"""Following a posting's own link to its full job description."""

from unittest.mock import MagicMock

import pytest

import utils.linked_description as linked
from utils.job_quality import (
    HOLD_US_WORK_AUTHORIZATION,
    needs_us_work_authorization,
    review_hold_reason,
)
from utils.linked_description import full_description_links, names_job, with_full_description
from utils.org_values import PublicFile

URL = "https://org.example/jobs/lead.pdf"
FULL = "Program Lead\nDuties include running programs with partners. " + "Plans and reports monthly. " * 20


@pytest.mark.parametrize("source, expected", [
    (f'<a href="{URL}">Click here</a> for a detailed job description', [URL]),
    (f'<p><a href="{URL}" target="_blank">Full Job Description </a></p>', [URL]),
    ('<a href="/jobs/lead.pdf">complete job description</a>', [URL]),
    (f"View the full Job Description [HERE!]({URL})", [URL]),
    (f"Full job posting details: {URL}. We offer benefits.", [URL]),
    (f'Pour la <a href="{URL}">description de poste complète</a>', [URL]),
    (f'Voir <a href="{URL}">l’offre complète</a>', [URL]),
    # Another link's words, a nearby but separate item, and unrelated links.
    (f'<a href="https://org.example/apply">Apply</a> or see the <a href="{URL}">full description</a>', [URL]),
    (f'<li>Full job description</li><li><a href="{URL}">Benefits</a></li>', []),
    (f'<a href="{URL}">Learn about us</a>', []),
    ('<a href="mailto:a@org.example">Full job description</a>', []),
    ("A full job description is available on request.", []),
    ("", []),
    (None, []),
])
def test_finds_the_link(source, expected):
    assert full_description_links(source, "https://org.example/posting") == expected


def _serve(monkeypatch, text, content_type="application/pdf"):
    asked = []

    def fetch(url, **_):
        asked.append(url)
        return PublicFile(url, content_type, text.encode(), "utf-8")

    monkeypatch.setattr(linked, "fetch_public_file", fetch)
    monkeypatch.setattr(linked, "pdf_text", lambda data: data.decode())
    return asked


SUMMARY = f"We are hiring a lead. Full job description: {URL}"


def test_adds_the_linked_text(monkeypatch):
    asked = _serve(monkeypatch, FULL)
    text, link = with_full_description(SUMMARY, "Program Lead")
    assert asked == [URL] and link == URL
    assert text.startswith(SUMMARY) and "Duties include" in text


def test_text_added_to_an_html_posting_is_escaped(monkeypatch):
    _serve(monkeypatch, "Program Lead <script>x</script>\nDuties of the role go here in full.")
    text, _ = with_full_description(f'<p><a href="{URL}">Full job description</a></p>', "Program Lead")
    assert "<p>Program Lead &lt;script&gt;" in text


def test_a_web_page_is_added_without_its_menus(monkeypatch):
    _serve(monkeypatch, f"<nav>Donate now</nav><main><h1>Lead</h1><p>{FULL}</p><footer>Contact</footer></main>", "text/html")
    text, _ = with_full_description(SUMMARY, "Program Lead")
    assert "Duties include" in text and "Donate" not in text and "Contact" not in text


@pytest.mark.parametrize("page", ["Our careers page lists many openings.", ""])
def test_a_page_about_something_else_is_not_added(monkeypatch, page):
    _serve(monkeypatch, page)
    assert with_full_description(SUMMARY, "Program Lead") == (SUMMARY, None)


def test_text_already_in_the_posting_is_not_repeated(monkeypatch):
    _serve(monkeypatch, FULL)
    whole = f"{FULL}\nFull job description: {URL}"
    assert with_full_description(whole, "Program Lead") == (whole, None)


def test_names_job():
    assert names_job("Job title: Lead, Programs", "Program Lead / Programs Lead")
    assert not names_job("Anything", None)


def test_scraper_finds_a_link_its_text_has_lost(monkeypatch):
    """Boards read as plain text keep "click here" but not where it goes."""
    from scrapers.base import BaseScraper

    page = MagicMock(url="https://board.example/1")
    page.content.return_value = f'<p>View the full job description <a href="{URL}">here</a></p>'
    assert BaseScraper._full_description_link(page, "View the full job description here") == URL
    page.content.side_effect = RuntimeError("closed")
    assert BaseScraper._full_description_link(page, "View the full job description here") is None


@pytest.mark.parametrize("text, expected", [
    ("Must be legally authorized to work in the USA.", True),
    ("Eligibility to work within the USA", True),
    ("Authorization to work for any employer in the U.S. is required.", True),
    ("Applicants must be authorized to work in the United States or Canada.", False),
    ("Legally eligible to work in Canada. Our partners work in the US.", False),
    ("You have the right to work with us in Canada.", False),
])
def test_us_work_authorization_is_held(text, expected):
    posting = text + " Duties of the role include planning and reporting." * 5
    assert needs_us_work_authorization(posting) is expected
    assert (review_hold_reason({"description": posting}) == HOLD_US_WORK_AUTHORIZATION) is expected
