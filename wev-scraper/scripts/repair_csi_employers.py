"""Re-link CSI jobs to the employer named on their own listing card.

Before #267 the CSI scraper gave every job the last card's "Hosted by", so
most saved CSI jobs name an employer the posting never mentions. A normal
scrape skips saved jobs, so it does not repair them. (Since the board's
December 2026 redesign the job page names the employer too, "Submitted by",
so rescrape_single_job can now fix one job, contract type included.)

This reads the live board with the fixed card reader and compares each saved
CSI job with its card. Jobs no longer on the board are listed with whether
their stored employer is named anywhere in the posting text, for a person to
check. Nothing is written without --apply.

Usage (from wev-scraper/):
    venv/bin/python -m scripts.repair_csi_employers [--prod]          # report only
    venv/bin/python -m scripts.repair_csi_employers --prod --apply    # re-link

With --apply each listed job gets its card's employer. The contract type is
re-linked only when the card shows one: the redesigned cards do not, so it is
left as stored and the report says so (rescrape_single_job reads it from the
job page).
Locations are only reported: a card's location is sometimes the CSI building
("spadina") rather than where the job is. Writes
reviews/csi_employers_<time>.md, and with --apply a list of the
re-linked job ids for the follow-up AI pass (the script prints the commands).
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from settings import ensure_env_loaded

ensure_env_loaded()

from utils.env import is_truthy_env  # noqa: E402
from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run  # noqa: E402

# Ask before writing to production however it was chosen: --prod, or
# USE_PROD_DB=1 already set in the environment.
if "--apply" in sys.argv[1:] and ("--prod" in sys.argv[1:] or is_truthy_env("USE_PROD_DB")):
    confirm_prod_run(full_prod=True)
if "--prod" in sys.argv[1:]:
    bootstrap_prod_from_argv(sys.argv, Path(__file__))

from utils.db import supabase  # noqa: E402
from utils.normalize import normalize_employment_type  # noqa: E402
from utils.organization_cache import (  # noqa: E402
    clean_organization_display_name,
    names_equivalent,
)
from utils.slug import nfkd_to_ascii  # noqa: E402

SOURCE_SLUG = "csi"
_MAX_LOAD_MORE = 60  # the board loads about 12 cards per click
_REVIEWS = Path(__file__).resolve().parents[1] / "reviews"


def url_key(url: str | None) -> str:
    """The same job's URL however it was written: no scheme, www or end slash."""
    text = (url or "").strip().lower()
    text = re.sub(r"^https?://(www\.)?", "", text)
    return text.split("#", 1)[0].split("?", 1)[0].rstrip("/")


def named_in_text(org: dict | None, text: str | None) -> bool:
    """True when the employer's name, or one of its other names, is in the text."""
    if not org or not text:
        return False

    def plain(s: str) -> str:
        return " ".join(re.findall(r"[a-z0-9]+", nfkd_to_ascii(s).lower()))

    haystack = f" {plain(re.sub(r'<[^>]+>', ' ', text))} "
    names = [org.get("name") or ""] + list(org.get("alternative_names") or [])
    return any(len(plain(n)) > 2 and f" {plain(n)} " in haystack for n in names)


def compare(jobs: list[dict], cards: dict[str, dict], orgs: dict[int, dict]) -> dict[str, list]:
    """Sort saved jobs into: right already, to re-link, and no longer listed."""
    result: dict[str, list] = {"right": [], "relink": [], "unlisted": []}
    for job in jobs:
        org_id = job.get("organization_id")
        org = orgs.get(org_id) if org_id is not None else None
        card = cards.get(url_key(job.get("listing_url")))
        if card is None:
            result["unlisted"].append({"job": job, "org": org, "named": named_in_text(org, job.get("description"))})
            continue
        host = clean_organization_display_name(card.get("organization"))
        if not host:
            result["unlisted"].append({"job": job, "org": org, "named": named_in_text(org, job.get("description")), "no_host": True})
        elif org and names_equivalent(org, host):
            result["right"].append({"job": job, "org": org, "card": card})
        else:
            result["relink"].append({"job": job, "org": org, "card": card, "host": host})
    return result


def read_board(source: dict) -> dict[str, dict]:
    """Every card on the live CSI board: URL key -> {url, organization, ...}."""
    from scrapers.registry import get_scraper_class

    scraper_class = get_scraper_class(source)
    if scraper_class is None:
        raise SystemExit(f"No scraper registered for {source.get('slug')!r}.")
    scraper = scraper_class(source)
    page = scraper.start_browser(headless=True)
    try:
        scraper.open_listings_page(page)
        clicks = 0
        while clicks < _MAX_LOAD_MORE and scraper.has_next_page(page):
            scraper.go_next_page(page)  # "Load More" adds cards to the same page
            clicks += 1
        cards = {}
        for item in scraper.get_listing_items(page).all():
            url = scraper.get_job_url(item)
            if url:
                cards[url_key(url)] = {"url": url, **scraper.get_listing_data(item)}
        return cards
    finally:
        scraper.close_browser()


def _fetch_all(query) -> list[dict]:
    rows, start, page = [], 0, 1000
    while True:
        batch = query.range(start, start + page - 1).execute().data or []
        rows.extend(batch)
        if len(batch) < page:
            return rows
        start += page


def _org_label(org: dict | None) -> str:
    return f"{org['name']} (#{org['id']})" if org else "(none)"


def existing_employers(names: set[str]) -> dict[str, list[dict]]:
    """Employers already in the database under each name (read only)."""
    from utils.organization_repository import OrganizationRepository

    repo = OrganizationRepository(supabase)
    return {name: repo.find_by_name(name) for name in names}


def write_report(result: dict[str, list], board_size: int, existing: dict[str, list[dict]]) -> Path:
    _REVIEWS.mkdir(exist_ok=True)
    path = _REVIEWS / f"csi_employers_{datetime.now():%Y-%m-%d_%H%M%S}.md"
    lines = [
        "# CSI employers",
        "",
        f"Cards on the live board: {board_size}. Saved CSI jobs: "
        f"{sum(len(v) for v in result.values())}. Right already: {len(result['right'])}. "
        f"To re-link: {len(result['relink'])}. Not on the board: {len(result['unlisted'])}.",
        "",
        "## To re-link (the card names a different employer)",
        "",
    ]
    for r in result["relink"]:
        lines.append(f"- {r['job']['job_title']} ({r['job']['id']})")
        lines.append(f"  - stored: {_org_label(r['org'])}")
        found = existing.get(r["host"]) or []
        where = ", ".join(_org_label(o) for o in found) if found else "new: would be created and assessed"
        lines.append(f"  - card:   {r['host']} ({where})")
        card_place = (r["card"].get("location") or "").strip()
        if card_place and card_place != (r["job"].get("location") or "").strip():
            lines.append(f"  - place (not changed): stored {r['job'].get('location') or '(none)'}, card {card_place}")
        if not normalize_employment_type(r["card"].get("employment_type")):
            lines.append(
                f"  - contract type (not changed): stored {r['job'].get('employment_type') or '(none)'}; "
                "the card shows none (rescrape_single_job reads it from the job page)"
            )
    lines += [
        "",
        "## Not on the board any more (check by hand)",
        "",
        "\"named\" says whether the stored employer appears anywhere in the posting text.",
        "",
    ]
    for r in result["unlisted"]:
        why = "card has no employer" if r.get("no_host") else ("named" if r["named"] else "NOT named")
        lines.append(f"- {r['job']['job_title']} ({r['job']['id']}): {_org_label(r['org'])}, {why}")
        lines.append(f"  - {r['job'].get('listing_url')}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def relink_update(org_id: int, host: str, card: dict) -> dict:
    """The columns to write when a job moves to its card's employer.

    The job's SSE answer was made for the old employer: it is cleared, so the
    move is not refused (an SSE job must have an SSE employer) and the job waits
    for a new answer, from the follow-up AI pass or the next catch-up.
    """
    update: dict = {"organization_id": org_id, "organization": host, "is_sse": None}
    contract = normalize_employment_type(card.get("employment_type"))
    if contract:
        update["employment_type"] = contract
    return update


def relink(rows: list[dict], ids_path: Path) -> list[str]:
    """Point each job at its card's employer; returns the ids changed.

    Each id is added to ids_path as soon as its job is written, so a run that
    stops part way still leaves the list of jobs that need the follow-up pass.
    """
    from utils.organization_resolver import create_resolver

    resolver = create_resolver()
    changed = []
    for r in rows:
        job, card = r["job"], r["card"]
        org_id = resolver.resolve(
            raw_name=r["host"],
            location=card.get("location"),
            job_title=job.get("job_title") or "",
            description=job.get("description") or "",
            job_id=job["id"],
        )
        if org_id is None:
            print(f"  ✗ no employer found or made for {r['host']!r}: {job['id']} left as it is")
            continue
        if org_id == job.get("organization_id"):
            # The card's name is another spelling of the stored employer.
            print(f"  = {job['job_title']}: already linked to {r['host']!r} (#{org_id})")
            continue
        query = supabase.table("jobs").update(relink_update(org_id, r["host"], card)).eq("id", job["id"])
        # Only if the job still has the employer this run compared: a newer
        # change (another run, a merge of duplicate employers) is not overwritten.
        old_id = job.get("organization_id")
        query = query.eq("organization_id", old_id) if old_id is not None else query.is_("organization_id", "null")
        try:
            written = query.execute().data
        except Exception as exc:  # noqa: BLE001 - report it and go on with the rest
            print(f"  ✗ {job['id']} not changed: {exc}")
            continue
        if not written:
            print(f"  ✗ {job['id']} not changed: its employer changed since it was compared")
            continue
        changed.append(job["id"])
        with ids_path.open("a", encoding="utf-8") as f:
            f.write(f"{job['id']}\n")
        print(f"  ✓ {job['job_title']}: {_org_label(r['org'])} -> {r['host']} (#{org_id})")
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n", 1)[0],
        allow_abbrev=False,  # --app must not count as --apply: the YES prompt looks for "--apply"
    )
    parser.add_argument("--prod", action="store_true", help="Use the production database")
    parser.add_argument("--apply", action="store_true", help="Re-link the jobs (default: report only)")
    args = parser.parse_args(argv)

    source = (
        supabase.table("sources").select("id, name, url, slug").eq("slug", SOURCE_SLUG).limit(1).execute().data
    )
    if not source:
        print(f"Source {SOURCE_SLUG!r} not found.")
        return 1
    source = source[0]
    jobs = _fetch_all(
        supabase.table("jobs")
        .select("id, job_title, listing_url, organization_id, description, location, employment_type")
        .eq("source_id", source["id"])
        .order("id")
    )
    org_ids = sorted({j["organization_id"] for j in jobs if j.get("organization_id")})
    orgs = {
        o["id"]: o
        for o in (
            supabase.table("organizations").select("id, name, alternative_names").in_("id", org_ids).execute().data
            if org_ids
            else []
        )
    }

    cards = read_board(source)
    if not cards:
        print("The board showed no cards: nothing compared. Is the site up?")
        return 1
    result = compare(jobs, cards, orgs)
    path = write_report(result, len(cards), existing_employers({r["host"] for r in result["relink"]}))
    print(
        f"{len(jobs)} saved CSI jobs: {len(result['right'])} right, {len(result['relink'])} to re-link, "
        f"{len(result['unlisted'])} not on the board. Report: {path}"
    )
    if not args.apply or not result["relink"]:
        return 0

    ids_path = path.with_suffix(".relinked.txt")
    changed = relink(result["relink"], ids_path)
    print(f"\nRe-linked {len(changed)} jobs ({ids_path}). Their SSE status and summary depend on the employer:")
    flag = " --prod" if args.prod else ""
    print(
        f"  CONFIRM_PROD_RUN=YES venv/bin/python -m scripts.unified_post_processor{flag} --task all "
        f"--force-reextract-skills --job-id $(cat {ids_path})"
    )
    print(f"  venv/bin/python -m scripts.tag_esco_skills_vector{flag} --retag --job-ids $(cat {ids_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
