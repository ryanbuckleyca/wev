"""The word check may accept a skill's wording in the other language."""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dataset import _translations  # noqa: E402
from scraper_checks import grounded_skills  # noqa: E402
from skill_canon import PhraseLanguageDetector, SkillCanonicalizer  # noqa: E402

FR, EN = "entreposage des aliments", "food storage"


class _Detector(PhraseLanguageDetector):
    """Reads each phrase's language outright."""

    def lean(self, phrase: str) -> tuple[str, float]:
        return ("fr" if phrase == FR else "en"), 1.0


def _canonicalizer() -> SkillCanonicalizer:
    # The group is named after its most common wording, the French one.
    return SkillCanonicalizer(
        {FR: FR, EN: FR},
        Counter({FR: 5, EN: 1}),
        phrase_languages={FR: Counter(fr=5), EN: Counter(en=3)},
        detector=_Detector(),
    )


def test_the_group_name_is_offered_as_the_other_language_wording():
    translations = _translations(_canonicalizer())
    assert translations(EN) == [FR]
    assert translations(FR) == [EN]


def test_an_english_skill_on_a_french_posting_is_kept():
    translations = _translations(_canonicalizer())
    posting = "Responsable de l'entreposage des aliments"
    assert grounded_skills([EN], posting, alternatives=translations) == [EN]
