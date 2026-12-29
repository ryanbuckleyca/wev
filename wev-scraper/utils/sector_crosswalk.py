"""Reverse-lookup vocabulary for the SSE sector taxonomy crosswalk (v2.5).

Indexes preferred labels + MASTER-sheet aliases so scraped source categories
and LLM prompts share one vocabulary. Facet matches (role / population /
employer type) are returned separately — they are not industry sectors.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from utils.sector_prompts import (
    Sector,
    get_crosswalk_source_ids,
    get_sector_facets,
    get_sector_taxonomy,
)

Confidence = Literal["exact", "ambiguous"]
MatchKind = Literal["sector", "facet"]


@dataclass(frozen=True)
class CrosswalkAlias:
    entry_id: str
    kind: MatchKind
    source: str | None
    raw_term: str
    normalized: str


@dataclass(frozen=True)
class CrosswalkMatch:
    entry_id: str
    kind: MatchKind
    source: str | None
    matched_term: str
    confidence: Confidence

    @property
    def sector_id(self) -> str | None:
        return self.entry_id if self.kind == "sector" else None

    @property
    def facet_id(self) -> str | None:
        return self.entry_id if self.kind == "facet" else None


def normalize_crosswalk_term(term: str | None) -> str:
    """Lowercase, strip accents/punctuation, collapse whitespace for matching."""
    if not term:
        return ""
    text = unicodedata.normalize("NFKD", str(term))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("&", " and ")
    # Treat underscores as separators so Non_Profit ≡ Non-Profit ≡ Non Profit.
    text = text.replace("_", " ")
    text = text.lower()
    text = re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _global_aliases_for_entry(entry: Sector) -> list[str]:
    """Preferred labels + curated aliases only (unscoped / global).

    Workbook source cells are NOT promoted here — they are indexed with their
    source key so CMC-only wording cannot match a GoodWork lookup.
    """
    aliases = [entry.label_en, entry.label_fr, *(entry.aliases or [])]
    seen: set[str] = set()
    out: list[str] = []
    for alias in aliases:
        key = normalize_crosswalk_term(alias)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(alias)
    return out


@lru_cache(maxsize=1)
def _source_wrapper_tokens() -> tuple[tuple[str, str], ...]:
    """(token, source_key) pairs for recognized MASTER board wrappers."""
    from utils.sector_prompts import get_sector_taxonomy_document

    doc = get_sector_taxonomy_document()
    sources = doc.get("crosswalk_sources") or {}
    rows: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(token: str, source_key: str) -> None:
        cleaned = str(token).strip()
        if not cleaned:
            return
        key = cleaned.lower()
        if key in seen:
            return
        seen.add(key)
        rows.append((cleaned, source_key))

    for source_key, meta in sources.items():
        add(str(source_key), str(source_key))
        label = ""
        if isinstance(meta, dict):
            label = str(meta.get("label") or "")
        if not label:
            continue
        # The full label first, then the part before "/" (e.g. "UN ICNPO /
        # ICNP-TSO" also matches as just "UN ICNPO").
        add(label, str(source_key))
        short = label.split("/")[0].strip()
        add(short, str(source_key))
        add(re.sub(r"\s+", "", short), str(source_key))
    rows.sort(key=lambda pair: len(pair[0]), reverse=True)
    return tuple(rows)


def _split_source_wrapper(raw: str) -> tuple[str | None, str]:
    """Split a recognized board wrapper; preserve colons inside facet labels."""
    text = re.sub(r"\s+(jobs|tags)$", "", str(raw).strip(), flags=re.I).strip()
    for token, source_key in _source_wrapper_tokens():
        escaped = re.escape(token)
        match = re.match(rf"^{escaped}\s*:\s*(.+)$", text, flags=re.I)
        if match:
            return source_key, match.group(1).strip()
        match = re.match(rf"^{escaped}\s+(.+)$", text, flags=re.I)
        if match:
            return source_key, match.group(1).strip()
    return None, text


def _strip_source_cell(raw: str) -> str:
    return _split_source_wrapper(raw)[1]


def split_crosswalk_cell(raw: object) -> list[str]:
    """Native labels in one MASTER cell. Several labels from one source that
    map to the same sector are joined with " + " (workbook RULE_01)."""
    if not raw:
        return []
    text = _strip_source_cell(str(raw))
    return [part.strip() for part in re.split(r"\s+\+\s+", text) if part.strip()]


@lru_cache(maxsize=1)
def get_crosswalk_aliases() -> tuple[CrosswalkAlias, ...]:
    rows: list[CrosswalkAlias] = []
    for entry, kind in (
        *((s, "sector") for s in get_sector_taxonomy()),
        *((f, "facet") for f in get_sector_facets()),
    ):
        for term in _global_aliases_for_entry(entry):
            rows.append(
                CrosswalkAlias(
                    entry_id=entry.id,
                    kind=kind,  # type: ignore[arg-type]
                    source=None,
                    raw_term=term,
                    normalized=normalize_crosswalk_term(term),
                )
            )
        for source, raw in (entry.term_crosswalk or {}).items():
            for text in split_crosswalk_cell(raw):
                rows.append(
                    CrosswalkAlias(
                        entry_id=entry.id,
                        kind=kind,  # type: ignore[arg-type]
                        source=source,
                        raw_term=text,
                        normalized=normalize_crosswalk_term(text),
                    )
                )
    return tuple(rows)


@lru_cache(maxsize=1)
def get_crosswalk_index() -> dict[str, tuple[CrosswalkAlias, ...]]:
    index: dict[str, list[CrosswalkAlias]] = {}
    for alias in get_crosswalk_aliases():
        index.setdefault(alias.normalized, []).append(alias)
    return {key: tuple(vals) for key, vals in index.items()}


def _candidate_keys(term: str | None, source: str | None = None) -> list[str]:
    """Normalize raw + stripped board-prefixed variants for lookup."""
    if not term:
        return []
    raw = str(term).strip()
    variants = [raw]
    wrapper_key, stripped = _split_source_wrapper(raw)
    source_norm = source.strip().lower() if source else None
    # Only expose the unprefixed label when the wrapper matches the lookup
    # source (or no source filter) so CQCM cells do not collapse into CMC hits.
    if (
        stripped
        and stripped not in variants
        and (source_norm is None or wrapper_key is None or wrapper_key == source_norm)
    ):
        variants.append(stripped)
    keys: list[str] = []
    seen: set[str] = set()
    for variant in variants:
        key = normalize_crosswalk_term(variant)
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def resolve_crosswalk_matches(
    term: str | None,
    *,
    source: str | None = None,
    include_facets: bool = True,
) -> list[CrosswalkMatch]:
    """Resolve a source category string to zero or more taxonomy matches."""
    source_key = source.strip().lower() if (source and source.strip()) else None
    keys = _candidate_keys(term, source_key)
    if not keys:
        return []

    index = get_crosswalk_index()
    aliases: list[CrosswalkAlias] = []
    seen_alias_ids: set[tuple[str, str, str | None, str]] = set()
    for key in keys:
        for alias in index.get(key, ()):
            ident = (alias.kind, alias.entry_id, alias.source, alias.normalized)
            if ident in seen_alias_ids:
                continue
            seen_alias_ids.add(ident)
            aliases.append(alias)
    if source_key:
        aliases = [
            a for a in aliases if a.source is None or a.source == source_key
        ]
    if not include_facets:
        aliases = [a for a in aliases if a.kind == "sector"]

    # One match per sector or facet. When a source was asked for and the term
    # matches both a general alias and that source's own label, report the
    # source's own label, so the match says which source it came from.
    by_entry: dict[tuple[str, str], CrosswalkAlias] = {}
    for alias in aliases:
        key = (alias.kind, alias.entry_id)
        kept = by_entry.get(key)
        if kept is None or (
            source_key and kept.source != source_key and alias.source == source_key
        ):
            by_entry[key] = alias

    confidence: Confidence = "exact" if len(by_entry) == 1 else "ambiguous"
    return [
        CrosswalkMatch(
            entry_id=alias.entry_id,
            kind=alias.kind,
            source=alias.source,
            matched_term=alias.raw_term,
            confidence=confidence,
        )
        for alias in by_entry.values()
    ]


def resolve_sector_from_crosswalk(
    term: str | None,
    *,
    source: str | None = None,
) -> str | None:
    """Return the unique industry sector id for a term, else None."""
    matches = [
        m
        for m in resolve_crosswalk_matches(term, source=source, include_facets=False)
        if m.kind == "sector"
    ]
    if len(matches) != 1 or matches[0].confidence != "exact":
        # If filtering left multiple sector aliases that collapsed wrongly:
        sector_ids = {m.entry_id for m in matches}
        if len(sector_ids) == 1:
            return next(iter(sector_ids))
        return None
    return matches[0].entry_id


def format_crosswalk_aliases_for_sector(sector: Sector) -> str:
    """Compact source-alias line for LLM prompts."""
    preferred = [sector.label_en, sector.label_fr]
    # Highlight a few scraped-board labels when they differ
    extras: list[str] = []
    for key in ("charityvillage", "idealist", "goodwork", "chantier", "cmc", "ccednet"):
        raw = (sector.term_crosswalk or {}).get(key)
        if not raw:
            continue
        text = re.sub(r"^[^:]+:\s*", "", str(raw)).strip()
        text = re.sub(r"\s+(jobs|tags)$", "", text, flags=re.I).strip()
        if text and text not in preferred and text not in extras:
            extras.append(text)
    parts = preferred + extras[:4]
    return "; ".join(parts)


def build_source_categories_payload(
    categories: list[str] | tuple[str, ...] | str | None,
    *,
    vocab: str | None = None,
) -> dict[str, Any]:
    """Structure scraped source categories for jobs.extra / org metadata."""
    if categories is None:
        raw_list: list[str] = []
    elif isinstance(categories, str):
        raw_list = [categories.strip()] if categories.strip() else []
    else:
        raw_list = [str(c).strip() for c in categories if str(c).strip()]

    resolved: list[str] = []
    facet_ids: list[str] = []
    ambiguous: list[dict[str, Any]] = []
    unresolved: list[str] = []
    seen_sectors: set[str] = set()
    seen_facets: set[str] = set()

    for raw in raw_list:
        matches = resolve_crosswalk_matches(raw, source=vocab, include_facets=True)
        sector_ids = [m.entry_id for m in matches if m.kind == "sector"]
        facet_hits = [m.entry_id for m in matches if m.kind == "facet"]
        # Dedup while preserving order
        sector_ids = list(dict.fromkeys(sector_ids))
        facet_hits = list(dict.fromkeys(facet_hits))

        if len(sector_ids) == 1 and not facet_hits:
            sid = sector_ids[0]
            if sid not in seen_sectors:
                seen_sectors.add(sid)
                resolved.append(sid)
        elif len(facet_hits) == 1 and not sector_ids:
            fid = facet_hits[0]
            if fid not in seen_facets:
                seen_facets.add(fid)
                facet_ids.append(fid)
        elif sector_ids or facet_hits:
            ambiguous.append(
                {
                    "term": raw,
                    "sector_ids": sector_ids,
                    "facet_ids": facet_hits,
                }
            )
        else:
            unresolved.append(raw)

    payload: dict[str, Any] = {
        "raw": raw_list,
        "resolved_sector_ids": resolved,
        "facet_ids": facet_ids,
        "ambiguous_terms": ambiguous,
        "unresolved_terms": unresolved,
    }
    if vocab:
        payload["vocab"] = vocab
    # Expose known source keys for callers/tests
    payload["known_sources"] = list(get_crosswalk_source_ids())
    return payload


def merge_source_categories_into_extra(
    extra: dict[str, Any] | None,
    categories: list[str] | tuple[str, ...] | str | None,
    *,
    vocab: str | None = None,
) -> dict[str, Any]:
    """Return a copy of ``extra`` with ``source_categories`` populated."""
    base = dict(extra) if isinstance(extra, dict) else {}
    base["source_categories"] = build_source_categories_payload(
        categories, vocab=vocab
    )
    return base


# Back-compat: old soft-cell parser no longer applies to v2.5 synthetic cells.
def parse_crosswalk_cell(raw: str | None) -> list[str]:
    """Return searchable aliases from a MASTER source cell."""
    if not raw:
        return []
    text = re.sub(r"^[^:]+:\s*", "", str(raw)).strip()
    text = re.sub(r"\s+(jobs|tags)$", "", text, flags=re.I).strip()
    return [text] if text else []
