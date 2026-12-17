"""How skills are named in the report, and spelled out on first mention.

Every skill named anywhere after Part 1 stands for several wordings, not a
single phrase an employer typed. A reader cannot act on "Spreadsheets: 289
jobs" without knowing that it counts "Excel" and "Google Sheets" too, so
a skill's wordings are spelled out the first time the report names it, and
the short name is used from then on.

Deliberately not called a cluster anywhere the reader can see. The word is
reserved for the frequent-pattern work in Part 4, where it means a set of
different skills that employers ask for together - a separate idea that
would be easy to confuse with this one.
"""

from __future__ import annotations

from skill_canon import SkillCanonicalizer

_SMALL_WORDS = frozenset(
    {
        "a",
        "à",
        "an",
        "and",
        "d",
        "de",
        "des",
        "du",
        "et",
        "la",
        "le",
        "les",
        "of",
        "the",
    }
)


# Words whose usual spelling is not plain title case: acronyms and product
# names. Matched word by word, lower case.
_SPELLING = {
    "ai": "AI",
    "autocad": "AutoCAD",
    "cad": "CAD",
    "cpr": "CPR",
    "crm": "CRM",
    "ia": "IA",
    "linkedin": "LinkedIn",
    "powerpoint": "PowerPoint",
    "quickbooks": "QuickBooks",
    "rcr": "RCR",
    "seo": "SEO",
    "sharepoint": "SharePoint",
    "wordpress": "WordPress",
}


class SkillNamer:
    def __init__(self, canonicalizer: SkillCanonicalizer) -> None:
        self._canonicalizer = canonicalizer
        self._introduced: set[str] = set()
        self._pending: list[str] = []

    def label(self, skill: str) -> str:
        """Title-case a skill name, respecting French particles."""
        self.mention(skill)
        words = []
        for i, word in enumerate(skill.split(" ")):
            particle = word.split("'", 1)[0] if "'" in word else word
            if word in _SPELLING:
                words.append(_SPELLING[word])
            elif i and particle in _SMALL_WORDS:
                words.append(word)
            elif word:
                words.append(word[:1].upper() + word[1:])
        return " ".join(words)

    def mention(self, skill: str) -> None:
        """Record that the report has named this skill."""
        if skill not in self._introduced and skill not in self._pending:
            self._pending.append(skill)

    def forget_pending(self) -> None:
        """Treat the skills named so far as already explained to the reader."""
        self._introduced.update(self._pending)
        self._pending.clear()

    def print_wording_notes(self, limit: int = 0) -> None:
        """Spell out the wordings behind skills named since the last call."""
        new = [s for s in self._pending if self._canonicalizer.aliases(s)]
        self._introduced.update(self._pending)
        self._pending.clear()
        if not new:
            return

        shown = new[:limit] if limit else new
        print("\nWhat these skills include (first mention)")
        print("-" * 80)
        print("Each name below stands for all the wordings listed after it.\n")
        for skill in shown:
            aliases = self._canonicalizer.aliases(skill)
            listed = ", ".join(aliases[:6])
            extra = f", +{len(aliases) - 6} more" if len(aliases) > 6 else ""
            print(f"  {self.label(skill)} = {listed}{extra}")
        if len(new) > len(shown):
            print(f"  ...and {len(new) - len(shown):,} more skills named above.")
