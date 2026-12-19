"""Give every skill an English and a French label, and say where each came from.

The report counts phrases employers wrote, which means a skill often has a name
in only one language. Filling the gap silently would let a translation we
invented look like evidence that someone asked for it, so each label carries
the strongest claim we can honestly make about it:

    merged      the wording was written in postings and is counted in this skill
    separate    the wording was written in postings, but as its own skill, so
                its postings are counted on a different row
    translated  nobody wrote it; we supplied it, and it is marked with *
    brand       a product name that should not be translated at all

Only "merged" is evidence. "separate" is a pointer at a split we did not merge,
and is shown with its own count so the two halves can be read together.

The convention of marking an unattested form with a leading asterisk is
borrowed from historical linguistics, where *form has always meant a
reconstruction rather than something anyone was recorded saying.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from skill_canon import normalize_phrase

_DIR = Path(__file__).resolve().parent
TRANSLATIONS_PATH = _DIR / "skill_translations.json"

# How close an other-language phrase must be before we point at it as the
# probable equivalent. Lower than the merge bar on purpose: we are flagging a
# possible split for the reader, not quietly combining two counts.
LINK_FLOOR = 0.75

MERGED = "merged"
SEPARATE = "separate"
TRANSLATED = "translated"
BRAND = "brand"
MISSING = "missing"


class BilingualLabels:
    """Resolves the English and French name of each canonical skill."""

    def __init__(
        self,
        canonicalizer,
        vectors_by_phrase,
        skill_freq,
        path: Path = TRANSLATIONS_PATH,
    ):
        self._canon = canonicalizer
        self._freq = skill_freq

        data = json.loads(path.read_text()) if path.exists() else {}
        self._do_not_translate = {
            normalize_phrase(p) for p in data.get("do_not_translate", [])
        }
        self._translations = {
            normalize_phrase(skill): {
                "en": entry.get("en"),
                "fr": entry.get("fr"),
                "note": entry.get("note"),
            }
            for skill, entry in data.get("translations", {}).items()
        }

        self._phrases = list(vectors_by_phrase) if vectors_by_phrase else []
        if self._phrases:
            self._index = {p: i for i, p in enumerate(self._phrases)}
            self._vectors = np.vstack([vectors_by_phrase[p] for p in self._phrases])
        else:
            self._index = {}
            self._vectors = None
        self._phrase_language = {
            p: canonicalizer.phrase_language(p) for p in self._phrases
        }

        # Skill pairs a reviewer ruled apart in skill_crosslang_pairs.json, by
        # skill, so a rejected wording is never offered as the other's
        # equivalent through any of its group's wordings.
        self._rejected = {
            frozenset({canonicalizer.canonical(e["en"]), canonicalizer.canonical(e["fr"])})
            for e in canonicalizer.rejected_crosslang
            if e.get("en") and e.get("fr")
        }

        self._cache: dict[str, dict] = {}
        self._nearest_cache: dict[tuple[str, str], tuple[str, float] | None] = {}

    def labels(self, canonical: str) -> dict:
        """Return {'en': {...}, 'fr': {...}} with text, count and source."""
        if canonical not in self._cache:
            self._cache[canonical] = self._resolve(canonical)
        return self._cache[canonical]

    def _resolve(self, canonical: str) -> dict:
        # The canonical phrase comes first so that, when several wordings in a
        # language qualify, the skill is shown under the name the rest of the
        # report already uses. Only wordings employers wrote count as merged
        # text: a hand-picked skill name ("spreadsheets") stays the row's name
        # but is not quoted as something a posting said.
        members = [
            p
            for p in [canonical, *self._canon.aliases(canonical)]
            if self._canon.written(p)
        ]
        by_language = {"en": [], "fr": []}
        for phrase in members:
            language = self._phrase_language.get(phrase) or self._canon.phrase_language(
                phrase
            )
            if language in by_language:
                by_language[language].append(phrase)
        # A name whose language can't be told ("crisis intervention" reads as
        # French word by word) is still the skill's own name, and the rest of
        # the report uses it; when the skill has English wordings, show it there.
        if (
            by_language["en"]
            and canonical in members
            and self._canon.phrase_language(canonical) == "?"
        ):
            by_language["en"].insert(0, canonical)

        resolved = {}
        for language in ("en", "fr"):
            observed = by_language[language]
            if observed:
                resolved[language] = {
                    "text": observed[0],
                    "count": self._freq.get(canonical, 0),
                    "source": MERGED,
                }
                continue

            if canonical in self._do_not_translate:
                resolved[language] = {
                    "text": canonical,
                    "count": self._freq.get(canonical, 0),
                    "source": BRAND,
                }
                continue

            # A wording somebody actually wrote beats one we supplied, even
            # when it is filed under a different skill.
            other = "fr" if language == "en" else "en"
            nearest = self._mutual_nearest(canonical, language, other)
            if nearest:
                phrase, similarity = nearest
                other_skill = self._canon.canonical(phrase)
                resolved[language] = {
                    "text": other_skill,
                    "count": self._freq.get(other_skill, 0),
                    "source": SEPARATE,
                    "similarity": similarity,
                }
                continue

            supplied = self._translations.get(canonical, {}).get(language)
            # A supplied name that employers did write, as a skill of its own,
            # is a split pair, not an invented name: show it with its count.
            written = self._canon.canonical(supplied) if supplied else None
            if written and written != canonical and self._freq.get(written, 0):
                resolved[language] = {
                    "text": written,
                    "count": self._freq[written],
                    "source": SEPARATE,
                }
                continue
            if supplied:
                resolved[language] = {
                    "text": supplied,
                    "count": 0,
                    "source": TRANSLATED,
                }
                continue

            resolved[language] = {"text": None, "count": 0, "source": MISSING}

        return resolved

    def _mutual_nearest(self, canonical: str, language: str, back_language: str):
        """Closest phrase in `language` that also points back at this skill.

        Requiring the pointer to run both ways is what keeps merely related
        words out. "Community engagement" is the nearest English phrase to a
        dozen French community terms, so a one-way rule would attach it to all
        of them; the return trip picks exactly one and discards the rest.
        """
        forward = self._nearest_in_language(canonical, language)
        if not forward:
            return None

        phrase, similarity = forward
        back = self._nearest_in_language(phrase, back_language)
        if not back or self._canon.canonical(back[0]) != canonical:
            return None
        return phrase, similarity

    def _nearest_in_language(
        self, phrase: str, language: str
    ) -> tuple[str, float] | None:
        """Closest phrase in `language` that belongs to some other skill."""
        key = (phrase, language)
        if key in self._nearest_cache:
            return self._nearest_cache[key]

        result = None
        if self._vectors is not None and phrase in self._index:
            own_skill = self._canon.canonical(phrase)
            similarities = self._vectors @ self._vectors[self._index[phrase]]
            for position in np.argsort(-similarities):
                candidate = self._phrases[int(position)]
                similarity = float(similarities[position])
                if similarity < LINK_FLOOR:
                    break
                if self._phrase_language.get(candidate) != language:
                    continue
                if self._canon.canonical(candidate) == own_skill:
                    continue
                if frozenset({own_skill, self._canon.canonical(candidate)}) in self._rejected:
                    continue  # a reviewer ruled these two apart
                result = (candidate, similarity)
                break

        self._nearest_cache[key] = result
        return result

    def format_pair(self, canonical: str) -> str:
        """One-line bilingual rendering used in the report tables."""
        labels = self.labels(canonical)
        parts = []
        for language in ("en", "fr"):
            entry = labels[language]
            if entry["source"] == BRAND:
                return f"{entry['text']} (product name, not translated)"
            if entry["text"] is None:
                parts.append(f"{language.upper()}: -")
            elif entry["source"] == TRANSLATED:
                parts.append(f"{language.upper()}: {entry['text']}* (0)")
            else:
                parts.append(f"{language.upper()}: {entry['text']} ({entry['count']})")
        return "   ".join(parts)

    def source_counts(self, skills) -> dict:
        """Tally label provenance across a set of skills, for the methods section."""
        tally: dict[str, int] = {}
        for skill in skills:
            for entry in self.labels(skill).values():
                tally[entry["source"]] = tally.get(entry["source"], 0) + 1
        return tally
