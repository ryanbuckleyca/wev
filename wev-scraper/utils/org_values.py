"""Organization-published values: find, extract, verify.

The source of truth for "what does this organization say it stands for" is a
titled values / principles section on a page the organization owns. This
module:

1. Finds candidate text on employer-owned pages (``values_windows``).
2. Asks a small model to copy the item labels (``build_values_prompt``).
3. Keeps only items that appear verbatim in that page text
   (``verify_items``). A model can miss a list, but it cannot invent one.

Knowdell mapping is a separate, optional step (``utils.org_values_knowdell``).
Job-posting work values are a different feature and do not use this module.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urljoin, urlparse

from utils.organization_cache import evidence_domain, extract_domain

logger = logging.getLogger(__name__)

# The headings we accept for values and mission, and what each is described
# as, live in shared/taxonomy/statement_terms.json (see DECISIONS.md there).
STATEMENT_TERMS_PATH = Path(__file__).resolve().parents[2] / "shared" / "taxonomy" / "statement_terms.json"
STATEMENT_TERMS = json.loads(STATEMENT_TERMS_PATH.read_text(encoding="utf-8"))


def _alternation(terms: list[dict]) -> str:
    return "|".join(p for t in terms for p in t["patterns"])


def _heading_re(terms: list[dict]) -> re.Pattern:
    return re.compile(rf"(?i)(?<![\w-])({_alternation(terms)})(?![\w-])")


_VALUES_TERMS = STATEMENT_TERMS["values"]["terms"]
_MISSION_TERMS = STATEMENT_TERMS["mission"]["terms"]

# Headings that introduce a values / principles list. Used to cut page text
# down to the part worth showing the model, and to skip the model entirely
# when no page mentions values at all.
_VALUES_HEADING_RE = _heading_re([t for t in _VALUES_TERMS if not t.get("heading_line_only")])

# Terms such as "We Value" head a values list only as a line of their own: in a
# sentence ("we value our freedom") they are running text.
_WE_VALUE_LINE_RE = re.compile(
    rf"(?im)^[ \t*#]*(?:{_alternation([t for t in _VALUES_TERMS if t.get('heading_line_only')])})[ \t*]*:?[ \t*]*$")

# Headings of mission / vision / purpose statements. Only used to widen the text
# shown for pages that already have a values window.
_STATEMENT_HEADING_RE = _heading_re(_MISSION_TERMS)
STATEMENT_KINDS = tuple(dict.fromkeys(t["kind"] for t in _MISSION_TERMS))


def described_as(heading: str | None, field: str) -> str | None:
    """The employer's own heading for its *field* ("values" or "mission") when
    it used a synonym, whole and without "our" / "notre": "What We Stand For" →
    "what we stand for", "Our Core Principles" → "core principles", "Notre
    raison d’être" → "raison d’être". None when the heading says what it is
    ("Our Values", "Our Mission"; names_itself in statement_terms.json)."""
    if not heading or not heading.strip():
        return None
    terms = _VALUES_TERMS if field == "values" else _MISSION_TERMS
    for term in terms:
        m = re.search(rf"(?i)(?<![\w-])(?:{_alternation([term])})(?![\w-])", heading)
        if m:
            if term["names_itself"]:
                return None  # "Our Values", "Our Mission": it says what it is
            break
    # The whole heading, as the employer wrote it ("core principles", not
    # just the matched "principles"), without "our" / "notre".
    phrase = " ".join(heading.strip().strip(":").split())
    phrase = re.sub(r"(?i)^(?:our|notre|nos|la|le|les)\s+", "", phrase)
    return phrase.lower()


def values_term_kind(heading: str | None) -> str | None:
    """How our rules treat a values list's heading (values or principles), or None."""
    for term in _VALUES_TERMS:
        if heading and re.search(rf"(?i)(?<![\w-])(?:{_alternation([term])})(?![\w-])", heading):
            return term["kind"]
    return None

MAX_ITEMS = 12
MAX_ITEM_CHARS = 200
MIN_ITEMS = 2
# A values section whose whole content is one sentence ("Our Values | We respect
# the individuality and diversity of each person…") is kept as one value when
# the sentence has at least this many words.
MIN_LONE_SENTENCE_WORDS = 8
WINDOW_BEFORE = 200
WINDOW_AFTER = 2200
MAX_PROMPT_TEXT_CHARS = 9000
LLM_ATTEMPTS = 3
LLM_RETRY_SLEEP_SEC = 2.0
LLM_RETRY_MAX_SLEEP_SEC = 90.0
# Tavily sometimes returns a ~150-char snippet instead of the page; refetch those.
SHORT_PAGE_CHARS = 500
MAX_DIRECT_FETCHES = 6
DIRECT_TIMEOUT_SEC = 15.0
DIRECT_429_MAX_WAIT_SEC = 15.0
# A run of this many "Label: sentence" lines is treated as a list even when the
# page text lost its heading.
MIN_LABEL_RUN = 3


@dataclass(frozen=True)
class ValuesPage:
    url: str
    text: str
    links: tuple[str, ...] = ()  # absolute hrefs; only set by the direct fetcher
    lang: str | None = None  # <html lang>, two letters; direct fetcher only
    alternates: tuple[tuple[str, str], ...] = ()  # (lang, url) other-language versions
    html: str = field(default="", repr=False, compare=False)  # direct fetcher only


@dataclass
class ValuesExtraction:
    """Result of the values step for one organization."""

    status: str  # "extracted" | "absent" | "error" (not checked; retry later)
    items: list[str] = field(default_factory=list)
    source_url: str | None = None
    heading: str | None = None
    dropped: list[str] = field(default_factory=list)  # model items not found verbatim
    reason: str = ""
    # Parallel to items: the item's explanation as published, or None.
    definitions: list[str | None] = field(default_factory=list)
    kind: str = "values"  # "values" | "principles"
    language: str | None = None  # language of the copied text ("en", "fr")
    # Explicitly headed statements on the same pages: {kind, heading, text}.
    statements: list[dict] = field(default_factory=list)
    # Why a person should look at this result (empty = clear case); see review_flags().
    flags: list[str] = field(default_factory=list)
    evidence: str | None = None  # page text around the first item, for review

    @property
    def flag(self) -> str:
        return "values via=extracted" if self.status == "extracted" else "values via=absent"

    @property
    def checked(self) -> bool:
        """False when the step failed and should run again later."""
        return self.status != "error"


ABSENT_NO_HOST = "no_employer_host"
ABSENT_NO_PAGES = "no_employer_pages"
ABSENT_NO_HEADING = "no_values_heading_in_pages"
ABSENT_MODEL_NONE = "model_found_no_list"
ABSENT_UNVERIFIED = "items_not_verbatim"
ABSENT_TOO_FEW = "fewer_than_min_items"
ABSENT_LLM_ERROR = "llm_error"


# ── Text normalization / verification ──────────────────────────────────────

_QUOTES = str.maketrans({
    "’": "'", "‘": "'", "ʼ": "'", "“": '"', "”": '"',
    "«": '"', "»": '"', "–": "-", "—": "-", "‐": "-",
    "‑": "-", " ": " ", " ": " ",
})


def normalize_for_match(text: str) -> str:
    """Lowercase, strip accents/punctuation noise, collapse whitespace."""
    t = unicodedata.normalize("NFKD", (text or "").translate(_QUOTES))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^\w&'+/-]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def clean_item(raw: str) -> str:
    """Trim bullets, numbering and trailing punctuation from one item."""
    item = re.sub(r"\s+", " ", str(raw or "")).strip()
    item = re.sub(r"^(?:[-–—•·*•]+|\d+[.)])\s*", "", item)
    return item.replace("**", "").strip(" \t:;,.*").strip()


def verify_items(items: Iterable[str], page_text: str) -> tuple[list[str], list[str]]:
    """Split *items* into (verbatim-in-page, not-found).

    Matching ignores case, accents, curly quotes and punctuation, so a label
    the page renders as "CULTURE OF CARE" matches "Culture of Care", but a
    paraphrase or translation does not.
    """
    haystack = f" {normalize_for_match(page_text)} "
    kept: list[str] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for raw in items:
        item = clean_item(raw)
        if not item or len(item) > MAX_ITEM_CHARS:
            if item:
                dropped.append(item)
            continue
        needle = normalize_for_match(item)
        if not needle or needle in seen:
            continue
        if f" {needle} " in haystack:
            seen.add(needle)
            kept.append(item)
        else:
            dropped.append(item)
    return kept[:MAX_ITEMS], dropped


# ── Employer-owned page filtering ──────────────────────────────────────────


def employer_hosts(*websites: str | None) -> set[str]:
    hosts = {evidence_domain(w) for w in websites if w}
    return {h for h in hosts if h}


def host_allowed(url: str, hosts: set[str]) -> bool:
    """True when *url* is on one of *hosts* or a subdomain of one."""
    h = extract_domain(url)
    if not h or not hosts:
        return False
    return any(h == allowed or h.endswith("." + allowed) for allowed in hosts)


_LABEL_LINE_RE = re.compile(r"^\s*(?:[-–—•·*]\s*)?\**([^\W\d_][^:\n]{0,59}?)\s?:\s+\S.{15,}$")


def _label_runs(text: str) -> list[tuple[int, int]]:
    """Character spans of >= MIN_LABEL_RUN consecutive "Label: sentence" lines.

    Search/reader text often drops section headings, leaving a values list as
    bare "Community Building: We believe…" lines.
    """
    spans: list[tuple[int, int]] = []
    run_start = run_end = None
    count = 0
    pos = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        m = _LABEL_LINE_RE.match(stripped) if stripped else None
        is_label = bool(m) and m.group(1)[0].isupper() and len(m.group(1).split()) <= 6
        if is_label:
            if count == 0:
                run_start = pos
            count += 1
            run_end = pos + len(line)
        elif stripped:
            if count >= MIN_LABEL_RUN:
                spans.append((run_start, run_end))
            count = 0
        pos += len(line)
    if count >= MIN_LABEL_RUN:
        spans.append((run_start, run_end))
    return spans


def values_windows(text: str, *, with_statements: bool = False) -> list[str]:
    """Slices of *text* around values/principles headings or label runs (merged, in order).

    With *with_statements*, a page that has such a window also gets short
    windows around mission / vision / purpose headings.
    """
    if not text:
        return []
    raw: list[tuple[int, int]] = [
        (max(0, m.start() - WINDOW_BEFORE), min(len(text), m.end() + WINDOW_AFTER))
        for rx in (_VALUES_HEADING_RE, _WE_VALUE_LINE_RE) for m in rx.finditer(text)
    ]
    raw += [(max(0, a - WINDOW_BEFORE), min(len(text), b + WINDOW_BEFORE)) for a, b in _label_runs(text)]
    pos = 0
    for line in text.splitlines(keepends=True):  # "…with the following as guide:"
        if _is_intro_line(line):
            raw.append((max(0, pos - WINDOW_BEFORE), min(len(text), pos + len(line) + WINDOW_AFTER)))
        pos += len(line)
    if raw and with_statements:
        raw += [(m.start(), min(len(text), m.end() + 600)) for m in _STATEMENT_HEADING_RE.finditer(text)]
    spans: list[list[int]] = []
    for start, end in sorted(raw):
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return [text[a:b] for a, b in spans]


_DOCUMENT_EXT_RE = re.compile(r"(?i)\.(?:pdf|docx?|pptx?|xlsx?)(?:$|[?#])")


def _is_document_url(url: str) -> bool:
    """True for document files (strategic-plan PDFs etc.), which are out of scope:
    only an organization's web pages count as its published values."""
    return bool(_DOCUMENT_EXT_RE.search(url or ""))


_ABOUT_SEGMENT_RE = re.compile(
    r"(?i)^(?:about|about-us|a-propos|apropos|qui-sommes-nous|who-we-are|notre-organisme"
    r"|mission|mission-vision-values|values|nos-valeurs|our-values|vision|mandate|mandat)$"
)
# Path segments that can sit before an About page without naming a sub-unit.
_NEUTRAL_SEGMENT_RE = re.compile(
    r"(?i)^(?:[a-z]{2}(?:[-_][a-z]{2})?|organisme|organisation|organization|company|corporate"
    r"|notre-organisme|qui-sommes-nous|who-we-are|about|about-us|a-propos|index\.php)$"
)


# A path segment naming a group of sub-units; the page below it is one of them.
_SUBUNIT_SEGMENT_RE = re.compile(
    r"(?i)^(?:comites?|committees?|programs?|programmes?|projets?|projects?|camps?"
    r"|schools?|ecoles?|events?|evenements?|chapters?|sections?)$"
)


def _is_subunit_page(url: str) -> bool:
    """True for an About/Values page of a sub-unit, e.g. ``/kidsability-school/about-us``.

    Programs, schools and camps publish their own values; those are not the
    organization's.
    """
    segs = [x for x in urlparse(url or "").path.split("/") if x]
    if any(_SUBUNIT_SEGMENT_RE.match(seg) for seg in segs[:-1]):
        return True  # /comites/comite-itinerance, /programs/youth-camp
    for i, seg in enumerate(segs):
        if _ABOUT_SEGMENT_RE.match(seg):
            return any(not _NEUTRAL_SEGMENT_RE.match(prev) for prev in segs[:i])
    return False


def _rank_path(url: str) -> str:
    """URL path for ranking, without words that come from the org's own domain.

    ``missionoldbrewery.ca/en/galerie-mission-old-brewery`` is a gallery, not a
    mission page: "mission" there is part of the organization's name.
    """
    host = (extract_domain(url) or "").split(".")[0].replace("-", "")
    tokens = [t for t in re.split(r"[/_.\-]+", urlparse(url or "").path.lower()) if t]
    return "/" + "-".join(t for t in tokens if not (len(t) >= 3 and t in host))


def _is_article_slug(url: str) -> bool:
    """A long last path segment ("five-principles-unlocking-potential-ontarios-green-bank")
    is an article, not a values page, even if it names principles."""
    segs = [x for x in urlparse(url or "").path.split("/") if x]
    return bool(segs) and len(re.split(r"[-_]+", segs[-1])) > 5


_REPORT_PATH_RE = re.compile(
    r"(?i)annual-report|rapport-annuel|report|rapport|publication|news|nouvelles|actualite|blog|press|communique"
    r"|assemblee|agm|annual-general|bilan"
)


def _is_news_or_report(url: str) -> bool:
    """News posts, reports and AGM pages, including dated ones (".../assemblee-generale-annuelle-2022")."""
    path = _rank_path(url)
    if re.search(r"strategic|strategique|plan", path):
        return False  # a strategic plan is where current values are published
    return bool(_REPORT_PATH_RE.search(path) or re.search(r"(?:19|20)\d{2}", path))

_VALUES_PATH_RE = re.compile(r"(?i)valeur|value|principe|principle")
_ABOUT_PATH_RE = re.compile(r"(?i)mission|vision|about|propos|organisme|qui-sommes|who-we|purpose|raison")


def _has_heading_line(text: str) -> bool:
    """True when a short line starts with a values heading ("What We Stand For",
    "Nos valeurs", "Le ROHMI adhère aux valeurs suivantes"). Menu sentences like
    "Learn about our mission, values and team" do not count, and neither do label
    runs, which also match careers pages ("Rémunération : nous proposons…")."""
    return any(_is_heading_line(line) for line in (text or "").splitlines())


STATEMENT_WINDOW_CHARS = 800


def statement_windows(text: str) -> list[str]:
    """Slices of *text* that start at a mission / vision / purpose heading line.

    Only short lines that begin with the heading count ("Our Mission",
    "Notre mission", "Raison d’être"); "mission" inside a sentence does not.
    """
    spans: list[list[int]] = []
    pos = 0
    for line in (text or "").splitlines(keepends=True):
        stripped = line.strip().strip("*").strip()
        m = _STATEMENT_HEADING_RE.search(stripped) if 0 < len(stripped) <= 40 else None
        if m and m.start() <= 10:
            end = min(len(text), pos + len(line) + STATEMENT_WINDOW_CHARS)
            if spans and pos <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], end)
            else:
                spans.append([pos, end])
        pos += len(line)
    return [text[a:b] for a, b in spans]


def statement_pages(pages: Iterable[ValuesPage], hosts: set[str]) -> list[ValuesPage]:
    """Employer pages with headed mission/vision/purpose statements, about pages first."""
    out: list[tuple[int, ValuesPage]] = []
    seen: set[str] = set()
    for page in pages:
        url = (page.url or "").split("#", 1)[0]
        if (not url or _url_key(url) in seen or not host_allowed(url, hosts)
                or _is_document_url(url) or _is_subunit_page(url)):
            continue
        windows = statement_windows(page.text)
        if not windows:
            continue
        seen.add(_url_key(url))
        rpath = _rank_path(url)
        rank = 0 if _ABOUT_PATH_RE.search(rpath) else (1 if rpath.strip("/-") in ("", "en", "fr") else 2)
        out.append((rank, ValuesPage(url=url, text="\n…\n".join(windows), lang=page.lang)))
    out.sort(key=lambda pair: pair[0])
    return [p for _, p in out]


def candidate_pages(pages: Iterable[ValuesPage], hosts: set[str]) -> list[ValuesPage]:
    """Employer-owned pages, cut to their values windows, best first.

    Pages whose URL path names values/principles come first, then about/mission
    pages; within each, pages with a heading line come first. Pages without any
    values heading or label run are dropped, as are sub-unit pages.
    """
    out: list[tuple[int, ValuesPage]] = []
    seen: set[str] = set()
    for page in pages:
        url = (page.url or "").split("#", 1)[0]
        if not url or _url_key(url) in seen or not host_allowed(url, hosts):
            continue
        if _is_document_url(url) or _is_subunit_page(url):
            continue
        windows = values_windows(page.text, with_statements=True)
        if not windows and _VALUES_PATH_RE.search(_rank_path(url)) and page.text.strip():
            # A page named for its values whose heading got lost: show its start.
            windows = [page.text[:WINDOW_AFTER]]
        if not windows:
            continue
        seen.add(_url_key(url))
        rpath = "" if _is_article_slug(url) else _rank_path(url)
        rank = 0 if _VALUES_PATH_RE.search(rpath) else (1 if _ABOUT_PATH_RE.search(rpath) else 2)
        if _REPORT_PATH_RE.search(_rank_path(url)):
            rank = 3  # an annual report or news post may show past values
        rank = rank * 2 + (0 if _has_heading_line(page.text) else 1)
        out.append((rank, ValuesPage(url=url, text="\n…\n".join(windows))))
    out.sort(key=lambda pair: pair[0])
    return [p for _, p in out]


# ── Prompt / parse ─────────────────────────────────────────────────────────

VALUES_SYSTEM = (
    "You copy an organization's published values list from text taken from its own "
    "web pages. You never invent, translate, or summarize."
)

_VALUES_PROMPT = """Below is text copied from web pages owned by the organization "{name}".
Decide whether the organization publishes its own list of values or guiding principles, and if so copy the items. **Double asterisks** mark text the page shows in bold.

COUNTS as a values list:
- A heading or label that introduces values or principles, followed by the named items. Examples of headings: "Our Values", "Core Values", "Values", "We Value", "Nos valeurs", "Valeurs", "Des valeurs qui inspirent nos actions", "Le [org] adhère aux valeurs suivantes", "Guiding Principles", "Principes directeurs", "What We Stand For", or a Values block inside a "Mission, Vision & Values" section.
- The items can be short labels ("Integrity"), labels with an explanation ("Community Building: We believe…"), or principle sentences.
- The heading may run over two lines ("Des valeurs qui se | vivent au quotidien.") or sit under a short kicker ("Ce qui nous guide"), and items may be numbered ("01 | Intégrité | Agir avec cohérence…"): the number is not part of the label.

Does NOT count:
- A mission statement, vision statement, mandate, or About paragraph.
- A sentence that only uses the word "values" (e.g. "values guide everything we do") without listing items.
- Values merely mentioned in running text ("We value our freedom and our employees", "thanks to our leadership, approach, values and goals").
  These DO count, and you copy the values they name: a sentence that explicitly declares the organization's values ("Equity, Responsibility, Respect, and Integrity are now the values that guide our decision-making", "Our core values are honesty and care", "Nos valeurs sont l'entraide et le respect"), or a sentence that is the whole content of the page's own "Values" / "Nos valeurs" section ("Values | The project channels values of social justice, autonomy, respect and democracy" → "social justice", "autonomy", "respect", "democracy"). If the page also has a titled list, use the titled list.
- Principles, lessons or recommendations discussed in a news post, blog post, report summary or article about a policy, a sector or another organization.
- Values of a program, school, camp or event run by the organization rather than the organization itself.
- Navigation menus or tables of contents that only name the section.

How to copy each item:
1. "label": the value's name exactly as written on the page: same language, spelling, accents, articles and capitalization ("L’égalité", "CULTURE OF CARE").
   - "Label: explanation", or a short label line followed by an explanation line: the label is the short part.
   - Part of the item in **bold**: the bold words are the label ("**Belonging** to a greater family" → "Belonging").
   - Items that repeat the same lead-in ("We clean with humility", "We clean with integrity"): the label is the part that differs ("humility").
   - Principle sentences with no label: the label is the whole sentence.
2. "definition": the rest of the item, exactly as written ("We believe that sharing food…", "to a greater family"), or null when the page gives only the label.
3. One published item stays one entry even if it contains commas, "&", "and" or "et" ("Equity, Diversity, and Inclusion" is ONE item; "Le respect, la tolérance, l’inclusion et l’ouverture" is ONE item).
4. Never add items that are not in the text.
5. If the text has several values lists, copy the one presented as the organization's own current values (e.g. "Our Values" in the current strategic plan), not an older or secondary one; if unclear, the first.

Also copy, from the same pages, any statement under its own heading of mission, vision, purpose (also "raison d’être", "why we exist"), north star or mandate: "kind" is one of mission, vision, purpose, north_star, mandate; "heading" as written; "text" copied exactly, starting at the statement itself: leave out a tagline or slogan shown between the heading and the statement ("Écouter · Soutenir · Accompagner"). Skip statements without such a heading.

"kind" is "principles" when the heading calls the items principles, else "values". "language" is the two-letter code of the copied text ("en", "fr").

Example A
PAGE 1 — https://example.org/about
Our Mission | To feed every child. | Our Values | Dignity: We treat everyone with respect. | Equity, Diversity & Inclusion: We celebrate difference. | Courage
Answer: {{"has_values": true, "source_url": "https://example.org/about", "heading": "Our Values", "kind": "values", "language": "en", "values": [{{"label": "Dignity", "definition": "We treat everyone with respect."}}, {{"label": "Equity, Diversity & Inclusion", "definition": "We celebrate difference."}}, {{"label": "Courage", "definition": null}}], "statements": [{{"kind": "mission", "heading": "Our Mission", "text": "To feed every child."}}]}}

Example B
PAGE 1 — https://exemple.qc.ca/notre-organisme
Mission | Offrir aux familles un milieu de vie. | Vision | Un quartier solidaire. | Nos valeurs guident nos actions au quotidien.
Answer: {{"has_values": false, "source_url": null, "heading": null, "kind": "values", "language": "fr", "values": [], "statements": [{{"kind": "mission", "heading": "Mission", "text": "Offrir aux familles un milieu de vie."}}, {{"kind": "vision", "heading": "Vision", "text": "Un quartier solidaire."}}]}}

Return ONLY a JSON object with keys has_values, source_url, heading, kind, language, values, statements.

{pages}
"""


def build_values_prompt(name: str, pages: list[ValuesPage]) -> str:
    blocks: list[str] = []
    used = 0
    for i, page in enumerate(pages, 1):
        text = re.sub(r"[ \t]+", " ", page.text)
        text = re.sub(r"\s*\n\s*", " | ", text).strip(" |")
        room = MAX_PROMPT_TEXT_CHARS - used
        if room <= 200:
            break
        text = text[:room]
        used += len(text)
        blocks.append(f"PAGE {i} — {page.url}\n{text}")
    return _VALUES_PROMPT.format(name=name, pages="\n\n".join(blocks))


def _parse_json_object(text: str) -> dict | None:
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        data = json.loads(t)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.DOTALL)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None


def _in_page(text: str, page_text: str) -> bool:
    needle = normalize_for_match(text)
    return bool(needle) and f" {needle} " in f" {normalize_for_match(page_text)} "


def _model_items(raw: list) -> list[tuple[str, str | None]]:
    """(label, definition) pairs from the model's values array (strings or objects)."""
    out: list[tuple[str, str | None]] = []
    for x in raw:
        if isinstance(x, dict):
            label = str(x.get("label") or "").strip()
            definition = x.get("definition")
            definition = str(definition).strip() if isinstance(definition, str) and definition.strip() else None
        else:
            label, definition = str(x or "").strip(), None
        if label:
            out.append((label, definition))
    return out


def verify_statements(raw: object, pages: list[ValuesPage]) -> list[dict]:
    """Headed mission/vision/purpose/mandate statements found verbatim on a page."""
    out: list[dict] = []
    seen: set[str] = set()
    for st in raw if isinstance(raw, list) else []:
        if not isinstance(st, dict):
            continue
        kind = str(st.get("kind") or "").strip().lower()
        # " | " is how the prompt shows line breaks; it is not page text.
        text = re.sub(r"\s*\|\s*", " ", str(st.get("text") or "").replace("**", ""))
        text = re.sub(r"\s+", " ", text).strip()
        heading = clean_item(str(st.get("heading") or "")) or None
        if kind not in STATEMENT_KINDS or len(text) < 10:
            continue
        page = next((p for p in pages if _in_page(text, p.text)), None)
        if page is None:
            continue
        # Kind and heading come from the heading line above the text on the
        # page, not from the model ("A city without hunger." under "Our
        # Vision" is a vision, whatever the model called it).
        section = _statement_section(text, page.text)
        if section is None:
            continue
        kind, heading = section
        if kind in seen:
            continue
        seen.add(kind)
        # "kind" is how statement_terms.json treats the heading; "heading" is the
        # employer's own words.
        out.append({"kind": kind, "described_as": described_as(heading, "mission"), "heading": heading,
                    "text": text, "url": page.url})
    return out


def _statement_kind(heading: str) -> str:
    """How statement_terms.json treats a heading term: the first entry that matches."""
    for term in _MISSION_TERMS:
        if re.search(rf"(?i)(?<![\w-])(?:{_alternation([term])})(?![\w-])", heading):
            return term["kind"]
    return "purpose"


def _statement_section(text: str, page_text: str) -> tuple[str, str] | None:
    """(kind, heading) of the statement heading line that *text* sits under."""
    words = normalize_for_match(text).split()
    head = " ".join(words[:6])
    current: tuple[str, str, int] | None = None
    pos = 0
    for line in (page_text or "").splitlines(keepends=True):
        stripped = line.strip().strip("*").strip()
        m = _STATEMENT_HEADING_RE.search(stripped) if 0 < len(stripped) <= 40 else None
        if m and m.start() <= 10:
            current = (_statement_kind(m.group(1)), stripped, pos)
        # The statement may wrap onto following lines, so compare its first
        # words with the text from this line onward.
        here = normalize_for_match((page_text or "")[pos:pos + len(text) + 200])
        if head and current and (head in f" {normalize_for_match(line)} " or here.startswith(head)):
            if pos - current[2] <= STATEMENT_WINDOW_CHARS:
                return current[0], current[1]
        pos += len(line)
    return None


ABSENT_NOT_UNDER_HEADING = "items_not_under_values_heading"


def _is_heading_line(line: str) -> bool:
    """A short line that starts with a values/principles heading ("Our Values",
    "Nos valeurs", "Le ROHMI adhère aux valeurs suivantes")."""
    line = line.strip().strip("*").strip()
    if not line or len(line) > 70:
        return False
    m = _VALUES_HEADING_RE.search(line)
    return (bool(m) and m.start() <= 25) or bool(_WE_VALUE_LINE_RE.fullmatch(line))


# Sentences that explicitly declare the organization's values, matched on
# normalized text: "X, Y and Z are now the values that guide…", "Our core
# values are…", "Nos valeurs sont…", "ces valeurs que sont…".
_VALUES_DECLARATION_RE = re.compile(
    r"\b(?:our|its|the)\s+(?:core\s+|guiding\s+|key\s+)?values\s+(?:are|include)\b"
    r"|\bare\s+(?:now\s+|also\s+)?(?:our|the)\s+(?:core\s+|guiding\s+)?values\b"
    r"|\b(?:nos|ses|les)\s+valeurs\s+(?:\w+\s+)?sont\b"
    r"|\bvaleurs\s+que\s+sont\b"
    r"|\bsont\s+(?:nos|les|ses)\s+valeurs\b"
)


def _in_values_declaration(item: str, page_text: str) -> bool:
    """True when *item* is named in a sentence that declares the org's values."""
    needle = normalize_for_match(item)
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", page_text or ""):
        norm = normalize_for_match(sentence)
        if needle in norm and _VALUES_DECLARATION_RE.search(norm):
            return True
    return False


_INTRO_LINE_RE = re.compile(
    r"(?i)(?:guide|guiding|guided|values?|principles?|believe|valeurs?|principes?|croyons|guident)\W{0,3}:\s*$"
)


def _is_intro_line(line: str) -> bool:
    """A line that introduces a list of guiding items ("…we approach house
    cleaning with the following as guide:", "Nous croyons en :")."""
    return bool(_INTRO_LINE_RE.search(line.strip().replace("**", "")))


_OTHER_SECTION_RE = re.compile(r"(?i)^(?:our|nos|notre|what\s+we|ce\s+que\s+nous)\s+\S")


def _is_other_section_heading(line: str) -> bool:
    """A short heading of another section ("Our Services", "Notre équipe",
    "Our Mission") that closes a values section."""
    text = line.strip().strip("*#").strip()
    if not text or len(text) > 40 or text.endswith((".", ":")):
        return False
    return bool(_OTHER_SECTION_RE.match(text) or _STATEMENT_HEADING_RE.match(text))


def _under_heading(item: str, page_text: str, *, declarations: bool = True) -> bool:
    """True when *item* appears below a values/principles heading line (within
    the window shown to the model), inside a "Label: sentence" run, or in a
    sentence that declares the org's values ("X and Y are the values that
    guide us"). The word "values" inside a sentence is not a heading."""
    needle = normalize_for_match(item)
    last_heading_end: int | None = None
    pos = 0
    for line in (page_text or "").splitlines(keepends=True):
        if _is_heading_line(line) or _is_intro_line(line):
            last_heading_end = pos + len(line)
        elif last_heading_end is not None and _is_other_section_heading(line):
            last_heading_end = None  # "Our Services" ends the "Our Values" section
        if (last_heading_end is not None and pos + len(line) - last_heading_end <= WINDOW_AFTER
                and needle in normalize_for_match(line)):
            return True
        pos += len(line)
    if any(needle in normalize_for_match(page_text[a:b]) for a, b in _label_runs(page_text)):
        return True
    return declarations and _in_values_declaration(item, page_text)


def _labels_from_preceding_lines(items: list[str], page_text: str) -> list[tuple[str, str]] | None:
    """Fix a model that copied each value's explanation instead of its name.

    When every item is a long sentence sitting on its own line, right below a
    short line (a name like "Culture of Curiosity"), return (name, explanation)
    pairs. Otherwise None: the items are used as they are.
    """
    if not items or any(len(i) < 50 for i in items):
        return None
    lines = [ln.strip() for ln in (page_text or "").splitlines() if ln.strip()]
    norm = [normalize_for_match(ln) for ln in lines]
    out: list[tuple[str, str]] = []
    for item in items:
        target = normalize_for_match(item)
        idx = next((k for k, n in enumerate(norm) if k and n.startswith(target)), None)
        if idx is None:
            return None
        label = clean_item(lines[idx - 1])
        if not label or len(label) > 60 or len(label.split()) > 6 or _VALUES_HEADING_RE.fullmatch(label.lower()):
            return None
        out.append((label, lines[idx].replace("**", "").strip()))
    return out


# Reasons a result goes to human review (scripts/review_org_values.py).
FLAG_FROM_SENTENCE = "values_from_sentence"  # named in a sentence, not listed under a heading
FLAG_PRINCIPLES = "principles_not_values"
FLAG_REPAIRED = "names_taken_from_lines_above"
FLAG_REPORT_PAGE = "source_is_report_or_plan"
FLAG_PHRASE_ITEMS = "items_are_phrases"  # e.g. "We clean with humility" → "humility"
FLAG_LONG_ITEMS = "items_are_sentences"
FLAG_REJECTED = "model_list_rejected"  # the model found a list the checks threw out
FLAG_HEADING_NO_LIST = "values_heading_but_no_list"
FLAG_LONE_SENTENCE = "single_values_sentence"  # the values section is one sentence, kept whole  # a page has a values heading, yet nothing was kept

_REVIEW_REJECTIONS = {ABSENT_UNVERIFIED, ABSENT_TOO_FEW, ABSENT_NOT_UNDER_HEADING}


def _evidence(items: list[str], page_text: str, width: int = 280) -> str | None:
    """Page text around the first item that can be located, for a reviewer."""
    text = page_text or ""
    low = text.lower()
    for item in items:
        for probe in (item.lower(), (item.split() or [""])[0].lower()):
            i = low.find(probe) if probe else -1
            if i >= 0:
                return " ".join(text[max(0, i - width // 2): i + width].replace("**", "").split())
    return None


def review_flags(ex: ValuesExtraction, page_text: str) -> list[str]:
    """Reasons this result is uncertain enough for a person to check."""
    if ex.status == "absent" and ex.reason in _REVIEW_REJECTIONS and ex.dropped:
        return [FLAG_REJECTED]
    if ex.status != "extracted":
        return []
    flags: list[str] = []
    if any(not _under_heading(i, page_text, declarations=False) for i in ex.items):
        flags.append(FLAG_FROM_SENTENCE)
    if ex.kind == "principles":
        flags.append(FLAG_PRINCIPLES)
    path = _rank_path(ex.source_url or "")
    if _REPORT_PATH_RE.search(path) or re.search(r"strategic|strategique|(?:19|20)\d{2}", path):
        flags.append(FLAG_REPORT_PAGE)
    if any(len(i) >= LONG_ITEM_CHARS for i in ex.items):
        flags.append(FLAG_LONG_ITEMS)
    # Each item is only part of a short line ("We clean with humility" → "humility").
    lines = [normalize_for_match(ln) for ln in (page_text or "").splitlines() if ln.strip()]
    line_set = set(lines)
    if all(normalize_for_match(i) not in line_set
           and any(f" {normalize_for_match(i)} " in f" {ln} " and len(ln) <= 60 for ln in lines)
           for i in ex.items):
        flags.append(FLAG_PHRASE_ITEMS)
    return flags


def finalize_extraction(data: dict | None, pages: list[ValuesPage]) -> ValuesExtraction:
    """Verified extraction plus review flags and an evidence quote (see ``_finalize``)."""
    ex = _finalize(data, pages)
    if ex.status == "absent" and not ex.dropped:
        titled = next((p for p in pages if _has_heading_line(p.text)), None)
        if titled is not None:
            ex.flags = [FLAG_HEADING_NO_LIST]
            heading = next(ln for ln in titled.text.splitlines() if _is_heading_line(ln))
            i = titled.text.find(heading)
            ex.source_url = None
            ex.evidence = f"{titled.url}: " + " ".join(titled.text[i:i + 300].replace("**", "").split())
        return ex
    page = next((p for p in pages if p.url == ex.source_url), None)
    if page is None and ex.dropped:
        page = max(pages, key=lambda p: len(verify_items(ex.dropped, p.text)[0]), default=None)
    if page is not None:
        ex.flags = ex.flags + [f for f in review_flags(ex, page.text) if f not in ex.flags]
        ex.evidence = _evidence(ex.items or ex.dropped, page.text)
    return ex


_NEWS_PATH_RE = re.compile(r"(?i)news|nouvelles|actualite|blog|press|communique")


def _opens_values_section(item: str, page_text: str) -> bool:
    """True when *item* starts on the line right after a values heading line
    of its own ("Our Values"), possibly wrapping onto the following lines,
    before any other heading. A label line in between ("Respect") means the
    item is that label's explanation, not the section's one sentence."""
    needle = normalize_for_match(item)
    lines = [ln for ln in (page_text or "").splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        if not _is_heading_line(line) or needle in normalize_for_match(line):
            continue
        body = ""
        for nxt in lines[i + 1:]:
            if _is_heading_line(nxt) or _is_other_section_heading(nxt):
                break
            body = normalize_for_match(f"{body} {nxt}")
            if body.startswith(needle):
                return True
            if not needle.startswith(body):
                break
    return False


def _lone_values_sentence(kept: list[str], page: ValuesPage, statements: list[dict]) -> bool:
    """True when the one verified item is a whole sentence that opens a values
    section on the organization's own (non-news) page, and is not the text of
    a mission, vision or other headed statement."""
    if len(kept) != 1 or len(kept[0].split()) < MIN_LONE_SENTENCE_WORDS:
        return False
    if _is_news_or_report(page.url) or _NEWS_PATH_RE.search(_rank_path(page.url)):
        return False
    norm = normalize_for_match(kept[0])
    if any(norm in normalize_for_match(str(s.get("text") or "")) for s in statements):
        return False
    return _opens_values_section(kept[0], page.text)


def _finalize(data: dict | None, pages: list[ValuesPage]) -> ValuesExtraction:
    """Turn the model's JSON into a verified extraction (or absent).

    Labels must appear verbatim on one page; a definition is kept only when it
    also appears verbatim there. Headed statements are verified the same way
    and kept even when there is no values list.
    """
    statements = verify_statements((data or {}).get("statements"), pages)
    language = (data or {}).get("language")
    language = language.strip().lower()[:2] if isinstance(language, str) and language.strip() else None
    if not data or not data.get("has_values"):
        return ValuesExtraction("absent", reason=ABSENT_MODEL_NONE, statements=statements, language=language)
    raw_values = data.get("values")
    pairs = _model_items(raw_values) if isinstance(raw_values, list) else []
    if not pairs:
        return ValuesExtraction("absent", reason=ABSENT_MODEL_NONE, statements=statements, language=language)
    raw_items = [label for label, _ in pairs]

    # Verify against the page the model named; fall back to the page that
    # contains the most items (models sometimes cite the wrong page number).
    by_url = {p.url: p for p in pages}
    named = str(data.get("source_url") or "").split("#", 1)[0]
    ordered = ([by_url[named]] if named in by_url else []) + [p for p in pages if p.url != named]
    # A page counts by the items that sit under a values heading there, so a
    # page that only mentions the words in prose cannot outrank the list.
    best: tuple[tuple[int, int], list[str], list[str], ValuesPage] | None = None
    for page in ordered:
        kept, dropped = verify_items(raw_items, page.text)
        declarations_ok = not _is_news_or_report(page.url)
        score = (sum(_under_heading(i, page.text, declarations=declarations_ok) for i in kept), len(kept))
        if best is None or score > best[0]:
            best = (score, kept, dropped, page)
    assert best is not None
    _, kept, dropped, page = best

    heading = data.get("heading")
    heading = clean_item(heading) if isinstance(heading, str) and heading.strip() else None
    # The heading decides when it is in statement_terms.json; else the model's word.
    kind = values_term_kind(heading) or (
        "principles" if str(data.get("kind") or "").strip().lower() == "principles" else "values")

    if not kept or len(dropped) > len(kept):
        logger.info("org_values: unverified items for %s: kept=%s dropped=%s", page.url, kept, dropped)
        return ValuesExtraction("absent", dropped=dropped, reason=ABSENT_UNVERIFIED,
                                statements=statements, language=language)
    if len(kept) < MIN_ITEMS:
        # Only when the model returned that one item: a single survivor of a
        # longer list (the rest unverified) is a partial list, not a section.
        if not dropped and _lone_values_sentence(kept, page, statements):
            return ValuesExtraction(
                "extracted", items=kept, source_url=page.url, heading=heading, dropped=dropped,
                definitions=[None], kind=kind, language=language, statements=statements,
                flags=[FLAG_LONE_SENTENCE],
            )
        return ValuesExtraction("absent", items=[], dropped=dropped, reason=ABSENT_TOO_FEW,
                                statements=statements, language=language)
    # Values named in ordinary prose ("We value our freedom, our employees…")
    # are not a published list: most items must sit under a values heading.
    # A values sentence in a news post or report ("Audace, courage et résilience,
    # telles sont les valeurs que le MUMAQ a portées cette année") describes a
    # moment, not the org's published values: there, only a heading counts.
    declarations_ok = not _is_news_or_report(page.url)
    supported = [i for i in kept if _under_heading(i, page.text, declarations=declarations_ok)]
    if len(supported) < MIN_ITEMS or len(supported) * 2 < len(kept):
        logger.info("org_values: items not under a values heading on %s: %s", page.url, kept)
        return ValuesExtraction("absent", dropped=kept, reason=ABSENT_NOT_UNDER_HEADING,
                                statements=statements, language=language)
    # Labels outside the values section (prose before the heading) are dropped.
    dropped = dropped + [i for i in kept if i not in supported]
    kept = supported
    repaired = _labels_from_preceding_lines(kept, page.text)
    if repaired:
        logger.info("org_values: %s: model copied explanations; using the label lines above them", page.url)
        fixed = ValuesExtraction(
            "extracted", items=[lab for lab, _ in repaired], source_url=page.url, heading=heading,
            dropped=dropped, definitions=[d for _, d in repaired], kind=kind, language=language,
            statements=statements, flags=[FLAG_REPAIRED],
        )
        return fixed
    by_label = {normalize_for_match(clean_item(label)): d for label, d in pairs}
    definitions: list[str | None] = []
    for item in kept:
        d = by_label.get(normalize_for_match(item))
        d = re.sub(r"\s*\|\s*", " ", d.replace("**", "")).strip(" \t") if d else None
        definitions.append(d if d and _definition_follows(item, d, page.text, kept) else None)
    return ValuesExtraction(
        "extracted", items=kept, source_url=page.url, heading=heading, dropped=dropped,
        definitions=definitions, kind=kind, language=language, statements=statements,
    )


_EVIDENCE_HEADER_RE = re.compile(r"^(?:.*\|\s*)?(https?://\S+)\s*$")


def evidence_pages(evidence: str, hosts: set[str]) -> list[ValuesPage]:
    """Split search evidence ("title | url" header, then text) into pages that
    keep their own URL, keeping only pages on *hosts*. Text with no source URL
    is dropped, so values are never attributed to a page they did not come from."""
    pages: list[ValuesPage] = []
    url: str | None = None
    body: list[str] = []

    def flush() -> None:
        if url and host_allowed(url, hosts) and "\n".join(body).strip():
            pages.append(ValuesPage(url=url, text="\n".join(body).strip()))

    for line in (evidence or "").splitlines():
        m = _EVIDENCE_HEADER_RE.match(line.strip())
        if m:
            flush()
            url, body = m.group(1), []
        else:
            body.append(line)
    flush()
    return pages


DEFINITION_GAP_CHARS = 400


def _definition_follows(label: str, definition: str, page_text: str, labels: list[str] = ()) -> bool:
    """True when *definition* sits in *label*'s own entry: after the label and
    before the next of the list's *labels* (or within a short gap), not merely
    somewhere on the page."""
    norm = f" {normalize_for_match(page_text)} "
    lab, d = normalize_for_match(label), normalize_for_match(definition)
    if not lab or not d:
        return False
    others = [o for o in (normalize_for_match(x) for x in labels) if o and o != lab]
    start = norm.find(f" {lab} ")
    while start >= 0:
        body = start + len(lab) + 1
        end = body + DEFINITION_GAP_CHARS + len(d)
        for o in others:
            nxt = norm.find(f" {o} ", body)
            if 0 <= nxt < end:
                end = nxt + 1
        at = norm.find(f" {d} ", body - 1)
        if 0 <= at and at + len(d) + 1 <= end:
            return True
        start = norm.find(f" {lab} ", start + 1)
    return False


# ── Orchestration ──────────────────────────────────────────────────────────

PageFetcher = Callable[[str, list[str]], list[ValuesPage]]
DirectFetcher = Callable[[str], "ValuesPage | None"]
Completer = Callable[[str, str], str]


def values_search_query(name: str) -> str:
    """Plain-words query; the employer domain filter does the targeting."""
    return f"{name} values valeurs principles mission"


def values_followup_query(name: str) -> str:
    """Second query when the first one surfaces no values list."""
    return f"{name} our values nos valeurs"


def tavily_page_fetcher(query: str, hosts: list[str]) -> list[ValuesPage]:
    """Employer-domain pages from Tavily, with full page text when available."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return []
    from llm.tavily_grounding import fetch_tavily_pages

    rows = fetch_tavily_pages(query, include_domains=hosts, max_results=5)
    return [ValuesPage(url=r["url"], text=r["text"]) for r in rows if r.get("url") and r.get("text")]


# ── Direct page fetch (plain HTTP) ─────────────────────────────────────────

_SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "head", "iframe"}
_BLOCK_TAGS = {
    "p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "td", "th",
    "section", "article", "header", "footer", "nav", "ul", "ol", "dt", "dd",
    "blockquote", "figcaption", "main", "aside",
}


_BOLD_TAGS = {"strong", "b"}
# What sites put around a page's own text.
_SURROUNDING_TAGS = {"form", "nav", "aside", "footer"}
_CONTAINER_TAGS = {"div", "section", "article", "main", "td"}
_LANG_SWITCH_TEXT = {
    "en": {"en", "eng", "english", "anglais"},
    "fr": {"fr", "fra", "français", "francais", "french"},
}


class _TextAndLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        # Indexes into parts: where each container begins and ends (None while
        # open), where each form, menu, sidebar or footer begins, and the ranges
        # of those and of links.
        self.containers: list[tuple[str, int, int | None]] = []
        self.surroundings: list[int] = []
        self.not_prose: list[tuple[int, int]] = []
        self._open_ranges: list[tuple[str, int]] = []
        self._open: list[int] = []  # indexes into containers
        self.links: list[str] = []
        self.lang: str | None = None
        self.alternates: list[tuple[str, str]] = []  # (lang, href)
        self._skip = 0
        self._anchor: tuple[str, str | None] | None = None  # (href, hreflang)
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html" and a.get("lang"):
            self.lang = a["lang"][:2].lower()
        if tag == "link" and (a.get("rel") or "").lower() == "alternate" and a.get("hreflang") and a.get("href"):
            self.alternates.append((a["hreflang"][:2].lower(), a["href"]))
        if tag in _SURROUNDING_TAGS:
            self.surroundings.append(len(self.parts))
        elif tag in _CONTAINER_TAGS:
            self._open.append(len(self.containers))
            self.containers.append((tag, len(self.parts), None))
        if tag == "a" or tag in _SURROUNDING_TAGS:
            self._open_ranges.append((tag, len(self.parts)))
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in _BOLD_TAGS and not self._skip:
            self.parts.append("**")
        if tag == "a":
            href = a.get("href")
            if href:
                self.links.append(href)
                self._anchor = (href, (a.get("hreflang") or "")[:2].lower() or None)
                self._anchor_text = []

    def handle_endtag(self, tag):
        for n in range(len(self._open_ranges) - 1, -1, -1):
            if self._open_ranges[n][0] == tag:
                self.not_prose.append((self._open_ranges.pop(n)[1], len(self.parts)))
                break
        if any(self.containers[i][0] == tag for i in self._open):
            closed = None
            while closed != tag:
                i = self._open.pop()
                closed, start, _ = self.containers[i]
                self.containers[i] = (closed, start, len(self.parts))
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in _BOLD_TAGS and not self._skip:
            self.parts.append("**")
        if tag == "a" and self._anchor:
            href, hreflang = self._anchor
            label = " ".join("".join(self._anchor_text).split()).lower()
            lang = hreflang or next((k for k, words in _LANG_SWITCH_TEXT.items() if label in words), None)
            if lang:
                self.alternates.append((lang, href))
            self._anchor = None

    def handle_data(self, data):
        if self._anchor:
            self._anchor_text.append(data)
        if not self._skip:
            self.parts.append(data)


def _tidy_text(parts: list[str]) -> str:
    text = re.sub(r"[ \t\r\f\v\u00a0]+", " ", "".join(parts))
    text = re.sub(r"\*\*[ \t]*\*\*", "", text)  # empty or adjacent bold runs on one line
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def containers_innermost_first(html: str) -> Iterable[tuple[str, str, Callable[[], str]]]:
    """(a container's own text, its text and what follows up to the next form,
    menu, sidebar or footer, a function for the prose after that) for each
    container on the page. One of those *inside* the container is part of it,
    not its end. Prose is text outside them and outside links."""
    parser = _TextAndLinks()
    parser.feed(html)
    parser.close()
    for _tag, start, end in reversed(parser.containers):
        until = None if end is None else next((i for i in parser.surroundings if i >= end), None)

        def prose_after(until=until) -> str:
            if until is None:
                return ""
            hidden = {i for a, b in parser.not_prose for i in range(a, b)}
            return _tidy_text([p for i, p in enumerate(parser.parts) if i >= until and i not in hidden])

        yield _tidy_text(parser.parts[start:end]), _tidy_text(parser.parts[start:until]), prose_after


def html_to_page(url: str, html: str) -> ValuesPage:
    """Visible text (one block per line, bold as **…**), links, language and
    other-language versions of an HTML page."""
    parser = _TextAndLinks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # pragma: no cover - HTMLParser is lenient
        pass
    text = _tidy_text(parser.parts)
    links: list[str] = []
    seen_links: set[str] = set()
    for href in parser.links:
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        absolute = urljoin(url, href).split("#", 1)[0]
        if absolute.startswith("http") and absolute not in seen_links:
            seen_links.add(absolute)
            links.append(absolute)
    alternates: list[tuple[str, str]] = []
    seen_alternates: set[tuple[str, str]] = set()
    for lang, href in parser.alternates:
        absolute = urljoin(url, href).split("#", 1)[0]
        if absolute.startswith("http") and lang != parser.lang and (lang, absolute) not in seen_alternates:
            seen_alternates.add((lang, absolute))
            alternates.append((lang, absolute))
    return ValuesPage(
        url=url,
        text=text,
        links=tuple(links),
        lang=parser.lang,
        alternates=tuple(alternates),
        html=html or "",
    )


_DIRECT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
}


MAX_DIRECT_BYTES = 3_000_000  # page builders (Wix, Squarespace) inline a lot of markup
MAX_DIRECT_REDIRECTS = 5


def _safe_public_url(url: str) -> bool:
    """Public http(s) URL only: no private, loopback, link-local or metadata hosts."""
    from utils.organization_language import _is_safe_public_url

    return _is_safe_public_url(url)


@dataclass(frozen=True)
class PublicFile:
    url: str  # after redirects
    content_type: str
    body: bytes
    encoding: str

    @property
    def text(self) -> str:
        try:
            return self.body.decode(self.encoding, errors="replace")
        except LookupError:  # the site names a charset that is not a text one
            return self.body.decode("utf-8", errors="replace")


# Reads a page behind a bot check with a person's help: address -> (final
# address, HTML), or None. Set while boards are scraped (see ``person_reads_checks``).
CheckReader = Callable[[str], "tuple[str, str] | None"]
_check_reader: CheckReader | None = None
# Pages not read because of a bot check, so a report can say so.
behind_human_check: set[str] = set()


@contextmanager
def person_reads_checks(reader: CheckReader):
    """While active, a page that shows a bot check is handed to *reader*."""
    global _check_reader
    _check_reader = reader
    try:
        yield
    finally:
        _check_reader = None


def _shows_human_check(resp) -> bool:
    return (
        resp.headers.get("cf-mitigated") == "challenge"
        or "sg-captcha" in resp.headers
        or "/.well-known/sgcaptcha/" in str(resp.url)
    )


def _read_with_person(requested: str, current: str, max_bytes: int) -> PublicFile | None:
    page = _check_reader(current) if _check_reader else None
    if page is None:
        behind_human_check.add(requested)
        return None
    behind_human_check.discard(requested)
    final_url, html = page
    body = html.encode("utf-8")
    # The browser follows redirects itself, so check where it ended up.
    if len(body) > max_bytes or not _safe_public_url(final_url):
        return None
    return PublicFile(final_url.split("#", 1)[0], "text/html", body, "utf-8")


def fetch_public_file(url: str, *, types: tuple[str, ...], max_bytes: int | None = None) -> PublicFile | None:
    """GET an org-controlled *url* whose content type contains one of *types*;
    None on failure.

    Every hop is checked with ``_safe_public_url`` (redirects are followed by
    hand), the body is capped (``MAX_DIRECT_BYTES`` by default) and the whole fetch at
    ``2 * DIRECT_TIMEOUT_SEC``. One retry on 429, honoring Retry-After
    (capped).
    """
    if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("ORG_VALUES_ALLOW_FETCH_IN_TESTS"):
        return None
    import httpx

    max_bytes = max_bytes or MAX_DIRECT_BYTES
    current, redirects, waited = url, 0, False
    deadline = time.monotonic() + 2 * DIRECT_TIMEOUT_SEC
    try:
        with httpx.Client(timeout=DIRECT_TIMEOUT_SEC, headers=_DIRECT_HEADERS, follow_redirects=False) as client:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.info("org_values: %s took too long; skipped", url)
                    return None
                if not _safe_public_url(current):
                    logger.info("org_values: blocked unsafe URL %s", current)
                    return None
                wait = 0.0
                with client.stream("GET", current, timeout=min(DIRECT_TIMEOUT_SEC, remaining)) as resp:
                    if _shows_human_check(resp):
                        return _read_with_person(url, current, max_bytes)
                    if resp.is_redirect:
                        location = resp.headers.get("location")
                        if not location or redirects >= MAX_DIRECT_REDIRECTS:
                            return None
                        redirects += 1
                        current = urljoin(current, location)
                        continue
                    if resp.status_code == 429 and not waited:
                        retry_after = resp.headers.get("retry-after", "")
                        wait = min(DIRECT_429_MAX_WAIT_SEC, float(retry_after) if retry_after.isdigit() else 5.0)
                    else:
                        ctype = resp.headers.get("content-type", "")
                        if resp.status_code >= 400 or not any(t in ctype for t in types):
                            return None
                        length = resp.headers.get("content-length", "")
                        if length.isdigit() and int(length) > max_bytes:
                            return None
                        body = bytearray()
                        for chunk in resp.iter_bytes():
                            body += chunk
                            if len(body) > max_bytes or time.monotonic() > deadline:
                                logger.info("org_values: %s too large or too slow; skipped", current)
                                return None
                        return PublicFile(current.split("#", 1)[0], ctype, bytes(body), resp.encoding or "utf-8")
                # Rate-limited: wait what the site asks (capped), then try once more.
                waited = True
                time.sleep(min(wait, max(0.0, deadline - time.monotonic())))
    except Exception as exc:
        logger.info("org_values: direct fetch failed for %s: %s", url, exc)
        return None


def http_page_fetcher(url: str) -> ValuesPage | None:
    """GET an org-controlled web page and return its text; None on failure.

    See ``fetch_public_file`` for the limits. The returned page's url is the
    final URL after redirects.
    """
    file = fetch_public_file(url, types=("html", "text"))
    return html_to_page(file.url, file.text) if file else None


_NAV_LINK_RE = re.compile(
    r"(?i)valeur|value|principe|principle|mission|about|propos|qui-sommes|who-we"
    r"|purpose|raison|notre-organisme|our-story|company-profile"
    # A mission is often published on a "vision" or "mandate" page
    # (ccira.ca/vision). Not "division", "supervision", "television".
    r"|(?<![a-z])vision|mandat"
)
_COMMON_PATHS = ("/about", "/about-us", "/a-propos", "/mission", "/values", "/our-values")


def _discovery_urls(home: ValuesPage | None, roots: list[str], hosts: set[str]) -> list[str]:
    """About/values URLs to fetch directly: homepage links first, then common paths."""
    linked: list[tuple[int, str]] = []
    if home is not None:
        for link in home.links:
            path = _rank_path(link)
            if not host_allowed(link, hosts) or _is_document_url(link) or _is_subunit_page(link):
                continue
            if not _NAV_LINK_RE.search(path):
                continue
            rank = 0 if _VALUES_PATH_RE.search(path) else 1
            linked.append((rank, link))
    linked.sort(key=lambda pair: pair[0])
    urls = [u for _, u in linked]
    if not any(_VALUES_PATH_RE.search(_rank_path(u)) for u in urls):
        for root in roots:
            urls += [root.rstrip("/") + p for p in _COMMON_PATHS]
    out: list[str] = []
    seen: set[str] = set()
    for u in urls:
        key = u.rstrip("/").lower()
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out


def _url_key(url: str) -> str:
    parsed = urlparse(url or "")
    key = (extract_domain(url) or "") + parsed.path.rstrip("/")
    return f"{key}?{parsed.query}" if parsed.query else key


def _refetch_short_pages(pages: list[ValuesPage], hosts: set[str], fetch_direct: DirectFetcher,
                         budget: list[int]) -> list[ValuesPage]:
    """Replace Tavily snippets (< SHORT_PAGE_CHARS) with the directly fetched page.

    About/mission/values pages are refetched first, since they are the ones
    likely to hold a list.
    """
    short = [i for i, p in enumerate(pages)
             if len(p.text or "") < SHORT_PAGE_CHARS and host_allowed(p.url, hosts)
             and not _is_document_url(p.url)]
    short.sort(key=lambda i: 0 if _VALUES_PATH_RE.search(_rank_path(pages[i].url))
               else (1 if _ABOUT_PATH_RE.search(_rank_path(pages[i].url)) else 2))
    out = list(pages)
    for i in short:
        if budget[0] <= 0:
            break
        budget[0] -= 1
        fetched = fetch_direct(pages[i].url)
        if fetched and len(fetched.text) > len(pages[i].text) and host_allowed(fetched.url, hosts):
            out[i] = fetched
    return out


def values_model_name() -> str:
    """Model used for extraction and translation (ORG_VALUES_MODEL overrides)."""
    return (os.environ.get("ORG_VALUES_MODEL") or "gemini-3.5-flash-lite").strip()


def default_completer() -> Completer | None:
    """flash-lite by default (ORG_VALUES_MODEL overrides)."""
    try:
        from llm.gemini import GeminiProvider

        model = values_model_name()
        provider = GeminiProvider(model=model)
        if not provider.is_available():
            return None
    except Exception as exc:  # pragma: no cover - import/config failure
        logger.warning("org_values: Gemini unavailable: %s", exc)
        return None

    def _complete(prompt: str, system: str) -> str:
        return provider.complete(prompt, system=system, task="org_values", use_grounding=False)

    return _complete


_RETRY_DELAY_RE = re.compile(r"""(?i)retry[_ ]?delay['"]?\s*[:=]\s*['"]?(\d+(?:\.\d+)?)s""")


def retry_delay_seconds(exc: BaseException, attempt: int) -> float:
    """Seconds to wait before retrying: Gemini's ``retryDelay`` on a 429, else a short backoff."""
    m = _RETRY_DELAY_RE.search(str(exc))
    if m:
        return min(LLM_RETRY_MAX_SLEEP_SEC, float(m.group(1)) + 1.0)
    return LLM_RETRY_SLEEP_SEC * (attempt + 1)


PROMPT_PAGES = 3


def prompt_pages(candidates: list[ValuesPage]) -> list[ValuesPage]:
    """The candidates shown to the model: those with a heading line when any
    have one (a values mention in a careers paragraph distracts the model from
    a titled list on another page), else the top few."""
    titled = [p for p in candidates if _has_heading_line(p.text)]
    return (titled or candidates)[:PROMPT_PAGES]


def _ask_model(name: str, candidates: list[ValuesPage], complete: Completer) -> ValuesExtraction:
    prompt = build_values_prompt(name, candidates)
    text = None
    for attempt in range(LLM_ATTEMPTS):
        try:
            text = complete(prompt, VALUES_SYSTEM)
            break
        except Exception as exc:
            logger.warning("org_values: LLM failed for %r (attempt %d/%d): %s",
                           name, attempt + 1, LLM_ATTEMPTS, exc)
            if attempt + 1 < LLM_ATTEMPTS:
                time.sleep(retry_delay_seconds(exc, attempt))
    if text is None:
        return ValuesExtraction("error", reason=ABSENT_LLM_ERROR)
    data = _parse_json_object(text)
    if data is None:
        logger.warning("org_values: unparseable model output for %r", name)
        return ValuesExtraction("error", reason="unparseable")
    if not isinstance(data.get("has_values"), bool):
        # An answer without an explicit yes/no is incomplete: retry later
        # rather than record "publishes none".
        logger.warning("org_values: model output for %r has no has_values boolean", name)
        return ValuesExtraction("error", reason="unparseable")
    return finalize_extraction(data, candidates)


LONG_ITEM_CHARS = 50


# Kinds usable as the mission, best first (statement_terms.json "rank").
MISSION_KINDS = tuple(t["kind"] for t in sorted(
    (t for t in _MISSION_TERMS if t["status"] in ("accepted", "fallback")), key=lambda t: t["rank"]))


def _statement_lang(text: str, *fallbacks: str | None) -> str | None:
    """"en" / "fr" for a statement: its own words when they are clear, else the
    first known *fallbacks* (the page's declared language, then the values
    step's). A page's language can differ from a statement copied from it."""
    from utils.organization_language import _detect_text_language

    detected = _detect_text_language(text).language
    for lang in (detected, *fallbacks):
        if lang in ("en", "fr"):
            return lang
    return None


def add_other_language_mission(
    name: str,
    result: ValuesExtraction,
    *,
    fetch_direct: DirectFetcher | None = None,
    complete: Completer | None = None,
) -> None:
    """Find the mission's other-language version on the employer's own site.

    Bilingual sites link each page to its translation (``hreflang`` links or
    an EN/FR switcher). The page holding the mission is fetched for its
    language and that link, the linked page is read the same way as the first
    (headed statements, kept only if found word for word there), and the
    statement of the same kind is added with its ``lang``. Every mission-kind
    statement gets a ``lang`` ("en", "fr" or None). Best effort: any failure
    leaves only the one language.
    """
    missions = [s for s in result.statements if s.get("kind") in MISSION_KINDS]
    if not missions:
        return
    first = min(missions, key=lambda s: MISSION_KINDS.index(s["kind"]))
    direct = fetch_direct or http_page_fetcher
    try:
        page = direct(first["url"])
    except Exception as exc:  # pragma: no cover - fetchers return None on failure
        logger.info("org_values: could not refetch %s: %s", first.get("url"), exc)
        page = None
    first["lang"] = _statement_lang(first["text"], page.lang if page else None, result.language)
    if page is None or first["lang"] is None:
        return
    other = "fr" if first["lang"] == "en" else "en"
    hosts = employer_hosts(first["url"], page.url)
    alt_url = next((u for lang, u in page.alternates if lang == other and host_allowed(u, hosts)), None)
    complete = complete or default_completer()
    if not alt_url or complete is None:
        return
    alt = direct(alt_url)
    if alt is None or not host_allowed(alt.url, hosts) or alt.lang == first["lang"]:
        return
    shown = statement_pages([alt], hosts)[:1]
    if not shown:
        return
    found = _ask_model(name, shown, complete)
    match = next((s for s in found.statements if s.get("kind") == first["kind"]), None)
    if match is None:
        return
    match["lang"] = _statement_lang(match["text"], alt.lang, other)
    if match["lang"] == other and normalize_for_match(match["text"]) != normalize_for_match(first["text"]):
        result.statements.append(match)


_OTHER_LANGUAGE_NAMES = {"en": "English", "fr": "French"}
_OTHER_LANGUAGE_SYSTEM = (
    "You copy text from an organization's own web page. You never translate, summarize or reword."
)
_OTHER_LANGUAGE_PROMPT = """The organization "{name}" says this about itself in {src_name} on its own website:

{text}

Below is the {dst_name} version of that page. Copy, word for word, the passage on it that says the same thing in {dst_name}: the same sentences, exactly as written there. Do not translate anything yourself. If the page has no such passage, answer null.

PAGE ({url}):
{page}

Return ONLY a JSON object: {{"text": "..."}} or {{"text": null}}."""


def find_other_language_text(
    name: str,
    text: str,
    source_url: str,
    lang: str,
    *,
    fetch_direct: DirectFetcher | None = None,
    complete: Completer | None = None,
) -> tuple[str, str] | None:
    """The employer's own *lang* version of *text*, from its site: (text, url).

    *text* was found on *source_url*. Bilingual sites link each page to its
    translation (``hreflang`` links or an EN/FR switcher); that page is
    fetched, the model copies the matching passage, and it is kept only if
    it is on the page word for word and in *lang*. Best effort: None when the
    page has no such link, cannot be fetched, or has no matching passage.
    """
    if lang not in _OTHER_LANGUAGE_NAMES or not text or not source_url:
        return None
    direct = fetch_direct or http_page_fetcher
    try:
        page = direct(source_url)
    except Exception as exc:  # pragma: no cover - fetchers return None on failure
        logger.info("org_values: could not fetch %s: %s", source_url, exc)
        return None
    if page is None:
        return None
    hosts = employer_hosts(source_url, page.url)
    alt_url = next((u for code, u in page.alternates if code == lang and host_allowed(u, hosts)), None)
    if not alt_url:
        return None
    complete = complete or default_completer()
    if complete is None:
        return None
    alt = direct(alt_url)
    if alt is None or not host_allowed(alt.url, hosts) or (alt.lang and alt.lang != lang):
        return None
    src = "fr" if lang == "en" else "en"
    prompt = _OTHER_LANGUAGE_PROMPT.format(
        name=name, text=text, src_name=_OTHER_LANGUAGE_NAMES[src], dst_name=_OTHER_LANGUAGE_NAMES[lang],
        url=alt.url, page=alt.text[:MAX_PROMPT_TEXT_CHARS])
    try:
        data = _parse_json_object(complete(prompt, _OTHER_LANGUAGE_SYSTEM)) or {}
    except Exception as exc:
        logger.info("org_values: other-language lookup failed for %r: %s", name, exc)
        return None
    found = re.sub(r"\s+", " ", str(data.get("text") or "")).strip()
    if len(found) < 10 or not _in_page(found, alt.text):
        return None
    if _statement_lang(found, alt.lang, lang) != lang:
        return None
    return found, alt.url


# Pages a mission is published on, by homepage link: mission/vision/mandate
# pages first, then about pages (the homepage itself is read too).
_MISSION_LINK_RE = re.compile(r"(?i)mission|(?<![a-z])vision|mandat|purpose|raison")
_MISSION_ABOUT_LINK_RE = re.compile(r"(?i)about|propos|qui-sommes|who-we|our-story|notre-organisme")
MAX_MISSION_FETCHES = 3


def add_missing_mission(
    name: str,
    result: ValuesExtraction,
    *websites: str | None,
    fetch_direct: DirectFetcher | None = None,
    complete: Completer | None = None,
) -> None:
    """Look for the mission when the values step kept none (a purpose, north
    star or mandate does not stop it: a mission outranks them).

    The values step stops at the first page with a values list, so a mission
    on another page ("/vision", "/mandat") is never read. Here the homepage
    is fetched, with up to ``MAX_MISSION_FETCHES`` of its mission, vision,
    mandate or about links on the employer's own hosts, and the model is asked
    for headed statements on those pages. Statements are kept only when found
    word for word there (as in the values step); kinds already present are not
    replaced. Best effort: any failure leaves the result as it was.
    """
    # Only a published mission ends the search: a purpose, north star or
    # mandate is kept, but a mission on another page outranks it.
    if result.status == "error" or any(s.get("kind") == MISSION_KINDS[0] for s in result.statements):
        return
    hosts = employer_hosts(*websites)
    roots = [w if "://" in w else "https://" + w for w in websites if w]
    complete = complete or default_completer()
    if not hosts or not roots or complete is None:
        return
    direct = fetch_direct or http_page_fetcher
    home = direct(roots[0])
    if home is None:
        return
    final_host = evidence_domain(home.url)
    if final_host:
        hosts = hosts | {final_host}
    if not host_allowed(home.url, hosts):
        return
    ranked: list[tuple[int, str]] = []
    seen = {_url_key(home.url)}
    for link in home.links:
        path = _rank_path(link)
        if (_url_key(link) in seen or not host_allowed(link, hosts)
                or _is_document_url(link) or _is_subunit_page(link)):
            continue
        rank = 0 if _MISSION_LINK_RE.search(path) else (1 if _MISSION_ABOUT_LINK_RE.search(path) else None)
        if rank is not None:
            seen.add(_url_key(link))
            ranked.append((rank, link))
    ranked.sort(key=lambda pair: pair[0])
    pages = [home]
    for _, url in ranked[:MAX_MISSION_FETCHES]:
        page = direct(url)
        if page is not None and host_allowed(page.url, hosts):
            pages.append(page)
    shown = statement_pages(pages, hosts)
    if not shown:
        return
    # Not prompt_pages: its preference for pages with a values heading would
    # drop a mission-only page when the homepage also lists values.
    found = _ask_model(name, shown[:PROMPT_PAGES], complete)
    have = {s.get("kind") for s in result.statements}
    result.statements.extend(s for s in found.statements if s.get("kind") not in have)


def extract_published_values(
    name: str,
    *websites: str | None,
    pages: list[ValuesPage] | None = None,
    fetch_pages: PageFetcher | None = None,
    fetch_direct: DirectFetcher | None = None,
    complete: Completer | None = None,
) -> ValuesExtraction:
    """Run the values step for one organization (see ``_extract_values``), look
    for the mission when it found none (``add_missing_mission``), then for the
    mission's other-language version (``add_other_language_mission``).
    """
    result = _extract_published_values(name, *websites, pages=pages, fetch_pages=fetch_pages,
                                       fetch_direct=fetch_direct, complete=complete)
    try:
        add_missing_mission(name, result, *websites, fetch_direct=fetch_direct, complete=complete)
    except Exception as exc:
        logger.warning("org_values: mission lookup failed for %r: %s", name, exc)
    try:
        add_other_language_mission(name, result, fetch_direct=fetch_direct, complete=complete)
    except Exception as exc:
        logger.warning("org_values: other-language mission lookup failed for %r: %s", name, exc)
    return result


def _extract_published_values(
    name: str,
    *websites: str | None,
    pages: list[ValuesPage] | None = None,
    fetch_pages: PageFetcher | None = None,
    fetch_direct: DirectFetcher | None = None,
    complete: Completer | None = None,
) -> ValuesExtraction:
    """Run the values step for one organization (see ``_extract_values``).

    When every extracted item is a long sentence, the page text may have lost
    the item names (search text drops headings): the source page is fetched
    directly and asked again, and that answer is kept if its items are shorter.
    """
    result = _extract_values(name, *websites, pages=pages, fetch_pages=fetch_pages,
                             fetch_direct=fetch_direct, complete=complete)
    if (result.status != "extracted" or not result.source_url
            or any(len(i) < LONG_ITEM_CHARS for i in result.items)):
        return result
    direct = fetch_direct or http_page_fetcher
    complete = complete or default_completer()
    page = direct(result.source_url)
    cands = candidate_pages([page], employer_hosts(*websites, result.source_url)) if page else []
    if not cands or complete is None:
        return result
    retry = _ask_model(name, cands[:1], complete)
    if retry.status == "extracted" and (
            sum(map(len, retry.items)) / len(retry.items) < sum(map(len, result.items)) / len(result.items)):
        merged = {s["kind"]: s for s in result.statements}
        merged.update({s["kind"]: s for s in retry.statements})
        retry.statements = list(merged.values())
        return retry
    return result


def _extract_values(
    name: str,
    *websites: str | None,
    pages: list[ValuesPage] | None = None,
    fetch_pages: PageFetcher | None = None,
    fetch_direct: DirectFetcher | None = None,
    complete: Completer | None = None,
) -> ValuesExtraction:
    """Run the values step for one organization.

    *websites* are the employer's known/assessed homepages; only pages on those
    hosts (and the host a homepage redirects to) are used.

    Pass 1 uses *pages* when given (e.g. a prefetched site scrape), otherwise a
    *fetch_pages* search (default: Tavily); snippet-length pages are refetched
    with *fetch_direct* (default: plain HTTP). If that finds no list, pass 2
    follows the homepage's redirect, runs a second search, and fetches the
    homepage's about/values links (or common paths) directly.
    """
    hosts = employer_hosts(*websites)
    if not hosts:
        return ValuesExtraction("absent", reason=ABSENT_NO_HOST)
    searched = pages is None
    fetch = fetch_pages or tavily_page_fetcher
    direct = fetch_direct or http_page_fetcher
    budget = [MAX_DIRECT_FETCHES]
    search_failed = False
    if pages is None:
        try:
            pages = fetch(values_search_query(name), sorted(hosts))
        except Exception as exc:
            # Search down or not configured: direct fetches may still find the
            # list, but a negative result must stay retryable (see the end).
            logger.warning("org_values: page search failed for %r: %s", name, exc)
            search_failed = True
            pages = []
    pages = _refetch_short_pages(list(pages or []), hosts, direct, budget)

    complete = complete or default_completer()
    result = ValuesExtraction("absent", reason=ABSENT_NO_PAGES if not pages else ABSENT_NO_HEADING)
    asked: list[tuple[str, str]] = []
    candidates = candidate_pages(pages, hosts)
    if candidates:
        if complete is None:
            return ValuesExtraction("error", reason=ABSENT_LLM_ERROR)
        shown = prompt_pages(candidates)
        asked = [(p.url, p.text) for p in shown]
        result = _ask_model(name, shown, complete)
        if result.status != "absent":
            return result

    # ── Pass 2: look harder ────────────────────────────────────────────────
    budget = [MAX_DIRECT_FETCHES]
    roots = [w if "://" in w else "https://" + w for w in websites if w]
    home: ValuesPage | None = None
    for root in roots[:1]:
        budget[0] -= 1
        home = direct(root)
        if home is not None:
            final_host = evidence_domain(home.url)
            if final_host and final_host not in hosts:
                hosts = hosts | {final_host}
                roots.append(f"{urlparse(home.url).scheme}://{urlparse(home.url).netloc}")
    extra: list[ValuesPage] = [home] if home is not None else []
    if searched:
        try:
            extra += fetch(values_followup_query(name), sorted(hosts))
        except Exception as exc:
            search_failed = True
            logger.warning("org_values: follow-up fetch failed for %r: %s", name, exc)
    # Search text of the pages already shown may have dropped part of the page
    # (a heading, a second list): replace it with the page fetched directly.
    if searched:
        by_key = {_url_key(p.url): i for i, p in enumerate(pages)}
        for url, _ in asked:
            i = by_key.get(_url_key(url))
            if i is None or budget[0] <= 0:
                continue
            budget[0] -= 1
            fetched = direct(url)
            if fetched and host_allowed(fetched.url, hosts) and len(fetched.text) > len(pages[i].text):
                pages[i] = fetched
    have = {_url_key(p.url) for p in pages + extra}
    extra = _refetch_short_pages(extra, hosts, direct, budget)
    for url in _discovery_urls(home, roots, hosts):
        if budget[0] <= 0:
            break
        if _url_key(url) in have:
            continue
        budget[0] -= 1
        page = direct(url)
        if page is not None and host_allowed(page.url, hosts) and _url_key(page.url) not in have:
            have.add(_url_key(page.url))
            extra.append(page)

    if not any(p.text.strip() for p in pages + extra):
        # Nothing readable (search outage, site down, empty HTML shell): not
        # the same as "publishes no values", so leave the org unchecked.
        return ValuesExtraction("error", reason=ABSENT_NO_PAGES)

    shown = prompt_pages(candidate_pages(pages + extra, hosts))
    if shown and [(p.url, p.text) for p in shown] != asked:
        if complete is None:
            return ValuesExtraction("error", reason=ABSENT_LLM_ERROR)
        result = _ask_model(name, shown, complete)
    if result.status == "absent" and search_failed:
        # The values page may be among the results the failed search never
        # returned: retry later rather than record "publishes none".
        return ValuesExtraction("error", reason="page_fetch_error")
    if result.status == "absent" and not result.statements and complete is not None:
        _add_statements_only(name, result, statement_pages(pages + extra, hosts), complete)
    return result


STATEMENT_PAGES = 2


def _add_statements_only(name: str, result: ValuesExtraction, pages: list[ValuesPage],
                         complete: Completer) -> None:
    """No values list: still record headed mission/vision/purpose statements.

    Any values the model reports from these pages are ignored: they come from
    pages without a values heading, which the values step already rejected.
    """
    if not pages:
        return
    found = _ask_model(name, pages[:STATEMENT_PAGES], complete)
    if found.status != "error" and found.statements:
        result.statements = found.statements
        result.language = result.language or found.language
