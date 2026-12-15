"""An organization's published values and statements, in English and French.

Builds one JSON document per organization from ``utils.org_values``:

* values (or principles) with their definitions, and headed mission / vision /
  purpose / mandate statements, each copied verbatim from the org's own pages;
* the other language (en <-> fr) taken from the org's own translated page when
  the site has one ("source": "published"), otherwise machine-translated and
  marked with the model and date ("source": "machine").

Nothing here writes to the database; see ``scripts/preview_org_profiles.py``.
"""

from __future__ import annotations

import json
import logging
from datetime import date

from utils.org_values import (
    Completer,
    DirectFetcher,
    PageFetcher,
    ValuesExtraction,
    ValuesPage,
    _ask_model,
    _parse_json_object,
    candidate_pages,
    default_completer,
    employer_hosts,
    extract_published_values,
    host_allowed,
    http_page_fetcher,
    statement_pages,
    values_model_name,
)

logger = logging.getLogger(__name__)

SCHEMA = "org_published_profile/v1"
LANGUAGES = ("en", "fr")


def _other(lang: str | None) -> str:
    return "fr" if lang == "en" else "en"


def _published(url: str, **fields) -> dict:
    return {**fields, "source": "published", "url": url}


def _machine(model: str, from_lang: str, **fields) -> dict:
    return {**fields, "source": "machine", "model": model,
            "translated_at": date.today().isoformat(), "from": from_lang}


# ── Other-language version from the org's own site ─────────────────────────


def find_alternate(page: ValuesPage | None, lang: str, hosts: set[str]) -> str | None:
    """URL of *page*'s version in *lang* on an employer host, if the page links one."""
    if page is None:
        return None
    for alt_lang, url in page.alternates:
        if alt_lang == lang and host_allowed(url, hosts) and url.rstrip("/") != page.url.rstrip("/"):
            return url
    return None


def published_counterpart(name: str, primary: ValuesExtraction, alt_page: ValuesPage,
                          complete: Completer, hosts: set[str] | None = None) -> ValuesExtraction | None:
    """Extraction from the other-language page, or None when it does not line up.

    *hosts* are the employer's own hosts: a link that redirected elsewhere is
    not the employer's translation. The two lists are paired by position, so
    they must have the same length.
    """
    hosts = hosts or employer_hosts(alt_page.url)
    if not host_allowed(alt_page.url, hosts):
        return None
    # A translated page may carry only the mission/vision, not a values list.
    cands = candidate_pages([alt_page], hosts) or statement_pages([alt_page], hosts)
    if not cands:
        return None
    alt = _ask_model(name, cands[:1], complete)
    if alt.status != "extracted" and not alt.statements:
        return None
    if primary.status == "extracted" and (alt.status != "extracted" or len(alt.items) != len(primary.items)):
        logger.info("org_profile: %s lists do not line up (%d vs %d items)",
                    alt_page.url, len(primary.items), len(alt.items))
        alt.items, alt.definitions = [], []
        alt.status = "absent"
    return alt


# ── Machine translation of whatever the site does not publish ──────────────

_TRANSLATE_PROMPT = """Translate this organization's published values and statements from {src} to {dst}.
Keep the meaning and tone; keep each value name short, as a name (not a sentence) when the original is a name.
Return ONLY JSON: {{"labels": [...], "definitions": [...], "statements": [...]}} with exactly one entry per input entry, in the same order (null stays null).

{payload}
"""


def machine_translate(payload: dict, src: str, dst: str, complete: Completer) -> dict | None:
    """Translate {labels, definitions, statements} lists; None on failure or bad shape."""
    names = {"en": "English", "fr": "French (Canadian usage)"}
    prompt = _TRANSLATE_PROMPT.format(src=names[src], dst=names[dst],
                                      payload=json.dumps(payload, ensure_ascii=False))
    try:
        data = _parse_json_object(complete(prompt, "You translate nonprofit and company texts."))
    except Exception as exc:
        logger.warning("org_profile: translation failed: %s", exc)
        return None
    if not isinstance(data, dict):
        return None
    out: dict = {}
    for key, source in payload.items():
        got = data.get(key, [] if not source else None)
        if not isinstance(got, list) or len(got) != len(source):
            return None
        # One entry per input; anything but a string becomes null.
        out[key] = [g.strip() if isinstance(g, str) and g.strip() else None for g in got]
    return out


# ── Document ───────────────────────────────────────────────────────────────


def build_published_profile(
    name: str,
    *websites: str | None,
    fetch_pages: PageFetcher | None = None,
    fetch_direct: DirectFetcher | None = None,
    complete: Completer | None = None,
    model: str | None = None,
) -> dict:
    """The org's values/principles and headed statements in English and French."""
    direct = fetch_direct or http_page_fetcher
    complete = complete or default_completer()
    model = model or values_model_name()
    doc: dict = {"schema": SCHEMA, "checked_at": date.today().isoformat()}
    ex = extract_published_values(name, *websites, fetch_pages=fetch_pages, fetch_direct=direct,
                                  complete=complete)
    doc["status"] = ex.status
    if ex.status == "error" or (ex.status != "extracted" and not ex.statements):
        doc["reason"] = ex.reason
        return doc

    src_url = ex.source_url or ex.statements[0]["url"]
    src_page = direct(src_url)
    page_lang = src_page.lang if src_page and src_page.lang in LANGUAGES else None
    lang = (ex.language if ex.language in LANGUAGES else None) or page_lang or "en"
    other = _other(lang)
    hosts = employer_hosts(*websites, src_url)
    alt_url = find_alternate(src_page, other, hosts)
    alt_page = direct(alt_url) if alt_url else None
    alt = published_counterpart(name, ex, alt_page, complete, hosts) if (alt_page and complete) else None
    # Only a page actually in the other language counts as its published
    # version; otherwise the machine-translation fallback covers it.
    if alt is not None and other not in (alt.language, alt_page.lang):
        alt = None

    # Values / principles.
    if ex.status == "extracted":
        items = [{lang: _published(ex.source_url, label=label, definition=d)}
                 for label, d in zip(ex.items, ex.definitions, strict=False)]
        values = {"kind": ex.kind, lang: _published(ex.source_url, heading=ex.heading), "items": items}
        if alt and alt.status == "extracted":
            values[other] = _published(alt.source_url, heading=alt.heading)
            for item, label, d in zip(items, alt.items, alt.definitions, strict=False):
                item[other] = _published(alt.source_url, label=label, definition=d)
        doc["values"] = values
    else:
        doc["reason"] = ex.reason

    # Statements, paired by kind.
    alt_statements = {s["kind"]: s for s in (alt.statements if alt else [])}
    statements = []
    for st in ex.statements:
        entry = {"kind": st["kind"], lang: _published(st["url"], heading=st["heading"], text=st["text"])}
        if st["kind"] in alt_statements:
            a = alt_statements[st["kind"]]
            entry[other] = _published(a["url"], heading=a["heading"], text=a["text"])
        statements.append(entry)
    doc["statements"] = statements

    # Machine-translate whatever the site does not publish in the other language.
    missing_items = [i for i in doc.get("values", {}).get("items", []) if other not in i]
    missing_statements = [s for s in statements if other not in s]
    if (missing_items or missing_statements) and complete:
        payload = {
            "labels": [i[lang]["label"] for i in missing_items],
            "definitions": [i[lang]["definition"] for i in missing_items],
            "statements": [s[lang]["text"] for s in missing_statements],
        }
        tr = machine_translate(payload, lang, other, complete)
        if tr:
            # An entry is added only with a translated label / text; a failed
            # element stays untranslated rather than becoming a null "machine" label.
            for i, label, d in zip(missing_items, tr["labels"], tr["definitions"], strict=False):
                if label:
                    i[other] = _machine(model, lang, label=label, definition=d)
            for s, text in zip(missing_statements, tr["statements"], strict=False):
                if text:
                    s[other] = _machine(model, lang, heading=None, text=text)
    return doc


def profile_value_labels(doc: dict, lang: str) -> list[str]:
    """Value labels in *lang* (published or machine), for display or matching."""
    return [i[lang]["label"] for i in (doc.get("values") or {}).get("items", []) if lang in i]


__all__ = ["SCHEMA", "build_published_profile", "find_alternate", "machine_translate",
           "profile_value_labels", "published_counterpart"]
