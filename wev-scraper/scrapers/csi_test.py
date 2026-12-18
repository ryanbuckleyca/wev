
from scrapers.csi import CSIScraper


def make_source():
    return {"id": "csi", "url": "https://socialinnovation.org/jobs/", "name": "CSI"}

def test_get_job_url(page):
    scraper = CSIScraper(make_source())
    page.set_content('<a href="https://socialinnovation.org/job1/">Job 1</a>')
    item = page.locator("a").first
    url = scraper.get_job_url(item)
    assert url == "https://socialinnovation.org/job1/"
    
    # Test duplicate URL
    assert scraper.get_job_url(item) is None

def test_extract_job_title(page):
    scraper = CSIScraper(make_source())
    page.set_content('<h2 class="elementor-heading-title elementor-size-default">Software Engineer</h2>')
    assert scraper.extract_job_title(page, {}) == "Software Engineer"

def test_extract_wage(page):
    scraper = CSIScraper(make_source())
    page.set_content("""
        <div data-widget_type="icon-list.default">
            <li class="elementor-icon-list-item">
                <span class="elementor-icon-list-text">Compensation: $50,000 - $60,000</span>
            </li>
        </div>
    """)
    wage = scraper.extract_wage(page, {})
    assert "50,000" in wage

def test_has_next_page(page):
    scraper = CSIScraper(make_source())
    page.set_content('<button>Load More</button>')
    assert scraper.has_next_page(page) is True
    
    page.set_content('<div>No button</div>')
    assert scraper.has_next_page(page) is False


def test_has_next_page_finds_the_load_more_link_until_it_hides(page):
    # The live board (December 2026) uses a link, and hides it once every job is shown.
    scraper = CSIScraper(make_source())
    page.set_content('<a id="load-more" href="#"><span>Load More</span></a>')
    assert scraper.has_next_page(page) is True

    page.set_content('<a id="load-more" href="#" style="display:none">Load More</a>')
    assert scraper.has_next_page(page) is False


_PIN = "M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7z"
_PERSON = "M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4z"


def _card(slug, host, place="spadina"):
    """A card as the live board (December 2026) shows it."""
    def row(icon, text):
        return f'<div class="ea-job-meta-row"><svg><path d="{icon}"></path></svg> <span>{text}</span></div>'
    return f"""
        <article class="ea-job-card">
            <a class="ea-job-img-wrap" href="/job_auto/{slug}/"><img alt="{slug}"></a>
            <div class="ea-job-info">
                <a class="ea-job-title" href="/job_auto/{slug}/"> {slug} </a>
                <div class="ea-job-meta">{row(_PIN, place)}{row(_PERSON, host)}</div>
            </div>
        </article>"""


def test_listing_selector_finds_one_link_per_card(page):
    # Each card links twice (logo and title); only the title is a listing.
    scraper = CSIScraper(make_source())
    page.set_content(f'<div class="ea-jobs-grid">{_card("job1", "Evergreen")}{_card("job2", "SolarShare")}</div>')
    items = page.locator(scraper.listing_selector)
    assert items.count() == 2
    assert [scraper.get_job_url(a) for a in items.all()] == ["/job_auto/job1/", "/job_auto/job2/"]


def test_get_listing_data_reads_each_jobs_own_card(page):
    scraper = CSIScraper(make_source())
    cards = _card("job1", "NABORS", "Toronto, Ontario") + _card("job2", "Evergreen") + _card("job3", "Equality Fund")
    page.set_content(f'<div class="ea-jobs-wrapper"><div class="ea-jobs-grid">{cards}</div></div>')
    data = [scraper.get_listing_data(a) for a in page.locator(scraper.listing_selector).all()]
    assert data == [
        {"location": "Toronto, Ontario", "organization": "NABORS"},
        {"location": "spadina", "organization": "Evergreen"},
        {"location": "spadina", "organization": "Equality Fund"},
    ]


def test_get_listing_data_skips_rows_it_cannot_tell_apart(page):
    # A row with an unknown icon is left out rather than guessed.
    scraper = CSIScraper(make_source())
    page.set_content(
        '<article class="ea-job-card"><a class="ea-job-title" href="/job_auto/x/">X</a>'
        '<div class="ea-job-meta-row"><svg><path d="M1 1"></path></svg><span>Mystery</span></div></article>'
    )
    assert scraper.get_listing_data(page.locator(scraper.listing_selector).first) == {}


_JOB_PAGE = """
    <div data-widget_type="icon-list.default"><ul class="elementor-icon-list-items">
        <li class="elementor-icon-list-item"><span class="elementor-icon-list-text"><b>Contract Type: </b>Full Time</span></li>
        <li class="elementor-icon-list-item"><span class="elementor-icon-list-text"><b>Compensation: </b>$57,000 - $76,000 per year</span></li>
        <li class="elementor-icon-list-item"><span class="elementor-icon-list-text"><b>Location: </b>spadina</span></li>
        <li class="elementor-icon-list-item"><span class="elementor-icon-list-text"><b>Submitted by: </b>Ontario Nature</span></li>
    </ul></div>"""


def test_job_page_details_fill_what_the_card_lacks(page):
    scraper = CSIScraper(make_source())
    page.set_content(_JOB_PAGE)
    assert scraper.extract_employment_type(page, {}) == "Full Time"
    assert scraper.extract_location(page, {}) == "spadina"
    assert scraper.extract_organization(page, {}) == "Ontario Nature"
    assert "57,000" in scraper.extract_wage(page, {})


def test_job_page_details_missing(page):
    scraper = CSIScraper(make_source())
    page.set_content("<div>No details</div>")
    assert scraper.extract_employment_type(page, {}) is None
    assert scraper.extract_organization(page, {}) is None


def test_get_listing_data_finds_the_icon_after_an_empty_frame_path(page):
    scraper = CSIScraper(make_source())
    page.set_content(
        '<article class="ea-job-card"><a class="ea-job-title" href="/job_auto/x/">X</a>'
        f'<div class="ea-job-meta-row"><svg><path d="M0 0h24v24H0z"></path><path d="{_PERSON}"></path></svg>'
        "<span>Evergreen</span></div></article>"
    )
    assert scraper.get_listing_data(page.locator(scraper.listing_selector).first) == {"organization": "Evergreen"}


def test_get_listing_data_logs_an_unknown_row_next_to_a_known_one(page, monkeypatch):
    # The location is read; the employer row's icon changed: kept out, and said so.
    import scrapers.csi as csi

    logged = []
    monkeypatch.setattr(csi, "scraper_log", logged.append)
    scraper = CSIScraper(make_source())
    page.set_content(
        '<article class="ea-job-card"><a class="ea-job-title" href="/job_auto/x/">X</a>'
        f'<div class="ea-job-meta-row"><svg><path d="{_PIN}"></path></svg><span>Toronto</span></div>'
        '<div class="ea-job-meta-row"><svg><path d="M1 1"></path></svg><span>Evergreen</span></div></article>'
    )
    assert scraper.get_listing_data(page.locator(scraper.listing_selector).first) == {"location": "Toronto"}
    assert any("1 CSI card row(s) not recognised" in line for line in logged)


def test_start_browser_passes_other_options_through(monkeypatch):
    # rescrape_single_job calls start_browser(headless=..., use_real_chrome=..., use_stealth=...).
    from scrapers.base import BaseScraper

    seen = {}
    monkeypatch.setattr(BaseScraper, "start_browser", lambda self, **kw: seen.update(kw) or "page")
    scraper = CSIScraper(make_source())
    assert scraper.start_browser(headless=True, use_real_chrome=True, use_stealth=False) == "page"
    assert seen == {"headless": True, "viewport": {"width": 1280, "height": 1400},
                    "use_real_chrome": True, "use_stealth": False}
