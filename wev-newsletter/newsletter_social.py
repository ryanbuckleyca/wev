#!/usr/bin/env python
"""Draft the Instagram, LinkedIn and Facebook posts for a newsletter issue.

Run from the repo root with the scraper's Python. Profiles found are kept
in the main local database (social_handles).

    wev-scraper/venv/bin/python wev-newsletter/newsletter_social.py URL
    wev-scraper/venv/bin/python wev-newsletter/newsletter_social.py URL --photo 1
    wev-scraper/venv/bin/python wev-newsletter/newsletter_social.py URL --drop "Name" --add "Name"
    wev-scraper/venv/bin/python wev-newsletter/newsletter_social.py --set "Name" instagram=@handle

Drafting an issue counts the tags of earlier issues' drafts as posted, so
those profiles give way to new ones when a platform's limit is reached.

Drafts and a review list of every profile are written to
wev-newsletter/drafts/<slug>/. Check that list before posting.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import requests

HERE = Path(__file__).resolve().parent
# Tavily, LLM and database helpers are the scraper's.
sys.path.insert(0, str(HERE.parent / "wev-scraper"))

from social_handles import (  # noqa: E402
    PLATFORMS,
    HandleCache,
    compact,
    find_profiles,
    profile_url,
)

OUT = HERE / "drafts"

# Checked December 2026. Instagram: 20 mentions, 5 hashtags. LinkedIn: 40
# mentions (stated for Page posts), no hashtag cap. Facebook publishes neither,
# so 25 mentions is a cautious figure; hashtag counts there are our choice.
LIMITS = {
    "instagram": {"mentions": 20, "hashtags": 5, "chars": 2200},
    "linkedin": {"mentions": 40, "hashtags": 8, "chars": 3000},
    "facebook": {"mentions": 25, "hashtags": 10, "chars": 63206},
}


@dataclass
class Mention:
    name: str
    section: str  # "art" or "jobs"
    context: str = ""
    website: str | None = None
    location: str | None = None
    is_artist: bool = False
    work: str = ""  # the credited work's title, which an artist's page should mention


class _Blocks(HTMLParser):
    """Flatten the post into (tag, text, links); <br> becomes a newline."""

    BLOCKS = {"h1", "h2", "h3", "h4", "p", "li", "figcaption"}

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[tuple[str, str, list[tuple[str, str]]]] = []
        self._tag: str | None = None
        self._text: list[str] = []
        self._links: list[list[str]] = []
        self._href: str | None = None

    def _flush(self) -> None:
        text = "".join(self._text).replace("\xa0", " ").strip()
        if self._tag and text:
            links = [(href, label.strip()) for href, label in self._links]
            self.blocks.append((self._tag, text, links))
        self._tag, self._text, self._links = None, [], []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCKS:
            self._flush()
            self._tag = tag
        elif tag == "br":
            self._text.append("\n")
        elif tag == "a" and self._tag:
            self._href = dict(attrs).get("href")
            if self._href:
                self._links.append([self._href, ""])

    def handle_endtag(self, tag):
        if tag == "a":
            self._href = None
        elif tag == self._tag:
            self._flush()

    def handle_data(self, data):
        if self._tag:
            self._text.append(data)
            if self._href:
                self._links[-1][1] += data


def _credits(line: str, links: list[tuple[str, str]]) -> list[str]:
    """Names after "by" on a line that names a linked work."""
    after = None
    for _, label in links:
        if label and label in line:
            after = line.split(label, 1)[1]
            break
    if after is None:
        after = line if "directed by" in line else ""
    match = re.search(r"\bby\s+(.+)$", after)
    if not match:
        return []
    # "Florence and the Machine" is one name, "Hayes and Kaba" two.
    names = re.split(r",\s*|\s+(?:and|&)\s+(?!the\s)", match.group(1))
    return [n.strip(" .;") for n in names if n.strip(" .;")]


def parse_post(html: str) -> tuple[list[Mention], list[str], str]:
    """(mentions, photo credits, article text without the job list)."""
    parser = _Blocks()
    parser.feed(html)
    parser.close()

    mentions: list[Mention] = []
    photos: list[str] = []
    article: list[str] = []
    section = ""
    previous: tuple[str, list] = ("", [])
    for tag, text, links in parser.blocks:
        if tag == "figcaption":
            if re.match(r"(photo|image|illustration)\b", text, re.I) and text not in photos:
                photos.append(text)
            continue
        if tag in ("h1", "h2", "h3"):
            section = text.lower()
        if "threads in motion" not in section:
            article.append(text)

        if "hands at the loom" in section and text.startswith("Mission:") and previous[0]:
            name, prev_links = previous
            href = None
            if prev_links:
                href, name = prev_links[0][0], prev_links[0][1] or name
            mentions.append(Mention(name.strip(), "art", website=href))
        elif re.search(r"new colou?rs", section) and tag != "h3":
            for line in text.split("\n"):
                work = next((label for _, label in links if label and label in line), "")
                for name in _credits(line, links):
                    mentions.append(
                        Mention(name, "art", context=line.strip(), is_artist=True, work=work)
                    )
        elif "threads in motion" in section:
            for line in text.split("\n"):
                who = re.match(r"\s*Who:\s*(.+)", line)
                where = re.match(r"\s*Where:\s*(.+)", line)
                if who:
                    mentions.append(Mention(who.group(1).strip(), "jobs"))
                elif where and mentions and mentions[-1].section == "jobs":
                    mentions[-1].location = where.group(1).strip()
        previous = (text, links)

    unique: dict[str, Mention] = {}
    for mention in mentions:
        unique.setdefault(f"{mention.section}:{compact(mention.name)}", mention)
    return list(unique.values()), photos, "\n".join(article)


def choose_tags(mentions: list[Mention], rows: dict[str, dict], platform: str) -> set[str]:
    """Keys to tag: all that fit, never-tagged ones first when they do not."""
    candidates: list[str] = []
    for mention in mentions:  # featured sections come before jobs
        key = compact(mention.name)
        if rows.get(key, {}).get(platform) and key not in candidates:
            candidates.append(key)
    candidates.sort(key=lambda k: bool(rows[k].get(f"{platform}_tagged_at")))
    return set(candidates[: LIMITS[platform]["mentions"]])


def _join(names: list[str]) -> str:
    if len(names) < 3:
        return " and ".join(names)
    return ", ".join(names[:-1]) + ", and " + names[-1]


def build_post(
    platform: str,
    mentions: list[Mention],
    rows: dict[str, dict],
    copy: dict,
    link: str,
    photo: str | None,
) -> str:
    tags = choose_tags(mentions, rows, platform)
    used: set[str] = set()

    def show(mention: Mention) -> str:
        key = compact(mention.name)
        if key not in tags or key in used:
            return mention.name
        used.add(key)
        if platform == "instagram":
            return "@" + profile_url(rows[key][platform], platform)[1]
        return "@" + mention.name  # re-pick from the dropdown when posting

    art = [show(m) for m in mentions if m.section == "art"]
    jobs = [show(m) for m in mentions if m.section == "jobs"]
    blocks = [
        f'"{copy["quote"]}"',
        copy["intro"],
        f"Art and inspiration by {_join(art)}" if art else "",
        f"Jobs by {_join(jobs)}" if jobs else "",
        f"Read more: {link}",
        photo or "",
        " ".join(copy["hashtags"][: LIMITS[platform]["hashtags"]]),
    ]
    return "\n\n".join(b for b in blocks if b) + "\n"


def _plain(text: str) -> str:
    text = text.translate(str.maketrans("‘’“”", "''\"\""))
    return " ".join(text.split()).lower()


def write_copy(title: str, article: str, used_hashtags: list[str]) -> dict:
    """Quote, intro and hashtags from the article, using the repo's LLM chain."""
    from llm.factory import get_fallback_llm_provider

    provider = get_fallback_llm_provider()
    if not provider:
        sys.exit("No LLM available (set GEMINI_API_KEY).")
    prompt = f"""You are drafting social media posts for a newsletter about the
social and solidarity economy (SSE). Reply with JSON only:
{{"quote": "...", "intro": "...", "hashtags": ["#...", ...]}}

quote: the catchiest sentence or two, copied word for word from the article.
intro: one or two sentences starting "In this issue" (or similar) on what it covers.
hashtags: 10, most relevant first, specific to this article yet connected to the
SSE and to work (in the spirit of #LabourOfLove #FutureOfWork #Degrowth).
Avoid these, used in earlier issues: {" ".join(used_hashtags) or "none"}

TITLE: {title}
ARTICLE:
{article[:20000]}"""
    best = None
    for _ in range(2):
        raw = provider.complete(prompt)
        match = re.search(r"\{.*\}", raw or "", re.S)
        try:
            copy = json.loads(match.group(0)) if match else {}
        except json.JSONDecodeError:
            continue
        if (
            all(copy.get(k) for k in ("quote", "intro", "hashtags"))
            and isinstance(copy["quote"], str)
            and isinstance(copy["intro"], str)
            and isinstance(copy["hashtags"], list)
            and all(isinstance(tag, str) for tag in copy["hashtags"])
        ):
            copy["quote"] = copy["quote"].strip().strip('"“”')
            copy["verbatim"] = _plain(copy["quote"]) in _plain(article)
            if copy["verbatim"]:
                return copy
            best = copy
    if best is None:
        sys.exit("The LLM did not return usable copy; run again.")
    return best


def choose_photo(photos: list[str], choice: int | None) -> str | None:
    if len(photos) <= 1:
        return photos[0] if photos else None
    listing = "\n".join(f"  {i}. {p}" for i, p in enumerate(photos, 1))
    if choice is None:
        if not sys.stdin.isatty():
            sys.exit(f"Several images. Run again with --photo N:\n{listing}")
        choice = int(input(f"Which image goes with the post?\n{listing}\nNumber: "))
    if not 1 <= choice <= len(photos):
        sys.exit(f"--photo must be 1 to {len(photos)}")
    return photos[choice - 1]


def fetch_post(url: str) -> tuple[dict, str]:
    parsed = urlparse(url)
    match = re.match(r"/p/([^/]+)", parsed.path)
    if not match:
        sys.exit("Expected a post link like https://name.substack.com/p/slug")
    slug = match.group(1)
    # The slug names the drafts folder: letters, digits, dashes and underscores only, so it
    # can never be "." or ".." and point at the drafts folder or above it.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", slug):
        sys.exit(f"Not a post slug: {slug!r}")
    resp = requests.get(f"https://{parsed.netloc}/api/v1/posts/{slug}", timeout=30)
    resp.raise_for_status()
    return resp.json(), slug


def _host(url: str | None) -> str | None:
    return (urlparse(url or "").hostname or "").removeprefix("www.") or None


def other_subject(checked: dict | None, subject: dict) -> str | None:
    """Why a saved profile was checked for someone else, or None when it may be reused.

    The same organization record settles it; otherwise an artist is not an
    organization, and two different websites are two different subjects.
    """
    if not checked or "kind" not in checked:  # saved before this was recorded
        return None
    ids = (checked.get("organization_id"), subject["organization_id"])
    if all(ids):
        return None if ids[0] == ids[1] else f"organization #{ids[0]}"
    if checked.get("kind") != subject["kind"]:
        return f"an {checked.get('kind')}"
    sites = (checked.get("website"), subject["website"])
    if all(sites) and sites[0] != sites[1]:
        return sites[0]
    return None


def resolve(mention: Mention, cache: HandleCache, orgs, refresh: bool) -> dict:
    """The cached row for a mention, searching only when there is none."""
    row = cache.get(mention.name)
    matches = orgs.find_by_name(mention.name)
    org = matches[0] if len(matches) == 1 else {}
    website = org.get("website") or mention.website
    is_artist = mention.is_artist and not org
    subject = {
        "kind": "artist" if is_artist else "organization",
        "organization_id": org.get("id"),
        "website": _host(website),
    }
    checked = (row or {}).get("checked_for") or {}
    other = other_subject(checked, subject)
    # Profiles set by hand are for whoever has the name; searched ones are only
    # for the subject they were searched for.
    # "" ("none") is only ever set by hand, including in rows saved before
    # set_by_hand was recorded.
    by_hand = {p for p in checked.get("set_by_hand", []) if p in PLATFORMS} | {
        p for p in PLATFORMS if (row or {}).get(p) == ""
    }
    if row and row.get("searched_at") and not refresh:
        if not other:
            return row
        # Same short name, someone else: a wrong tag is worse than none.
        return {
            **row,
            **{p: None for p in PLATFORMS if p not in by_hand},
            "conflict": f"saved for {other}, not this one;"
            f' run with --refresh "{mention.name}" to search for this one',
            "conflict_platforms": [p for p in PLATFORMS if p not in by_hand],
        }
    location = mention.location or org.get("location")
    town = re.split(r"[,/(]", location)[-1 if "/" in location else 0].strip() if location else ""
    work = mention.context[:120] if mention.is_artist else ""
    print(f"  searching: {mention.name}")
    found = find_profiles(
        mention.name,
        context=" ".join(p for p in (work, town, subject["website"]) if p),
        is_artist=is_artist,
        website=website,
        hints=[town, mention.work],
    )
    # A stored profile (entered by hand or imported) wins, unless a refresh
    # finds a new one. Another subject's profiles are not carried over.
    # "" means "none", set by hand: it stays even through a refresh.
    prior = {p: row[p] for p in by_hand} if other else (row or {})
    found = {
        p: "" if prior.get(p) == "" else (url if refresh else None) or prior.get(p) or url
        for p, url in found.items()
    }
    # A hand-set profile a refresh replaced is a searched one now.
    by_hand = {p for p in by_hand if found.get(p) == prior.get(p)}
    if not other and all(found.get(p, prior.get(p)) == prior.get(p) for p in PLATFORMS):
        # The same subject and every profile kept as it was: what this search
        # couldn't tell (no single organization match, no website) keeps what
        # was known before, so the kept profiles still clash with a different
        # subject later. A new profile is only for what this search knew.
        subject = {
            **subject,
            "organization_id": subject["organization_id"] or checked.get("organization_id"),
            "website": subject["website"] or checked.get("website"),
        }
    saved, kept = cache.save_search(
        mention.name,
        row,
        found,
        # No single match this time (none, or one per location) keeps the
        # organization the name was linked to before.
        organization_id=org.get("id") or (None if other else (row or {}).get("organization_id")),
        searched_at=datetime.now(timezone.utc).isoformat(),
        checked_for={**subject, "set_by_hand": sorted(by_hand)} if by_hand else subject,
    )
    for platform in kept:
        print(f"  kept your change to {platform} for {mention.name}, made during the search")
    if kept:
        # Those were set by hand while the search ran.
        saved = cache.save(
            mention.name, checked_for={**subject, "set_by_hand": sorted(by_hand | set(kept))}
        )
    return saved


def resolve_all(mentions: list[Mention], cache: HandleCache, orgs, refresh: set[str]) -> dict:
    """Each mention's row, by short name.

    Two mentions can share a short name (an artist and a job). If either one is
    a conflict, the conflict is kept: a wrong tag is worse than none.
    """
    rows: dict[str, dict] = {}
    for m in mentions:
        key = compact(m.name)
        # A refresh searches once, for the first mention. A second mention of
        # the name is then checked against what that search saved.
        row = resolve(m, cache, orgs, key in refresh and key not in rows)
        if key not in rows or row.get("conflict"):
            rows[key] = row
    return rows


def set_handles(cache: HandleCache, name: str, pairs: list[str]) -> None:
    fields = {}
    for pair in pairs:
        platform, _, value = pair.partition("=")
        if platform not in PLATFORMS or not value:
            sys.exit(f"Use instagram=, linkedin= or facebook= (got {pair!r})")
        if value == "none":
            # "" (not null) marks a deliberate "none", so a search never fills it in.
            fields[platform] = ""
            continue
        if platform == "instagram" and not value.startswith("http"):
            value = f"https://www.instagram.com/{value.lstrip('@')}/"
        found = profile_url(value, platform)
        if not found:
            sys.exit(f"Not a {platform} profile link: {value}")
        fields[platform] = found[0]
    before = cache.get(name) or {}
    for platform in [p for p in PLATFORMS if p in fields]:
        if fields[platform] != before.get(platform):
            # The old profile's tag date is not the new one's.
            fields[f"{platform}_tagged_at"] = None
    # Set by hand: used for whoever has the name, even where the row was
    # searched for someone else. The row's other, searched, profiles stay tied
    # to the subject they were searched for.
    # A row never searched gets only the list: with no "kind" it still counts
    # as unchecked, and its first search keeps these as set by hand.
    checked = before.get("checked_for") or {}
    hand = set(checked.get("set_by_hand", [])) | {p for p in PLATFORMS if p in fields}
    fields["checked_for"] = {**checked, "set_by_hand": sorted(hand)}
    cache.save(name, **fields)
    print(f"Saved {name}: { {p: v for p, v in fields.items() if p in PLATFORMS} }")


def _manifests() -> list[tuple[Path, dict]]:
    """Every issue's manifest, leaving out a redraft still being written."""
    return [
        (path, json.loads(path.read_text()))
        for path in sorted(OUT.glob("*/manifest.json"))
        if not path.parent.name.startswith(".")
    ]


def used_hashtags(slug: str) -> list[str]:
    tags: list[str] = []
    for path, manifest in _manifests():
        if path.parent.name != slug:
            tags += manifest.get("hashtags", [])
    return sorted(set(tags))


def earlier_posted(post_date: str) -> list[tuple]:
    """Earlier issues' drafts, counted as posted, as (path, manifest).

    Only older issues, so redrafting one (or an old one) marks nothing newer.
    All of them every time: counting is safe to repeat, so the database catches
    up after a restore or when another checkout's drafts are used.
    """
    return [
        (path, manifest)
        for path, manifest in _manifests()
        # Drafts written before profiles were recorded say when they were counted.
        if manifest["post_date"] < post_date
        and not (manifest.get("marked") and _legacy(manifest))
    ]


def _legacy(manifest: dict) -> bool:
    """True for a draft that recorded names (a list), not the profiles tagged."""
    return any(isinstance(tagged, list) for tagged in manifest["tagged"].values())


def apply_earlier_tags(rows: dict[str, dict], pending: list[tuple]) -> None:
    """Count earlier drafts' tags in memory, so this draft's choice already sees them.

    A profile is credited, not a name: if a name's profile was corrected since,
    the new profile has not been tagged.
    """
    for _, manifest in pending:
        for platform, tagged in manifest["tagged"].items():
            for key, row in rows.items():
                if isinstance(tagged, list):
                    hit = key in {compact(n) for n in tagged}
                else:
                    hit = bool(row.get(platform)) and row.get(platform) in tagged.values()
                if hit and not row.get(f"{platform}_tagged_at"):
                    row[f"{platform}_tagged_at"] = manifest["post_date"]


def mark_earlier_posted(cache: HandleCache, pending: list[tuple]) -> None:
    """Save earlier drafts' tags, once this draft has been written."""
    for path, manifest in pending:
        for platform, tagged in manifest["tagged"].items():
            if isinstance(tagged, list):
                cache.mark_tagged(platform, manifest["post_date"], names=tagged)
            else:
                cache.mark_tagged(platform, manifest["post_date"], urls=list(tagged.values()))
        if _legacy(manifest):
            # Its names are counted once: a name's profile may have changed since.
            # Marked only if no other run replaced it meanwhile (a redraft's
            # manifest describes its own posts).
            with drafts_lock():
                try:
                    unchanged = json.loads(path.read_text()) == manifest
                except (FileNotFoundError, json.JSONDecodeError):
                    unchanged = False
                if unchanged:
                    # Written whole or not at all: a half-written manifest would
                    # stop every later run.
                    tmp = path.with_name(".manifest.json.tmp")
                    tmp.write_text(json.dumps({**manifest, "marked": True}, indent=2))
                    os.replace(tmp, path)
    if pending:
        print(f"Counted as posted: {len(pending)} earlier draft(s)")


@contextlib.contextmanager
def drafts_lock():
    """Let one run at a time swap or recover draft folders.

    Another run waits here instead of seeing a swap half done. The lock is
    released when the run ends, even if it crashes.
    """
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / ".lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def recover_drafts(slug: str = "*") -> None:
    """Finish or undo a redraft that was interrupted while swapping folders.

    Call it holding drafts_lock, so no other run is in the middle of a swap.
    """
    for old in OUT.glob(f".{slug}.old"):
        folder = OUT / old.name[1 : -len(".old")]
        if folder.exists():
            shutil.rmtree(old)
        else:
            old.rename(folder)
    for new in OUT.glob(f".{slug}.new"):
        shutil.rmtree(new)


def write_drafts(folder: Path, files: dict[str, str]) -> None:
    """Replace the folder's drafts as one complete set, never a mix of old and new."""
    with drafts_lock():
        recover_drafts(folder.name)
        new = folder.with_name(f".{folder.name}.new")
        old = folder.with_name(f".{folder.name}.old")
        new.mkdir(parents=True)
        for name, text in files.items():
            (new / name).write_text(text)
        if folder.exists():
            folder.rename(old)
        new.rename(folder)
        if old.exists():
            shutil.rmtree(old)


def review_line(row: dict, platform: str) -> str:
    if row.get("conflict") and platform in row.get("conflict_platforms", PLATFORMS):
        return f"- {platform}: not used, {row['conflict']}"
    value = row.get(platform)
    return f"- {platform}: {value or ('none (set by hand)' if value == '' else 'not found')}"


def draft_files(
    post: dict, mentions: list[Mention], rows: dict[str, dict], copy: dict, link: str, photo
) -> dict[str, str]:
    """Every file of one draft: the three posts, review.md and manifest.json."""
    review = [f"# {post['title']}", ""]
    if not copy["verbatim"]:
        review += ["**The quote is not word for word from the post. Fix it.**", ""]
    for mention in mentions:
        row = rows[compact(mention.name)]
        review.append(f"## {mention.name} ({mention.section})")
        review += [review_line(row, p) for p in PLATFORMS]
        review.append("")
    files = {}
    tagged = {}
    for platform in PLATFORMS:
        text = build_post(platform, mentions, rows, copy, link, photo)
        files[f"{platform}.txt"] = text
        keys = choose_tags(mentions, rows, platform)
        # The profile tagged, not only the name, is what later issues credit.
        tagged[platform] = {key: rows[key][platform] for key in sorted(keys)}
        over = len(text) - LIMITS[platform]["chars"]
        print(f"{platform}: {len(keys)} tags" + (f", {over} characters too long" if over > 0 else ""))
    files["review.md"] = "\n".join(review)
    files["manifest.json"] = json.dumps(
        {"post_date": post["post_date"], "tagged": tagged, "hashtags": copy["hashtags"]},
        indent=2,
    )
    return files


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("url", nargs="?", help="Substack post link")
    ap.add_argument("--photo", type=int, help="which image to credit")
    ap.add_argument("--add", action="append", default=[], help="also credit under art")
    ap.add_argument("--drop", action="append", default=[], help="leave a name out")
    ap.add_argument("--refresh", action="append", default=[], help="search a name again")
    ap.add_argument("--set", nargs="+", metavar=("NAME", "PLATFORM=VALUE"), dest="set_")
    args = ap.parse_args()

    from settings import ensure_env_loaded

    ensure_env_loaded()
    from utils.db import get_supabase_client
    from utils.organization_repository import OrganizationRepository

    client = get_supabase_client()
    cache = HandleCache(client)
    try:
        cache.check()
    except Exception as exc:
        sys.exit(f"Cannot read social_handles (is the migration applied?): {exc}")

    if args.set_:
        set_handles(cache, args.set_[0], args.set_[1:])
        return
    if not args.url:
        ap.error("a post link is required")

    post, slug = fetch_post(args.url)
    folder = OUT / slug
    with drafts_lock():
        recover_drafts()
        # Read earlier drafts while no other run is swapping one of them.
        pending = earlier_posted(post["post_date"])
    mentions, photos, article = parse_post(post["body_html"])
    photo = choose_photo(photos, args.photo)
    dropped = {compact(n) for n in args.drop}
    mentions += [Mention(n, "art", is_artist=True) for n in args.add]
    mentions = sorted(
        (m for m in mentions if compact(m.name) not in dropped),
        key=lambda m: m.section != "art",
    )
    if not mentions:
        sys.exit("No names found. Are the section headings unchanged?")

    orgs = OrganizationRepository(client)
    refresh = {compact(n) for n in args.refresh}
    rows = resolve_all(mentions, cache, orgs, refresh)
    apply_earlier_tags(rows, pending)

    # Read after the search, so hashtags from runs that finished meanwhile count too.
    with drafts_lock():
        hashtags = used_hashtags(slug)
    copy = write_copy(post["title"], article, hashtags)
    files = draft_files(post, mentions, rows, copy, args.url, photo)
    write_drafts(folder, files)
    # Only now that this draft is written do earlier drafts count as posted.
    mark_earlier_posted(cache, pending)
    print(f"\nDrafts in {folder}\nCheck review.md before posting.")
    print("LinkedIn and Facebook: retype each @Name and pick it from the dropdown.")


if __name__ == "__main__":
    main()
