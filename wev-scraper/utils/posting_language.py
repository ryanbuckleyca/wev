"""The language a posting is written in, and the languages a job asks for.

Two different facts, kept in two columns:

* ``jobs.language``: the language the posting is *written* in ("en", "fr", or
  "bilingual" when it is written in both). Decided here from the text, by
  counting common words, not by the model: it is a property of the text, and
  the model used to mix it up with the job's requirements.
* ``jobs.language_required``: the languages the job asks the person to speak
  or write, each ``{"language", "level", "quote"}``. The model reads these;
  ``language_requirements`` keeps only well-formed items whose quote is in
  the posting.
"""

from __future__ import annotations

import re

from utils.skill_quotes import quote_in_posting

# Short, very common words that tell French from English. Words both
# languages use ("a", "on", "important") are left out, so each word counts
# for one side only.
_FRENCH = frozenset(
    "le la les des du de et un une pour dans avec sur est sont nous vous notre "
    "votre nos vos au aux qui que ou en ce cette ces leur leurs être avoir".split()
)
_ENGLISH = frozenset(
    "the and of to for with in our you your we is are will be an this that "
    "these their they or as at by from have has".split()
)
_WORD = re.compile(r"[a-zàâäçéèêëîïôöûùüÿœæ']+")

# A paragraph needs this many words to count toward either language, so a
# French heading over an English posting does not make it bilingual.
_MIN_PARAGRAPH_WORDS = 6
# Long paragraphs are judged in pieces of this many words: two thirds of
# postings arrive as one long line, and an English half followed by a French
# half ("la version française suit") must count as both, not as one majority.
_CHUNK_WORDS = 40
# Each language must hold this share of the counted words, and this many
# words, for the posting to be written in both.
_BILINGUAL_SHARE = 0.25
_BILINGUAL_MIN_WORDS = 40

POSTING_LANGUAGES = frozenset({"en", "fr", "bilingual"})
LEVELS = frozenset({"required", "asset"})

# Names the model may use instead of a code.
_LANGUAGE_NAMES = {
    "french": "fr", "français": "fr", "francais": "fr", "fra": "fr", "fre": "fr",
    "english": "en", "anglais": "en", "eng": "en",
    "spanish": "es", "espagnol": "es", "español": "es",
    "arabic": "ar", "arabe": "ar",
    "mandarin": "zh", "chinese": "zh", "chinois": "zh", "cantonese": "yue", "cantonais": "yue",
    "vietnamese": "vi", "vietnamien": "vi", "russian": "ru", "russe": "ru",
    "ukrainian": "uk", "ukrainien": "uk", "farsi": "fa", "persian": "fa", "persan": "fa",
    "somali": "so", "tamil": "ta", "korean": "ko", "coréen": "ko", "japanese": "ja", "japonais": "ja",
    "cri": "cr", "ojibway": "oj", "anishinaabemowin": "oj",
    "cree": "cr", "inuktitut": "iu", "ojibwe": "oj",
    "portuguese": "pt", "portugais": "pt",
    "italian": "it", "italien": "it",
    "german": "de", "allemand": "de",
    "punjabi": "pa", "tagalog": "tl", "hindi": "hi", "urdu": "ur",
    "creole": "ht", "créole": "ht", "haitian creole": "ht",
    "other": "mul", "another language": "mul", "multiple": "mul",
    "asl": "ase", "american sign language": "ase",
    "lsq": "fcs", "langue des signes québécoise": "fcs",
}
_CODE = re.compile(r"^[a-z]{2,3}$")


def _pieces(words: list[str]) -> list[list[str]]:
    return [words[i : i + _CHUNK_WORDS] for i in range(0, len(words), _CHUNK_WORDS)]


def detect_posting_language(text: str | None) -> str | None:
    """'fr', 'en' or 'bilingual' for the posting's text; None if too little text.

    Counts common French and English words paragraph by paragraph (a long
    paragraph in pieces of _CHUNK_WORDS words). Each piece counts, with all
    its words, toward the language most of its common words are in. A posting is bilingual only when both languages hold
    a real share of it (a French posting with one English line is French).
    """
    french = english = 0
    chunks: list[list[str]] = []
    short: list[str] = []  # consecutive short lines (list items), judged together
    for paragraph in re.split(r"\n+", text or ""):
        paragraph_words = _WORD.findall(paragraph.lower())
        if len(paragraph_words) < _MIN_PARAGRAPH_WORDS:
            short += paragraph_words
            continue
        if short:
            chunks += _pieces(short)
            short = []
        chunks += _pieces(paragraph_words)
    if short:
        chunks += _pieces(short)
    for words in chunks:
        if len(words) < _MIN_PARAGRAPH_WORDS:
            continue
        n_fr = sum(w in _FRENCH for w in words)
        n_en = sum(w in _ENGLISH for w in words)
        if n_fr > n_en:
            french += len(words)
        elif n_en > n_fr:
            english += len(words)
    total = french + english
    if total == 0:
        return None
    if min(french, english) >= max(_BILINGUAL_MIN_WORDS, _BILINGUAL_SHARE * total):
        return "bilingual"
    return "fr" if french >= english else "en"


def _language_code(value) -> str | None:
    name = " ".join(str(value or "").strip().lower().split())
    if name in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[name]
    return name if _CODE.match(name) else None


def language_requirements(items, text: str | None) -> list[dict] | None:
    """The model's language_required answer, checked against the posting.

    Keeps items with a known language, a level of "required" or "asset", and
    a quote found in the posting. One item per language: "required" wins over
    "asset". None when the model gave no list, or gave items none of which
    held up (unknown: leave the column alone); [] only when the model itself
    answered that the posting asks for no language.
    """
    if not isinstance(items, list):
        return None
    kept: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("language") or "").strip().lower()
        # "Bilingual" in a Canadian posting means French and English.
        codes = ["fr", "en"] if name.startswith(("bilingu", "bilingue")) else [_language_code(name)]
        level = str(item.get("level") or "").strip().lower()
        quote = str(item.get("quote") or "").strip()
        if level not in LEVELS or not quote_in_posting(quote, text):
            continue
        for code in codes:
            if not code or (code in kept and kept[code]["level"] == "required"):
                continue
            kept[code] = {"language": code, "level": level, "quote": quote}
    if items and not kept:
        return None  # every item was rejected: that is not "none stated"
    return list(kept.values())
