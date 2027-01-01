"""Find and cache the social profiles of organizations and artists.

A wrong tag is worse than a missing one, so a profile is only accepted when its
page title or handle matches the name, and a tie between two is left unresolved.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse

from llm.tavily_grounding import fetch_tavily_pages
from utils.slug import spell_out_letters

PLATFORMS = ("instagram", "linkedin", "facebook")
_DOMAINS = {p: f"{p}.com" for p in PLATFORMS}

_NOT_PROFILES = {
    "instagram": {"p", "reel", "reels", "explore", "tv", "stories", "accounts"},
    "facebook": {
        "events", "groups", "watch", "share", "sharer", "photo", "photo.php",
        "story.php", "profile.php", "pages", "people", "reel", "videos",
        "hashtag", "marketplace", "public", "login",
    },
}
_HANDLE_SUFFIXES = ("", "mtl", "montreal", "ca", "canada", "qc", "org")


def compact(text: str) -> str:
    """Lowercase letters and digits only, accents removed."""
    plain = unicodedata.normalize("NFKD", spell_out_letters(text or ""))
    return "".join(c for c in plain.lower() if c.isalnum())


def _words(text: str) -> str:
    """Lowercase words, accents removed, padded with spaces for whole-word search."""
    plain = unicodedata.normalize("NFKD", spell_out_letters(text or ""))
    letters = "".join(c if c.isalnum() else " " for c in plain.lower() if not unicodedata.combining(c))
    return f" {' '.join(letters.split())} "


def mentions_host(text: str, host: str) -> bool:
    """True when the page names this website (www. or another subdomain included),
    not a longer one that merely contains it."""
    pattern = rf"(?<![\w.-])(?:[\w-]+\.)*{re.escape(host)}(?![\w-]|\.\w)"
    return bool(host) and re.search(pattern, text.lower()) is not None


def mentions_place(text: str, hint: str) -> bool:
    """True when the page names this town as a whole word ("Laval", not "Lavaltrie")."""
    words = _words(hint).strip()
    return bool(words) and f" {words} " in _words(text)


def aliases(name: str, *, drop_article: bool = False) -> set[str]:
    """The forms of a name a profile may use: "A / B", "Long Name (LN)"."""
    parts = re.findall(r"\(([^)]+)\)", name)
    bare = re.sub(r"\([^)]*\)", " ", name)
    parts += [bare, *re.split(r"\s*[/|—–]\s*|\s+-\s+", bare)]
    if drop_article:
        parts += [re.sub(r"^\s*(the|le|la|les)\s+|^\s*l['’]", "", p, flags=re.I) for p in parts]
    return {c for c in (compact(p) for p in parts) if len(c) >= 3}


def profile_url(url: str, platform: str) -> tuple[str, str] | None:
    """(canonical profile URL, handle), or None when *url* is not a profile."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    domain = _DOMAINS[platform]
    if host != domain and not host.endswith("." + domain):
        return None
    path = [s for s in parsed.path.split("/") if s]
    if not path:
        return None
    if platform == "linkedin":
        if len(path) < 2 or path[0] not in ("company", "school", "showcase", "in"):
            return None
        return f"https://www.linkedin.com/{path[0]}/{path[1]}/", path[1]
    if platform == "facebook" and path[0] == "p" and len(path) > 1:
        return f"https://www.facebook.com/p/{path[1]}/", re.sub(r"-\d+$", "", path[1])
    if path[0].lower() in _NOT_PROFILES[platform]:
        return None
    if len(path) > 1 and path[1] not in ("about", "posts", "photos", "videos", "reels", "tagged"):
        return None
    return f"https://www.{domain}/{path[0]}/", path[0]


def _score(
    name: str, handle: str, page: dict, *, website: str | None, hints: list[str], is_artist: bool
) -> int:
    """0 when the profile cannot be trusted; higher with more evidence."""
    head = re.split(r"\(@|\||•|·|\s[-–—]\s|:\s", page.get("title") or "")[0]
    text = f"{page.get('title', '')} {page.get('text', '')}"
    host = (urlparse(website or "").hostname or "").removeprefix("www.")
    context = 3 if mentions_host(text, host) else 0
    # Accents vary between sources: "Montreal" and "Montréal" are one place.
    context += sum(1 for hint in hints if mentions_place(text, hint))

    def matches(wanted: set[str]) -> int:
        by_title = 2 if compact(head) in wanted else 0
        by_handle = 2 if compact(handle) in {w + s for w in wanted for s in _HANDLE_SUFFIXES} else 0
        return by_title + by_handle

    whole = compact(re.sub(r"\([^)]*\)", " ", name))
    # People share names, so an artist's long name is not enough either.
    score = matches({whole}) if len(whole) >= 8 and not is_artist else 0
    if score:
        return score + context
    # A short name, an acronym ("CAP") or one half of "A / B" can be anyone's,
    # and so can a name without its article ("Interstices") or a longer handle
    # that starts with it: all need the context to agree.
    full = aliases(name)
    longer = any(len(w) >= 10 and compact(handle).startswith(w) for w in full)
    score = matches(full) or matches(aliases(name, drop_article=True)) or (2 if longer else 0)
    return score + context if score and context else 0


def pick_profile(
    name: str,
    platform: str,
    pages: list[dict],
    *,
    is_artist: bool = False,
    website: str | None = None,
    hints: list[str] | None = None,
) -> str | None:
    """The single best matching profile URL among search results, else None."""
    scores: dict[str, int] = {}
    for page in pages:
        found = profile_url(page.get("url") or "", platform)
        if not found:
            continue
        url, handle = found
        # A personal LinkedIn page is never an organization's.
        if "linkedin.com/in/" in url and not is_artist:
            continue
        score = _score(name, handle, page, website=website, hints=hints or [], is_artist=is_artist)
        if score > scores.get(url.lower(), 0):
            scores[url.lower()] = score
    if not scores:
        return None
    best = max(scores.values())
    winners = [url for url, score in scores.items() if score == best]
    return winners[0] if len(winners) == 1 else None


def find_profiles(
    name: str,
    *,
    context: str = "",
    is_artist: bool = False,
    website: str | None = None,
    hints: list[str] | None = None,
) -> dict[str, str | None]:
    """Search Tavily: once across all three sites, then once per missing one.

    Raises ``TavilySearchError`` on an outage, so it is not cached as a miss.
    """
    query = f'"{name}" {context}'.strip()

    def search(platforms) -> list[dict]:
        return fetch_tavily_pages(
            query,
            include_domains=[_DOMAINS[p] for p in platforms],
            max_results=10,
            max_page_chars=4000,
        )

    def pick(platform, pages):
        return pick_profile(
            name, platform, pages, is_artist=is_artist, website=website, hints=hints
        )

    pages = search(PLATFORMS)
    found = {p: pick(p, pages) for p in PLATFORMS}
    for platform in PLATFORMS:
        if not found[platform]:
            found[platform] = pick(platform, pages + search([platform]))
    return found


class HandleCache:
    """The social_handles table, keyed by compacted name."""

    def __init__(self, client) -> None:
        self._client = client

    def _table(self):
        return self._client.table("social_handles")

    def check(self) -> None:
        """Fail before any credit is spent if the table (or its newest column) is not there."""
        self._table().select("id,checked_for").limit(1).execute()

    def get(self, name: str) -> dict | None:
        rows = self._table().select("*").eq("name_key", compact(name)).execute().data
        return rows[0] if rows else None

    def save(self, name: str, **fields) -> dict:
        row = {"name_key": compact(name), "name": name, **fields}
        return self._table().upsert(row, on_conflict="name_key").execute().data[0]

    def save_search(
        self, name: str, before: dict | None, profiles: dict, **fields
    ) -> tuple[dict, list[str]]:
        """Save a search's profiles without losing a change made while it ran.

        A platform is only written if it still holds what *before* read, so a
        ``--set`` that finished during the search is kept. Returns the saved row
        and the platforms kept that way.
        """
        short = compact(name)
        first = {"name_key": short, "name": name}
        self._table().upsert(first, on_conflict="name_key", ignore_duplicates=True).execute()
        kept, written, failed = [], [], []
        for platform, value in profiles.items():
            old = (before or {}).get(platform)
            if value == old:
                continue
            # The old profile's tag date is not the new one's; a profile that was
            # tagged gets it back when earlier drafts are counted.
            query = self._table().update({platform: value, f"{platform}_tagged_at": None})
            query = query.eq("name_key", short)
            query = query.is_(platform, "null") if old is None else query.eq(platform, old)
            if query.execute().data:
                written.append(platform)
            else:
                failed.append(platform)
        # A platform someone set by hand while the search ran is kept: one whose
        # write failed because of that change, or one the search left alone (it
        # found nothing, or the same profile). A failed write counts only while
        # the row still marks the platform set by hand: another search that got
        # there first clears the mark when it finishes. (Two searches of one name
        # overlapping so closely that the mark isn't cleared yet is a known limit.)
        current = self.get(name) or {}
        earlier = ((before or {}).get("checked_for") or {}).get("set_by_hand", [])
        for platform in (current.get("checked_for") or {}).get("set_by_hand", []):
            # A failed write to a platform set by hand is that --set (even one
            # that was set by hand before); a search that wins clears the mark.
            if platform in failed or (platform not in earlier and platform not in written):
                kept.append(platform)
        row = self._table().update(fields).eq("name_key", short).execute().data[0]
        return row, kept

    def mark_tagged(
        self, platform: str, post_date: str, *, urls: list[str] = (), names: list[str] = ()
    ) -> None:
        """Record that an issue posted on *post_date* tagged these profiles.

        Each profile keeps the date of the latest issue that tagged it, so
        counting the same draft again changes nothing. *names* is for drafts
        written before profiles were recorded.
        """
        column = f"{platform}_tagged_at"
        for field, values in ((platform, list(urls)), ("name_key", [compact(n) for n in names])):
            if not values:
                continue
            for stale in ("never", "older"):
                query = self._table().update({column: post_date}).in_(field, values)
                query = query.is_(column, "null") if stale == "never" else query.lt(column, post_date)
                query.execute()
