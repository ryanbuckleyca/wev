"""Structured compensation extraction from raw wage text.

Pure regex implementation — no LLM. The wage strings in the DB are already
short, extracted salary phrases (e.g. '26,78$', '67 000$ à 80 000$', '$25/hr').
Regex is faster, deterministic, and more accurate than a small LLM for this task.

Provides:
- CompensationExtraction dataclass
- extract_compensation: regex-based extraction
- currency_guard: nulls structured fields for non-CAD currencies
- normalize_biweekly: maps "par quinzaine" to WEEK unit with halved amounts
- extract_and_guard: main entry point chaining all steps
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Vague / non-extractable patterns
# ---------------------------------------------------------------------------

_VAGUE_PATTERNS = re.compile(
    r"^\s*(competitive|to be discussed|à discuter|selon expérience|"
    r"selon l'expérience|à déterminer|to be determined|negotiable|"
    r"à négocier|tbd|n/a|na|not available|à confirmer|to be confirmed|"
    r"selon la convention|selon l'échelle)\s*$",
    re.IGNORECASE,
)

_BIWEEKLY_PATTERN = re.compile(r"par quinzaine", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Unit keyword patterns
# ---------------------------------------------------------------------------

_HOUR_RE = re.compile(
    r"heure|horaire|/h\b|/\s*hr\b|/\s*hour\b|de l'heure|par heure|\$/h\b|per hour|an hour|hourly",
    re.IGNORECASE,
)
_DAY_RE = re.compile(r"\bjour\b|/day\b|par jour|per day|daily", re.IGNORECASE)
_WEEK_RE = re.compile(r"semaine|/week\b|par semaine|hebdo|per week|weekly", re.IGNORECASE)
_MONTH_RE = re.compile(r"\bmois\b|/month\b|par mois|mensuel|per month|monthly", re.IGNORECASE)
_YEAR_RE = re.compile(
    r"ann[ée]e|/\s*year\b|annuel|annual|par an\b|per year|yearly|per annum|\bannum\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Number parsing
# Handles all formats seen in the DB:
#   French decimal:    25,53   25,78   18,50
#   French thousands:  67 000  58 000  25 000
#   French both:       58 614,50
#   English decimal:   25.63   29.73
#   English thousands: 100,000  75,000
#   English both:      $56,987.50
#   Plain integer:     18  21  35  4700  100000
# ---------------------------------------------------------------------------

# Matches a salary number token: optional $, digits with optional
# space/comma/dot separators, optional trailing $
_NUM_TOKEN_RE = re.compile(
    r"""
    \$?                          # optional leading $
    (
      \d{1,3}                    # 1-3 digits
      (?:[\s\u00a0]\d{3})+       # French thousands: "67 000", "100 000"
      (?:[,\.]\d{1,2})?          # optional decimal
    |
      \d{1,3}                    # 1-3 digits
      (?:,\d{3})+                # English thousands: "67,000", "100,000"
      (?:\.\d{1,2})?             # optional decimal
    |
      \d+\.\d{1,3}(?!\d)         # dot decimal: "25.63", "26.074"
    |
      \d+,\d{1,2}(?!\d)          # comma decimal: "25,53" "18,50"
    |
      \d+                        # plain integer: "18" "21" "4700"
    )
    \s*\$?                       # optional trailing $
    """,
    re.VERBOSE,
)


def _parse_number(s: str) -> Optional[float]:
    """Parse a number token, handling French and English formatting."""
    s = s.strip().replace("\u00a0", " ").replace("$", "").strip()

    has_space = " " in s
    has_comma = "," in s
    has_dot = "." in s

    if has_space:
        # French thousands: "67 000" or "67 000,53"
        s = s.replace(" ", "")
        if has_comma:
            s = s.replace(",", ".")
    elif has_comma and has_dot:
        # English: "25,000.50" — comma is thousands separator
        s = s.replace(",", "")
    elif has_comma:
        # Ambiguous: "25,53" (French decimal) vs "25,000" (English thousands)
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            # French decimal: "25,53" → 25.53
            s = s.replace(",", ".")
        else:
            # English thousands: "25,000" → 25000
            s = s.replace(",", "")

    try:
        return float(s)
    except ValueError:
        return None


# Numbers in wage text that are not pay: percentages ("4% vacation pay"),
# pay-scale positions ("Step 1", "classe 9"; a short number only, so "Grade
# 55,000-65,000" keeps its pay), hours ("37.5 hours/week"), contract lengths
# ("6 month contract"), head counts ("2 positions") and FTE ("0.8 FTE").
_NOT_PAY_RE = re.compile(
    r"""
    \d+(?:[.,]\d+)?\s*%
    | \b(?:step|level|grade|class|classe|[ée]chelon|niveau|band|tier)\s*\d{1,2}[a-z]?\b(?![,.\s  ]?\d{3})
    | (?:\d+(?:[.,]\d+)?\s*(?:-|–|à|to)\s*)?\d+(?:[.,]\d+)?\s*(?:hours?|hrs?|heures?|h)\s*(?:/|per|par|a|an?)\s*(?:week|semaine)
    | (?:\d+(?:[.,]\d+)?\s*(?:-|–|à|to)\s*)?\d+(?:[.,]\d+)?\s*(?:hours|hrs|heures)\b
    | \b\d+\s*(?:days?|jours?)\s*(?:/|per|par|a|an?)\s*(?:week|semaine)
    | \b\d+\s*(?:months|weeks|days|years|mois|semaines|jours|ans)\b
    | \b\d+[\s-]*(?:month|week|year|day)[\s-]*(?:contract|term|position|appointment|assignment)
    | \b\d+\s*(?:positions?|postes?|openings?)\b
    | \b\d*[.,]?\d+\s*(?:FTE|ETP)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)
# "$86k", "121.6K" -> thousands.
_THOUSANDS_K_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*k\b", re.IGNORECASE)
# "52, 000" (a space after the thousands comma) -> "52,000".
_SPACED_COMMA_RE = re.compile(r"\b(\d{1,3}),\s(\d{3})\b")


# "Salary: $121.6k - $150k Paid benefits: $29.4k - $40.3k": amounts after a
# benefits label are not pay.
_BENEFITS_LABEL_RE = re.compile(r"\b(?:benefits?|avantages(?: sociaux)?)\s*:", re.IGNORECASE)


def _clean_wage_text(wage_text: str, guesses: list[str]) -> str:
    """Remove numbers that are not pay and spell out shorthand thousands."""
    text = _BENEFITS_LABEL_RE.split(wage_text, maxsplit=1)[0]
    if not _NUM_TOKEN_RE.search(text):  # "Benefits: yes. $50,000": pay is after the label
        text = wage_text
    elif text != wage_text and _NUM_TOKEN_RE.search(wage_text[len(text):]):
        guesses.append("amounts after a benefits label ignored")
    text = _NOT_PAY_RE.sub(" ", text)
    text = _SPACED_COMMA_RE.sub(r"\1,\2", text)
    return _THOUSANDS_K_RE.sub(
        lambda m: f"{(_parse_number(m.group(1)) or 0) * 1000:.0f}", text
    )


def _expand_shorthand(amounts: list[float], guesses: list[str], wage_text: str = "") -> list[float]:
    """"$78-$80,000" means $78,000-$80,000; "$60,689 to $75," means $75,000.

    A small number (under 1,000) next to a large one (1,000 or more) is in
    thousands when the result lands within a factor of two of the large one.
    Not when the small number has cents or the text says hourly: "$30/hour
    ($58,500 annually)" is an hourly rate with its yearly equivalent.
    """
    if len(amounts) != 2:
        return amounts
    small, large = sorted(amounts)
    if small != int(small) or _HOUR_RE.search(_NOT_PAY_RE.sub(" ", wage_text)):
        return amounts
    if small < 1000 <= large and large / 2 <= small * 1000 <= large * 2:
        guesses.append(f"read {small:g} as {small * 1000:,.0f}")
        return [small * 1000, large]
    return amounts


def _extract_amounts(wage_text: str, guesses: list[str]) -> list[float]:
    """Every pay amount in the wage text, in order.

    Interpretations (rather than plain reading) are added to `guesses`.
    """
    tokens = _NUM_TOKEN_RE.findall(_clean_wage_text(wage_text, guesses))
    amounts = []
    for tok in tokens:
        val = _parse_number(tok)
        if val is not None and val > 0:
            amounts.append(val)
    return _expand_shorthand(amounts, guesses, wage_text)


def _min_max(amounts: list[float]) -> tuple[Optional[float], Optional[float]]:
    if not amounts:
        return None, None
    if len(amounts) == 1:
        return amounts[0], None
    return min(amounts), max(amounts)


def _extract_numbers(
    wage_text: str, guesses: list[str] | None = None
) -> tuple[Optional[float], Optional[float]]:
    """Extract all salary amounts from wage text, return (min, max)."""
    return _min_max(_extract_amounts(wage_text, [] if guesses is None else guesses))


def _magnitude_unit(dollars: float) -> str:
    """The unit an amount must be in when no keyword says otherwise."""
    if dollars >= 20_000:
        return "YEAR"
    if dollars >= 1_500:
        return "MONTH"
    if dollars >= 200:
        return "WEEK"
    return "HOUR"  # < 200 is clearly hourly (e.g. $18, $26.78)


def _infer_unit(wage_text: str, min_dollars: Optional[float]) -> Optional[str]:
    """Infer unit from keywords first, then magnitude as fallback."""
    if _HOUR_RE.search(wage_text):
        return "HOUR"
    if _DAY_RE.search(wage_text):
        return "DAY"
    if _WEEK_RE.search(wage_text):
        return "WEEK"
    if _MONTH_RE.search(wage_text):
        return "MONTH"
    if _YEAR_RE.search(wage_text):
        return "YEAR"

    if min_dollars is None:
        return None

    # Magnitude fallback — no unit keyword found, so we guess from the amount.
    # Thresholds are tuned for Canadian salary data. Confidence is reduced to
    # 0.5 when this path is taken (see extract_compensation).
    return _magnitude_unit(min_dollars)


def _settle_unit(
    unit: Optional[str], amounts: list[float], guesses: list[str]
) -> tuple[Optional[str], Optional[float], Optional[float]]:
    """Make the unit and the amounts agree; return (unit, min, max).

    "$30 per hour, equivalent to $62,400 annually" states both: keep the
    amounts that fit the unit _infer_unit picked (hourly wins). When no
    amount can be in the named unit ("$89,067 - $104,023 CAD hourly"), the
    keyword is the mistake: take the unit from the amounts instead, except a
    yearly salary written in thousands ("$101.00 - $107.00 CAD annually").
    """
    min_d, max_d = _min_max(amounts)
    if unit not in ("HOUR", "YEAR") or min_d is None:
        return unit, min_d, max_d
    fits = [a for a in amounts if (a < 1_000 if unit == "HOUR" else a >= 10_000)]
    if fits and len(fits) < len(amounts):
        guesses.append(f"kept the {unit.lower()} amounts; ignored the others")
        return unit, min(fits), (max(fits) if len(fits) > 1 else None)
    if not fits and unit == "YEAR" and max(amounts) < 1_000:
        # "$101.00 - $107.00 CAD annually": a yearly salary written in thousands.
        guesses.append("yearly amounts read as thousands")
        return unit, min_d * 1_000, (max_d * 1_000 if max_d is not None else None)
    if not fits:
        settled = _magnitude_unit(min(amounts))
        guesses.append(f"the text says {unit.lower()}, the amounts say {settled.lower()}")
        return settled, min_d, max_d
    return unit, min_d, max_d


def _detect_currency(wage_text: str) -> str:
    """Detect currency. Defaults to CAD."""
    if re.search(r"\bUSD\b|\bUS\$", wage_text, re.IGNORECASE):
        return "USD"
    if re.search(r"\bEUR\b|€", wage_text):
        return "EUR"
    if re.search(r"\bGBP\b|£", wage_text):
        return "GBP"
    return "CAD"


def _extract_hours_per_week(wage_text: str) -> Optional[int]:
    """Extract explicitly stated hours per week."""
    number = r"(\d+(?:[.,]\d+)?)"  # "37.5 hours/week" is 37.5, not 5
    m = re.search(number + r"\s*h(?:eures?)?(?:/|\s+par\s+)semaine", wage_text, re.IGNORECASE)
    if m:
        return round(float(m.group(1).replace(",", ".")))
    m = re.search(number + r"\s*(?:hours?|hrs?)\s*(?:per|/)\s*week", wage_text, re.IGNORECASE)
    if m:
        return round(float(m.group(1).replace(",", ".")))
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

# compensation_meta.notes starts with this when the pay was interpreted, not
# just read ("$78-$80,000" taken as $78,000-$80,000): a person should confirm it.
GUESS_PREFIX = "to confirm: "
# ...and this once a person has confirmed (or corrected) it.
CONFIRMED_PREFIX = "confirmed by a person: "


@dataclass
class CompensationExtraction:
    unit_text: Optional[str]    # 'HOUR'|'DAY'|'WEEK'|'MONTH'|'YEAR'|None
    min_value: Optional[int]    # CAD cents
    max_value: Optional[int]    # CAD cents
    hours_per_week: Optional[int]
    currency: Optional[str]
    raw_note: Optional[str]
    confidence: float           # 0.0–1.0


def _null_extraction(raw_note: str = "extraction_failed") -> CompensationExtraction:
    return CompensationExtraction(
        unit_text=None, min_value=None, max_value=None,
        hours_per_week=None, currency=None, raw_note=raw_note, confidence=0.0,
    )


def _to_cents(dollars: Optional[float]) -> Optional[int]:
    if dollars is None:
        return None
    return int(round(dollars * 100))


def extract_compensation(wage_text: str) -> CompensationExtraction:
    """Extract structured compensation from a raw wage string using regex."""
    guesses: list[str] = []
    amounts = _extract_amounts(wage_text, guesses)
    min_d, max_d = _min_max(amounts)
    # No amount, no unit ("0 CAD / Year"): the database requires both or neither.
    # Unit words that belong to hours or days per week ("37.5 hours/week") are
    # not the pay's unit.
    unit_words = _NOT_PAY_RE.sub(" ", wage_text)
    unit = _infer_unit(unit_words, min_d) if min_d is not None else None
    has_keyword = any(p.search(unit_words) for p in [_HOUR_RE, _DAY_RE, _WEEK_RE, _MONTH_RE, _YEAR_RE])
    if has_keyword:  # only a unit the text names can disagree with the amounts
        unit, min_d, max_d = _settle_unit(unit, amounts, guesses)
    currency = _detect_currency(wage_text)
    hours = _extract_hours_per_week(wage_text)

    if min_d is None:
        confidence = 0.0
    elif guesses or not has_keyword:
        # Interpreted rather than read (or the unit comes from the amount's
        # size, as it always has): lower confidence. Interpretations are also
        # named in compensation_meta.notes so a person can confirm them.
        confidence = 0.5
    else:
        confidence = 0.9

    return CompensationExtraction(
        unit_text=unit,
        min_value=_to_cents(min_d),
        max_value=_to_cents(max_d),
        hours_per_week=hours,
        currency=currency,
        raw_note=(f"{GUESS_PREFIX}{'; '.join(guesses)}" if min_d is not None and guesses else None),
        confidence=confidence,
    )


def currency_guard(extraction: CompensationExtraction) -> CompensationExtraction:
    """Null structured fields when currency is not CAD."""
    if extraction.currency is not None and extraction.currency != "CAD":
        note = extraction.currency
        if extraction.min_value is not None:
            note = f"${extraction.min_value / 100:.2f} {extraction.currency}"
        return CompensationExtraction(
            unit_text=None, min_value=None, max_value=None, hours_per_week=None,
            currency=extraction.currency, raw_note=note, confidence=extraction.confidence,
        )
    return extraction


def normalize_biweekly(extraction: CompensationExtraction, wage_text: str) -> CompensationExtraction:
    """Map 'par quinzaine' (bi-weekly) to WEEK unit with halved amounts."""
    if not _BIWEEKLY_PATTERN.search(wage_text):
        return extraction
    return CompensationExtraction(
        unit_text="WEEK",
        min_value=(round(extraction.min_value / 2)) if extraction.min_value is not None else None,
        max_value=(round(extraction.max_value / 2)) if extraction.max_value is not None else None,
        hours_per_week=extraction.hours_per_week,
        currency=extraction.currency,
        raw_note=extraction.raw_note,
        confidence=extraction.confidence,
    )


def extract_and_guard(wage_text: str) -> CompensationExtraction:
    """Main entry point: extract + apply all guards."""
    if not wage_text or not wage_text.strip():
        return _null_extraction("extraction_failed")

    if _VAGUE_PATTERNS.match(wage_text):
        return _null_extraction("vague")

    extraction = extract_compensation(wage_text)
    extraction = currency_guard(extraction)
    extraction = normalize_biweekly(extraction, wage_text)

    # Ensure max >= min — if inverted, swap and flag it so callers can audit
    if (extraction.min_value is not None and extraction.max_value is not None
            and extraction.max_value < extraction.min_value):
        logger.warning(
            "min/max inverted for wage=%r (min=%s, max=%s) — swapping",
            wage_text, extraction.min_value, extraction.max_value,
        )
        extraction = CompensationExtraction(
            unit_text=extraction.unit_text,
            min_value=extraction.max_value,
            max_value=extraction.min_value,
            hours_per_week=extraction.hours_per_week,
            currency=extraction.currency,
            raw_note=(extraction.raw_note or "") + " [min_max_swapped]",
            confidence=extraction.confidence,
        )

    return extraction


def is_guess(extraction: CompensationExtraction) -> bool:
    """True when the pay was interpreted, not just read: a person must confirm it."""
    return (extraction.raw_note or "").startswith(GUESS_PREFIX)


def pay_to_save(extraction: CompensationExtraction) -> CompensationExtraction:
    """The pay as a new posting is saved: a guess is held back.

    A guessed salary ("$78-$80,000" taken as $78,000-$80,000) is not shown
    until a person confirms it: the unit and amounts stay empty, the wage
    text and the "to confirm" note are kept, and scripts/reread_pay.py lists
    it with the guess for a person to confirm or correct.
    """
    if not is_guess(extraction):
        return extraction
    return replace(extraction, unit_text=None, min_value=None, max_value=None)
