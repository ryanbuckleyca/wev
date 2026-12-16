from scrapers.base import BaseScraper
from utils.extractors import extract_salary_from_text
from utils.log import scraper_log


class CSIScraper(BaseScraper):
    is_chronological = True
    listing_selector = "h4.elementor-heading-title a"
    job_wait_selector = "h2.elementor-heading-title"

    SELECTORS = {
        "description": "[data-widget_type='theme-post-content.default']",
    }

    def __init__(self, source):
        super().__init__(source)
        self.processed_urls = set()

    def start_browser(self, headless=True, viewport=None):
        return super().start_browser(headless=headless, viewport={"width": 1280, "height": 1400})

    def setup_pagination(self, page):
        pass  # CSI uses a "Load More" link; no page count needed

    def get_job_url(self, item):
        try:
            job_url = item.get_attribute("href")
            if not job_url or job_url == "https://socialinnovation.org":
                return None
            if job_url in self.processed_urls:
                return None
            self.processed_urls.add(job_url)
            return job_url
        except Exception:
            return None

    def get_listing_data(self, item):
        data = {}
        try:
            # The job's own card. Without [1] the xpath matches every ancestor
            # wrap in document order and .first is the outermost one, which
            # holds the whole grid: each job then got the last card's details.
            # [1] on the ancestor axis is the nearest one.
            card = item.locator("xpath=ancestor::div[contains(@class, 'jet-listing-grid__item')][1]")
            if card.count() == 0:
                card = item.locator("xpath=ancestor::div[contains(@class, 'elementor-widget-wrap')][1]")
            parent = card.first
            icon_items = parent.locator(".elementor-icon-list-item").all()
            for icon_item in icon_items:
                sr_loc = icon_item.locator(".sr-only-text")
                sr_only = sr_loc.inner_text().strip() if sr_loc.count() > 0 else ""
                text_loc = icon_item.locator(".elementor-icon-list-text")
                if text_loc.count() > 0:
                    full_text = text_loc.inner_text().strip()
                else:
                    full_text = icon_item.inner_text().strip()

                if "Contract Type:" in sr_only:
                    data["employment_type"] = full_text.replace("Contract Type:", "").strip()
                elif "Location:" in sr_only:
                    data["location"] = full_text.replace("Location:", "").strip()
                elif "Hosted by:" in sr_only:
                    data["organization"] = full_text.replace("Hosted by:", "").strip()
        except Exception as e:
            scraper_log(f"\tWarning: Could not extract listing data: {e}")
        return data

    def open_listings_page(self, page):
        self.processed_urls = set()
        return super().open_listings_page(page)

    # The board's "Load More" is a link (<a id="load-more">) that hides itself
    # once every job is shown; an older layout used a button.
    _LOAD_MORE = "#load-more:visible, button:has-text('Load More'):visible"

    def has_next_page(self, page):
        try:
            btn = page.locator(self._LOAD_MORE)
            return btn.count() > 0 and btn.first.is_enabled(timeout=2000)
        except Exception:
            return False

    def go_next_page(self, page):
        btn = page.locator(self._LOAD_MORE).first
        btn.scroll_into_view_if_needed()
        btn.click(timeout=5000)
        page.wait_for_timeout(2000)

    # ---- Field extraction ----

    def extract_date_posted(self, page, listing_data):
        date = self.extract_meta_date(page)
        if date:
            return date
        try:
            loc = page.locator(".post-date, .date-posted")
            if loc.count() == 0:
                return None
            return loc.first.inner_text().strip()
        except Exception:
            return None

    def extract_job_title(self, page, listing_data):
        for sel in (
            "h2.elementor-heading-title.elementor-size-default",
            "h2.elementor-heading-title",
        ):
            try:
                loc = page.locator(sel)
                if loc.count() == 0:
                    continue
                return loc.first.inner_text().strip()
            except Exception:
                continue
        return None

    def extract_wage(self, page, listing_data):
        """Extract wage from icon-list on the job detail page."""
        try:
            icon_list = page.locator("[data-widget_type='icon-list.default']")
            if icon_list.count() == 0:
                return None
            for item in icon_list.locator(".elementor-icon-list-item").all():
                text_loc = item.locator(".elementor-icon-list-text")
                if text_loc.count() > 0:
                    full_text = text_loc.inner_text().strip()
                else:
                    full_text = item.inner_text().strip()
                if "$" in full_text or "salary" in full_text.lower() or "Compensation:" in full_text:
                    raw = full_text.split(":", 1)[-1].strip() if ":" in full_text else full_text
                    return extract_salary_from_text(raw) or raw
        except Exception:
            pass
        return None
