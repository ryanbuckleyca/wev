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

from utils.job_quality import US_AND_CANADA_RE, US_RE, is_cut_off, posting_text
from utils.linked_description import (
    full_description_links,
    names_job,
    page_html,
    read_description,
)
from utils.org_values import ValuesPage, containers_innermost_first, http_page_fetcher

PageFetcher = Callable[[str], ValuesPage | None]

# One job reads at most this many pages, and starts none after this many seconds.
MAX_PAGES = 8
MAX_SECONDS = 60
# The most one page counts for: longer means a person was completing its check.
MAX_SECONDS_A_PAGE = 30
MAX_DESCRIPTION_LINKS = 5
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
    above: str = ""  # what the page shows before it, such as the location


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


def _posting_on_page(teaser: str, page_text: str) -> tuple[str, str] | None:
    """(the page's text from where the teaser begins to where it begins again, if
    it does, the text above it), or None if the teaser is not there."""
    wanted = _words(teaser)
    # The last word may be cut in half ("Ont…").
    wanted, cut_word = wanted[:-1], wanted[-1] if wanted else ""
    if len(wanted) < _MATCH_WORDS:
        return None
    runs = ["".join(wanted[i:i + _MATCH_WORDS]) for i in range(len(wanted) - _MATCH_WORDS + 1)]
    # Compare letters and digits only: a page can lose the space between two
    # words ("RegionalCampaign").
    letters: list[str] = []
    positions: list[int] = []  # where each letter is in page_text
    for word in re.finditer(r"\w+", page_text):
        for offset, char in enumerate(word.group()):
            for lowered in char.lower():
                letters.append(lowered)
                positions.append(word.start() + offset)
    page_letters = "".join(letters)
    at = [page_letters.find(run) for run in runs]
    # A place named near either end breaks only a run or two, so both ends count.
    if sum(i >= 0 for i in at) < _MATCH_SHARE * len(runs) or at[0] < 0 or at[-1] < 0:
        return None
    # The page may show the same opening lines, then other jobs.
    after = at[-1] + len(runs[-1])
    if after < len(page_letters) and not page_letters.startswith(cut_word, after):
        return None
    end = positions[after - 1] + 1
    if re.match(r"\W*(?:\w+\W*?)?(?:…|\.\.\.)", page_text[end:end + 60]):
        return None
    begin = positions[at[0]]
    # Another job further down can have the same opening lines.
    again = page_letters.find(runs[0], after)
    stop = positions[again] if again >= 0 else None
    return page_text[begin:stop].strip(), page_text[:begin]


def _without_surroundings(teaser: str, page: ValuesPage, text: str) -> str:
    """*text* up to the form, menu, sidebar or footer that follows the posting.

    A site's sidebar can name the United States on every page, which would say
    nothing about this job. Its tags and menus are links, though: when the rest
    of the page names the US in a sentence, that may be this posting going on
    after a form, so nothing is cut."""
    beginning = "".join(_words(teaser)[:_MATCH_WORDS])
    for own, with_rest, prose_after in containers_innermost_first(page.html):
        if len(own) > 2 * len(teaser) and beginning in "".join(_words(own)):
            found = _posting_on_page(teaser, with_rest)
            if found and text.startswith(found[0]):
                return text if US_RE.search(prose_after()) else found[0]
    return text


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


def _linked_from_careers_page(page: ValuesPage, title: str) -> OriginalPosting | None:
    """The one full description linked there that names this job. Two that do
    could be sister jobs, so neither is used; nor is any when one cannot be
    read or there are too many to read them all."""
    links = full_description_links(page_html(page.url), page.url)
    if len(links) > MAX_DESCRIPTION_LINKS:
        return None
    found = []
    for link in links:
        linked = read_description(link, title)
        if linked is None:
            return None
        if names_job(linked, title):
            found.append(OriginalPosting(link, linked.text, above=page.text))
    return found[0] if len(found) == 1 else None


def find_original_posting(
    *,
    title: str,
    teaser: str,
    apply_url: str | None,
    website: str | None,
    fetch: PageFetcher = http_page_fetcher,
) -> OriginalPosting | None:
    """The full posting *teaser* was cut from, or None when it cannot be found.

    A site that refuses automated visitors is left alone unless a person can
    complete its check (see ``utils.human_check``); then the next place is tried.
    """
    teaser_text = posting_text(teaser)
    employer_host = _host(website or "")
    home = f"https://{urlsplit(website).netloc}/" if employer_host else None
    queue = [u for u in (apply_url, website, home) if u]
    seen: set[str] = set()
    pages = 0
    spent = 0.0
    while queue and pages < MAX_PAGES and spent < MAX_SECONDS:
        url = queue.pop(0)
        key = url.split("#", 1)[0].rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        pages += 1
        started = time.monotonic()
        page = fetch(url)
        spent += min(time.monotonic() - started, MAX_SECONDS_A_PAGE)
        if page is None:
            continue
        text, above = _posting_on_page(teaser_text, page.text) or (None, "")
        # A page listing several jobs would add the other jobs' details, so the
        # link itself must be this job's.
        if text and _title_match(title, page.url) >= 0.6 and not is_cut_off(text) \
                and len(text) > 2 * len(teaser_text):
            return OriginalPosting(page.url, _without_surroundings(teaser_text, page, text), above)
        if text:
            # A page listing several jobs may link to this one's full description.
            linked = _linked_from_careers_page(page, title)
            if linked:
                return linked
        jobs, careers = _next_links(page, title, employer_host)
        queue = [*jobs, *queue, *careers]
    return None


# Words that say where the job is or who may apply, then Canada.
_CANADA_ELIGIBLE_RE = re.compile(
    r"(?i)\b(?:remote\w*|locations?|located|based|resid\w+|live|living|anywhere|authori[sz]\w*"
    r"|eligib\w*|right\s+to\s+work|open\s+to|applicants?|candidates?|hir(?:e|ing))\b.{0,100}\bCanada\b"
    r"|\bCanada\b\W{0,3}remote\b"
    r"|\bCanadian\s+(?:citizens?|(?:permanent\s+)?residents?|work\s+permits?|applicants?|candidates?)\b"
)
# Canada excluded, or named as where others are.
_NOT_ELIGIBLE_RE = re.compile(
    r"(?i)\b(?:not|cannot|unable|except\w*|exclud\w*|outside|partners?|offices?|clients?|projects?)\b|n['’]t\b"
)


def open_to_canada(text: str, above: str = "") -> bool:
    """True when the posting says people in Canada can have the job, and neither
    it nor the page *above* it mentions the United States, other than together
    with Canada ("the US or Canada").

    There are too many ways to say "US only" to list, so any other mention
    leaves the job for a person to check. The board's own location is not
    evidence.
    """
    text, above = (US_AND_CANADA_RE.sub(" Canada ", t or "") for t in (text, above))
    if US_RE.search(text) or US_RE.search(above):
        return False
    return any(
        _CANADA_ELIGIBLE_RE.search(sentence) and not _NOT_ELIGIBLE_RE.search(sentence)
        for sentence in re.split(r"[.!?;]\s|\n", text)
    )
