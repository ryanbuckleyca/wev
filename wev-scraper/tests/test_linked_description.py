"""Following a posting's own link to its full job description."""

from unittest.mock import MagicMock

import pytest

import utils.linked_description as linked
from utils.job_quality import (
    HOLD_US_WORK_AUTHORIZATION,
    needs_us_work_authorization,
    review_hold_reason,
)
from utils.linked_description import (
    LinkedDescription,
    add_full_description,
    full_description_links,
    names_job,
)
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


def _serve(monkeypatch, files, content_type="application/pdf"):
    """Serve *files* {url: text}, or one text for every address."""
    asked = []

    def fetch(url, **_):
        asked.append(url)
        text = files.get(url) if isinstance(files, dict) else files
        return PublicFile(url, content_type, text.encode(), "utf-8") if text else None

    monkeypatch.setattr(linked, "fetch_public_file", fetch)
    monkeypatch.setattr(linked, "pdf_text", lambda data: data.decode())
    return asked


SUMMARY = f"We are hiring a lead. Full job description: {URL}"


def _add(description=SUMMARY, title="Program Lead", links=None, **job):
    return add_full_description({"description": description, "job_title": title, **job}, links)


def test_adds_the_linked_text(monkeypatch):
    asked = _serve(monkeypatch, FULL)
    job = _add(extra={"kept": 1})
    assert asked == [URL]
    assert job["description"].startswith(SUMMARY) and "Duties include" in job["description"]
    assert job["extra"] == {"kept": 1, "full_description_link": URL}


def test_text_added_to_an_html_posting_is_escaped(monkeypatch):
    _serve(monkeypatch, "Program Lead <script>x</script>\n" + "Duties of the role go here in full, with partners across the region and beyond.")
    job = _add(f'<p><a href="{URL}">Full job description</a></p>')
    assert "<p>Program Lead &lt;script&gt;" in job["description"]


def test_a_web_page_is_added_without_its_menus(monkeypatch):
    _serve(monkeypatch, f"<nav>Donate now</nav><main><h1>Program Lead</h1><p>{FULL}</p><footer>Contact</footer></main>", "text/html")
    text = _add()["description"]
    assert "Duties include" in text and "Donate" not in text and "Contact" not in text


@pytest.mark.parametrize("page, content_type", [
    # A careers page naming this job among others, a home page, a sister job.
    (f"<title>Org</title><h1>Join our team</h1><h2>Program Lead</h2>{FULL}<h2>Driver</h2>$20 an hour", "text/html"),
    (f"<title>Org | Home</title>Program Lead {FULL}", "text/html"),
    (f"<h1>Program Lead</h1>{FULL}".replace("Program Lead", "Program Officer"), "text/html"),
    (FULL.replace("Program Lead", "Program Officer"), "application/pdf"),
    ("", "application/pdf"),
])
def test_a_page_not_about_this_job_is_not_added(monkeypatch, page, content_type):
    _serve(monkeypatch, page, content_type)
    assert _add() == {"description": SUMMARY, "job_title": "Program Lead"}


def test_tries_the_next_link_on_the_page(monkeypatch):
    other = "https://org.example/jobs/driver.pdf"
    _serve(monkeypatch, {other: "Driver\n" + "Drives. " * 40, URL: FULL})
    job = _add("View the full job description here", links=[other, URL])
    assert job["extra"]["full_description_link"] == URL


def test_only_new_lines_are_added(monkeypatch):
    extra = "The salary range is $60,000 to $70,000 a year with full benefits, a pension plan and four weeks off."
    _serve(monkeypatch, f"{FULL}\n{extra}")
    whole = f"{FULL} Full job description: {URL}"
    text = _add(whole)["description"]
    assert text.count("Duties include running") == 1 and text.endswith(extra)
    _serve(monkeypatch, FULL)
    assert _add(whole)["description"] == whole


def test_a_changed_or_short_requirement_is_added(monkeypatch):
    whole = f"{FULL} Applicants must be legally authorized to work in Canada. Full job description: {URL}"
    changed = "Applicants must be legally authorized to work in the US."
    _serve(monkeypatch, f"{FULL}\n{changed}")
    job = _add(whole)
    assert job["description"].endswith(changed)
    assert review_hold_reason(job) == HOLD_US_WORK_AUTHORIZATION


def test_a_requirement_wrapped_over_two_lines_is_added(monkeypatch):
    whole = (f"{FULL} Our partners work in the US. Applicants must be legally authorized to work in Canada. "
             f"Full job description: {URL}")
    for wrapped in ("work in\nthe US.", "work in the\nUS."):
        _serve(monkeypatch, f"{FULL}\nApplicants must be legally authorized to {wrapped}\nBenefits: dental")
        job = _add(whole)
        assert "authorized to work in the US. Benefits: dental" in job["description"]
        assert review_hold_reason(job) == HOLD_US_WORK_AUTHORIZATION


def test_a_requirement_wrapped_before_a_known_word_is_kept(monkeypatch):
    _serve(monkeypatch, f"{FULL}\nApplicants must be authorized to work in the United\nStates.\nBenefits: dental")
    job = _add(f"{FULL} We partner with many States. Full job description: {URL}")
    assert review_hold_reason(job) == HOLD_US_WORK_AUTHORIZATION


@pytest.mark.parametrize("page", [
    "<main><h1>Program Lead</h1>Intro<h1>Requirements</h1>{us}</main>",
    "<main><p>{us}</p><h1>Program Lead</h1>Intro<h1>Driver</h1>Drives</main>",
])
def test_a_us_requirement_outside_this_jobs_part_is_kept(monkeypatch, page):
    us = "Applicants must be authorized to work in the United States. " + "Plans and reports monthly. " * 8
    _serve(monkeypatch, page.format(us=us), "text/html")
    assert review_hold_reason(_add()) == HOLD_US_WORK_AUTHORIZATION


def test_the_heading_nearest_the_title_is_used(monkeypatch):
    for heads in (["Program Lead, Energy", "Program Lead"], ["Program Lead", "Program Lead, Energy"]):
        pay = {"Program Lead": "Our pay is $30", "Program Lead, Energy": "Other pay is $25"}
        _serve(monkeypatch, "".join(f"<h1>{h}</h1><p>{pay[h]}</p>" for h in heads), "text/html")
        text = _add()["description"]
        assert "$30" in text and "$25" not in text


def test_a_job_heading_after_the_site_name_and_outside_main(monkeypatch):
    _serve(monkeypatch, f"<h1>Our Charity</h1><h1>Program Lead</h1><main>{FULL}</main>", "text/html")
    assert "Duties include" in _add()["description"]


@pytest.mark.parametrize("before", ["", "<h1>Our Charity</h1>", "<h1>Program Lead</h1>"])
def test_only_this_jobs_part_of_a_page_is_added(monkeypatch, before):
    _serve(monkeypatch, f"<main>{before}<h1>Program Lead</h1><p>{FULL}</p>"
                        "<h1>Driver</h1><p>Drives buses for $25/hour.</p></main>", "text/html")
    text = _add()["description"]
    assert "Duties include" in text and "$25" not in text


def test_section_headings_stay_with_the_job(monkeypatch):
    _serve(monkeypatch, "<h1>Program Lead</h1>Intro<h1>Key Responsibilities</h1>Runs programs<h1>Salary</h1>$30"
                        "<h1>Skills and Experience:</h1>Speaks French<h1>Compensation Analyst</h1>Other pay is $25", "text/html")
    text = _add()["description"]
    assert "Runs programs" in text and "$30" in text and "Speaks French" in text and "$25" not in text


def test_the_boards_details_block_stays_last(monkeypatch):
    _serve(monkeypatch, "Program Lead\nApplicants must be authorized to work in the US.")
    job = _add(f"{FULL} Full job description: {URL} Domaine: Administration 35 heures / semaine")
    assert job["description"].endswith("Domaine: Administration 35 heures / semaine")
    assert review_hold_reason(job) == HOLD_US_WORK_AUTHORIZATION


def test_a_us_requirement_late_in_a_long_text_is_kept():
    from utils.linked_description import MAX_LINKED_CHARS, shortened

    long = "Plans and reports. " * 1200
    assert len(shortened(long)) == MAX_LINKED_CHARS
    assert shortened(f"{long}Must be authorized to work in the US.").endswith("in the US.")


def test_the_end_of_a_wrapped_sentence_is_kept(monkeypatch):
    _serve(monkeypatch, f"{FULL}\nOur team serves communities across\nCanada.\nBenefits: dental")
    assert "communities across Canada." in _add(f"{FULL} Work in Canada. Full job description: {URL}")["description"]


@pytest.mark.parametrize("section", [
    "Salary range", "Responsibilities include", "What you’ll do", "What we offer", "About us", "Compensation & Benefits",
    "Application deadline", "Échelle salariale", "Profil recherché",
])
def test_common_section_headings_do_not_end_the_job(monkeypatch, section):
    _serve(monkeypatch, f"<h1>Program Lead</h1>Intro<h1>{section}</h1>Kept to the end", "text/html")
    assert "Kept to the end" in _add()["description"]


@pytest.mark.parametrize("other", ["Benefits Manager", "Compensation Analyst", "Team Lead", "Education Coordinator"])
def test_another_jobs_heading_ends_the_job(monkeypatch, other):
    _serve(monkeypatch, f"<h1>Program Lead</h1>{FULL}<h1>{other}</h1>Not this job", "text/html")
    assert "Not this job" not in _add()["description"]


def test_two_headings_do_not_add_up_to_this_job(monkeypatch):
    _serve(monkeypatch, f"<h1>Program Officer</h1><h1>Team Lead</h1>{FULL}", "text/html")
    assert _add()["description"] == SUMMARY


def test_a_cut_off_posting_or_no_job_is_left_alone(monkeypatch):
    asked = _serve(monkeypatch, FULL)
    assert _add(f"{SUMMARY} …")["description"] == f"{SUMMARY} …"
    assert add_full_description(None) is None
    assert add_full_description({"description": ""}) == {"description": ""}
    assert asked == []


@pytest.mark.parametrize("heading, title, expected", [
    ("Job Description Position Title: Youth and Family Therapist", "Youth and Family Therapist (MAT Leave)", True),
    ("Program Manager, Energy", "Program Manager, Water", False),
    ("Anything", None, False),
    ("Senior Program Manager", "Program Manager", False),
    ("Senior Program Manager", "Senior Program Manager", True),
    ("Program Manager. Reports to: Senior Program Manager", "Program Manager", True),
    ("Senior Program Manager Reports to: Program Director", "Program Manager", False),
    ("Finance and Program Manager", "Finance & Program Manager", True),
    ("Planner 2", "Planner 1", False),
    ("Technician II", "Technician I", False),
    ("Technician II", "Technician II", True),
    ("Planner", "Planner 1", True),
    ("Planner 2\n1 position", "Planner 1", False),
    ("Planner\nPosted January 15, 2026", "Planner 1", True),
    ("Technician II", "Technician 2", True),
    ("Planner 2, Water", "Planner 1, Water", False),
    ("Program Officer\nReports to: Program Lead\nSalary: $55,000", "Program Lead", False),
    ("Program Lead\nReports to: Director", "Program Lead", True),
    ("Executive Assistant / Office Manager", "Office Manager", True),
    ("Sr. Program Manager", "Program Manager", False),
    ("Senior - Program Manager", "Program Manager", False),
    ("Senior Finance and Program Manager\nFinance Department", "Finance & Program Manager", False),
    ("Finance & Program Manager", "Finance and Program Manager", True),
    ("Executive Director", "Director", False),
    ("Executive Director", "Executive Director", True),
    ("Program Supervisor", "Program Supervisor", True),
    ("Program Supervisor: Youth", "Program Supervisor", True),
    ("Superviseur de programme", "Superviseur de programme", True),
    ("Program Officer\nSupervisor: Program Lead", "Program Lead", False),
])
def test_names_job(heading, title, expected):
    assert names_job(LinkedDescription("text", heading), title) is expected


def test_linked_text_does_not_change_the_employment_type(monkeypatch):
    from scrapers.base import BaseScraper

    _serve(monkeypatch, FULL + "\nSupervises volunteers at every event through the year.")
    scraper = BaseScraper.__new__(BaseScraper)
    job = scraper.create_job_dict(job_title="Program Lead", description=SUMMARY, listing_url="https://b.example/1")
    assert "volunteers" in job["description"]
    assert job["employment_type"] is None


def test_scraper_finds_links_its_text_has_lost():
    """Boards read as plain text keep "click here" but not where it goes."""
    from scrapers.base import BaseScraper

    page = MagicMock(url="https://board.example/1")
    page.content.return_value = (
        '<script>{"about": "full job description", "logo": "https://board.example/logo.png"}</script>'
        '<aside><a href="/jobs/2">View full description</a></aside>'
        f'<p>View the full job description <a href="{URL}">here</a></p>'
    )
    assert BaseScraper._full_description_links(page) == [URL]
    page.content.side_effect = RuntimeError("closed")
    assert BaseScraper._full_description_links(page) == []


@pytest.mark.parametrize("text, expected", [
    ("Must be legally authorized to work in the USA.", True),
    ("Eligibility to work within the USA", True),
    ("Authorization to work for any employer in the U.S. is required.", True),
    ("Applicants must be authorized to work in the United States or Canada.", False),
    ("Legally eligible to work in Canada. Our partners work in the US.", False),
    ("You have the right to work with us in Canada.", False),
    ("Applicants must be authorized to work in the United States and Canada.", True),
    ("Applicants must be authorized to work in the United States and/or Canada.", False),
    ("Applicants must be eligible to work in the United States or in Canada.", False),
    ("Applicants must be authorized to work in the U.S. (or Canada).", False),
    ("Applicants must be authorized to work in Canada and the United States.", True),
    ("Applicants must be authorized to work in Canada or the United States.", False),
    ("U.S. work authorization is required.", True),
    ("Applicants must have US work authorization.", True),
    ("Tell us about your work authorization.", False),
    ("U.S. work authorization is not required for this role.", False),
    ("Authorization to work in the US is not required for this Canada-based role.", False),
    ("US work authorization is not required at the time of application but will be by the start date.", True),
    ("Must be authorized to work in both the US and Canada.", True),
    ("Applicants need work authorization in the United States.", True),
    ("Applicants must be legally able to work in the US.", True),
    ("Applicants must be legally able to work in the US or Canada.", False),
    ("Must be authorized to work in Canada as well as the US.", True),
])
def test_us_work_authorization_is_held(text, expected):
    posting = text + " Duties of the role include planning and reporting." * 5
    assert needs_us_work_authorization(posting) is expected
    assert (review_hold_reason({"description": posting}) == HOLD_US_WORK_AUTHORIZATION) is expected
