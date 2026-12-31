"""Follow a posting's own link to its full job description.

Some postings are a summary that says "click here for the full job
description" and link to a page or a PDF. That file has the most complete,
up-to-date details (duties, pay, who may apply), so its text is added.
"""

from __future__ import annotations

import html as html_lib
import re
from urllib.parse import urljoin

from utils.attachments import MAX_ATTACHMENT_BYTES, is_pdf_response, pdf_text
from utils.log import scraper_log
from utils.org_values import fetch_public_file, html_to_page

MAX_LINKED_CHARS = 20_000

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
    source = source or ""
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


def read_description(url: str) -> str | None:
    """Text of a linked page or PDF, or None when it cannot be read."""
    file = fetch_public_file(
        url, types=("html", "pdf", "octet-stream"), max_bytes=MAX_ATTACHMENT_BYTES
    )
    if file is None:
        return None
    if is_pdf_response(file.content_type, file.body):
        return pdf_text(file.body)
    return _main_text(file.url, file.text) if "html" in file.content_type else None


def names_job(text: str, title: str | None) -> bool:
    """True when the text's opening names the job, so it is not a general page."""
    def words(value: str) -> set[str]:
        return {w for w in re.findall(r"\w+", value.lower()) if len(w) > 1} - _TITLE_STOP_WORDS

    wanted = words(title or "")
    return bool(wanted) and len(wanted & words(text[:1500])) >= 0.6 * len(wanted)


def _already_has(description: str, linked: str) -> bool:
    """True when the posting already holds most of the linked text."""
    def runs(value: str) -> set[tuple[str, ...]]:
        w = re.findall(r"\w+", value.lower())
        return {tuple(w[i:i + 5]) for i in range(len(w) - 4)}

    new = runs(linked)
    return not new or len(new & runs(_plain(description))) >= 0.7 * len(new)


def with_full_description(
    description: str | None, title: str | None, link: str | None = None
) -> tuple[str | None, str | None]:
    """(description with the linked full text added, the link used or None)."""
    if not description:
        return description, None
    links = [link] if link else full_description_links(description)[:1]
    for url in links:
        text = read_description(url)
        if not text or not names_job(text, title):
            scraper_log(f"\tFull job description not read: {url}")
            continue
        if _already_has(description, text):
            continue
        scraper_log(f"\tRead the full job description at {url}")
        added = text[:MAX_LINKED_CHARS].strip()
        if re.search(r"<(?:p|div|li|br|ul|h\d)\b", description, re.I):
            added = "".join(f"<p>{html_lib.escape(line, quote=False)}</p>" for line in added.splitlines() if line.strip())
        return f"{description}\n\n{added}", url
    return description, None
