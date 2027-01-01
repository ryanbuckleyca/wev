from unittest.mock import MagicMock

import pytest

from scrapers.ecocanada import EcoCanadaScraper


def make_source():
    return {"id": "ecocanada", "url": "https://ecoworks.eco.ca/", "name": "ECO Canada"}

def test_get_listings_url():
    scraper = EcoCanadaScraper(make_source())
    assert scraper.get_listings_url() == "https://ecoworks.eco.ca/jobs"


def test_job_page_timeout_is_longer_than_default():
    scraper = EcoCanadaScraper(make_source())
    assert scraper.job_page_timeout_ms == 30_000


def test_has_next_page(page):
    scraper = EcoCanadaScraper(make_source())

    # Live JBoard markup: next link without Bootstrap .page-item
    page.set_content(
        '<ul class="pagination">'
        '<li class="disabled" aria-label="« Previous"></li>'
        '<li><a rel="next" href="/jobs?page=2" aria-label="Next »"></a></li>'
        "</ul>"
    )
    assert scraper.has_next_page(page) is True

    # Legacy markup with .page-item still works
    page.set_content(
        '<ul class="pagination"><li class="page-item">'
        '<a rel="next" href="/jobs?page=2">Next</a></li></ul>'
    )
    assert scraper.has_next_page(page) is True

    page.set_content('<ul class="pagination"><li><span>1</span></li></ul>')
    assert scraper.has_next_page(page) is False


def test_wait_for_job_page_ready_waits_on_window_job():
    scraper = EcoCanadaScraper(make_source())
    page = MagicMock()
    scraper.wait_for_job_page_ready(page, timeout=30_000)
    page.wait_for_function.assert_called_once()
    expr, kwargs = page.wait_for_function.call_args.args[0], page.wait_for_function.call_args.kwargs
    assert "window.job" in expr
    assert kwargs["timeout"] == 30_000


def test_peek_core_fields_reads_window_job():
    scraper = EcoCanadaScraper(make_source())
    page = MagicMock()
    page.evaluate.return_value = {
        "title": "Planner, Lands",
        "description": "<p>Full role body</p>",
    }
    fields = scraper._peek_core_fields(page, {})
    assert fields["job_title"] == "Planner, Lands"
    assert fields["description"] == "<p>Full role body</p>"
    page.evaluate.assert_called_once_with("window.job")


def test_get_job_url_prefers_detail_over_apply_and_filters():
    scraper = EcoCanadaScraper(make_source())
    hrefs = [
        "/jobs/full-time",
        "/jobs/804301000/apply",
        "/companies/eco-canada",
        "/jobs/804301000-project-manager",
    ]
    anchors = MagicMock()
    anchors.count.return_value = len(hrefs)

    def nth(i):
        link = MagicMock()
        link.get_attribute.return_value = hrefs[i]
        return link

    anchors.nth.side_effect = nth
    item = MagicMock()
    item.locator.return_value = anchors
    scraper.build_full_url = lambda href: f"https://ecoworks.eco.ca{href}"

    assert scraper.get_job_url(item) == "https://ecoworks.eco.ca/jobs/804301000-project-manager"

def test_extract_job_fields(page):
    scraper = EcoCanadaScraper(make_source())
    page.set_content("<script>window.job = {"
        "'title': 'Environmental Scientist',"
        "'description': '<p>Test description</p>',"
        "'employer': {'name': 'Test Org', 'website': 'https://testorg.ca'},"
        "'location': 'Calgary, AB',"
        "'min_compensation': '60000.00',"
        "'max_compensation': '80000.00',"
        "'compensation_currency': 'cad',"
        "'compensation_time_frame': 'annually',"
        "'employmentType': 'FULL_TIME',"
        "'posted_at': '2026-07-15T15:08:23.000000Z',"
        "'validThrough': '2026-07-29T15:08:23.000000Z'"
    "};</script>")
    
    scraper.extract_job_fields(page, {"listing_url": "https://ecoworks.eco.ca/jobs/123"}, 0)
    
    assert len(scraper.jobs) == 1
    job = scraper.jobs[0]
    
    assert job["job_title"] == "Environmental Scientist"
    assert job["organization"] == "Test Org"
    assert job["website"] == "https://testorg.ca"
    assert job["description"] == "<p>Test description</p>"
    assert job["location"] == "Calgary, AB"
    assert job["wage"] == "$60000.00 - $80000.00 CAD annually"
    assert job["employment_type"] == "full-time"
    assert job["date_posted"] == "2026-07-15"
    assert job["close_date"] == "2026-07-29"
    assert job["listing_url"] == "https://ecoworks.eco.ca/jobs/123"

def test_parse_job_data_includes_employer_website():
    scraper = EcoCanadaScraper(make_source())
    fields = scraper._parse_job_data(
        {
            "title": "Role",
            "employer": {"name": "Test Org", "website": "https://testorg.ca"},
            "description": "desc",
            "location": "Calgary, AB",
        },
        "https://ecoworks.eco.ca/jobs/1",
    )
    assert fields["organization"] == "Test Org"
    assert fields["website"] == "https://testorg.ca"
    assert fields["listing_url"] == "https://ecoworks.eco.ca/jobs/1"


def test_parse_job_data_skips_board_url_fallbacks():
    scraper = EcoCanadaScraper(make_source())
    fields = scraper._parse_job_data(
        {
            "title": "Role",
            "employer": {
                "name": "Test Org",
                "website": None,
                "url": "https://ecoworks.eco.ca/companies/test-org",
                "company_url": "https://www.eco.ca/employers/test-org",
            },
            "description": "desc",
            "location": "Calgary, AB",
        },
        "https://ecoworks.eco.ca/jobs/1",
    )
    assert fields["website"] is None


def test_parse_job_data_uses_first_employer_owned_fallback():
    scraper = EcoCanadaScraper(make_source())
    fields = scraper._parse_job_data(
        {
            "title": "Role",
            "employer": {
                "name": "Test Org",
                "website": "https://ecoworks.eco.ca/companies/test-org",
                "url": "https://facebook.com/test-org",
                "company_url": "https://testorg.ca",
            },
            "description": "desc",
            "location": "Calgary, AB",
        },
        "https://ecoworks.eco.ca/jobs/1",
    )
    assert fields["website"] == "https://testorg.ca"


def test_extract_wage():
    # Test min and max
    assert EcoCanadaScraper._extract_wage({
        "min_compensation": "60000",
        "max_compensation": "80000",
        "compensation_currency": "cad",
        "compensation_time_frame": "annually"
    }) == "$60000 - $80000 CAD annually"

    # Test same min and max
    assert EcoCanadaScraper._extract_wage({
        "min_compensation": "60000",
        "max_compensation": "60000",
        "compensation_currency": "usd",
        "compensation_time_frame": ""
    }) == "$60000 USD"

    # Test only max
    assert EcoCanadaScraper._extract_wage({
        "max_compensation": "100",
        "compensation_currency": "cad",
        "compensation_time_frame": "hourly"
    }) == "$100 CAD hourly"
    
    # Test defaults
    assert EcoCanadaScraper._extract_wage({
        "min_compensation": "50000",
    }) == "$50000 CAD"

def test_extract_iso_date():
    assert EcoCanadaScraper._extract_iso_date({
        "datePosted": "2026-07-15T15:08:23.000000Z"
    }, ["posted_at", "datePosted"]) == "2026-07-15"
    
    assert EcoCanadaScraper._extract_iso_date({
        "some_other_key": "2026-07-15T15:08:23.000000Z"
    }, ["posted_at"]) is None

def test_extract_employment_type():
    assert EcoCanadaScraper._extract_employment_type({
        "employmentType": "FULL_TIME"
    }) == "full-time"
    
    assert EcoCanadaScraper._extract_employment_type({
        "job_type": {"title": "PART_TIME"}
    }) == "part-time"

    assert EcoCanadaScraper._extract_employment_type({
        "job_type": None
    }) is None


_TEASER = "<p>" + "Our team seeks a coordinator to run projects across the organization and " * 3 + "…</p>"


def _extract(monkeypatch, original, description=_TEASER, **job):
    import scrapers.ecocanada as module

    calls = []
    monkeypatch.setattr(
        module, "find_original_posting", lambda **kwargs: calls.append(kwargs) or original
    )
    scraper = EcoCanadaScraper(make_source())
    monkeypatch.setattr(scraper, "create_job_dict", lambda **fields: fields)
    page = MagicMock()
    page.evaluate.return_value = {
        "title": "Coordinator",
        "description": description,
        "employer": {"name": "Org", "website": "https://org.example"},
        "apply_by": "by_link",
        "apply_to": "https://board.example/jobs/coordinator/",
        **job,
    }
    scraper.extract_job_fields(page, {"listing_url": "https://ecoworks.eco.ca/jobs/1-x"}, 0)
    return scraper.jobs[0], calls


def test_cut_off_posting_is_replaced_by_the_original(monkeypatch):
    from utils.original_posting import OriginalPosting

    original = OriginalPosting("https://org.example/careers/coordinator", "Full text. Remote in Canada.")
    job, calls = _extract(monkeypatch, original)

    assert calls[0]["apply_url"] == "https://board.example/jobs/coordinator/"
    assert calls[0]["website"] == "https://org.example"
    assert job["description"] == original.text
    assert job["extra"] == {"original_link": original.url, "open_to_canada": True}


def test_cut_off_posting_without_its_original_is_held(monkeypatch):
    from utils.job_quality import HOLD_CUT_OFF_POSTING, review_hold_reason

    job, _ = _extract(monkeypatch, None)

    assert review_hold_reason(job) == HOLD_CUT_OFF_POSTING
    assert job["extra"]["original_link"] == "https://board.example/jobs/coordinator/"


def test_an_application_email_is_not_followed(monkeypatch):
    _, calls = _extract(monkeypatch, None, apply_by="by_email", apply_to="jobs@org.example")
    assert calls[0]["apply_url"] is None


def test_complete_posting_is_not_looked_up(monkeypatch):
    job, calls = _extract(monkeypatch, None, description="<p>A complete summary.</p>")
    assert calls == []
    assert job["description"] == "<p>A complete summary.</p>"


def test_a_failed_lookup_holds_the_job(monkeypatch):
    import scrapers.ecocanada as module
    from utils.job_quality import HOLD_CUT_OFF_POSTING, review_hold_reason

    def fail(**_):
        raise ValueError("Invalid IPv6 URL")

    monkeypatch.setattr(module, "find_original_posting", fail)
    fields = {"description": _TEASER, "website": "https://[bad", "listing_url": "u"}
    EcoCanadaScraper(make_source())._use_original_posting(fields, {})
    assert review_hold_reason(fields) == HOLD_CUT_OFF_POSTING


@pytest.mark.parametrize("blocked", [
    "https://board.example/jobs/coordinator/",
    "https://org.example/careers/coordinator",  # linked from the board's page
])
def test_original_behind_an_uncompleted_check_says_so(monkeypatch, blocked):
    """Not "not found": the page may exist, but its site asks for a human check."""
    import scrapers.ecocanada as module
    from utils.job_quality import HOLD_BEHIND_HUMAN_CHECK, HOLD_CUT_OFF_POSTING, review_hold_reason

    def lookup(result):
        monkeypatch.setattr(module, "find_original_posting", result)
        fields = {"description": _TEASER, "website": "https://org.example", "listing_url": "u"}
        EcoCanadaScraper(make_source())._use_original_posting(fields, {})
        return review_hold_reason(fields)

    assert lookup(lambda **_: module.behind_human_check.add(blocked)) == HOLD_BEHIND_HUMAN_CHECK
    # The next job's lookup met no check.
    assert lookup(lambda **_: None) == HOLD_CUT_OFF_POSTING


def test_listings_open_while_a_picture_never_arrives(browser):
    def site(route):
        if route.request.resource_type == "document":
            route.fulfill(
                content_type="text/html",
                body='<div class="job-listings-item">Job</div><img src="/stuck.png">',
            )
        # The picture is never answered.

    context = browser.new_context()
    context.route("**/*", site)
    page = context.new_page()
    page.set_default_navigation_timeout(3_000)
    EcoCanadaScraper(make_source()).open_listings_page(page)
    assert page.locator(".job-listings-item").count() == 1
    context.close()
