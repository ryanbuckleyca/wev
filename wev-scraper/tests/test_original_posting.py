"""Following a cut-off job-board posting to the full one."""

import pytest

from utils.job_quality import (
    HOLD_CUT_OFF_POSTING,
    HOLD_NOT_SHOWN_OPEN_TO_CANADA,
    is_cut_off,
    preserve_core_fields_on_empty_scrape,
    review_hold_reason,
)
from utils.org_values import ValuesPage, html_to_page
from utils.original_posting import MAX_PAGES, find_original_posting, open_to_canada

OPENING = (
    "Example Climate seeks an experienced and organized Communications Project Coordinator. "
    "The person in this role will be an important member of the marketing and communications "
    "team with responsibilities including managing"
)
TEASER = f"<p>{OPENING}…</p>"
FULL = f"{OPENING} projects and budgets.\n" + "Duties and qualifications. " * 40
TITLE = "Communications Project Coordinator"
HOME = "https://example.org/"
CAREERS = "https://example.org/careers"
JOB = "https://example.org/careers/communications-project-coordinator"
BOARD = "https://board.example.net/jobs/communications-project-coordinator/"


def _site(pages):
    """A fetcher over *pages* {url: (text, links)}; anything else is refused."""
    read = []

    def fetch(url):
        read.append(url)
        if url not in pages:
            return None
        text, links = pages[url]
        return ValuesPage(url=url, text=text, links=tuple(links))

    return fetch, read


def _find(pages, **overrides):
    fetch, read = _site(pages)
    args = {"title": TITLE, "teaser": TEASER, "apply_url": BOARD, "website": HOME, **overrides}
    return find_original_posting(**args, fetch=fetch), read


def test_follows_the_employers_careers_page_when_the_board_refuses():
    found, read = _find({
        HOME: ("Welcome", ["https://example.org/about", CAREERS]),
        CAREERS: ("Open roles", [JOB]),
        JOB: (f"Main menu\n{FULL}", []),
    })
    assert found.url == JOB
    # Starts at the posting, not at the site's menu.
    assert found.text.startswith("Example Climate seeks")
    assert read[0] == BOARD
    assert "https://example.org/about" not in read


def test_uses_the_apply_link_when_it_can_be_read():
    found, read = _find({BOARD: (FULL, [])})
    assert found.url == BOARD
    assert read == [BOARD]


def test_follows_a_hiring_site_but_no_other_outside_link():
    hiring = "https://example.breezy.hr/p/abc123-communications-project-coordinator"
    found, read = _find({
        HOME: ("Welcome", [
            "https://elsewhere.example.com/jobs/communications-project-coordinator", hiring,
        ]),
        hiring: (FULL, []),
    })
    assert found.url == hiring
    assert not any("elsewhere" in url for url in read)


@pytest.mark.parametrize("page", [
    "A different Communications Project Coordinator posting. " * 40,  # same title, other words
    f"{OPENING}…",  # just as cut off
    f"{OPENING}…\nSimilar jobs\n" + "Another job. " * 60,
])
def test_a_page_without_the_full_posting_is_not_used(page):
    found, _ = _find({HOME: ("Welcome", [JOB]), JOB: (page, [])})
    assert found is None


def test_a_location_above_the_text_counts():
    found, _ = _find({HOME: ("Welcome", [JOB]), JOB: (f"Location: Remote, United States\n{FULL}", [])})
    assert "United States" in found.above and "United States" not in found.text
    canadian = "Remote in Canada."
    assert open_to_canada(canadian, found.above) is False
    assert open_to_canada(canadian, "Location: United States or Canada") is True


@pytest.mark.parametrize("cut, used", [("Alb", True), ("Alberta", True), ("Ontario", False)])
def test_the_cut_off_last_word_has_to_fit(cut, used):
    page = f"{OPENING} Alberta programs. " + "Duties. " * 90
    found, _ = _find({HOME: ("Welcome", [JOB]), JOB: (page, [])}, teaser=f"{OPENING} {cut}…")
    assert (found is not None) is used


def test_a_page_listing_several_jobs_is_not_used():
    """Its text would mix in the other jobs' pay and places."""
    found, _ = _find({HOME: ("Welcome", [CAREERS]), CAREERS: (FULL + "Another job. " * 40, [])})
    assert found is None


def test_a_sister_job_is_not_used():
    """Same employer and wording, another region."""
    text = (
        "Job Title: Regional Campaign Manager Reports to: Senior Manager, Campaigns "
        "Start Date: ASAP Salary Range: $75,000-$100,000 Location: Remote in {} with "
        "frequent travel required. Overview: Example is the leading"
    )
    sister = "https://example.org/careers/regional-campaign-manager-ne-mo"
    found, _ = _find(
        {HOME: ("Welcome", [sister]), sister: (text.format("Nebraska or Missouri") + " group. " * 90, [])},
        title="Regional Campaign Manager, TX/OK",
        teaser=text.format("Texas or Oklahoma") + "…",
    )
    assert found is None


@pytest.mark.parametrize("wording", [
    "The {} Campaign Organizer is part of a growing team that " + "plans events with local groups and trains volunteers " * 9,
    "The Campaign Organizer is part of a team that " + "plans events with local groups and trains volunteers " * 9 + "across {} and",
])
def test_a_sister_job_naming_its_place_at_either_end_is_not_used(wording):
    sister = "https://example.org/careers/campaign-organizer-alberta"
    found, _ = _find(
        {HOME: ("Welcome", [sister]), sister: (wording.format("Alberta") + " more details." * 90, [])},
        title="Campaign Organizer, Ontario",
        teaser=wording.format("Ontario") + " beyo…",
    )
    assert found is None


@pytest.mark.parametrize("wording", [
    "Remote - US only.", "Remote within the United States.", "Location: United States (Remote).",
    "Candidates must be US-based.", "Located in the continental United States.",
    "Authorized to work for any employer in the U.S.", "We can only hire in the USA.",
])
def test_us_wording_is_held_even_when_canada_is_named(wording):
    assert open_to_canada(f"{wording} We protect rivers across the US and Canada.") is False
    assert open_to_canada(f"We work in Canada and the United States. {wording}") is False


def test_stops_when_time_is_up(monkeypatch):
    monkeypatch.setattr("utils.original_posting.MAX_SECONDS", 0)
    found, read = _find({BOARD: (FULL, [])})
    assert found is None and read == []


def test_reads_a_limited_number_of_pages():
    links = [f"https://example.org/jobs/{i}" for i in range(50)]
    found, read = _find({HOME: ("Welcome", links)})
    assert found is None
    assert len(read) == MAX_PAGES


def test_without_a_website_or_link_nothing_is_read():
    found, read = _find({}, apply_url=None, website=None)
    assert found is None and read == []


@pytest.mark.parametrize("text, expected", [
    ("Candidates currently authorized to work in the United States may apply.", False),
    ("Our Canadian partners matter. Must be eligible to work in the U.S.", False),
    ("Remote anywhere in Canada.", True),
    ("Remote role.", False),
    ("Applicants must be authorized to work in the United States or Canada.", True),
    ("Work anywhere in Canada or the US.", True),
    ("You will have the right to work in the US office.", False),
    # Canada named only in passing.
    ("Applicants must reside in the United States. Offices in Canada.", False),
    ("Must live in the U.S. Our Canadian partners matter.", False),
    ("Authorized to work within the United States. Canada", False),
    ("U.S. work authorization required. Canada", False),
    ("Remote anywhere in the US. Canada", False),
    # "us" the word is not the country.
    ("Remote in Canada. People based in us-friendly towns.", True),
    ("Location: Canada", True),
    ("Open to Canadian citizens and permanent residents.", True),
    # Named only in passing, or excluded.
    ("Must reside in the U.S or its territories. Remote in Canada.", False),
    ("Location: Denver, CO. We protect rivers across the US and Canada.", False),
    ("Location: Denver, CO. Our Canadian partners matter.", False),
    ("Location: Denver, CO. We work with partners based in Canada.", False),
    ("This position is not open to applicants in Canada.", False),
    ("Applicants in Canada can't be considered.", False),
])
def test_open_to_canada(text, expected):
    assert open_to_canada(text) is expected


@pytest.mark.parametrize("description, expected", [
    (TEASER, True),
    (f"{OPENING}...", True),
    (f"{OPENING} [...]", True),
    (OPENING + ".", False),
    ("Long and complete. " * 60 + "And more…", False),
    ("", False),
])
def test_is_cut_off(description, expected):
    assert is_cut_off(description) is expected


def test_cut_off_and_us_only_postings_are_held():
    assert review_hold_reason({"description": TEASER}) == HOLD_CUT_OFF_POSTING
    held = {"description": FULL, "extra": {"open_to_canada": False}}
    assert review_hold_reason(held) == HOLD_NOT_SHOWN_OPEN_TO_CANADA
    assert review_hold_reason({"description": FULL, "extra": {"open_to_canada": True}}) is None
    assert review_hold_reason({"description": FULL}) is None


def test_a_cut_off_scrape_does_not_replace_the_full_text():
    row = preserve_core_fields_on_empty_scrape({"description": TEASER}, {"description": FULL})
    assert row["description"] == FULL
    row = preserve_core_fields_on_empty_scrape({"description": FULL}, {"description": TEASER})
    assert row["description"] == FULL


@pytest.mark.parametrize("second, used", [
    ("Marketing Project Coordinator", True),
    (f"{TITLE}, Ontario", False),  # two that fit could be sister jobs
])
def test_a_careers_page_leads_to_the_full_description(monkeypatch, second, used):
    """Several jobs on one page, each linking to its own file."""
    import utils.original_posting as module
    from utils.linked_description import LinkedDescription

    files = {
        "https://example.org/a.pdf": LinkedDescription("Other job.", second),
        "https://example.org/b.pdf": LinkedDescription("Must live in New England.", f"Job: {TITLE}"),
    }
    monkeypatch.setattr(module, "page_html", lambda url: "".join(
        f'<p><a href="{link}">Click here</a> for a detailed job description</p>' for link in files
    ))
    monkeypatch.setattr(module, "read_description", lambda link, _title: files.get(link))
    found, _ = _find({HOME: ("Welcome", [CAREERS]), CAREERS: (FULL + "Another job. " * 40, [])})
    assert (found and found.text) == ("Must live in New England." if used else None)


@pytest.mark.parametrize("linked", [True, False])
def test_us_wording_late_in_a_long_posting_still_counts(monkeypatch, linked):
    import utils.original_posting as module
    from utils.linked_description import LinkedDescription

    long = "Candidates in Canada may apply. " + "Plans and reports. " * 1200 + "This position must be based in the United States."
    if linked:
        monkeypatch.setattr(module, "page_html", lambda url: '<a href="/a.pdf">Full job description</a>')
        monkeypatch.setattr(module, "read_description", lambda link, _title: LinkedDescription(long, TITLE))
        found, _ = _find({HOME: ("Welcome", [CAREERS]), CAREERS: (FULL + "Another job. " * 40, [])})
    else:
        found, _ = _find({HOME: ("Welcome", [JOB]), JOB: (f"{FULL} {long}", [])})
    assert found.text.endswith("United States.")
    assert open_to_canada(found.text, found.above) is False


def test_an_unreadable_description_leaves_the_careers_page_unclear(monkeypatch):
    import utils.original_posting as module
    from utils.linked_description import LinkedDescription

    monkeypatch.setattr(module, "page_html", lambda url: "".join(
        f'<p><a href="/{n}.pdf">Full job description</a></p>' for n in "ab"
    ))
    monkeypatch.setattr(module, "read_description", lambda link, _title: (
        LinkedDescription("Ontario job.", f"{TITLE}, Ontario") if link.endswith("/b.pdf") else None
    ))
    found, _ = _find({HOME: ("Welcome", [CAREERS]), CAREERS: (FULL + "Another job. " * 40, [])})
    assert found is None


def test_too_many_descriptions_to_read_are_not_guessed_from(monkeypatch):
    import utils.original_posting as module
    from utils.linked_description import LinkedDescription

    links = [f"https://example.org/{n}.pdf" for n in range(6)]
    monkeypatch.setattr(module, "page_html", lambda url: "".join(
        f'<p><a href="{link}">Full job description</a></p>' for link in links
    ))
    monkeypatch.setattr(module, "read_description", lambda link, _title: LinkedDescription(
        "Text.", TITLE if link.endswith("/0.pdf") else "Driver"
    ))
    found, _ = _find({HOME: ("Welcome", [CAREERS]), CAREERS: (FULL + "Another job. " * 40, [])})
    assert found is None


def test_us_wording_on_the_careers_page_still_counts(monkeypatch):
    import utils.original_posting as module
    from utils.linked_description import LinkedDescription

    monkeypatch.setattr(module, "page_html", lambda url: '<a href="/a.pdf">Full job description</a>')
    monkeypatch.setattr(module, "read_description", lambda link, _title: LinkedDescription("Candidates based in Canada may apply.", TITLE))
    found, _ = _find({HOME: ("Welcome", [CAREERS]), CAREERS: ("US residents only.\n" + FULL + "Another job. " * 40, [])})
    assert open_to_canada(found.text) is True
    assert open_to_canada(found.text, found.above) is False


def _find_on(html, **overrides):
    page = html_to_page(BOARD, html)
    args = {"title": TITLE, "teaser": TEASER, "apply_url": BOARD, "website": None, **overrides}
    return find_original_posting(**args, fetch=lambda _url: page)


@pytest.mark.parametrize("after", [
    "<form><label>Name</label></form><div>Tags: <a href='/us'>U.S. jobs</a></div>",
    "<aside>Tags: U.S. jobs</aside>",
    "<footer>Jobs across the U.S.</footer>",
])
def test_what_the_site_shows_after_the_posting_is_left_out(after):
    """A sidebar naming the US on every page would hold every job from that site."""
    found = _find_on(
        f"<nav>Home</nav><h1>{TITLE}</h1><div><p>{FULL}</p><p>Remote in Canada.</p></div>{after}"
    )
    assert found.text.endswith("Remote in Canada.")
    assert open_to_canada(found.text, found.above) is True


def test_another_job_below_with_the_same_opening_is_not_used():
    found = _find_on(
        f"<div><p>{FULL}</p><p>Vancouver</p></div><div><p>{FULL}</p><p>Seattle</p></div><footer>Site</footer>"
    )
    assert found.text.endswith("Vancouver")


@pytest.mark.parametrize("inside", ["<aside>Apply now</aside>", "<div><form>Apply</form></div>"])
def test_a_form_or_sidebar_inside_the_posting_does_not_end_it(inside):
    found = _find_on(f"<main><p>{FULL}</p>{inside}<p>Must live in the U.S.</p></main><footer>Site</footer>")
    assert found.text.endswith("Must live in the U.S.")


def test_a_us_requirement_after_a_form_is_not_lost():
    found = _find_on(
        f"<main><div>{FULL} Remote in Canada.</div><form>Apply</form>"
        "<p>Must be authorized to work in the United States.</p></main>"
    )
    assert open_to_canada(found.text, found.above) is False


def test_a_page_wrapped_in_one_form_is_kept_whole():
    found = _find_on(f"<form><p>{FULL}</p><p>Must live in the U.S.</p></form>")
    assert found.text.endswith("Must live in the U.S.")


def test_a_place_above_a_menu_still_counts():
    found = _find_on(f"<p>Location: United States</p><nav>Share</nav><p>{FULL}</p>")
    assert "United States" in found.above


def test_words_the_page_runs_together_still_match():
    found, _ = _find({BOARD: (FULL.replace("experienced and", "experiencedand"), [])})
    assert found is not None and found.text.startswith("Example Climate seeks")


def test_time_spent_on_a_human_check_does_not_end_the_search(monkeypatch):
    clock = iter([0, 600, 600, 601])  # ten minutes at the check, then a normal page
    monkeypatch.setattr("utils.original_posting.time.monotonic", lambda: next(clock))
    found, read = _find({HOME: (FULL, []), JOB: (FULL, [])}, website=JOB)
    assert found.url == JOB
    assert read == [BOARD, JOB]
