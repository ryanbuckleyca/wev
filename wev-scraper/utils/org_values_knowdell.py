"""Optional: map published value phrases to Knowdell labels.

Raw published phrases are the feature; Knowdell labels are glue for the
existing user↔org values matcher. A phrase gets a label only when its best
taxonomy match clears a similarity floor AND beats the runner-up by a margin.
Anything weaker stays unmapped. ``[]`` means the mapping ran and found no label;
``None`` means it could not run (no Jina key, network, incomplete embeddings),
and writers then leave the org's values fields unchanged so a later run retries.

French labels are scored twice, as written and with a short English gloss,
because English-leaning embeddings score "égalité" or "respect" poorly.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Callable, Sequence

logger = logging.getLogger(__name__)

TAXONOMY_PATH = Path(__file__).resolve().parents[2] / "shared" / "taxonomy" / "work_values.json"
FLOOR = 0.50
MARGIN = 0.08
LEXICAL_FLOOR = 0.55
MAX_LABELS = 5

# Alternate embedding query for common French value words. The stored phrase
# stays in the source language; only the matching query gets the gloss.
_FR_GLOSS = {
    "egalite": "equality equity inclusion",
    "respect": "respect honesty integrity",
    "perseverance": "perseverance persistence determination",
    "confiance": "trust honesty integrity",
    "solidarite": "solidarity community help others",
    "dignite": "dignity respect honesty integrity",
    "compassion": "compassion help others care",
    "empathie": "empathy compassion help others",
    "entraide": "mutual aid help others community",
    "engagement": "commitment help society",
    "ouverture": "openness diversity inclusion",
    "reconnaissance": "recognition appreciation",
    "equite": "equity diversity inclusion fairness",
    "justice sociale": "social justice help society",
    "inclusion": "inclusion diversity",
    "integrite": "integrity honesty",
    "autonomie": "autonomy independence",
    "democratie": "democracy participation fairness",
    "generosite": "generosity help others",
    "excellence": "excellence quality competence",
    "collaboration": "collaboration teamwork",
    "creativite": "creativity innovation",
    "bienveillance": "kindness care help others",
}

_ARTICLE_RE = re.compile(r"^(?:l'|le |la |les |des |du |de la |d')", re.IGNORECASE)


def _plain(text: str) -> str:
    t = unicodedata.normalize("NFKD", (text or "").replace("’", "'"))
    return "".join(c for c in t if not unicodedata.combining(c)).lower().strip(" .")


def gloss_query(phrase: str) -> str:
    """Phrase plus an English gloss when it holds a known French value word."""
    key = _ARTICLE_RE.sub("", _plain(phrase)).strip()
    if key in _FR_GLOSS:
        return f"{phrase} ({_FR_GLOSS[key]})"
    for fr, en in sorted(_FR_GLOSS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<!\w){re.escape(fr)}(?!\w)", key):
            return f"{phrase} ({en})"
    return phrase


@lru_cache(maxsize=1)
def load_taxonomy() -> tuple[dict, ...]:
    return tuple(json.loads(TAXONOMY_PATH.read_text(encoding="utf-8")))


def _passage(entry: dict) -> str:
    signals = ", ".join(entry.get("signals") or [])
    return f"{entry['label']}: {entry['definition']} Signals: {signals}"


Embedder = Callable[[list[str]], list[list[float]]]
# (embedder, taxonomy vectors) pairs. Keyed by the embedder object itself, not
# its id(), so a collected embedder's id reused by a new one cannot pick up
# vectors from a different model. Small: one default embedder plus test fakes.
_TAX_CACHE: list[tuple[Embedder, object]] = []
_TAX_CACHE_MAX = 4
_DEFAULT_EMBEDDER: list[Embedder | None] = []


def _jina_embedder() -> Embedder | None:
    """One shared Jina embedder per process (None when Jina is unavailable)."""
    if _DEFAULT_EMBEDDER:
        return _DEFAULT_EMBEDDER[0]
    try:
        from llm.jina_embedding import JinaEmbeddingService

        svc = JinaEmbeddingService()
    except Exception as exc:
        logger.info("org_values_knowdell: Jina unavailable (%s) — skipping Knowdell mapping", exc)
        return None
    _DEFAULT_EMBEDDER.append(lambda texts: svc.embed(texts, task="text-matching"))
    return _DEFAULT_EMBEDDER[0]


def _taxonomy_vectors(embed: Embedder, taxonomy: list[dict]):
    for cached_embed, vectors in _TAX_CACHE:
        if cached_embed is embed:
            return vectors
    vectors = _unit(_embed_all(embed, [_passage(e) for e in taxonomy]))
    _TAX_CACHE.append((embed, vectors))
    del _TAX_CACHE[:-_TAX_CACHE_MAX]
    return vectors


def _embed_all(embed: Embedder, texts: list[str]) -> list[list[float]]:
    """Embed *texts*; an incomplete batch is an error, never a partial result."""
    rows = embed(texts)
    if rows is None or len(rows) != len(texts):
        raise ValueError(f"embedder returned {0 if rows is None else len(rows)} vectors for {len(texts)} texts")
    return rows


def _unit(rows):
    import numpy as np

    arr = np.asarray(rows, dtype=np.float32)
    return arr / (np.linalg.norm(arr, axis=1, keepdims=True) + 1e-12)


def match_phrases(
    phrases: Sequence[str],
    *,
    embed: Embedder | None = None,
    floor: float = FLOOR,
    margin: float = MARGIN,
) -> list[dict] | None:
    """Score each phrase against the taxonomy. Returns one dict per phrase:
    ``{phrase, label, score, second, second_score, keep}``, or None when the
    mapping could not run (no embedder, embedding failure)."""
    phrases = [p for p in (str(x).strip() for x in phrases) if p]
    if not phrases:
        return []
    embed = embed or _jina_embedder()
    if embed is None:
        return None
    try:
        taxonomy = load_taxonomy()
        labels = [e["label"] for e in taxonomy]
        label_l = [lab.lower() for lab in labels]
        tax = _taxonomy_vectors(embed, taxonomy)
        raw = _unit(_embed_all(embed, phrases))
        queries = [gloss_query(p) for p in phrases]
        glossed_idx = [i for i, q in enumerate(queries) if q != phrases[i]]
        gloss = _unit(_embed_all(embed, [queries[i] for i in glossed_idx])) if glossed_idx else None
    except Exception as exc:
        logger.warning("org_values_knowdell: embedding failed (%s) — skipping", exc)
        return None

    out: list[dict] = []
    for i, phrase in enumerate(phrases):
        scores = tax @ raw[i]
        if gloss is not None and i in glossed_idx:
            import numpy as np

            scores = np.maximum(scores, tax @ gloss[glossed_idx.index(i)])
        pl = _plain(phrase)
        for j, lab in enumerate(label_l):
            if pl == lab or re.search(rf"(?<!\w){re.escape(lab)}(?!\w)", pl):
                scores[j] = max(scores[j], LEXICAL_FLOOR)
        order = scores.argsort()[::-1]
        best, second = int(order[0]), int(order[1])
        sc, sc2 = float(scores[best]), float(scores[second])
        out.append({
            "phrase": phrase,
            "label": labels[best],
            "score": round(sc, 3),
            "second": labels[second],
            "second_score": round(sc2, 3),
            "keep": sc >= floor and (sc - sc2) >= margin,
        })
    return out


def knowdell_labels(phrases: Sequence[str], *, embed: Embedder | None = None) -> list[str] | None:
    """Evidence-backed Knowdell labels for *phrases* ([] = none matched).

    None means the mapping could not run: writers keep the stored labels and
    a later run can map again, instead of saving "no labels".
    """
    matches = match_phrases(phrases, embed=embed)
    if matches is None:
        return None
    kept = [m["label"] for m in matches if m["keep"]]
    return list(dict.fromkeys(kept))[:MAX_LABELS]
