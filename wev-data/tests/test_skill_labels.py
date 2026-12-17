"""Merged labels quote only employers' wording; rejected pairs are never linked."""

import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skill_canon import PhraseLanguageDetector, SkillCanonicalizer  # noqa: E402
from skill_labels import MERGED, SEPARATE, BilingualLabels  # noqa: E402


class _Detector(PhraseLanguageDetector):
    """French when accented or tagged, English otherwise."""

    def lean(self, phrase: str) -> tuple[str, float]:
        return ("fr" if "é" in phrase or "tableur" in phrase else "en"), 1.0


def _labels(tmp_path, mapping, counts, vectors=None, rejected=None):
    canon = SkillCanonicalizer(
        mapping,
        Counter(counts),
        phrase_languages={},
        detector=_Detector(),
        rejected_crosslang=rejected,
    )
    freq = Counter()
    for phrase, n in counts.items():
        freq[mapping[phrase]] += n
    return BilingualLabels(canon, vectors, freq, path=tmp_path / "none.json")


def test_a_hand_picked_name_is_not_quoted_as_employers_wording(tmp_path):
    # Overrides named the group "spreadsheets"; no posting wrote that.
    mapping = {"excel": "spreadsheets", "google sheets": "spreadsheets", "tableur": "spreadsheets"}
    labels = _labels(tmp_path, mapping, {"excel": 5, "google sheets": 2, "tableur": 1})
    en = labels.labels("spreadsheets")["en"]
    assert (en["text"], en["source"]) == ("excel", MERGED)
    assert labels.labels("spreadsheets")["fr"]["text"] == "tableur"


def _mental_health(tmp_path, rejected):
    en, alias, fr = "mental health assessment", "mental health evaluation", "santé mentale"
    vector = np.array([1.0, 0.0], dtype=np.float32)
    return _labels(
        tmp_path,
        {en: en, alias: en, fr: fr},
        {en: 3, alias: 1, fr: 4},
        vectors={en: vector, alias: vector, fr: vector},
        rejected=rejected,
    )


def test_without_a_verdict_the_close_pair_is_shown_as_separate(tmp_path):
    labels = _mental_health(tmp_path, rejected=None)
    assert labels.labels("mental health assessment")["fr"]["source"] == SEPARATE


def test_a_rejected_pair_is_not_offered_either_way_even_through_an_alias(tmp_path):
    rejected = [{"en": "mental health evaluation", "fr": "santé mentale", "decision": "reject"}]
    labels = _mental_health(tmp_path, rejected)
    assert labels.labels("mental health assessment")["fr"]["source"] != SEPARATE
    assert labels.labels("santé mentale")["en"]["source"] != SEPARATE
