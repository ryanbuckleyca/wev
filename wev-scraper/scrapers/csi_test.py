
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

def test_get_listing_data(page):
    scraper = CSIScraper(make_source())
    page.set_content("""
        <div class="elementor-widget-wrap">
            <h4 class="elementor-heading-title"><a href="/job1/">Job 1</a></h4>
            <ul class="elementor-icon-list-items">
                <li class="elementor-icon-list-item">
                    <span class="sr-only-text">Location:</span>
                    <span class="elementor-icon-list-text">Toronto, ON</span>
                </li>
                <li class="elementor-icon-list-item">
                    <span class="sr-only-text">Contract Type:</span>
                    <span class="elementor-icon-list-text">Full-time</span>
                </li>
                <li class="elementor-icon-list-item">
                    <span class="sr-only-text">Hosted by:</span>
                    <span class="elementor-icon-list-text">CSI</span>
                </li>
            </ul>
        </div>
    """)
    item = page.locator("a").first
    data = scraper.get_listing_data(item)
    assert data["location"] == "Toronto, ON"
    assert data["employment_type"] == "Full-time"
    assert data["organization"] == "CSI"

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


def _card(slug, host, *, grid_item=True):
    inner = f"""
        <div class="elementor-widget-wrap">
            <h4 class="elementor-heading-title"><a href="/{slug}/">{slug}</a></h4>
            <ul class="elementor-icon-list-items">
                <li class="elementor-icon-list-item">
                    <span class="elementor-icon-list-text"><span class="sr-only-text">Hosted by: </span>{host}</span>
                </li>
            </ul>
        </div>"""
    return f'<div class="jet-listing-grid__item">{inner}</div>' if grid_item else inner


def test_get_listing_data_reads_each_jobs_own_card(page):
    """The live board nests every card inside one outer widget wrap; each job
    must get its own card's employer, not the last card's."""
    scraper = CSIScraper(make_source())
    cards = _card("job1", "NABORS") + _card("job2", "Evergreen") + _card("job3", "Equality Fund")
    page.set_content(f'<div class="elementor-widget-wrap"><div class="jet-listing-grid">{cards}</div></div>')
    hosts = [scraper.get_listing_data(a)["organization"] for a in page.locator("h4 a").all()]
    assert hosts == ["NABORS", "Evergreen", "Equality Fund"]


def test_get_listing_data_nearest_wrap_without_grid_items(page):
    scraper = CSIScraper(make_source())
    cards = _card("job1", "NABORS", grid_item=False) + _card("job2", "Evergreen", grid_item=False)
    page.set_content(f'<div class="elementor-widget-wrap">{cards}</div>')
    hosts = [scraper.get_listing_data(a)["organization"] for a in page.locator("h4 a").all()]
    assert hosts == ["NABORS", "Evergreen"]
