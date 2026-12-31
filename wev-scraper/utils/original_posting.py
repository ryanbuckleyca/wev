"""Find the full posting when a job board shows only its opening lines.

ECO Canada copies some jobs from another board and keeps about 55 words ending
in "…". The rest, including who may apply, is on the original page. This looks
for it from the board's apply link and the employer's own website, and accepts
a page only when it holds the very words the board shows.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import unquote, urlsplit

from utils.job_quality import CANADA_RE, is_cut_off, mentions_us_alone, posting_text
from utils.linked_description import (
    full_description_links,
    names_job,
    page_html,
    read_description,
)
from utils.org_values import ValuesPage, http_page_fetcher

PageFetcher = Callable[[str], ValuesPage | None]

# One job reads at most this many pages, and starts none after this many seconds.
MAX_PAGES = 8
MAX_SECONDS = 60
MAX_POSTING_CHARS = 20_000
MAX_DESCRIPTION_LINKS = 3
# A page is the same posting when it holds nearly every run of this many words
# of the teaser. Sister jobs share whole sentences and differ in a place name.
_MATCH_WORDS = 10
_MATCH_SHARE = 0.9

_CAREERS_LINK_RE = re.compile(
    r"(?i)(?:^|[/._-])(?:careers?|jobs?|job-opportunit\w*|employment|join-us|join-our-team"
    r"|work-with-us|work-for-us|opportunities|openings|open-positions|hiring|vacanc\w*)(?:$|[/._-])"
)
# Sites employers post their jobs on.
_HIRING_HOSTS = (
    "ashbyhq.com", "bamboohr.com", "breezy.hr", "greenhouse.io", "lever.co",
    "applytojob.com", "paylocity.com", "rippling.com", "smartrecruiters.com",
    "workable.com",
)
_TITLE_STOP_WORDS = frozenset({"and", "or", "the", "of", "for", "a", "an", "to", "in", "at", "with"})


@dataclass(frozen=True)
class OriginalPosting:
    url: str
    text: str


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def _title_match(title: str, url: str) -> float:
    """Share of the title's words found in the link."""
    wanted = {w for w in _words(title) if w not in _TITLE_STOP_WORDS and len(w) > 1}
    if not wanted:
        return 0.0
    parts = urlsplit(url)
    return len(wanted & set(_words(unquote(parts.path).replace("_", "-")))) / len(wanted)


def _posting_on_page(teaser: str, page_text: str) -> str | None:
    """The page's text from where the teaser begins, or None if it is not there."""
    wanted = _words(teaser)
    # The last word may be cut in half.
    wanted = wanted[:-1]
    if len(wanted) < _MATCH_WORDS:
        return None
    runs = [tuple(wanted[i:i + _MATCH_WORDS]) for i in range(len(wanted) - _MATCH_WORDS + 1)]
    found = list(re.finditer(r"\w+", page_text))
    words = [m.group().lower() for m in found]
    at: dict[tuple[str, ...], int] = {}
    for i in range(len(words) - _MATCH_WORDS + 1):
        at.setdefault(tuple(words[i:i + _MATCH_WORDS]), i)
    matched = [n for n, run in enumerate(runs) if run in at]
    # A place named near either end breaks only a run or two, so both ends count.
    if len(matched) < _MATCH_SHARE * len(runs) or runs[0] not in at or runs[-1] not in at:
        return None
    # The page may show the same opening lines, then other jobs.
    end = found[at[runs[matched[-1]]] + _MATCH_WORDS - 1].end()
    if re.match(r"\W*(?:\w+\W*?)?(?:…|\.\.\.)", page_text[end:end + 60]):
        return None
    begin = found[max(0, at[runs[matched[0]]] - matched[0])].start()
    return page_text[begin:begin + MAX_POSTING_CHARS].strip()


def _next_links(page: ValuesPage, title: str, employer_host: str) -> tuple[list[str], list[str]]:
    """(links to this job, links to careers pages) on the employer's site or a hiring site."""
    jobs: list[tuple[float, str]] = []
    careers: list[str] = []
    for link in page.links:
        host = _host(link)
        own = bool(employer_host) and (host == employer_host or host.endswith("." + employer_host))
        hiring = any(host == h or host.endswith("." + h) for h in _HIRING_HOSTS)
        if not own and not hiring:
            continue
        match = _title_match(title, link)
        if match >= 0.6:
            jobs.append((match, link))
        elif hiring or _CAREERS_LINK_RE.search(urlsplit(link).path):
            careers.append(link)
    return [link for _, link in sorted(jobs, key=lambda j: -j[0])], careers


def _linked_from_careers_page(url: str, title: str) -> OriginalPosting | None:
    for link in full_description_links(page_html(url), url)[:MAX_DESCRIPTION_LINKS]:
        text = read_description(link)
        if text and names_job(text, title):
            return OriginalPosting(link, text[:MAX_POSTING_CHARS])
    return None


def find_original_posting(
    *,
    title: str,
    teaser: str,
    apply_url: str | None,
    website: str | None,
    fetch: PageFetcher = http_page_fetcher,
) -> OriginalPosting | None:
    """The full posting *teaser* was cut from, or None when it cannot be found.

    A site that refuses automated visitors is left alone; the next place is tried.
    """
    teaser_text = posting_text(teaser)
    employer_host = _host(website or "")
    home = f"https://{urlsplit(website).netloc}/" if employer_host else None
    queue = [u for u in (apply_url, website, home) if u]
    seen: set[str] = set()
    pages = 0
    deadline = time.monotonic() + MAX_SECONDS
    while queue and pages < MAX_PAGES and time.monotonic() < deadline:
        url = queue.pop(0)
        key = url.split("#", 1)[0].rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        pages += 1
        page = fetch(url)
        if page is None:
            continue
        text = _posting_on_page(teaser_text, page.text)
        # A page listing several jobs would add the other jobs' details, so the
        # link itself must be this job's.
        if text and _title_match(title, page.url) >= 0.6 and not is_cut_off(text) \
                and len(text) > 2 * len(teaser_text):
            return OriginalPosting(page.url, text)
        if text:
            # A page listing several jobs may link to this one's full description.
            linked = _linked_from_careers_page(page.url, title)
            if linked:
                return linked
        jobs, careers = _next_links(page, title, employer_host)
        queue = [*jobs, *queue, *careers]
    return None


def open_to_canada(text: str) -> bool:
    """True when the posting names Canada and does not mention the United States,
    other than together with Canada ("the US or Canada").

    There are too many ways to say "US only" to list, so any other mention
    leaves the job for a person to check. The board's own location is not
    evidence.
    """
    text = text or ""
    return bool(CANADA_RE.search(text)) and not mentions_us_alone(text)
