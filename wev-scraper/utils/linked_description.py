"""Follow a posting's own link to its full job description.

Some postings are a summary that says "click here for the full job
description" and link to a page or a PDF. That file has the most complete,
up-to-date details (duties, pay, who may apply), so its text is added.
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass
from urllib.parse import urljoin

from utils.attachments import MAX_ATTACHMENT_BYTES, is_pdf_response, pdf_text
from utils.job_quality import is_cut_off
from utils.log import scraper_log
from utils.org_values import fetch_public_file, html_to_page
from utils.text_normalize import normalize_text

MAX_LINKED_CHARS = 20_000
MAX_LINKS_TRIED = 3
_PDF_HEADING_CHARS = 400
_RANKS = (
    r"(?:senior|sr|junior|jr|assistant|associate|deputy|lead|vice|chief|principal|acting|interim"
    r"|adjointe?|principale?|premi[èe]re?)"
)

_FULL_DESCRIPTION_RE = re.compile(
    r"(?i)\b(?:full|complete|detailed)\s+(?:(?:job|position|role)\s+)?(?:description|posting)s?\b"
    r"|\bdescription\s+(?:(?:de\s+(?:poste|l['’]emploi|t[âa]ches)|du\s+poste)\s+)?(?:compl[èe]te|d[ée]taill[ée]e)\b"
    r"|\boffre\s+(?:d['’]emploi\s+)?(?:compl[èe]te|d[ée]taill[ée]e)\b"
)
# The link itself, or the words "click here" or a bare address just after.
_LINK_RE = re.compile(
    r"""(?is)<a\b[^>]*?\bhref\s*=\s*["'](?P<href>[^"']+)["'][^>]*>(?P<label>.*?)</a>"""
    r"""|\[(?P<mlabel>[^\]]{1,120})\]\((?P<mhref>https?://[^\s)]+)\)"""
    r"""|(?P<bare>https?://[^\s<>"')]+)"""
)
_NEAR_CHARS = 90
_TITLE_STOP_WORDS = frozenset({"and", "or", "the", "of", "for", "a", "an", "to", "in", "at", "with",
                               "et", "ou", "de", "du", "des", "la", "le", "les"})


@dataclass(frozen=True)
class LinkedDescription:
    text: str
    heading: str  # where a page or file about one job names it


def mentions_full_description(text: str | None) -> bool:
    return bool(_FULL_DESCRIPTION_RE.search(_plain(text or "")))


def _plain(fragment: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]*>", " ", fragment)))


def full_description_links(source: str | None, base_url: str = "") -> list[str]:
    """Links the posting offers as its full description, in page order.

    *source* is HTML, markdown or plain text. A link counts when its own words
    say so ("Full job description"), or the words next to it do ("Click here
    for a detailed job description", "Full posting: https://…").
    """
    # Page data (such as a logo address) and side lists are not the posting.
    source = re.sub(r"(?is)<(script|style|aside)\b.*?</\1>", " ", source or "")
    matches = list(_LINK_RE.finditer(source))
    links: list[str] = []
    for n, m in enumerate(matches):
        label = _plain(m["label"] or m["mlabel"] or "")
        # Only the text between this link and its neighbours describes it.
        before = source[matches[n - 1].end() if n else 0:m.start()]
        after = source[m.end():matches[n + 1].start() if n + 1 < len(matches) else None]
        # Block ends separate one sentence or list item from the next.
        before = re.split(r"(?i)</(?:p|li|div|tr|h\d)>", before)[-1]
        after = re.split(r"(?i)</(?:p|li|div|tr|h\d)>", after)[0]
        near = f"{_plain(before)[-_NEAR_CHARS:]} {label} {_plain(after)[:_NEAR_CHARS]}"
        if not _FULL_DESCRIPTION_RE.search(near):
            continue
        href = html_lib.unescape(m["href"] or m["mhref"] or m["bare"].rstrip(".,;:"))
        try:
            url = urljoin(base_url, href.strip()).split("#", 1)[0]
        except ValueError:
            continue
        if url.startswith(("http://", "https://")) and url != base_url.split("#", 1)[0] and url not in links:
            links.append(url)
    return links


def page_html(url: str) -> str:
    file = fetch_public_file(url, types=("html",))
    return file.text if file else ""


def _main_text(url: str, html: str) -> str:
    """The page's text without its menus and footer."""
    main = re.search(r"(?is)<main\b.*?</main>", html)
    body = main.group() if main else html
    body = re.sub(r"(?is)<(nav|footer|form|aside)\b.*?</\1>", " ", body)
    return html_to_page(url, body).text.replace("**", "")


def read_description(url: str) -> LinkedDescription | None:
    """A linked page or PDF, or None when it cannot be read."""
    file = fetch_public_file(
        url, types=("html", "pdf", "octet-stream"), max_bytes=MAX_ATTACHMENT_BYTES
    )
    if file is None:
        return None
    if is_pdf_response(file.content_type, file.body):
        text = pdf_text(file.body)
        return LinkedDescription(text, text[:_PDF_HEADING_CHARS]) if text else None
    if "html" not in file.content_type:
        return None
    html = file.text
    headings = re.findall(r"(?is)<h1\b[^>]*>(.*?)</h1>", html) or re.findall(r"(?is)<title\b[^>]*>(.*?)</title>", html)[:1]
    return LinkedDescription(_main_text(file.url, html), _plain(" ".join(headings)))


def names_job(linked: LinkedDescription, title: str | None) -> bool:
    """True when the heading holds every word of the job title. A general
    careers page or a sister job ("Program Manager, Energy") does not."""
    def words(value: str) -> set[str]:
        return {w for w in re.findall(r"\w+", value.lower()) if len(w) > 1} - _TITLE_STOP_WORDS

    # "(MAT leave)", "(6 positions)" are the board's own notes.
    title = re.sub(r"\([^)]*\)?", " ", title or "").strip().lower()
    wanted = words(title)
    if not wanted or not wanted <= words(linked.heading):
        return False
    # "Senior Program Manager" is not "Program Manager".
    first = re.escape(re.findall(r"\w+", title)[0])
    named = re.findall(rf"(\b{_RANKS}\W{{1,3}})?\b{first}\b", linked.heading.lower())
    return not all(named)


def _new_lines(description: str, linked: str) -> str:
    """The lines of *linked* that the posting does not already have."""
    def runs(words: list[str]) -> set[tuple[str, ...]]:
        size = min(5, len(words))
        return {tuple(words[i:i + size]) for i in range(len(words) - size + 1)} if words else set()

    have = re.findall(r"\w+", _plain(description).lower())
    have_runs = {size: {tuple(have[i:i + size]) for i in range(len(have) - size + 1)} for size in range(1, 6)}
    kept = []
    for line in linked.splitlines():
        words = re.findall(r"\w+", line.lower())
        # One changed word can matter ("work in Canada" / "work in the US").
        if any(run not in have_runs[len(run)] for run in runs(words)):
            kept.append(line.strip())
    return "\n".join(kept)


def add_full_description(job: dict | None, links: list[str] | None = None) -> dict | None:
    """Add the text of the full description a normalized *job* links to.

    *links* come from the posting's page when its text has lost them. Runs
    after normalizing, so the job's own text alone sets fields such as the
    employment type.
    """
    description = (job or {}).get("description")
    # A cut-off posting is only the board's teaser; saving holds it.
    if not description or is_cut_off(description):
        return job
    links = full_description_links(description, job.get("listing_url") or "") or links or []
    for url in links[:MAX_LINKS_TRIED]:
        linked = read_description(url)
        if linked is None or not names_job(linked, job.get("job_title")):
            scraper_log(f"\tFull job description not used (unreadable, or not about this job): {url}")
            continue
        added = _new_lines(description, linked.text[:MAX_LINKED_CHARS])
        if not added:
            return job
        scraper_log(f"\tRead the full job description at {url}")
        if re.search(r"<(?:p|div|li|br|ul|h\d)\b", description, re.I):
            added = "".join(f"<p>{html_lib.escape(line, quote=False)}</p>" for line in added.splitlines())
        job["description"] = f"{description}\n\n{normalize_text(added)}"
        job["extra"] = {**(job.get("extra") or {}), "full_description_link": url}
        return job
    return job
