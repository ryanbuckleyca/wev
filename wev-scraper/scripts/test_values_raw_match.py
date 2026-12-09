#!/usr/bin/env python
"""Prototype: extract published org values, match to Knowdell via embeddings.

Improvements over the first pass:
  - Assessor prompt accepts titled Mission & Vision / valeurs sections
  - Values Tavily query prefers site:employer and /values|/valeurs paths
  - Phrase split on commas / semicolons / French lists
  - French raw phrases also scored via a small gloss before embedding
  - Keep only when score >= FLOOR and margin over 2nd-best >= MARGIN
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np

from settings import ensure_env_loaded

ensure_env_loaded()

from llm.jina_embedding import JinaEmbeddingService  # noqa: E402
from utils.db import supabase  # noqa: E402
from utils.organization_assessment import OrganizationAssessor  # noqa: E402

TAXONOMY_PATH = Path(__file__).resolve().parents[2] / "shared" / "taxonomy" / "work_values.json"
FLOOR = 0.50
MARGIN = 0.08

# Short FR/EN glosses for common published value words. Used only as an
# alternate embedding query; the stored raw phrase stays in the source language.
_FR_GLOSS = {
    "egalite": "equality equity inclusion",
    "egalité": "equality equity inclusion",
    "respect": "respect honesty integrity",
    "perseverance": "perseverance persistence determination",
    "persévérance": "perseverance persistence determination",
    "confiance": "trust honesty integrity",
    "solidarite": "solidarity community help others",
    "solidarité": "solidarity community help others",
    "dignite": "dignity respect honesty integrity",
    "dignité": "dignity respect honesty integrity",
    "compassion": "compassion help others care",
    "engagement": "commitment help society",
    "ouverture": "openness diversity inclusion",
    "reconnaissance": "recognition appreciation",
    "equite": "equity diversity inclusion fairness",
    "équité": "equity diversity inclusion fairness",
    "justice sociale": "social justice help society",
    "inclusion": "inclusion diversity",
    "integrite": "integrity honesty",
    "intégrité": "integrity honesty",
}


def _deaccent(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text)
    return "".join(c for c in nfd if not unicodedata.combining(c))


def split_phrases(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    # Prefer author-separated lists, then sentence breaks.
    parts = re.split(r"[\n|;•·]+|(?<=\.)\s+(?=[A-ZÀ-Ÿ])", text)
    phrases: list[str] = []
    for part in parts:
        part = re.sub(r"^[\-\d\.\)\s]+", "", part).strip(" .,:;")
        if not part:
            continue
        # "Label: gloss" → keep the label
        if ":" in part and len(part.split(":", 1)[0]) <= 40:
            part = part.split(":", 1)[0].strip()
        # Comma lists of short nouns (Solidarité, Dignité, Compassion)
        if "," in part:
            bits = [b.strip(" .") for b in part.split(",")]
            if bits and all(2 <= len(b) <= 40 and b.count(" ") <= 4 for b in bits):
                phrases.extend(bits)
                continue
        if 2 <= len(part) <= 100:
            phrases.append(part)
    return list(dict.fromkeys(p for p in phrases if p))


def gloss_query(phrase: str) -> str:
    key = phrase.lower().strip(" .")
    key_plain = _deaccent(key)
    if key in _FR_GLOSS:
        return f"{phrase} ({_FR_GLOSS[key]})"
    if key_plain in _FR_GLOSS:
        return f"{phrase} ({_FR_GLOSS[key_plain]})"
    # multi-word FR: try longest contained gloss key
    for fr, en in sorted(_FR_GLOSS.items(), key=lambda kv: -len(kv[0])):
        if fr in key or _deaccent(fr) in key_plain:
            return f"{phrase} ({en})"
    return phrase


def load_taxonomy() -> list[dict]:
    return json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))


def taxonomy_passage(entry: dict) -> str:
    signals = ", ".join(entry.get("signals") or [])
    return f"{entry['label']}: {entry['definition']} Signals: {signals}"


def score_phrase(
    phrase: str,
    vec: np.ndarray,
    gloss_vec: np.ndarray | None,
    tax_vecs: np.ndarray,
    labels: list[str],
    label_l: list[str],
) -> tuple[str, float, str, float]:
    scores = tax_vecs @ vec
    if gloss_vec is not None:
        scores = np.maximum(scores, tax_vecs @ gloss_vec)
    pl = phrase.lower()
    for i, lab in enumerate(label_l):
        if pl == lab or pl in lab or lab in pl:
            scores[i] = max(scores[i], 0.55)
        else:
            for tok in re.findall(r"[a-zà-ÿ]{5,}", pl):
                if tok in lab:
                    scores[i] = max(scores[i], float(scores[i]) + 0.08)
                    break
    order = scores.argsort()[::-1]
    best, second = int(order[0]), int(order[1])
    return labels[best], float(scores[best]), labels[second], float(scores[second])


def main() -> int:
    # Fresh subset — intentionally avoids the previous 20-id sample.
    org_ids = [
        8, 3270, 530,  # Thames Talbot (known good), Project Canoe (was miss), Go Jeunesse (FR)
        2096, 1902, 2048,  # KidsAbility, Halton, Fondation Gisèle (split test)
        85, 1645, 1544, 949,  # earlier absents / mixed
        1480, 1332, 384, 1764, 2120,  # new-ish mix from restored DB
    ]
    # Dedup while keeping order
    org_ids = list(dict.fromkeys(org_ids))

    rows = supabase.table("organizations").select(
        "id,name,website,municipality,province,description"
    ).in_("id", org_ids).execute().data
    by_id = {r["id"]: r for r in rows}
    ordered = [by_id[i] for i in org_ids if i in by_id]

    print(f"Assessing {len(ordered)} orgs with improved values search/prompt…")
    assessor = OrganizationAssessor()
    extracted = []
    absent = 0
    skipped = 0
    for i, org in enumerate(ordered, 1):
        name = org["name"]
        print(f"\n=== {i}/{len(ordered)} {name} ===", flush=True)
        outcome = assessor.assess_with_outcome(
            raw_name=name,
            municipality=org.get("municipality"),
            province=org.get("province"),
            known_website=org.get("website"),
            existing_description=org.get("description") or "",
        )
        result = outcome.result or {}
        flags = [
            f for f in (result.get("flags") or [])
            if isinstance(f, str) and f.lower().startswith("values")
        ]
        raw = result.get("values_raw")
        print("flags", flags, "skip", outcome.skip_reason, flush=True)
        print("raw", (raw or "")[:240], flush=True)
        if outcome.skip_reason:
            skipped += 1
            continue
        if "values via=extracted" in [f.lower() for f in flags] and raw:
            extracted.append({
                "id": org["id"],
                "name": name,
                "website": org.get("website"),
                "values_raw": raw,
                "llm_mapped": result.get("values") or [],
            })
        else:
            absent += 1

    Path("/tmp/values_sample3_extracted.json").write_text(
        json.dumps(extracted, ensure_ascii=False, indent=2)
    )
    print(f"\nExtracted: {len(extracted)}  absent: {absent}  skipped: {skipped}")

    taxonomy = load_taxonomy()
    labels = [e["label"] for e in taxonomy]
    label_l = [lab.lower() for lab in labels]
    passages = [taxonomy_passage(e) for e in taxonomy]
    embedder = JinaEmbeddingService()
    print(f"Embedding {len(passages)} Knowdell passages…")
    tax_vecs = np.array(embedder.embed(passages, task="text-matching"), dtype=np.float32)
    tax_vecs /= np.linalg.norm(tax_vecs, axis=1, keepdims=True) + 1e-12

    report = []
    print("\n" + "=" * 72)
    print(f"FLOOR={FLOOR}  MARGIN={MARGIN}  (text-matching + FR gloss + lexical)")
    print("=" * 72)
    for org in extracted:
        phrases = split_phrases(org["values_raw"])
        if not phrases:
            phrases = [org["values_raw"][:80]]
        queries = [gloss_query(p) for p in phrases]
        raw_vecs = np.array(embedder.embed(phrases, task="text-matching"), dtype=np.float32)
        raw_vecs /= np.linalg.norm(raw_vecs, axis=1, keepdims=True) + 1e-12
        gloss_vecs = np.array(embedder.embed(queries, task="text-matching"), dtype=np.float32)
        gloss_vecs /= np.linalg.norm(gloss_vecs, axis=1, keepdims=True) + 1e-12

        kept: list[str] = []
        matches = []
        print(f"\n{org['name']}")
        print(f"  website: {org['website']}")
        print(f"  raw split: {phrases}")
        for phrase, vec, gvec, query in zip(phrases, raw_vecs, gloss_vecs, queries, strict=False):
            use_gloss = gvec if query != phrase else None
            lab, sc, lab2, sc2 = score_phrase(phrase, vec, use_gloss, tax_vecs, labels, label_l)
            margin = sc - sc2
            ok = sc >= FLOOR and margin >= MARGIN
            matches.append({
                "phrase": phrase,
                "query": query,
                "label": lab,
                "score": round(sc, 3),
                "second": lab2,
                "second_score": round(sc2, 3),
                "margin": round(margin, 3),
                "keep": ok,
            })
            mark = "KEEP" if ok else "drop"
            print(
                f"  [{mark}] {phrase!r:40} → {lab:28} {sc:.3f}  Δ{margin:.3f}"
                + (f"  [gloss: {query}]" if query != phrase else "")
            )
            if ok:
                kept.append(lab)
        unique = list(dict.fromkeys(kept))
        print(f"  → embed values_list: {unique or '[]'}")
        print(f"  → LLM mapped:        {org['llm_mapped']}")
        report.append({
            "name": org["name"],
            "website": org["website"],
            "phrases": phrases,
            "matches": matches,
            "values_list": unique,
            "llm_mapped": org["llm_mapped"],
        })

    Path("/tmp/values_sample3_matched.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2)
    )
    print(f"\nOrgs assessed: {len(ordered)}")
    print(f"Published values found: {len(extracted)}")
    print(f"No published list: {absent}")
    print(f"Skipped: {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
