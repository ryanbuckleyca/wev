"""Tests for BaseScraper utility methods using minimal inline HTML."""

from unittest.mock import MagicMock, patch

import pytest
from playwright.sync_api import Locator

from conftest import make_source
from scrapers.base import BaseScraper, _get_stealth, _is_ci


class StubScraper(BaseScraper):
    listing_selector = ".item"
    job_wait_selector = ".detail"
    SELECTORS = {
        "job_title": "h1",
        "description": (".content", "html"),
        "wage": ".pay",
    }


class StubWithCustomExtract(BaseScraper):
    SELECTORS = {"job_title": "h1"}

    def extract_job_title(self, page, listing_data):
        return "custom-title"


# --- extract_with_selectors ---


def test_text_selector(page):
    page.set_content('<div><h1>My Title</h1></div>')
    scraper = StubScraper(make_source())
    result = scraper.extract_with_selectors(page, {"job_title": "h1"})
    assert result["job_title"] == "My Title"


def test_html_selector(page):
    page.set_content('<div class="content"><p>Hello <b>World</b></p></div>')
    scraper = StubScraper(make_source())
    result = scraper.extract_with_selectors(page, {"desc": (".content", "html")})
    assert "<b>World</b>" in result["desc"]


def test_attr_selector(page):
    page.set_content('<a id="link" href="https://example.com">Click</a>')
    scraper = StubScraper(make_source())
    result = scraper.extract_with_selectors(page, {"url": ("#link", ("attr", "href"))})
    assert result["url"] == "https://example.com"


def test_strip_prefix_selector(page):
    page.set_content('<span class="date">Posted on February 15, 2026</span>')
    scraper = StubScraper(make_source())
    result = scraper.extract_with_selectors(page, {
        "date_posted": (".date", "text", "Posted on")
    })
    assert result["date_posted"] == "February 15, 2026"


def test_strip_prefix_with_html(page):
    """Strip prefix should be ignored for html extraction method."""
    page.set_content('<div class="d"><p>Hello</p></div>')
    scraper = StubScraper(make_source())
    result = scraper.extract_with_selectors(page, {
        "desc": (".d", "html", "ignored")
    })
    assert "<p>Hello</p>" in result["desc"]


def test_missing_selector_returns_none(page):
    page.set_content('<div>nothing here</div>')
    scraper = StubScraper(make_source())
    result = scraper.extract_with_selectors(page, {"wage": ".nonexistent"})
    assert result["wage"] is None


# --- _get_field ---


def test_get_field_uses_selector(page):
    page.set_content('<div><h1>Selector Title</h1></div>')
    scraper = StubScraper(make_source())
    result = scraper._get_field("job_title", page, {})
    assert result == "Selector Title"


def test_get_field_custom_method_beats_selector(page):
    page.set_content('<div><h1>Selector Title</h1></div>')
    scraper = StubWithCustomExtract(make_source())
    result = scraper._get_field("job_title", page, {})
    assert result == "custom-title"


def test_get_field_returns_none_for_unknown(page):
    page.set_content('<div>nothing</div>')
    scraper = StubScraper(make_source())
    result = scraper._get_field("close_date", page, {})
    assert result is None


# --- get_listing_items ---


def test_get_listing_items(page):
    page.set_content("""
        <div>
            <div class="item"><a href="/job/1">Job 1</a></div>
            <div class="item"><a href="/job/2">Job 2</a></div>
        </div>
    """)
    scraper = StubScraper(make_source())
    items = scraper.get_listing_items(page)
    assert isinstance(items, Locator)
    assert items.count() == 2


# --- get_job_url ---


def test_get_job_url_absolute(page):
    page.set_content('<div class="item"><a href="https://example.com/job/1">Job</a></div>')
    scraper = StubScraper(make_source())
    item = page.locator(".item").first
    url = scraper.get_job_url(item)
    assert url == "https://example.com/job/1"


def test_get_job_url_relative(page):
    page.set_content('<div class="item"><a href="/job/1">Job</a></div>')
    scraper = StubScraper(make_source(url="https://example.com/jobs"))
    scraper.listings_page = page
    item = page.locator(".item").first
    url = scraper.get_job_url(item)
    assert url is not None
    assert "/job/1" in url


# --- build_full_url ---


def test_build_full_url():
    scraper = StubScraper(make_source(url="https://example.com/jobs"))
    result = scraper.build_full_url("/job/123")
    assert result == "https://example.com/job/123"


# --- listing_url preservation (unique URL must survive into final job dict) ---


JOB_PAGE_HTML = """
<div>
    <h1>Test Job</h1>
    <div class="content"><p>Description</p></div>
    <span class="org">Acme Corp</span>
    <span class="date">March 1, 2026</span>
</div>
"""


class StubScraperWithOrg(BaseScraper):
    listing_selector = ".item"
    job_wait_selector = "h1"
    SELECTORS = {
        "job_title": "h1",
        "description": (".content", "html"),
        "organization": ".org",
        "date_posted": ".date",
    }


@patch("scrapers.base.is_recent_job", return_value=True)
def test_listing_url_uses_unique_url_not_page_url(mock_recent, page):
    """The job's listing_url must come from listing_data (the unique URL from
    get_job_url), not from job_page.url which may be a generic board URL."""
    page.set_content(JOB_PAGE_HTML)
    scraper = StubScraperWithOrg(make_source())

    unique_url = "https://example.com/jobs/unique-abc-123"
    listing_data = {"listing_url": unique_url}

    scraper.extract_job_fields(page, listing_data, index=0)

    assert len(scraper.jobs) == 1
    assert scraper.jobs[0]["listing_url"] == unique_url
    assert scraper.jobs[0]["listing_url"] != page.url


@patch("scrapers.base.is_recent_job", return_value=True)
def test_listing_url_falls_back_to_page_url_when_not_in_listing_data(mock_recent, page):
    """When listing_data has no listing_url, fall back to the page URL."""
    page.set_content(JOB_PAGE_HTML)
    scraper = StubScraperWithOrg(make_source())

    scraper.extract_job_fields(page, {}, index=0)

    assert len(scraper.jobs) == 1
    assert scraper.jobs[0]["listing_url"] == page.url


@patch("scrapers.base.is_recent_job", return_value=True)
def test_process_listing_items_passes_unique_url_to_extract(mock_recent, page):
    """_process_listing_items must set listing_data['listing_url'] to the URL
    returned by get_job_url, so extract_job_fields gets the unique URL."""

    class InlinePageScraper(StubScraperWithOrg):
        """Scraper that returns a unique URL from get_job_url but whose job
        page resolves to a different (generic) URL."""
        def get_job_url(self, item):
            return "https://board.example.com/jobs?id=42"

        def safe_open_job_page(self, job_url, wait_selector=None, timeout=10000):
            # Simulate: the page loads but its URL is the generic board URL
            assert self.page is not None
            self.page.set_content(JOB_PAGE_HTML)
            return (self.page, True)

    page.set_content("""
        <div>
            <div class="item"><a href="https://board.example.com/jobs?id=42">Job</a></div>
        </div>
    """)
    scraper = InlinePageScraper(make_source(url="https://board.example.com/jobs"))
    scraper.listings_page = page
    scraper.page = page

    items = scraper.get_listing_items(page)
    scraper._process_listing_items(items)

    assert len(scraper.jobs) == 1
    assert scraper.jobs[0]["listing_url"] == "https://board.example.com/jobs?id=42"
    # Crucially, NOT the generic board URL
    assert scraper.jobs[0]["listing_url"] != "https://board.example.com/jobs"


# --- _parse_int_env ---


def test_parse_int_env_valid(monkeypatch):
    monkeypatch.setenv("MAX_JOBS_PER_SOURCE", "10")
    scraper = StubScraper(make_source())
    assert scraper._max_jobs == 10


def test_parse_int_env_empty(monkeypatch):
    monkeypatch.delenv("MAX_JOBS_PER_SOURCE", raising=False)
    scraper = StubScraper(make_source())
    assert scraper._max_jobs is None


def test_parse_int_env_invalid(monkeypatch):
    monkeypatch.setenv("MAX_JOBS_PER_SOURCE", "not-a-number")
    scraper = StubScraper(make_source())
    assert scraper._max_jobs is None


def test_parse_int_env_whitespace(monkeypatch):
    monkeypatch.setenv("MAX_JOBS_PER_SOURCE", "  ")
    scraper = StubScraper(make_source())
    assert scraper._max_jobs is None


def test_parse_int_env_zero(monkeypatch):
    monkeypatch.setenv("MAX_JOBS_PER_SOURCE", "0")
    scraper = StubScraper(make_source())
    assert scraper._max_jobs == 0


def test_max_jobs_per_page_resolved_at_init(monkeypatch):
    monkeypatch.setenv("MAX_JOBS_PER_PAGE", "5")
    scraper = StubScraper(make_source())
    assert scraper._max_jobs_per_page == 5


# --- _resolve_headless ---


def test_resolve_headless_default_passes_through(monkeypatch):
    monkeypatch.delenv("SCRAPER_HEADED", raising=False)
    scraper = StubScraper(make_source())
    assert scraper._resolve_headless(True) is True
    assert scraper._resolve_headless(False) is False


def test_resolve_headless_env_forces_headed(monkeypatch):
    monkeypatch.setenv("SCRAPER_HEADED", "1")
    scraper = StubScraper(make_source())
    assert scraper._resolve_headless(True) is False


def test_resolve_headless_env_other_value_does_not_force(monkeypatch):
    monkeypatch.setenv("SCRAPER_HEADED", "0")
    scraper = StubScraper(make_source())
    assert scraper._resolve_headless(True) is True


# --- human check (--vpn) ---

CHALLENGE = "<html><head><title>Just a moment...</title></head><body></body></html>"
LISTINGS = "<html><head><title>Jobs</title></head><body>Listings</body></html>"


class HumanCheckScraper(BaseScraper):
    force_headed_on_vpn = True


def _human_check_scraper(monkeypatch, *, vpn=True, headless=False, tty=True):
    monkeypatch.delenv("SCRAPER_HEADED", raising=False)
    if vpn:
        monkeypatch.setenv("SCRAPER_VPN_MODE", "1")
    else:
        monkeypatch.delenv("SCRAPER_VPN_MODE", raising=False)
    monkeypatch.setattr("sys.stdin", MagicMock(isatty=lambda: tty))
    scraper = HumanCheckScraper(make_source(name="Ma Communauté"))
    scraper._headless = headless
    return scraper


@pytest.mark.parametrize("slug", ["mac", "macb", "csi", "coco"])
def test_vpn_opens_boards_with_a_bot_check_in_a_visible_browser(slug, monkeypatch):
    from scrapers.registry import SCRAPER_MAP

    monkeypatch.delenv("SCRAPER_HEADED", raising=False)
    monkeypatch.delenv("SCRAPER_VPN_MODE", raising=False)
    scraper = SCRAPER_MAP[slug](make_source())
    assert scraper._resolve_headless(True) is True
    monkeypatch.setenv("SCRAPER_VPN_MODE", "1")
    assert scraper._resolve_headless(True) is False


def test_vpn_leaves_other_boards_hidden(monkeypatch):
    monkeypatch.delenv("SCRAPER_HEADED", raising=False)
    monkeypatch.setenv("SCRAPER_VPN_MODE", "1")
    assert StubScraper(make_source())._resolve_headless(True) is True


def test_waits_for_the_person_then_continues(page, monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    page.set_content(CHALLENGE)

    def complete(_prompt):
        page.set_content(LISTINGS)
        return ""

    with patch("builtins.input", side_effect=complete) as asked:
        scraper._is_error_page(page)
    asked.assert_called_once()


def test_fails_when_the_check_is_still_showing_after_enter(page, monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    page.set_content(CHALLENGE)
    with patch("builtins.input", return_value=""), pytest.raises(Exception, match="Cloudflare"):
        scraper._is_error_page(page)


def test_skipping_stops_asking_for_that_source(page, monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    page.set_content(CHALLENGE)
    with patch("builtins.input", return_value="s") as asked:
        for _ in range(3):
            with pytest.raises(Exception, match="Cloudflare"):
                scraper._is_error_page(page)
    asked.assert_called_once()


@pytest.mark.parametrize("setup", [{"vpn": False}, {"headless": True}, {"tty": False}])
def test_never_waits_when_no_one_can_complete_the_check(page, monkeypatch, setup):
    scraper = _human_check_scraper(monkeypatch, **setup)
    page.set_content(CHALLENGE)
    with patch("builtins.input") as asked, pytest.raises(Exception, match="Cloudflare"):
        scraper._is_error_page(page)
    asked.assert_not_called()


def test_job_page_showing_a_check_waits_too(page, monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    scraper.context = MagicMock(new_page=lambda: page)
    monkeypatch.setattr(page, "goto", lambda *a, **k: page.set_content(CHALLENGE))

    def complete(_prompt):
        page.set_content("<article>Job</article>")
        return ""

    with patch("builtins.input", side_effect=complete) as asked:
        opened, ok = scraper.safe_open_job_page("https://example.org/job", "article", timeout=300)
    assert ok and opened is page
    asked.assert_called_once()


@pytest.mark.parametrize(
    "html",
    [
        "<title>Job</title><article>Apply <label>Verify you are human</label></article>",
        "<title>Cloudflare specialist</title><article>Job</article>",
        "<title>Just a moment...</title><script>setTimeout(() => {"
        "document.title = 'Job'; document.body.innerHTML = '<article>Job</article>'}, 300)</script>",
    ],
    ids=["mentions a check", "title names cloudflare", "clears by itself"],
)
def test_job_page_that_opens_is_never_treated_as_a_check(page, monkeypatch, html):
    scraper = _human_check_scraper(monkeypatch)
    scraper.context = MagicMock(new_page=lambda: page)
    monkeypatch.setattr(page, "goto", lambda *a, **k: page.set_content(html))
    with patch("builtins.input") as asked:
        _, ok = scraper.safe_open_job_page("https://example.org/job", "article", timeout=3000)
    assert ok
    asked.assert_not_called()


def test_skipping_on_a_job_page_stops_the_source_without_retrying(monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    blocked = MagicMock(url="https://example.org/job")
    blocked.title.return_value = "Just a moment..."
    blocked.content.return_value = CHALLENGE
    scraper.context = MagicMock()
    scraper.context.new_page.return_value = blocked
    monkeypatch.setattr(scraper, "safe_wait_for_selector", lambda *a, **k: False)
    with patch("builtins.input", return_value="s"):
        assert scraper.safe_open_job_page("https://example.org/job", "article") == (None, False)
    assert scraper.context.new_page.call_count == 1
    assert scraper.should_quit_list is True


def _source_with_pages(monkeypatch, pages):
    """A --vpn board whose listing pages show *pages*, one after the other."""
    scraper = _human_check_scraper(monkeypatch)
    scraper.listing_selector = ".item"
    page = MagicMock(url="https://example.org/jobs")
    shown = iter(pages)
    monkeypatch.setattr(scraper, "start_browser", lambda headless=True: page)
    monkeypatch.setattr(scraper, "close_browser", MagicMock())
    monkeypatch.setattr(scraper, "upload_error_screenshot_from_page", MagicMock())
    monkeypatch.setattr(scraper, "_run_layout_preflight", lambda items: None)
    monkeypatch.setattr(scraper, "setup_pagination", lambda page: None)
    monkeypatch.setattr(scraper, "has_next_page", lambda page: True)

    def go(*_args, **_kwargs):
        html = next(shown)
        page.content.return_value = html
        page.title.return_value = "Just a moment..." if html == CHALLENGE else "Jobs"

    def read(items):
        scraper.jobs.append({"job_title": "Read"})
        return 1, 0, 0

    monkeypatch.setattr(scraper, "_goto_with_networkidle", go)
    monkeypatch.setattr(scraper, "go_next_page", go)
    monkeypatch.setattr(scraper, "_process_listing_items", read)
    return scraper


def test_skipping_on_a_later_page_keeps_the_jobs_already_read(monkeypatch):
    scraper = _source_with_pages(monkeypatch, [LISTINGS, CHALLENGE])
    with patch("builtins.input", return_value="s") as asked:
        assert scraper.fetch_jobs() == [{"job_title": "Read"}]
    asked.assert_called_once()
    scraper.close_browser.assert_called_once()


def test_skipping_before_any_job_is_read_is_reported_as_a_failure(monkeypatch):
    scraper = _source_with_pages(monkeypatch, [CHALLENGE])
    with patch("builtins.input", return_value="s"), pytest.raises(Exception, match="Cloudflare"):
        scraper.fetch_jobs()


def test_skipping_during_preflight_opens_no_more_samples(monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    monkeypatch.delenv("SKIP_SCRAPER_PREFLIGHT", raising=False)
    monkeypatch.setattr(scraper, "get_job_url", lambda item: f"https://example.org/{item}")
    monkeypatch.setattr(scraper, "get_listing_data", lambda item: {})

    def skip(*_args, **_kwargs):
        scraper._skip_human_checks = True
        return None, False

    opened = MagicMock(side_effect=skip)
    monkeypatch.setattr(scraper, "safe_open_job_page", opened)
    with pytest.raises(RuntimeError, match="Human check skipped"):
        scraper._run_layout_preflight(["a", "b", "c"])
    opened.assert_called_once()


@pytest.mark.parametrize("pages", [[CHALLENGE], [LISTINGS, CHALLENGE]], ids=["first page", "later page"])
def test_hidden_board_stops_at_a_check_to_be_read_in_a_visible_browser(monkeypatch, pages):
    scraper = _source_with_pages(monkeypatch, pages)
    scraper.force_headed_on_vpn = False
    scraper._headless = True
    with patch("builtins.input") as asked, pytest.raises(Exception, match="Cloudflare"):
        scraper.fetch_jobs()
    asked.assert_not_called()
    assert scraper.needs_visible_browser is True


def test_hidden_board_stops_when_a_job_page_shows_a_check(monkeypatch):
    """The page before it was read, but the board isn't reported as finished."""
    scraper = _source_with_pages(monkeypatch, [LISTINGS])
    scraper.force_headed_on_vpn = False
    scraper._headless = True
    blocked = MagicMock(url="https://example.org/job")
    blocked.title.return_value = "Just a moment..."
    blocked.content.return_value = CHALLENGE
    scraper.context = MagicMock()
    scraper.context.new_page.return_value = blocked
    monkeypatch.setattr(scraper, "safe_wait_for_selector", lambda *a, **k: False)

    def open_job(_items):
        assert scraper.safe_open_job_page("https://example.org/job", "article") == (None, False)
        return 1, 0, 0

    monkeypatch.setattr(scraper, "_process_listing_items", open_job)
    with pytest.raises(Exception, match="human check"):
        scraper.fetch_jobs()
    assert scraper.context.new_page.call_count == 1


def test_window_for_a_human_check_changes_nothing_about_the_browser(monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    browser = MagicMock()
    monkeypatch.setattr(scraper, "_launch_browser", lambda *a: browser)
    with patch("playwright.sync_api.sync_playwright"), patch("scrapers.base._get_stealth") as stealth:
        scraper.start_browser()
    assert set(browser.new_context.call_args.kwargs) == {"viewport"}
    stealth.assert_not_called()


def test_human_check_can_use_the_persons_own_browser(monkeypatch):
    scraper = _human_check_scraper(monkeypatch)
    monkeypatch.setenv("SCRAPER_BROWSER_PATH", "/Applications/Brave")
    scraper.playwright = MagicMock()
    size = {"width": 1, "height": 1}
    launch = scraper.playwright.chromium.launch

    scraper._launch_browser(False, size, True)
    assert launch.call_args.kwargs["executable_path"] == "/Applications/Brave"
    scraper._launch_browser(True, size, True)
    assert "executable_path" not in launch.call_args.kwargs


# --- get_job_url board-URL guard ---


def test_get_job_url_rejects_board_url(page):
    """A card that links back to the source board URL should return None."""
    source_url = "https://example.com/jobs"
    page.set_content(f'<div class="item"><a href="{source_url}">Board</a></div>')
    scraper = StubScraper(make_source(url=source_url))
    item = page.locator(".item").first
    assert scraper.get_job_url(item) is None


def test_get_job_url_rejects_board_url_with_trailing_slash(page):
    """Trailing slash variants of the board URL should also be rejected."""
    source_url = "https://example.com/jobs"
    page.set_content('<div class="item"><a href="https://example.com/jobs/">Board</a></div>')
    scraper = StubScraper(make_source(url=source_url))
    item = page.locator(".item").first
    assert scraper.get_job_url(item) is None


def test_get_job_url_allows_job_subpath(page):
    """A URL that starts with the board URL but has a subpath is a valid job URL."""
    source_url = "https://example.com/jobs"
    page.set_content('<div class="item"><a href="https://example.com/jobs/123">Job</a></div>')
    scraper = StubScraper(make_source(url=source_url))
    item = page.locator(".item").first
    assert scraper.get_job_url(item) == "https://example.com/jobs/123"


# --- _retry ---

def test_retry_success():
    scraper = BaseScraper(make_source())
    mock_func = MagicMock(return_value="ok")
    assert scraper._retry(mock_func) == "ok"
    assert mock_func.call_count == 1


def test_retry_fails_then_success():
    scraper = BaseScraper(make_source())
    mock_func = MagicMock(side_effect=[Exception("fail"), "ok"])
    assert scraper._retry(mock_func) == "ok"
    assert mock_func.call_count == 2


def test_retry_bails_on_403_non_ci(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    scraper = BaseScraper(make_source())
    mock_func = MagicMock(side_effect=Exception("403 Forbidden"))
    with pytest.raises(Exception, match="403 Forbidden"):
        scraper._retry(mock_func)
    assert mock_func.call_count == 1


def test_retry_bails_on_403_ci(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    scraper = BaseScraper(make_source())
    mock_func = MagicMock(side_effect=Exception("403 Forbidden"))
    with pytest.raises(Exception, match="403 Forbidden"):
        scraper._retry(mock_func)
    assert mock_func.call_count == 1


# --- _is_error_page ---

def test_is_error_page_403(page):
    page.set_content("<html><head><title>403 Forbidden</title></head><body></body></html>")
    scraper = BaseScraper(make_source())
    with pytest.raises(Exception, match="403 Forbidden"):
        scraper._is_error_page(page)


def test_is_error_page_404(page):
    page.set_content("<html><head><title>404 Not Found</title></head><body></body></html>")
    scraper = BaseScraper(make_source())
    with pytest.raises(Exception, match="404 Not Found"):
        scraper._is_error_page(page)


def test_is_error_page_cloudflare(page):
    page.set_content('<html><body><div class="cf-challenge"></div></body></html>')
    scraper = BaseScraper(make_source())
    with pytest.raises(Exception, match="Bot challenge detected"):
        scraper._is_error_page(page)


# --- extract_job_fields ---

@patch("scrapers.base.is_recent_job", return_value=False)
def test_extract_job_fields_stops_chronological(mock_recent, page):
    scraper = StubScraper(make_source())
    scraper.is_chronological = True
    page.set_content(JOB_PAGE_HTML)

    scraper.extract_job_fields(page, {"date_posted": "2020-01-01"}, index=0)

    assert scraper.should_quit_list is True
    assert len(scraper.jobs) == 0


# --- _process_listing_items ---

def test_process_listing_items_skips_duplicates(page):
    scraper = StubScraper(make_source())
    scraper.existing_urls = {"https://example.com/job/1"}
    scraper.listings_page = page
    scraper.page = page

    page.set_content('<a class="item" href="https://example.com/job/1">Job</a>')
    items = page.locator(".item")
    scraper._process_listing_items(items)

    assert scraper.skipped_duplicates == 1
    assert len(scraper.jobs) == 0


def test_process_listing_items_reaches_max_jobs(page):
    scraper = StubScraper(make_source())
    scraper._max_jobs = 1
    scraper.listings_page = page
    scraper.page = page
    scraper.jobs = [{"id": "prev-job"}]

    page.set_content('<a class="item" href="https://example.com/job/2">Job</a>')
    items = page.locator(".item")
    scraper._process_listing_items(items)

    assert scraper.should_quit_list is True
    assert len(scraper.jobs) == 1


def test_process_listing_items_per_page_limit_ignores_skipped_extractions():
    """US-only / normalize drops must not consume max_jobs_per_page budget."""

    class SkipAllScraper(StubScraper):
        def get_job_url(self, item):
            return item

        def safe_open_job_page(self, job_url, wait_selector=None, timeout=10000):
            return (MagicMock(), True)

        def extract_job_fields(self, page, listing_data, index):
            # Simulate normalize_job_data returning None (no append)
            return

        def get_listing_data(self, item):
            return {}

    scraper = SkipAllScraper(make_source())
    scraper._max_jobs_per_page = 1
    scraper.listings_page = MagicMock()
    scraper.page = MagicMock()

    items = [
        "https://example.com/job/1",
        "https://example.com/job/2",
    ]
    scraper._process_listing_items(items)

    # Both listings opened/extracted; neither counted toward the per-page cap
    assert scraper.total_listings_found == 2
    assert len(scraper.jobs) == 0


# --- Layout preflight ---


def test_preflight_passes_when_sample_job_has_title_and_description():
    scraper = StubScraper(make_source())
    detail = MagicMock()
    scraper.safe_open_job_page = MagicMock(return_value=(detail, True))
    scraper.get_job_url = MagicMock(return_value="https://example.com/job/1")
    scraper.get_listing_data = MagicMock(return_value={})
    scraper._peek_core_fields = MagicMock(
        return_value={"job_title": "Program Manager", "description": "Full role details."}
    )
    scraper.upload_error_screenshot_from_page = MagicMock()
    scraper._close_page_safely = MagicMock()

    scraper._run_layout_preflight(["listing-item"])
    scraper.safe_open_job_page.assert_called_once()
    scraper._close_page_safely.assert_called_once_with(detail)


def test_preflight_fails_when_all_samples_missing_description():
    scraper = StubScraper(make_source())
    detail = MagicMock()
    scraper.safe_open_job_page = MagicMock(return_value=(detail, True))
    scraper.get_job_url = MagicMock(side_effect=[
        "https://example.com/job/1",
        "https://example.com/job/2",
    ])
    scraper.get_listing_data = MagicMock(return_value={})
    scraper._peek_core_fields = MagicMock(
        return_value={"job_title": "Program Manager", "description": ""}
    )
    scraper.upload_error_screenshot_from_page = MagicMock()
    scraper._close_page_safely = MagicMock()

    with pytest.raises(RuntimeError, match="Preflight failed after 2 sample"):
        scraper._run_layout_preflight(["a", "b"], max_samples=2)
    assert scraper.upload_error_screenshot_from_page.call_count == 2


def test_preflight_passes_on_later_sample_after_thin_first():
    scraper = StubScraper(make_source())
    detail = MagicMock()
    scraper.safe_open_job_page = MagicMock(return_value=(detail, True))
    scraper.get_job_url = MagicMock(side_effect=[
        "https://example.com/job/1",
        "https://example.com/job/2",
    ])
    scraper.get_listing_data = MagicMock(return_value={})
    scraper._peek_core_fields = MagicMock(side_effect=[
        {"job_title": "Program Manager", "description": ""},
        {"job_title": "Program Manager", "description": "Full role details."},
    ])
    scraper.upload_error_screenshot_from_page = MagicMock()
    scraper._close_page_safely = MagicMock()

    scraper._run_layout_preflight(["a", "b"], max_samples=3)
    assert scraper.safe_open_job_page.call_count == 2


def test_preflight_continues_after_listing_and_extraction_errors():
    scraper = StubScraper(make_source())
    detail = MagicMock()
    scraper.safe_open_job_page = MagicMock(return_value=(detail, True))
    scraper.get_job_url = MagicMock(side_effect=[
        "https://example.com/job/1",
        "https://example.com/job/2",
        "https://example.com/job/3",
    ])
    scraper.get_listing_data = MagicMock(side_effect=[
        RuntimeError("stale listing locator"),
        {},
        {},
    ])
    scraper._peek_core_fields = MagicMock(side_effect=[
        RuntimeError("extract blew up"),
        {"job_title": "Program Manager", "description": "Full role details."},
    ])
    scraper.upload_error_screenshot_from_page = MagicMock()
    scraper._close_page_safely = MagicMock()

    scraper._run_layout_preflight(["a", "b", "c"], max_samples=3)
    assert scraper.safe_open_job_page.call_count == 2
    assert scraper._peek_core_fields.call_count == 2
    assert scraper._close_page_safely.call_count == 2


def test_preflight_raises_after_all_samples_error():
    scraper = StubScraper(make_source())
    detail = MagicMock()
    scraper.safe_open_job_page = MagicMock(return_value=(detail, True))
    scraper.get_job_url = MagicMock(side_effect=[
        "https://example.com/job/1",
        "https://example.com/job/2",
    ])
    scraper.get_listing_data = MagicMock(side_effect=[
        RuntimeError("listing boom"),
        {},
    ])
    scraper._peek_core_fields = MagicMock(side_effect=RuntimeError("extract boom"))
    scraper.upload_error_screenshot_from_page = MagicMock()
    scraper._close_page_safely = MagicMock()

    with pytest.raises(RuntimeError, match="sample extraction failed"):
        scraper._run_layout_preflight(["a", "b"], max_samples=2)
    assert scraper._close_page_safely.call_count == 1


def test_preflight_restores_processed_urls_after_sampling():
    """CSI-style get_job_url mutates processed_urls; preflight must not keep those."""
    scraper = StubScraper(make_source())
    scraper.processed_urls = set()
    detail = MagicMock()
    scraper.safe_open_job_page = MagicMock(return_value=(detail, True))

    def tracking_get_job_url(item):
        url = f"https://example.com/job/{item}"
        if url in scraper.processed_urls:
            return None
        scraper.processed_urls.add(url)
        return url

    scraper.get_job_url = tracking_get_job_url
    scraper.get_listing_data = MagicMock(return_value={})
    scraper._peek_core_fields = MagicMock(
        return_value={"job_title": "Program Manager", "description": "Full role details."}
    )
    scraper.upload_error_screenshot_from_page = MagicMock()
    scraper._close_page_safely = MagicMock()

    scraper._run_layout_preflight(["a", "b"], max_samples=2)
    assert scraper.processed_urls == set()
    assert tracking_get_job_url("a") == "https://example.com/job/a"


def test_preflight_skipped_via_env(monkeypatch):
    monkeypatch.setenv("SKIP_SCRAPER_PREFLIGHT", "1")
    scraper = StubScraper(make_source())
    scraper.safe_open_job_page = MagicMock()
    scraper._run_layout_preflight(["listing-item"])
    scraper.safe_open_job_page.assert_not_called()


def test_preflight_skipped_when_listing_page_is_empty():
    """Legitimate zero results (e.g. Idealist Canada internships) must not fail preflight."""
    scraper = StubScraper(make_source())
    scraper.safe_open_job_page = MagicMock()
    empty = MagicMock()
    empty.count.return_value = 0
    empty.nth = MagicMock()
    scraper._run_layout_preflight(empty)
    scraper.safe_open_job_page.assert_not_called()


def test_preflight_fails_when_cards_exist_but_no_urls():
    scraper = StubScraper(make_source())
    scraper.get_job_url = MagicMock(return_value=None)
    scraper.safe_open_job_page = MagicMock()
    with pytest.raises(RuntimeError, match="no job URL extracted"):
        scraper._run_layout_preflight(["card-a", "card-b"])
    scraper.safe_open_job_page.assert_not_called()


def test_fetch_jobs_screenshots_before_closing_browser_on_error():
    scraper = StubScraper(make_source())
    page = MagicMock()
    scraper.start_browser = MagicMock(return_value=page)
    scraper.open_listings_page = MagicMock()
    scraper.setup_pagination = MagicMock()
    scraper.get_listing_items = MagicMock(side_effect=RuntimeError("boom"))
    order: list[str] = []
    scraper.upload_error_screenshot_from_page = MagicMock(
        side_effect=lambda *a, **k: order.append("screenshot")
    )
    scraper.close_browser = MagicMock(side_effect=lambda: order.append("close"))

    with pytest.raises(RuntimeError, match="boom"):
        scraper.fetch_jobs()

    scraper.upload_error_screenshot_from_page.assert_called_once()
    assert scraper.upload_error_screenshot_from_page.call_args.args[0] is page
    assert scraper.upload_error_screenshot_from_page.call_args.kwargs.get("reason") == "boom"
    assert order == ["screenshot", "close"]


# --- Utilities & Browser Lifecycle ---

@pytest.fixture
def reset_stealth():
    """Fixture to reset the stealth instance and restore it after test."""
    import scrapers.base
    original = scrapers.base._stealth_instance
    scrapers.base._stealth_instance = None
    yield
    scrapers.base._stealth_instance = original


def test_is_ci(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert _is_ci() is True
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert _is_ci() is False


def test_get_stealth(reset_stealth):
    # Test lazy init and caching
    with patch("playwright_stealth.Stealth") as mock_stealth_class:
        _get_stealth()
        assert mock_stealth_class.call_count == 1
        _get_stealth()
        assert mock_stealth_class.call_count == 1


@patch("playwright.sync_api.sync_playwright")
def test_start_browser(mock_sync_pw):
    scraper = BaseScraper(make_source())
    mock_pw = mock_sync_pw.return_value.start.return_value
    mock_browser = mock_pw.chromium.launch.return_value
    mock_context = mock_browser.new_context.return_value
    mock_page = mock_context.new_page.return_value

    page = scraper.start_browser(headless=True)

    assert page == mock_page
    assert scraper.playwright == mock_pw
    assert scraper.browser == mock_browser
    assert scraper.context == mock_context


def test_close_browser():
    scraper = BaseScraper(make_source())
    mock_playwright = MagicMock()
    mock_browser = MagicMock()
    mock_context = MagicMock()
    scraper.playwright = mock_playwright
    scraper.browser = mock_browser
    scraper.context = mock_context

    scraper.close_browser()

    mock_context.close.assert_called_once()
    mock_browser.close.assert_called_once()
    mock_playwright.stop.assert_called_once()
    assert scraper.context is None
    assert scraper.browser is None
    assert scraper.playwright is None

    scraper.close_browser()

    mock_context.close.assert_called_once()
    mock_browser.close.assert_called_once()
    mock_playwright.stop.assert_called_once()


def test_close_browser_failure_handling():
    """Ensure all resources are attempted to be closed even if one fails."""
    scraper = BaseScraper(make_source())
    mock_playwright = MagicMock()
    mock_browser = MagicMock()
    mock_context = MagicMock()

    # Simulate failures
    mock_context.close.side_effect = Exception("context-close-failed")
    mock_browser.close.side_effect = Exception("browser-close-failed")

    scraper.playwright = mock_playwright
    scraper.browser = mock_browser
    scraper.context = mock_context

    # Should raise the first error encountered
    with pytest.raises(Exception, match="context-close-failed"):
        scraper.close_browser()

    # All resources should still have been attempted
    mock_context.close.assert_called_once()
    mock_browser.close.assert_called_once()
    mock_playwright.stop.assert_called_once()

    # Attributes for failed closes should still be intact
    assert scraper.context is not None
    assert scraper.browser is not None
    # Attribute for successful close should be None
    assert scraper.playwright is None


# --- one shared job tab in a visible browser ---

@pytest.fixture
def tab_scraper(browser):
    """A scraper with its own browser context, told whether the window is visible."""
    context = browser.new_context()

    def make(*, headless):
        scraper = BaseScraper(make_source())
        scraper._headless = headless
        scraper.context = context
        return scraper

    yield make
    context.close()


JOB_URLS = [f"data:text/html,<article>Job {n}</article>" for n in (1, 2, 3)]


def _open_all(scraper, monkeypatch):
    """Open each job in turn as the scraper does; return (texts, tabs opened)."""
    opened = []
    real_new_page = scraper.context.new_page
    monkeypatch.setattr(scraper.context, "new_page", lambda: opened.append(1) or real_new_page())
    monkeypatch.setattr(scraper, "build_full_url", lambda url: url)
    texts = []
    for url in JOB_URLS:
        job_page, ok = scraper.safe_open_job_page(url, "article", timeout=2000)
        assert ok
        texts.append(job_page.inner_text("article"))
        scraper._close_page_safely(job_page)
    return texts, len(opened)


@pytest.mark.parametrize("headless, tabs", [(False, 1), (True, 3)])
def test_visible_browser_opens_one_tab_for_all_jobs(tab_scraper, monkeypatch, headless, tabs):
    """Each new tab takes the focus on macOS, so a visible browser reuses one."""
    scraper = tab_scraper(headless=headless)
    assert _open_all(scraper, monkeypatch) == (["Job 1", "Job 2", "Job 3"], tabs)


def test_shared_job_tab_is_blank_between_jobs(tab_scraper):
    """A job that fails to load can't be read as the one before it."""
    scraper = tab_scraper(headless=False)
    tab = scraper._new_job_page()
    tab.set_content("<article>Job 1</article>")
    scraper._close_page_safely(tab)
    assert tab.url == "about:blank"
    assert tab.locator("article").count() == 0


def test_shared_job_tab_is_replaced_once_closed(tab_scraper):
    """If the person closes the job tab, the next job gets a new one."""
    scraper = tab_scraper(headless=False)
    first = scraper._new_job_page()
    first.close()
    second = scraper._new_job_page()
    assert second is not first and not second.is_closed()
    # Blanking a closed tab must not raise either.
    second.close()
    scraper._close_page_safely(second)
    assert not scraper._new_job_page().is_closed()


def test_jobs_read_before_a_check_do_not_look_like_the_same_page_again(monkeypatch):
    """A job pinned on every page, and the rest read before the check: keep turning pages."""
    monkeypatch.delenv("SHOULD_OVERRIDE_EXISTING", raising=False)
    monkeypatch.delenv("COMPARE_ONLY", raising=False)
    pages = [["a", "b"], ["a", "c"], ["a", "d"], ["a", "e"]]
    scraper = StubScraper(make_source())
    scraper.jobs = [{"listing_url": f"https://example.org/{j}"} for j in "abcd"]
    scraper.existing_urls = {job["listing_url"] for job in scraper.jobs}
    opened = []
    at = iter(pages)
    monkeypatch.setattr(scraper, "start_browser", lambda headless=True: MagicMock(url="https://example.org/jobs"))
    monkeypatch.setattr(scraper, "open_listings_page", lambda page: None)
    monkeypatch.setattr(scraper, "setup_pagination", lambda page: None)
    monkeypatch.setattr(scraper, "_run_layout_preflight", lambda items: None)
    monkeypatch.setattr(scraper, "get_listing_items", lambda page: next(at))
    monkeypatch.setattr(scraper, "get_job_url", lambda item: f"https://example.org/{item}")
    monkeypatch.setattr(scraper, "get_listing_data", lambda item: {})
    monkeypatch.setattr(scraper, "has_next_page", lambda page: "https://example.org/e" not in opened)
    monkeypatch.setattr(scraper, "go_next_page", lambda page: None)
    monkeypatch.setattr(scraper, "safe_open_job_page", lambda url, **k: (opened.append(url), (None, False))[1])
    scraper.fetch_jobs()
    assert opened == ["https://example.org/e"]
