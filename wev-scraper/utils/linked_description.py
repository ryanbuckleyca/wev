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
from utils.job_quality import is_cut_off, needs_us_work_authorization, without_details_block
from utils.log import scraper_log
from utils.org_values import fetch_public_file, html_to_page
from utils.text_normalize import normalize_text

MAX_LINKED_CHARS = 20_000
MAX_LINKS_TRIED = 3
_PDF_HEADING_CHARS = 400
_RANKS = (
    r"(?:executive|senior|sr|junior|jr|assistant|associate|deputy|lead|vice|chief|principal|acting|interim"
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


_LEVEL = r"(?:\d{1,2}|i{1,3}|iv|v)"
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5"}
_SUPERVISOR_RE = re.compile(
    r"\b(?:report(?:s|ing)?\s+to|supervised\s+by|rel[èe]ve\s+d[eu])\b[^\n]*"
    r"|(?m:^)[ \t]*(?:(?:direct|immediate)\s+)?(?:supervisor|superviseure?)[ \t]*:[^\n]*"
)
# A heading that is only the name of a part of a posting, not another job.
_SECTION_WORDS = (
    r"(?:(?:(?:key|main|job|position|required|preferred|minimum|your|the|our|about|application)\s+)*"
    r"(?:requirements?|qualifications?|responsibilit(?:y|ies)|dut(?:y|ies)|skills?|experience|education|compensation"
    r"|salary|pay|wages?|hours|benefits?|perks|details|summary|description|overview|role|position|job|location"
    r"|deadline|process|us|team|organi[sz]ation)"
    r"(?:\s+(?:range|package|details|include|required))?"
    r"|(?:how\s+)?to\s+apply|(?:who|what)\s+(?:you|we)(?:\s+|['’])(?:are|do|offer|bring|need|have|ll\s+(?:do|bring|need))"
    r"|why\s+(?:join|work\s+with)\s+us"
    r"|exigences?|responsabilit[ée]s?|t[âa]ches|profil(?:\s+recherch[ée])?|conditions(?:\s+de\s+travail)?|avantages"
    r"|salaire|[ée]chelle\s+salariale|(?:comment\s+)?postuler)"
)
_SECTION_RE = re.compile(rf"(?i)\s*{_SECTION_WORDS}(?:\s*(?:,|&|and|et)\s*{_SECTION_WORDS})*\s*[:.]?\s*")
_H1_RE = re.compile(r"(?is)<h1\b[^>]*>(.*?)</h1>")
# A line that goes on: the next starts in lower case, or this one ends mid-phrase.
_WRAP_RE = re.compile(
    r"(?<![.!?:;\n])[ \t]*\n[ \t]*(?=[a-zà-ÿ])"
    r"|(?:(?<=\s(?:in|of|to|at))|(?<=\sthe))[ \t]*\n[ \t]*(?=\w)"
)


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


def _job_section(html: str, title: str | None) -> tuple[str, str, str]:
    """(the page's body, its part about the job *title*, that part's heading).
    A page can give each job its own <h1>; the other jobs' duties and pay are
    left out."""
    main = re.search(r"(?is)<main\b.*?</main>", html)
    body = main.group() if main else html

    def ours(headings: list[str]) -> str | None:
        """The heading nearest the title ("Program Lead", not "Program Lead, Energy")."""
        naming = [h for h in headings if names_job(LinkedDescription("", h), title)]
        return min(naming, key=len, default=None)

    heads = [(m.start(), _plain(m[1]).strip()) for m in _H1_RE.finditer(body)]
    heading = ours([h for _, h in heads])
    if heading:
        start = next(at for at, h in heads if h == heading)
        # The same heading can come twice (one for phones).
        end = next((at for at, h in heads if at > start and h != heading and not _SECTION_RE.fullmatch(h)), None)
        return body, body[start:end], heading
    headings = [_plain(h) for h in _H1_RE.findall(html) or re.findall(r"(?is)<title\b[^>]*>(.*?)</title>", html)[:1]]
    # Several headings that each name something else are not this job together.
    return body, body, ours(headings) or (headings[0] if headings else "")


def _main_text(url: str, body: str) -> str:
    """The text of a page, or part of one, without its menus and footer."""
    body = re.sub(r"(?is)<(nav|footer|form|aside)\b.*?</\1>", " ", body)
    return html_to_page(url, body).text.replace("**", "")


def read_description(url: str, title: str | None) -> LinkedDescription | None:
    """A linked page's part about the job *title*, or a PDF; None when it
    cannot be read. Check it with ``names_job`` before using it."""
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
    body, section, heading = _job_section(file.text, title)
    text = _main_text(file.url, section)
    if section != body and not needs_us_work_authorization(text):
        # Never lose a US requirement stated elsewhere on the page.
        whole = _main_text(file.url, body)
        text = whole if needs_us_work_authorization(whole) else text
    return LinkedDescription(text, heading)


def _level_number(level: str) -> str:
    return _ROMAN.get(level, level)


def names_job(linked: LinkedDescription, title: str | None) -> bool:
    """True when the heading holds every word of the job title. A general
    careers page or a sister job ("Program Manager, Energy") does not."""
    def words(value: str) -> set[str]:
        return {w for w in re.findall(r"\w+", value.lower()) if len(w) > 1} - _TITLE_STOP_WORDS

    # "(MAT leave)", "(6 positions)" are the board's own notes.
    title = re.sub(r"\([^)]*\)?", " ", title or "").strip().lower().replace("&", " and ")
    # "Reports to: Program Lead" names the supervisor, not the job.
    heading = _SUPERVISOR_RE.sub(" ", linked.heading.lower()).replace("&", " and ")
    wanted = words(title)
    # "Planner 1" is not "Planner 2"; a heading may leave the level out.
    leveled = re.search(rf"^(.*?\w)\W+({_LEVEL})\b", title)
    if leveled:
        base = r"\W+".join(re.escape(w) for w in re.findall(r"\w+", leveled[1]))
        levels = re.findall(rf"\b{base}[^\w\n]+({_LEVEL})\b", heading)
        if levels and _level_number(leveled[2]) not in map(_level_number, levels):
            return False
        wanted -= {leveled[2]}
    if not wanted or not wanted <= words(heading):
        return False
    # "Senior Program Manager" is not "Program Manager". The heading can word the
    # title differently ("Manager, Programs"); then its first word is looked at.
    title_words = [re.escape(w) for w in re.findall(r"\w+", title)]
    for phrase in (r"\W+".join(title_words), title_words[0]):
        named = re.findall(rf"(\b{_RANKS}[.\s–—-]{{1,3}})?\b{phrase}\b", heading)
        if named:
            return not all(named)
    return False


def shortened(text: str) -> str:
    """The first part of a long text; all of it when a US work requirement
    comes later."""
    start = text[:MAX_LINKED_CHARS]
    return text if needs_us_work_authorization(text) and not needs_us_work_authorization(start) else start


def _new_lines(description: str, linked: str) -> str:
    """The lines of *linked* that the posting does not already have."""
    def runs(words: list[str]) -> set[tuple[str, ...]]:
        size = min(5, len(words))
        return {tuple(words[i:i + size]) for i in range(len(words) - size + 1)} if words else set()

    have = re.findall(r"\w+", _plain(description).lower())
    have_runs = {size: {tuple(have[i:i + size]) for i in range(len(have) - size + 1)} for size in range(1, 6)}
    kept = []
    unfinished = False  # the line above was kept and stops mid-sentence
    # A PDF breaks a sentence over several lines; compare and add it whole.
    for line in _WRAP_RE.sub(" ", linked).splitlines():
        words = re.findall(r"\w+", line.lower())
        # One changed word can matter ("work in Canada" / "work in the US").
        new = any(run not in have_runs[len(run)] for run in runs(words))
        # "… communities across" / "Canada.": keep the end of the sentence too.
        if new or (unfinished and 0 < len(words) < 5 and line.rstrip().endswith((".", "!", "?"))):
            kept.append(line.strip())
        unfinished = new and not line.rstrip().endswith((".", "!", "?", ":", ";"))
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
        linked = read_description(url, job.get("job_title"))
        if linked is None or not names_job(linked, job.get("job_title")):
            scraper_log(f"\tFull job description not used (unreadable, or not about this job): {url}")
            continue
        added = _new_lines(description, shortened(linked.text))
        posting, details = without_details_block(description)
        if needs_us_work_authorization(linked.text) and not needs_us_work_authorization(f"{posting}\n{added}"):
            # Comparing by line dropped part of a US requirement: keep every word.
            added = linked.text
        if not added:
            return job
        scraper_log(f"\tRead the full job description at {url}")
        if re.search(r"<(?:p|div|li|br|ul|h\d)\b", description, re.I):
            added = "".join(f"<p>{html_lib.escape(line, quote=False)}</p>" for line in added.splitlines())
        # The board's details stay last: they are not read as posting text.
        job["description"] = "\n\n".join(p for p in (posting.rstrip(), normalize_text(added), details) if p)
        job["extra"] = {**(job.get("extra") or {}), "full_description_link": url}
        return job
    return job
