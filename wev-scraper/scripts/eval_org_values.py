#!/usr/bin/env python
"""Score the published-values step against the Opus-reviewed gold set.

No database. For each gold org: run utils.org_values with its website (Tavily on
the employer domain → model → verbatim check), then compare with
tests/fixtures/org_values_gold.json.

Detection metrics (did we find that the org publishes values at all?)
  org precision  = of orgs we marked extracted, share the gold also marks extracted
  org recall     = of gold-extracted orgs, share we extracted
  false extract  = gold-absent orgs we filled (the failure that matters most)

List-correctness metrics (is the list we returned the right one?)
  item recall    = of gold labels, share we returned verbatim
  item precision = of labels we returned for gold-extracted orgs with complete
                   gold lists, share that match a gold label
  lists correct  = gold-extracted orgs with a complete gold list whose returned
                   list has every gold label, no extra label and a source on
                   the employer's own site; list accuracy = lists correct /
                   gold-extracted orgs with complete gold lists (partial gold
                   lists can't confirm an exact list, so they count only in
                   item recall)
  off-site source = extracted orgs whose source page is not on the employer's site

    python scripts/eval_org_values.py                  # flash-lite (default)
    python scripts/eval_org_values.py --pages-file .tmp/org_values_pages_live.json   # no Tavily

A live run saves every Tavily result (with its query) and every direct HTTP
fetch to --capture. --pages-file replays both: Tavily queries not in the file
return nothing, and URLs not yet fetched directly are fetched live and added
to the file.
    ORG_VALUES_MODEL=gemini-3.6-flash python scripts/eval_org_values.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from settings import ensure_env_loaded  # noqa: E402

ensure_env_loaded()

from llm.tavily_grounding import TavilySearchError  # noqa: E402
from utils.org_values import (  # noqa: E402
    ValuesPage,
    candidate_pages,
    employer_hosts,
    extract_published_values,
    host_allowed,
    http_page_fetcher,
    normalize_for_match,
    tavily_page_fetcher,
    values_search_query,
)

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
GOLD_PATH = FIXTURES / "org_values_gold.json"
PAGES_PATH = FIXTURES / "org_values_pages.json"


def org_metrics(tp: int, fp: int, fn: int) -> tuple[float | None, float | None]:
    """(precision, recall), each None when its denominator is zero (not a perfect score)."""
    prec = round(tp / (tp + fp), 3) if tp + fp else None
    rec = round(tp / (tp + fn), 3) if tp + fn else None
    return prec, rec


def _max_matching(labels: list[set[str]], returned: set[str]) -> int:
    """Largest one-to-one pairing of gold labels (sets of accepted spellings) to returned labels.

    Augmenting paths (Kuhn's algorithm): a label whose spellings overlap
    another's never takes the only match the other one has.
    """
    owner: dict[str, int] = {}  # returned label -> index of the gold label it is paired with

    def assign(i: int, seen: set[str]) -> bool:
        for x in sorted(labels[i] & returned):
            if x in seen:
                continue
            seen.add(x)
            if x not in owner or assign(owner[x], seen):
                owner[x] = i
                return True
        return False

    return sum(assign(i, set()) for i in range(len(labels)))


def list_score(gold_org: dict, items: list[str]) -> tuple[float, int]:
    """(gold labels matched, returned labels outside that gold list) for one org.

    Each accepted gold list is scored on its own: the main list (values_raw,
    with its English gloss values_raw_en as an equivalent for each label) and,
    when present, the alternate list (values_raw_alt). Labels match one-to-one,
    so a label returned with its gloss counts once and the gloss is an extra. Hits and extras come
    from the same list, and the best-matching one counts, so returning both
    lists is never an exact match. Alternate hits are scaled to len(values_raw).
    """
    got_norm = {normalize_for_match(x) for x in items}
    gold = gold_org["values_raw"]
    en = gold_org.get("values_raw_en") or [None] * len(gold)
    # Each gold label as the set of its accepted spellings.
    lists = [[{normalize_for_match(x) for x in pair if x} for pair in zip(gold, en, strict=False)]]
    if gold_org.get("values_raw_alt"):
        lists.append([{normalize_for_match(x)} for x in gold_org["values_raw_alt"]])
    best: tuple[float, float, int] | None = None
    for labels in lists:
        # One-to-one: each gold label takes at most one returned label, so
        # returning a label and its gloss counts the second one as an extra.
        matched = _max_matching(labels, got_norm)
        extra = len(got_norm) - matched
        score = (matched / len(labels), -extra, matched * len(gold) / len(labels))
        if best is None or score[:2] > best[:2]:
            best = score
    return best[2], -int(best[1])


def list_exact(gold_org: dict, items: list[str], on_site: bool) -> bool | None:
    """Whether *items* is exactly the gold list; None when the gold list is partial.

    Exact means every gold label, no extra label and a source on the employer's
    site. A partial gold list ("complete": false) can't confirm that, so it is
    left out of exact-list accuracy rather than counted as correct.
    """
    if not gold_org.get("complete", True):
        return None
    hits, extra = list_score(gold_org, items)
    return bool(items) and on_site and hits >= len(gold_org["values_raw"]) and extra == 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", help="comma-separated subset of gold ids")
    ap.add_argument("--out", default=".tmp/org_values_eval.json")
    ap.add_argument("--fixture-pages", action="store_true",
                    help="skip Tavily; run the model on the captured page excerpts only")
    ap.add_argument("--pages-file",
                    help="skip Tavily; replay pages from a capture file (fixture format)")
    ap.add_argument("--capture", default=".tmp/org_values_pages_live.json",
                    help="where to save the Tavily pages of a live run (fixture format)")
    ap.add_argument("--refetch-failed", action="store_true",
                    help="with --pages-file: retry direct fetches that failed when the capture was made")
    args = ap.parse_args()
    gold = [o for o in json.loads(GOLD_PATH.read_text(encoding="utf-8"))["orgs"] if o["expected"] != "skip"]
    replay = PAGES_PATH if args.fixture_pages else (Path(args.pages_file) if args.pages_file else None)
    replay_data: dict = {"pages": [], "direct": {}}
    cohort: set[int] = set()
    if replay:
        replay_data = json.loads(replay.read_text(encoding="utf-8"))
        replay_data.setdefault("direct", {})
        # A capture records every org it ran ("ids"), including orgs whose
        # search returned nothing; fixture excerpts (and older captures) only
        # cover the orgs they have pages for.
        ids = set(replay_data.get("ids") or {p["id"] for p in replay_data["pages"]})
        if args.fixture_pages:
            ids = {p["id"] for p in replay_data["pages"]}
        gold = [o for o in gold if o["id"] in ids]
        cohort = ids  # kept whole in the capture even when --ids runs a subset
    if args.ids:
        keep = {int(x) for x in args.ids.split(",")}
        gold = [o for o in gold if o["id"] in keep]
    if not gold:
        sys.exit("no organizations to evaluate (check --ids and the pages file)")

    captured: list[dict] = []
    direct_cache: dict[str, dict | None] = dict(replay_data["direct"])
    current: dict = {}

    # Searches that failed (as opposed to finding nothing), so a replay fails
    # them the same way instead of treating them as empty results.
    failed_searches: list[dict] = list(replay_data.get("failed_searches") or [])

    def recording_fetcher(query: str, hosts: list[str]) -> list[ValuesPage]:
        try:
            pages = tavily_page_fetcher(query, hosts)
        except Exception:
            failed_searches.append({"id": current["id"], "query": query})
            raise
        captured.extend({"id": current["id"], "query": query, "url": p.url, "text": p.text} for p in pages)
        return pages

    def replay_fetcher(query: str, hosts: list[str]) -> list[ValuesPage]:
        if {"id": current["id"], "query": query} in failed_searches:
            raise TavilySearchError(f"search failed when the capture was made: {query!r}")
        first = values_search_query(current["name"])
        rows = [p for p in replay_data["pages"] if p["id"] == current["id"]
                and p.get("query", first) == query]
        captured.extend({**p, "query": query} for p in rows)
        return [ValuesPage(p["url"], p["text"]) for p in rows]

    retried: set[str] = set()

    def caching_direct(url: str) -> ValuesPage | None:
        # A cached None is a fetch that failed when the capture was made; it is
        # replayed as-is (deterministic) unless --refetch-failed asks to retry.
        if url not in direct_cache or (direct_cache[url] is None and args.refetch_failed
                                       and url not in retried):
            retried.add(url)
            page = http_page_fetcher(url)
            direct_cache[url] = None if page is None else {
                "url": page.url, "text": page.text, "links": list(page.links)}
        hit = direct_cache[url]
        current["direct"].append(url)
        return None if hit is None else ValuesPage(hit["url"], hit["text"], tuple(hit["links"]))

    def offline_direct(url: str) -> ValuesPage | None:
        return None

    rows = []
    tp = fp = fn = tn = err = 0
    item_hit = item_total = 0
    returned = returned_extra = lists_correct = complete_gold = off_site = 0
    for o in gold:
        current.update(id=o["id"], name=o["name"], direct=[])
        if args.fixture_pages:
            fixture = [ValuesPage(p["url"], p["text"]) for p in replay_data["pages"] if p["id"] == o["id"]]
            ex = extract_published_values(o["name"], o["website"], pages=fixture, fetch_direct=offline_direct)
            seen_pages = fixture
        else:
            ex = extract_published_values(o["name"], o["website"],
                                          fetch_pages=replay_fetcher if replay else recording_fetcher,
                                          fetch_direct=caching_direct)
            seen_pages = [ValuesPage(p["url"], p["text"]) for p in captured if p["id"] == o["id"]]
            seen_pages += [ValuesPage(d["url"], d["text"]) for u in current["direct"]
                           if (d := direct_cache.get(u))]
        cands = candidate_pages(seen_pages, employer_hosts(o["website"]))
        got = ex.status == "extracted"
        want = o["expected"] == "extracted"
        # An error (fetch or model failure) is not evidence either way: it is
        # never a true negative, and on a gold-positive org it is still a miss.
        if ex.status == "error":
            err += 1
        if got and want:
            tp += 1
        elif got and not want:
            fp += 1
        elif want:
            fn += 1
        elif ex.status != "error":
            tn += 1
        hits = extra = None
        on_site = None
        if got:
            on_site = bool(ex.source_url) and host_allowed(ex.source_url, employer_hosts(o["website"]))
            off_site += not on_site
        if want:
            hits, extra = list_score(o, ex.items if got else [])
            item_hit += hits
            item_total += len(o["values_raw"])
            complete = o.get("complete", True)
            if got and complete:
                returned += len({normalize_for_match(x) for x in ex.items})
                returned_extra += extra
            exact = list_exact(o, ex.items if got else [], bool(on_site))
            if exact is not None:
                complete_gold += 1
                lists_correct += exact
        if ex.status == "error":
            mark = "ERROR"
        else:
            mark = "OK " if got == want else ("FP " if got else "MISS")
        score = "" if hits is None else f"[{round(hits, 2):g}/{len(o['values_raw'])}" + (f" +{extra}]" if extra else "]")
        if on_site is False:
            score += " OFF-SITE"
        print(f"{mark} {o['id']:>5} {o['name'][:40]:40} {ex.status:9} {ex.reason or ''} "
              f"{ex.items if got else ''} {score}", flush=True)
        rows.append({"id": o["id"], "name": o["name"], "expected": o["expected"], "status": ex.status,
                     "reason": ex.reason, "items": ex.items, "dropped": ex.dropped,
                     "source_url": ex.source_url, "gold_source_url": o.get("source_url"),
                     "gold_items": o.get("values_raw"), "item_hits": hits, "extra_items": extra,
                     "source_on_site": on_site,
                     "pages_seen": [p.url for p in seen_pages],
                     "direct_fetched": list(current["direct"]),
                     "candidates": [p.url for p in cands]})

    prec, rec = org_metrics(tp, fp, fn)
    summary = {"orgs": len(gold),
               # detection: does the org publish values at all?
               "tp": tp, "fp": fp, "fn": fn, "tn": tn, "errors": err,
               "org_precision": prec, "org_recall": rec,
               # list correctness: is the returned list the right one?
               "item_recall": round(item_hit / item_total, 3) if item_total else None,
               "item_precision": round((returned - returned_extra) / returned, 3) if returned else None,
               "lists_correct": lists_correct,
               "list_accuracy": round(lists_correct / complete_gold, 3) if complete_gold else None,
               "complete_gold_lists": complete_gold,
               "off_site_sources": off_site}
    print(json.dumps(summary))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.fixture_pages:
        target = replay or Path(args.capture)
        pages_out = replay_data["pages"] if replay else captured
        target.parent.mkdir(parents=True, exist_ok=True)
        ran = sorted(cohort | {o["id"] for o in gold})
        target.write_text(json.dumps({"ids": ran, "pages": pages_out, "direct": direct_cache,
                                      "failed_searches": failed_searches},
                                     ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"pages saved to {target} (replay with --pages-file)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
