from scrapers.base import BaseScraper
from utils.job_quality import is_cut_off
from utils.log import scraper_log
from utils.org_values import behind_human_check
from utils.organization_cache import evidence_domain
from utils.original_posting import find_original_posting, open_to_canada


class EcoCanadaScraper(BaseScraper):
    """Scraper for the JBoard-based EcoWorks (ECO Canada) jobs platform."""

    is_chronological = True

    # Start on the jobs listing page to ensure we get pagination
    listing_selector = ".job-listings-item"

    # Shell appears before window.job is assigned; readiness waits for the JSON.
    job_wait_selector = ".job-inner"
    # JBoard detail pages can hydrate past the default 10s under headless load.
    job_page_timeout_ms = 30_000

    # Live markup uses <li> without Bootstrap's .page-item class.
    _NEXT_PAGE_SELECTOR = ".pagination a[rel='next']"

    def get_listings_url(self):
        return "https://ecoworks.eco.ca/jobs"

    def open_listings_page(self, page):
        """Navigate to the main listings page."""
        # Not the default "load": a picture that never arrives would hold it up.
        page.goto(self.get_listings_url(), wait_until="domcontentloaded")
        page.wait_for_selector(self.listing_selector, state="attached", timeout=30000)

    def has_next_page(self, page):
        """Return True if the pagination widget has an enabled next-page button."""
        try:
            btn = page.locator(self._NEXT_PAGE_SELECTOR).first
            return btn.count() > 0
        except Exception:
            return False

    def go_next_page(self, page):
        """Click the next pagination button and wait for list to refresh."""
        next_btn = page.locator(self._NEXT_PAGE_SELECTOR).first
        if next_btn.count() > 0:
            old_first_item_text = page.locator(self.listing_selector).first.inner_text()
            next_btn.click()
            page.wait_for_function(
                "(oldText) => {"
                "  const el = document.querySelector('.job-listings-item');"
                "  return el && el.innerText !== oldText;"
                "}",
                arg=old_first_item_text,
                timeout=15000,
            )
            self.current_page_number += 1

    def wait_for_job_page_ready(self, page, timeout: int) -> None:
        """Wait until JBoard assigns window.job (extraction reads that object)."""
        page.wait_for_function(
            "() => !!(window.job && typeof window.job === 'object' && window.job.title)",
            timeout=timeout,
        )

    def get_job_url(self, item):
        """Prefer ``/jobs/<id>-slug`` over tag filters or ``/apply`` links."""
        try:
            anchors = item.locator("a[href*='/jobs/']")
            count = anchors.count()
        except Exception:
            return super().get_job_url(item)

        for i in range(count):
            try:
                href = anchors.nth(i).get_attribute("href") or ""
            except Exception:
                continue
            if "/apply" in href:
                continue
            # Real detail URLs look like /jobs/834265492-director-fish-and-wildlife
            path = href.split("?", 1)[0].rstrip("/")
            slug = path.rsplit("/", 1)[-1]
            if slug.isdigit() or (slug[:1].isdigit() and "-" in slug):
                return href if href.startswith("http") else self.build_full_url(href)
        return super().get_job_url(item)

    @staticmethod
    def _extract_wage(job_data: dict) -> str | None:
        min_comp = job_data.get("min_compensation")
        max_comp = job_data.get("max_compensation")
        currency = (job_data.get("compensation_currency") or "CAD").upper()
        time_frame = job_data.get("compensation_time_frame") or ""

        currency_suffix = f"{currency} {time_frame}".strip()

        if min_comp and max_comp:
            if min_comp == max_comp:
                return f"${min_comp} {currency_suffix}".strip()
            return f"${min_comp} - ${max_comp} {currency_suffix}".strip()
        elif min_comp:
            return f"${min_comp} {currency_suffix}".strip()
        elif max_comp:
            return f"${max_comp} {currency_suffix}".strip()
        return None

    @staticmethod
    def _extract_iso_date(job_data: dict, keys: list) -> str | None:
        for k in keys:
            date_str = job_data.get(k)
            if date_str:
                return str(date_str).split("T")[0]
        return None

    @staticmethod
    def _extract_employment_type(job_data: dict) -> str | None:
        emp_type = job_data.get("employmentType") or (job_data.get("job_type") or {}).get("title")
        if emp_type:
            return str(emp_type).lower().replace("_", "-").replace(" ", "-")
        return None

    @staticmethod
    def _employer_website(emp: dict) -> str | None:
        """Prefer website, then url/company_url — only employer-owned hosts."""
        for key in ("website", "url", "company_url"):
            candidate = emp.get(key)
            if not candidate:
                continue
            cleaned = str(candidate).strip()
            if cleaned and evidence_domain(cleaned):
                return cleaned
        return None

    def _parse_job_data(self, job_data: dict, listing_url: str) -> dict:
        emp = job_data.get("employer") or {}
        return {
            "job_url": listing_url,
            "job_title": job_data.get("title"),
            "organization": emp.get("name"),
            "website": self._employer_website(emp),
            "description": job_data.get("description"),
            "wage": self._extract_wage(job_data),
            "location": job_data.get("location"),
            "date_posted": self._extract_iso_date(job_data, ["posted_at", "datePosted"]),
            "close_date": self._extract_iso_date(job_data, ["validThrough"]),
            "employment_type": self._extract_employment_type(job_data),
            "listing_url": listing_url,
        }

    def _use_original_posting(self, fields: dict, job_data: dict) -> None:
        """Replace a cut-off description with the posting it was copied from.

        Without the original the text stays cut off, and saving holds the job
        for a person to check. These jobs are often US-only although the board
        marks them open to Canada, so the original has to show that itself.
        """
        apply_url = job_data.get("apply_to") if job_data.get("apply_by") == "by_link" else None
        fields["extra"] = extra = {"original_link": apply_url}
        behind_human_check.clear()  # only this lookup's pages
        try:
            original = find_original_posting(
                title=fields.get("job_title") or "",
                teaser=fields["description"],
                apply_url=apply_url,
                website=fields.get("website"),
            )
        except Exception as e:  # e.g. a malformed link: hold the job, don't lose it
            scraper_log(f"  Could not look for the original posting: {e}")
            original = None
        if original is None and behind_human_check:
            extra["behind_human_check"] = True
            scraper_log(f"  The original posting is behind a human check that was not completed: {', '.join(sorted(behind_human_check))}")
            return
        if original is None:
            scraper_log(f"  Only the opening lines are shown, and the original was not found: {fields['listing_url']}")
            return
        scraper_log(f"  Read the full posting at {original.url}")
        fields["description"] = original.text
        extra["original_link"] = original.url
        extra["open_to_canada"] = open_to_canada(original.text, original.above)

    def _peek_core_fields(self, job_page, listing_data=None):
        """Preflight reads title/description from window.job (no CSS SELECTORS)."""
        listing_data = listing_data or {}
        job_data = job_page.evaluate("window.job") or {}
        return {
            "job_title": listing_data.get("job_title") or job_data.get("title"),
            "description": listing_data.get("description") or job_data.get("description"),
        }

    def extract_job_fields(self, page, listing_data, index):
        """Extract job fields directly from the JBoard window.job JSON object."""
        job_data = page.evaluate("window.job")
        if not job_data:
            raise Exception("window.job not found on page")

        job_url = listing_data.get("listing_url") or page.url
        fields = self._parse_job_data(job_data, job_url)
        if is_cut_off(fields["description"]):
            self._use_original_posting(fields, job_data)

        job_dict = self.create_job_dict(language=getattr(self, "language", "en"), **fields)
        if job_dict is not None:
            self.jobs.append(job_dict)
