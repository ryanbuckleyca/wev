from scrapers.base import BaseScraper
from utils.extractors import extract_salary_from_text
from utils.log import scraper_log


class CSIScraper(BaseScraper):
    is_chronological = True
    force_headed_on_vpn = True
    # The board's cards (December 2026): <article class="ea-job-card"> with the
    # title link, then two rows: location (pin icon) and employer (person icon).
    listing_selector = ".ea-job-card a.ea-job-title"
    job_wait_selector = "h2.elementor-heading-title"

    SELECTORS = {
        "description": "[data-widget_type='theme-post-content.default']",
    }

    def __init__(self, source):
        super().__init__(source)
        self.processed_urls = set()

    def start_browser(self, headless=True, viewport=None, **kwargs):
        # Other options (use_real_chrome, use_stealth: rescrape_single_job passes them) go through.
        return super().start_browser(headless=headless, viewport={"width": 1280, "height": 1400}, **kwargs)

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

    # The card's rows carry no label, only an icon: a map pin for the location,
    # a person for the employer. Matched by the start of the icon's SVG path.
    _ROW_ICONS = {"M12 2C8": "location", "M12 12c2": "organization"}

    def get_listing_data(self, item):
        """Location and employer from the job's own card (the job page also
        lists them, and the contract type, labelled: see _job_page_detail)."""
        data = {}
        try:
            # [1]: the nearest card, not the outermost ancestor.
            card = item.locator("xpath=ancestor::article[contains(@class, 'ea-job-card')][1]")
            if card.count() == 0:
                return data
            unknown = 0
            for row in card.first.locator(".ea-job-meta-row").all():
                # Every path: an icon may start with an empty frame path.
                paths = [p.get_attribute("d") or "" for p in row.locator("svg path").all()]
                field = next((f for d in paths for start, f in self._ROW_ICONS.items() if d.startswith(start)), None)
                text = row.inner_text().strip()
                if field and text:
                    data[field] = text
                elif text:
                    unknown += 1
            if unknown:
                # The job page still has them, labelled; this says an icon changed.
                scraper_log(
                    f"\tWarning: {unknown} CSI card row(s) not recognised (icon changed?); "
                    "using the job page for them"
                )
        except Exception as e:
            scraper_log(f"\tWarning: Could not extract listing data: {e}")
        return data

    def _job_page_detail(self, page, label):
        """The value after "<label>:" in the job page's detail list, or None.

        The list reads "Contract Type: Full Time", "Compensation: ...",
        "Location: ...", "Submitted by: <employer>".
        """
        try:
            for item in page.locator("[data-widget_type='icon-list.default'] .elementor-icon-list-item").all():
                text = item.inner_text().strip()
                if text.lower().startswith(label.lower() + ":"):
                    return text.split(":", 1)[1].strip() or None
        except Exception:
            pass
        return None

    def extract_employment_type(self, page, listing_data):
        return self._job_page_detail(page, "Contract Type")

    def extract_location(self, page, listing_data):
        return self._job_page_detail(page, "Location")

    def extract_organization(self, page, listing_data):
        return self._job_page_detail(page, "Submitted by") or self._job_page_detail(page, "Hosted by")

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
