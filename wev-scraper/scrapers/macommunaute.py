import re
from urllib.parse import urljoin, urlparse

from scrapers.base import BaseScraper
from utils.attachments import (
    MAX_ATTACHMENT_BYTES,
    attachment_kind,
    is_pdf_response,
    keep_attachment,
    pdf_text,
    storage_key,
)
from utils.extractors import extract_salary_from_text
from utils.job_quality import MIN_POSTING_CHARS, posting_text
from utils.log import scraper_log

_MONTH = (
    r"(?:janv(?:ier)?|january|jan|f[ée]vr(?:ier)?|february|feb|mars|march|mar|avr(?:il)?|april|apr|"
    r"mai|may|juin|june|jun|juil(?:let)?|july|jul|ao[uû]t|august|aug|"
    r"septembre|september|sept|sep|octobre|october|oct|novembre|november|nov|"
    r"d[ée]cembre|december|d[ée]c)\b\.?"
)
_CARD_DATE = re.compile(
    rf"\b(?:\d{{1,2}}(?:er|st|nd|rd|th)?\s+{_MONTH}\s+\d{{4}}"  # 23 décembre 2026
    rf"|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"  # December 23, 2026
    r"|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)


def _card_date(text: str) -> str:
    """Return only the date from a card's date line.

    Some cards add other words to it ("23 Décembre 2026 Acheter un agenda").
    Text with no date in it is returned as is, so the log shows what was there.
    """
    match = _CARD_DATE.search(text)
    return " ".join(match.group().split()) if match else text


class MaCommunauteScraper(BaseScraper):
    """Scraper for macommunaute.ca — handles both /emplois/ and /benevolat/ URLs.

    The listing page is JS-rendered; each card contains date, location, title,
    organization, and a "Consulter" link to the detail page.
    Pagination follows WordPress-style /page/N/ URLs.
    """

    is_chronological = True
    force_headed_on_vpn = True
    language = "fr"
    # macommunaute.ca is a Greater-Montréal community board — every posting is in
    # Québec. Card locations are bare city names ("LaSalle", "Lachine"), so declare
    # the province to keep geocoding from drifting out of Québec (e.g. LaSalle, MB).
    default_province = "QC"
    listing_selector = ".card-posts a.card-post"
    content_selectors = (".post-content", ".entry-content", ".single-content")
    # Attachments are fetched only from the board itself, through the browser
    # session (the site sits behind a bot check). Others are listed, not fetched.
    attachment_hosts = ("macommunaute.ca",)
    max_attachments = 3
    job_wait_selector = ".entry-content, .single-content, article"

    def setup_pagination(self, page):
        try:
            # Find the highest page number from the numeric pagination links
            links = page.locator(".page-numbers a, nav.navigation a").all()
            page_numbers = []
            for link in links:
                href = link.get_attribute("href") or ""
                m = re.search(r"/page/(\d+)/?$", href)
                if m:
                    page_numbers.append(int(m.group(1)))
            self.page_count = max(page_numbers) if page_numbers else 1
        except Exception as e:
            scraper_log(f"MaCommunaute: could not determine page count ({e})")
            self.page_count = 1

    def has_next_page(self, page):
        # DOM "next" link is the single source of truth — more reliable than a
        # pre-computed page_count which can be stale or miscounted on the last page.
        return page.locator("a.next.page-numbers, .page-numbers a[rel='next']").count() > 0

    def go_next_page(self, page):
        next_num = self.current_page_number + 1
        base = self.source["url"].rstrip("/")
        next_url = f"{base}/page/{next_num}/"
        self._goto_with_networkidle(page, next_url)
        self.current_page_number += 1
        self.setup_pagination(page)

    def get_job_url(self, item):
        # Each listing item IS the <a> tag
        try:
            href = item.get_attribute("href")
            if href:
                return href if href.startswith("http") else self.build_full_url(href)
        except Exception:
            pass
        return None

    def get_listing_data(self, item):
        """Extract date, location, title, and organization from the listing card."""
        data = {}
        try:
            date_loc = item.locator(".date")
            if date_loc.count() > 0:
                # "12 mars 2026 • <i>Montréal</i>" — strip the location part to get just the date
                date_text = date_loc.inner_text().strip()
                data["date_posted"] = _card_date(date_text.split("•")[0].strip())
                loc_loc = date_loc.locator("i")
                if loc_loc.count() > 0:
                    data["location"] = loc_loc.inner_text().strip()
        except Exception:
            pass

        try:
            title_loc = item.locator("h3")
            if title_loc.count() > 0:
                data["job_title"] = title_loc.inner_text().strip()
        except Exception:
            pass

        try:
            org_loc = item.locator(".auteur")
            if org_loc.count() > 0:
                data["organization"] = org_loc.inner_text().strip()
        except Exception:
            pass

        return data

    # ---- Detail page field extraction ----

    def extract_date_posted(self, page, listing_data):
        # Meta tag is most reliable; fall back to the date captured from the listing card
        return self.extract_meta_date(page) or listing_data.get("date_posted")

    def extract_job_title(self, page, listing_data):
        for sel in ["h1.entry-title", "h1", "h2"]:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0:
                    txt = loc.inner_text().strip()
                    if txt:
                        return txt
            except Exception:
                continue
        return listing_data.get("job_title") or "Unknown"

    def extract_description(self, page, listing_data):
        self._attachments = []
        text = None
        for sel in self.content_selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0:
                    found = loc.inner_text()
                    if found and found.strip():
                        text = found.strip()
                        # Strip the breadcrumb/share bar that appears at the top of
                        # bénévolat pages: "Accueil » … OPPORTUNITÉ DE BÉNÉVOLAT …"
                        for marker in ("OPPORTUNITÉ DE BÉNÉVOLAT", "OFFRE D'EMPLOI", "OPPORTUNITÉ D'EMPLOI"):
                            if marker in text:
                                text = text.split(marker, 1)[-1].strip()
                                break
                        break
            except Exception:
                continue

        # Some employers post the description only as an attached PDF or image;
        # the page then shows just the file name. Read PDFs into the text.
        # Images are only kept when the page itself has too little text to use.
        thin = len(posting_text(text)) < MIN_POSTING_CHARS
        files_text: list[str] = []
        for url in self._attachment_urls(page):
            if attachment_kind(url) == "image" and not thin:
                continue
            entry, file_text = self._fetch_attachment(page, url, listing_data)
            self._attachments.append(entry)
            if file_text:
                files_text.append(file_text)
        # Attachment text goes first: the page ends with the board's details
        # block ("Domaine: …"), which posting_text() cuts off the end, and
        # appended PDF text would be cut off with it.
        return "\n\n".join(files_text + ([text] if text else [])) or None

    def _attachment_urls(self, page) -> list[str]:
        """Links to attached files (and images) inside the posting, in page order."""
        urls: list[str] = []
        for sel in self.content_selectors:
            try:
                content = page.locator(sel).first
                if content.count() == 0:
                    continue
                links = [a.get_attribute("href") for a in content.locator("a[href]").all()]
                images = [i.get_attribute("src") for i in content.locator("img[src]").all()]
            except Exception:
                continue
            for raw in links + images:
                if not raw:
                    continue
                url = urljoin(page.url, raw)
                if attachment_kind(url) and url not in urls:
                    urls.append(url)
            break
        # Files first: a PDF is far more likely to be the description than an image.
        order = {"pdf": 0, "document": 1, "image": 2}
        urls.sort(key=lambda u: order.get(attachment_kind(u) or "", 3))
        return urls[: self.max_attachments]

    def _fetch_attachment(self, page, url: str, listing_data) -> tuple[dict, str | None]:
        """Fetch one attachment, keep a copy, and return (record, PDF text)."""
        entry: dict = {"url": url, "kind": attachment_kind(url)}
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not any(
            host == h or host.endswith("." + h) for h in self.attachment_hosts
        ):
            entry["status"] = "not_fetched_other_host"
            return entry, None
        resp = None
        try:
            # No redirects: a redirect could leave the allowed host.
            resp = page.request.get(url, timeout=20000, max_redirects=0)
            if not resp.ok:
                entry["status"] = f"http_{resp.status}"
                return entry, None
            content_type = resp.headers.get("content-type")
            size = int(resp.headers.get("content-length") or 0)
            if size > MAX_ATTACHMENT_BYTES:
                entry["status"] = "too_large"
                return entry, None
            data = resp.body()
        except Exception as e:
            scraper_log(f"MaCommunaute: attachment fetch failed ({url}): {type(e).__name__}: {e}")
            entry["status"] = "fetch_failed"
            return entry, None
        finally:
            # The browser context outlives the job page; free the body now.
            if resp is not None:
                try:
                    resp.dispose()
                except Exception:
                    pass
        if len(data) > MAX_ATTACHMENT_BYTES:
            entry["status"] = "too_large"
            return entry, None

        listing_url = listing_data.get("listing_url") or page.url
        key = storage_key(self.source.get("name", "") if self.source else "", listing_url, url)
        entry.update(keep_attachment(data, key, content_type))
        file_text = pdf_text(data) if is_pdf_response(content_type, data) else None
        entry["status"] = "read" if file_text else "kept"
        if file_text:
            entry["chars"] = len(file_text)
            scraper_log(f"MaCommunaute: read {len(file_text)} characters from attachment {url}")
        return entry, file_text

    def create_job_dict(self, **kwargs):
        attachments = getattr(self, "_attachments", None)
        self._attachments = []
        if attachments:
            extra = dict(kwargs.get("extra") or {})
            extra["attachments"] = attachments
            kwargs["extra"] = extra
        return super().create_job_dict(**kwargs)

    def extract_organization(self, page, listing_data):
        # The organization is shown in the listing card; use it if available
        if listing_data.get("organization"):
            return listing_data["organization"]
        # Try the detail page sidebar/meta
        for sel in [".organization", ".company", "[class*='org']", ".author"]:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0:
                    txt = loc.inner_text().strip()
                    if txt:
                        return txt
            except Exception:
                continue
        return None

    def extract_location(self, page, listing_data):
        if listing_data.get("location"):
            return listing_data["location"]
        return None

    def extract_employment_type(self, page, listing_data):
        # Check if this is a volunteer source (/benevolat/)
        url = self.source.get("url", "")
        if "benevolat" in url:
            return "volunteer"
        # Try to detect from the detail page meta block
        try:
            loc = page.locator(".job-meta, .entry-meta, aside, .sidebar")
            if loc.count() > 0:  # count() does not wait
                meta_text = loc.first.inner_text()
                meta_lower = meta_text.lower()
                if "temps plein" in meta_lower:
                    return "full-time"
                if "temps partiel" in meta_lower:
                    return "part-time"
                # "poste contractuel" or "emploi contractuel" = fixed-term contract
                if re.search(r"(?:poste|emploi)\s+contractuel", meta_lower):
                    return "contract"
                if "bénévol" in meta_lower or "benevol" in meta_lower:
                    return "volunteer"
        except Exception:
            pass
        # Fall back to scanning the full page text
        try:
            loc = page.locator("article, .entry-content")
            if loc.count() == 0:
                return None
            text = loc.first.inner_text().lower()
            if "temps plein" in text:
                return "full-time"
            if "temps partiel" in text:
                return "part-time"
            if re.search(r"(?:poste|emploi)\s+contractuel", text):
                return "contract"
        except Exception:
            pass
        return None

    def extract_wage(self, page, listing_data):
        try:
            loc = page.locator(".post-content, .entry-content, article")
            if loc.count() == 0:
                return None
            return extract_salary_from_text(loc.first.inner_text())
        except Exception:
            pass
        return None
