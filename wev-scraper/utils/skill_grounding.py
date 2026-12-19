"""Keep only the skills a posting actually asks for.

The model sometimes adds skills the posting never mentions: guessed from the
job title, or what similar jobs usually need, or carried over from another
posting in the same batch. A posting with no text at all still got five
skills. This module checks each skill against the posting.

Not used by the scraper: production keeps every skill with its quote and flags
the ones whose quote is not found (utils/skill_quotes.py). The report
(wev-data/scraper_checks.py) and the skill check's experiments
(wev-data/checks/tools/skills/run_extraction.py) use the stricter rule below.

Plain skill labels (the default prompt): a skill is kept only if at least one
of its words appears in the posting. Words are compared on their first four
letters, ignoring case and accents, so "animer" supports "animation". This
removed 10 of 11 invented skills in the hand-checked sample while keeping
almost every real one (wev-data/checks/skills). It cannot catch an invented
skill that happens to share a word with the posting.

Quoted skills (from an earlier, since-removed prompt variant) are checked more strictly. The
model returns each skill with the words it came from:

    {"skill": "food handling", "quote": "Bonne connaissance des procédures de manipulation des aliments"}

and the skill is kept only when the quote is really in the posting, word for
word, and the skill shares a word with its quote. Stricter, but on the lite
model it found only half as many real skills, so it is not the default.

With no posting text to check against, skills are kept as they are.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Callable, Iterable

_TAG = re.compile(r"<[^>]+>")

# Words that carry no meaning on their own, in either official language
# (accents stripped, since words are compared after _fold).
_FILLER = frozenset(
    {
        "and",
        "the",
        "for",
        "with",
        "des",
        "les",
        "une",
        "aux",
        "par",
        "sur",
        "pour",
        "avec",
        "dans",
        "skills",
        "skill",
        "competences",
        "competence",
    }
)


def _fold(text: str) -> str:
    """Lower-case, strip HTML, accents and extra spaces, for comparing text."""
    text = html.unescape(_TAG.sub(" ", str(text)))
    decomposed = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(plain.replace("’", "'").replace("\u00a0", " ").split())


def _stems(text: str) -> set[str]:
    """Rough word stems: the first four letters of each meaningful word.

    Four letters lets a verb in the posting support the matching noun in the
    label ("animer" / "animation"). Irregular pairs ("rédige" / "rédaction")
    still fail, so the model is asked to reuse the posting's own words.
    """
    words = re.findall(r"\w+", _fold(text))
    return {w[:4] for w in words if len(w) >= 3 and w not in _FILLER}


def quote_in_posting(quote: str, description: str) -> bool:
    """True when the quote appears in the posting as whole words."""
    needle = _fold(quote)
    if not needle:
        return False
    return (
        re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", _fold(description)) is not None
    )


def skill_matches_quote(skill: str, quote: str) -> bool:
    """True when the skill label shares at least one word with the text.

    The text is the skill's quote, or the whole posting for plain labels.
    """
    label = _stems(skill)
    if not label:
        # Very short labels ("CPR", "RCR", "Git") must appear whole in the quote.
        return quote_in_posting(skill, quote)
    evidence = _stems(quote)
    return any(a.startswith(b) or b.startswith(a) for a in label for b in evidence)


def phrase_fully_in_text(phrase: str, text: str) -> bool:
    """True when every word of the phrase is in the text.

    Stricter than skill_matches_quote, for wordings borrowed from elsewhere
    (translations): one shared word is enough for the model's own label, but a
    borrowed wording must be there in full, or "psycho-social support" would
    pass on any posting that says "social".
    """
    label = _stems(phrase)
    if not label:
        return quote_in_posting(phrase, text)
    evidence = _stems(text)
    return all(any(a.startswith(b) or b.startswith(a) for b in evidence) for a in label)


def grounded_skills(
    raw: object,
    description: str,
    alternatives: Callable[[str], Iterable[str]] | None = None,
) -> list[str] | None:
    """Turn the model's skills_raw into the list to store.

    Returns None when the model sent something unusable (the column is then
    left alone), and a possibly empty list otherwise.

    `alternatives`, if given, returns other wordings of a skill, typically its
    known translations. A skill that fails the check is kept when every word of
    one of those wordings is in the text, so "food storage" on a French posting survives when the
    posting says "entreposage des aliments". Without it, the check is literal.
    """
    if not isinstance(raw, list):
        return None

    def supported(skill: str, text: str) -> bool:
        if skill_matches_quote(skill, text):
            return True
        return alternatives is not None and any(
            phrase_fully_in_text(other, text) for other in alternatives(skill) if other
        )

    kept: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            skill = str(item.get("skill") or "").strip()
            quote = str(item.get("quote") or "").strip()
            if not skill or not quote_in_posting(quote, description):
                continue
            if not supported(skill, quote):
                continue
        else:
            skill = str(item).strip()
            if not skill:
                continue
            if description.strip() and not supported(skill, description):
                continue
        key = _fold(skill)
        if key not in seen:
            seen.add(key)
            kept.append(skill)
    return kept
