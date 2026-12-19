"""Unit tests for extract_compensation and currency_guard.

Validates: Requirements 4.2, 4.3, 4.4, 4.9
"""
import pytest

from lib.compensation import (
    CompensationExtraction,
    currency_guard,
    extract_and_guard,
    extract_compensation,
)

# ---------------------------------------------------------------------------
# extract_compensation tests
# ---------------------------------------------------------------------------

class TestExtractCompensation:
    """Tests for extract_compensation() -- pure regex, no LLM."""

    def test_cad_hourly(self):
        """CAD hourly: unit detected and amount converted to cents.

        Validates: Requirement 4.6
        """
        result = extract_compensation("25$/heure")

        assert result.unit_text == "HOUR"
        assert result.min_value == 2500          # 25.00 * 100
        assert result.max_value is None
        assert result.currency == "CAD"
        assert result.confidence == pytest.approx(0.9)

    def test_hours_per_week_extracted(self):
        """Explicit hours/week in wage text is captured in hours_per_week.

        Validates: Requirement 4.6
        """
        result = extract_compensation("28$ de l'heure, 35 heures/semaine")

        assert result.hours_per_week == 35

    def test_cad_annual(self):
        """CAD annual range: both min and max converted to cents.

        Validates: Requirement 4.6
        """
        result = extract_compensation("60 000$ a 75 000$ par annee")

        assert result.unit_text == "YEAR"
        assert result.min_value == 6_000_000     # 60000 * 100
        assert result.max_value == 7_500_000     # 75000 * 100
        assert result.hours_per_week is None
        assert result.currency == "CAD"

    def test_no_numbers_returns_null_extraction(self):
        """Wage text with no parseable numbers: all structured fields None, confidence 0.0.

        Validates: Requirement 4.9 -- graceful handling of unextractable input.
        """
        result = extract_compensation("some wage text with no numbers")

        assert result.unit_text is None
        assert result.min_value is None
        assert result.max_value is None
        assert result.hours_per_week is None
        assert result.confidence == 0.0


# ---------------------------------------------------------------------------
# currency_guard tests
# ---------------------------------------------------------------------------

class TestCurrencyGuard:
    """Tests for currency_guard()."""

    def test_usd_nulls_structured_fields_and_sets_raw_note(self):
        """Non-CAD currency: structured fields nulled, raw_note contains currency.

        Validates: Requirement 4.2
        """
        extraction = CompensationExtraction(
            unit_text="YEAR",
            min_value=10_000_000,
            max_value=None,
            hours_per_week=None,
            currency="USD",
            raw_note=None,
            confidence=0.85,
        )

        result = currency_guard(extraction)

        assert result.unit_text is None
        assert result.min_value is None
        assert result.max_value is None
        assert result.hours_per_week is None
        assert result.raw_note is not None
        assert "USD" in result.raw_note

    def test_cad_passes_through_unchanged(self):
        """CAD currency: extraction returned unchanged."""
        extraction = CompensationExtraction(
            unit_text="HOUR",
            min_value=2500,
            max_value=None,
            hours_per_week=40,
            currency="CAD",
            raw_note=None,
            confidence=0.9,
        )

        result = currency_guard(extraction)

        assert result.unit_text == "HOUR"
        assert result.min_value == 2500
        assert result.currency == "CAD"

    def test_none_currency_passes_through(self):
        """None currency: extraction returned unchanged (no guard applied)."""
        extraction = CompensationExtraction(
            unit_text=None,
            min_value=None,
            max_value=None,
            hours_per_week=None,
            currency=None,
            raw_note="vague",
            confidence=0.0,
        )

        result = currency_guard(extraction)

        assert result.raw_note == "vague"
        assert result.unit_text is None


# ---------------------------------------------------------------------------
# extract_and_guard integration tests
# ---------------------------------------------------------------------------

class TestExtractAndGuard:
    """Integration tests for the full extract_and_guard pipeline."""

    def test_usd_currency_guard_applied(self):
        """USD input: after currency_guard all structured fields None, raw_note contains 'USD'.

        Validates: Requirement 4.2
        """
        result = extract_and_guard("$100,000 USD annually")

        assert result.unit_text is None
        assert result.min_value is None
        assert result.max_value is None
        assert result.hours_per_week is None
        assert result.raw_note is not None
        assert "USD" in result.raw_note

    def test_biweekly_normalization(self):
        """'par quinzaine': unit set to WEEK, amounts halved.

        Validates: Requirement 4.4
        2000$ bi-weekly -> 1000$/week -> 100000 cents/week.
        """
        result = extract_and_guard("2000$ par quinzaine")

        assert result.unit_text == "WEEK"
        assert result.min_value == 100_000       # 2000 * 100 / 2 = 100000 cents
        assert result.max_value is None

    def test_vague_string_competitive(self):
        """'Competitive': all structured fields None, raw_note='vague', confidence=0.0.

        Validates: Requirement 4.3
        """
        result = extract_and_guard("Competitive")

        assert result.unit_text is None
        assert result.min_value is None
        assert result.max_value is None
        assert result.hours_per_week is None
        assert result.raw_note == "vague"
        assert result.confidence == 0.0

    @pytest.mark.parametrize("vague_text", [
        "Competitive",
        "To be discussed",
        "negotiable",
        "TBD",
    ])
    def test_vague_strings_parametrized(self, vague_text):
        """Various vague strings all return null extraction with raw_note='vague'.

        Validates: Requirement 4.3
        """
        result = extract_and_guard(vague_text)

        assert result.unit_text is None
        assert result.min_value is None
        assert result.raw_note == "vague"
        assert result.confidence == 0.0

    def test_empty_and_whitespace_returns_extraction_failed(self):
        """Empty/whitespace input: raw_note='extraction_failed', all fields None.

        Validates: Requirement 4.9 -- graceful handling of missing wage data.
        """
        for bad_input in ("", "   "):
            result = extract_and_guard(bad_input)
            assert result.unit_text is None
            assert result.min_value is None
            assert result.max_value is None
            assert result.hours_per_week is None
            assert result.confidence == 0.0
            assert result.raw_note == "extraction_failed"


# ---------------------------------------------------------------------------
# _infer_unit magnitude fallback tests
# ---------------------------------------------------------------------------

class TestInferUnitMagnitudeFallback:
    """Tests for the keyword-less magnitude-based unit inference path."""

    def test_bare_annual_salary_inferred_as_year(self):
        """$45,000 with no unit keyword: inferred as YEAR, confidence 0.5."""
        result = extract_compensation("$45,000")

        assert result.unit_text == "YEAR"
        assert result.min_value == 4_500_000
        assert result.confidence == pytest.approx(0.5)

    def test_bare_hourly_amount_inferred_as_hour(self):
        """$18 with no unit keyword: inferred as HOUR (< 200 threshold), confidence 0.5."""
        result = extract_compensation("$18")

        assert result.unit_text == "HOUR"
        assert result.min_value == 1800
        assert result.confidence == pytest.approx(0.5)

    def test_magnitude_fallback_confidence_lower_than_keyword_match(self):
        """Magnitude-inferred confidence (0.5) is lower than keyword-matched (0.9)."""
        keyword_result = extract_compensation("25$/heure")
        magnitude_result = extract_compensation("$25")

        assert keyword_result.confidence > magnitude_result.confidence


# ---------------------------------------------------------------------------
# min/max swap signal tests
# ---------------------------------------------------------------------------

class TestMinMaxSwap:
    """Tests that inverted min/max is corrected and flagged."""

    def test_inverted_range_is_swapped(self):
        """If the regex picks up values in wrong order, extract_and_guard corrects them."""
        # Construct an extraction with inverted range directly
        from lib.compensation import extract_and_guard
        # Use a wage string that would produce a valid range — verify swap via raw_note
        # We test the guard indirectly: a string where regex finds two values
        result = extract_and_guard("75 000$ a 60 000$ par annee")

        # After swap: min should be the smaller value
        assert result.min_value is not None and result.max_value is not None
        assert result.min_value <= result.max_value

    def test_inverted_range_sets_raw_note(self):
        """Swapped min/max is flagged in raw_note with '[min_max_swapped]'."""
        # Force an inverted extraction by patching extract_compensation
        from unittest.mock import patch

        from lib.compensation import CompensationExtraction

        inverted = CompensationExtraction(
            unit_text="YEAR",
            min_value=7_500_000,
            max_value=6_000_000,  # inverted
            hours_per_week=None,
            currency="CAD",
            raw_note=None,
            confidence=0.9,
        )

        with patch("lib.compensation.extract_compensation", return_value=inverted):
            result = extract_and_guard("some wage")

        assert result.min_value == 6_000_000
        assert result.max_value == 7_500_000
        assert result.raw_note is not None
        assert "min_max_swapped" in result.raw_note


# ---------------------------------------------------------------------------
# Misreads found in production wage text (Dec 2026)
# ---------------------------------------------------------------------------

def _cents(dollars):
    return None if dollars is None else round(dollars * 100)


@pytest.mark.parametrize(
    "wage, unit, low, high",
    [
        # Shorthand thousands in a range
        ("$78-$80,000", "YEAR", 78_000, 80_000),
        ("$70-75000", "YEAR", 70_000, 75_000),
        ("$70-90,000/year + benefits", "YEAR", 70_000, 90_000),
        ("$60,689 to $75,", "YEAR", 60_689, 75_000),
        ("$52,000 - $56,", "YEAR", 52_000, 56_000),
        # "k"
        ("$86k - $120k", "YEAR", 86_000, 120_000),
        ("90-95K", "YEAR", 90_000, 95_000),
        ("95k et 125k", "YEAR", 95_000, 125_000),
        ("60K", "YEAR", 60_000, None),
        # A space after the thousands comma
        ("52, 000 $ - 63, 500 CAD", "YEAR", 52_000, 63_500),
        # Percentages, pay-scale steps and hours are not pay
        ("$16.74/hour plus 4% vacation pay", "HOUR", 16.74, None),
        ("$30.00 per hour plus 12% in lieu of benefits", "HOUR", 30, None),
        ("Bachelor - Hourly, Step 1:$28.12 –– Step 4: $33.09", "HOUR", 28.12, 33.09),
        ("Step 1 $70,358.09 – Step 8 $80,819.33", "YEAR", 70_358.09, 80_819.33),
        ("entre 101 000 $ et 127 000 $ (classe 9) CAD / Year", "YEAR", 101_000, 127_000),
        ("$35.00 CAD per hour for a maximum of 15 hours per week", "HOUR", 35, None),
        ("$48.53 per hour, starting at 20 hours per month.", "HOUR", 48.53, None),
        ("$27.20/hour, 35 hours per week", "HOUR", 27.20, None),
        ("$26.50 an hour min 30 hours per week", "HOUR", 26.50, None),
        # Three-decimal rates
        ("$26.074-$28.007", "HOUR", 26.07, 28.01),
        # Amounts after a benefits label are not pay
        ("Salaries: $121.6k - $150k Paid benefits: $ 29.4k – $ 40.3k", "YEAR", 121_600, 150_000),
        # Two units stated: keep the one named first
        ("$30 per hour, equivalent to $62,400 annually", "HOUR", 30, None),
        # The keyword is wrong when no amount can be in that unit
        ("$89067.00 - $104023.00 CAD hourly", "YEAR", 89_067, 104_023),
        ("$4600.00 CAD hourly", "MONTH", 4_600, None),
        ("$101.00 - $107.00 CAD annually", "YEAR", 101_000, 107_000),
    ],
)
def test_misread_wage_text_is_read_correctly(wage, unit, low, high):
    result = extract_and_guard(wage)
    assert (result.unit_text, result.min_value, result.max_value) == (unit, _cents(low), _cents(high))


@pytest.mark.parametrize(
    "wage, unit, low, high",
    [
        ("25,53 $/heure", "HOUR", 25.53, None),
        ("67 000$ à 80 000$", "YEAR", 67_000, 80_000),
        ("$8.00 - $65.00 CAD hourly", "HOUR", 8, 65),
        ("$180-$250", "HOUR", 180, 250),
        ("$300,000 to $350,000", "YEAR", 300_000, 350_000),
        # A pay-scale word right before the amount is not a step number.
        ("Grade 55,000-65,000/year", "YEAR", 55_000, 65_000),
        ("Salary band 55,000 - 65,000 per year", "YEAR", 55_000, 65_000),
        ("Entry level 45,000 - 50,000", "YEAR", 45_000, 50_000),
        ("Niveau 45 000 $ à 52 000 $", "YEAR", 45_000, 52_000),
        ("Classe 67 000 $ à 80 000 $", "YEAR", 67_000, 80_000),
        ("Tier 52,000", "YEAR", 52_000, None),
        ("classe 9, 25,53 $/heure", "HOUR", 25.53, None),
    ],
)
def test_wage_text_that_was_read_correctly_is_unchanged(wage, unit, low, high):
    result = extract_and_guard(wage)
    assert (result.unit_text, result.min_value, result.max_value) == (unit, _cents(low), _cents(high))


@pytest.mark.parametrize(
    "wage",
    ["$78-$80,000", "$89067.00 - $104023.00 CAD hourly", "$101.00 - $107.00 CAD annually",
     "$30 per hour, equivalent to $62,400 annually"],
)
def test_an_interpreted_wage_is_marked_to_confirm(wage):
    result = extract_and_guard(wage)
    assert result.confidence == 0.5
    assert result.raw_note.startswith("to confirm: ")


@pytest.mark.parametrize(
    "wage",
    ["$16.74/hour plus 4% vacation pay", "67 000$ à 80 000$ par année",
     "68, 000 $ - 75, 000 $ CAD / Year", "$72,594 - $94,371 per annum"],
)
def test_a_plainly_read_wage_is_not_marked(wage):
    result = extract_and_guard(wage)
    assert result.confidence == 0.9
    assert result.raw_note is None


@pytest.mark.parametrize("wage", ["0 CAD / Year", "Selon l'échelle salariale / par année"])
def test_a_unit_without_an_amount_is_no_pay(wage):
    result = extract_and_guard(wage)
    assert (result.unit_text, result.min_value, result.max_value) == (None, None, None)


@pytest.mark.parametrize(
    ("wage", "unit", "low", "high", "hours"),
    [
        # An hourly rate with its yearly equivalent is not shorthand thousands.
        ("$30/hour ($58,500 annually)", "HOUR", 3000, None, None),
        ("$35/hour, $65,000 per year", "HOUR", 3500, None, None),
        ("$28/hr (approximately $52,000/yr)", "HOUR", 2800, None, None),
        # Durations and hour ranges are not pay.
        ("$2,500 per month for 4 months", "MONTH", 250_000, None, None),
        ("$60,000-$65,000 + 4 weeks vacation", "YEAR", 6_000_000, 6_500_000, None),
        ("$20.00 - $22.00 per hour, 30-35 hours/week", "HOUR", 2000, 2200, 35),
        ("$17.50/hour, 20-25 hours per week", "HOUR", 1750, None, 25),
        ("$65,000, 37.5 hours/week", "YEAR", 6_500_000, None, 38),
        ("70,200 $ - 73,125 $ (pour 4 jours par semaine) CAD / Year", "YEAR", 7_020_000, 7_312_500, None),
        # Pay after a benefits label, when none comes before it.
        ("Benefits: yes. $50,000", "YEAR", 5_000_000, None, None),
    ],
)
def test_review_cases(wage, unit, low, high, hours):
    result = extract_and_guard(wage)
    assert (result.unit_text, result.min_value, result.max_value, result.hours_per_week) == (unit, low, high, hours)


def test_a_unit_from_the_amount_alone_is_not_marked_to_confirm():
    """Most postings ("26,78$", "67 000 $") name no unit: the size says it, as before."""
    result = extract_and_guard("67 000 $")
    assert (result.unit_text, result.confidence, result.raw_note) == ("YEAR", 0.5, None)


@pytest.mark.parametrize(
    "wage, unit, low, high",
    [
        # Head counts, FTE, contract lengths and posting numbers are not pay.
        ("$45,000 - $55,000 per year, 2 positions", "YEAR", 45_000, 55_000),
        ("$50,000 - $60,000 annually (0.8 FTE)", "YEAR", 50_000, 60_000),
        ("$3,000 per month, 6 month contract", "MONTH", 3_000, None),
        ("$22 - $25/hour, 1 year contract", "HOUR", 22, 25),
        ("Posting 2024-15: $50,000 - $60,000 annually", "YEAR", 50_000, 60_000),
        # French hours per week don't make a shorthand range hourly.
        ("$45-$55,000, 35 heures par semaine", "YEAR", 45_000, 55_000),
    ],
)
def test_numbers_beside_the_pay_are_not_pay(wage, unit, low, high):
    result = extract_and_guard(wage)
    assert (result.unit_text, result.min_value, result.max_value) == (unit, _cents(low), _cents(high))


def test_pay_to_save_holds_only_a_guess():
    from lib.compensation import pay_to_save

    held = pay_to_save(extract_and_guard("$78-$80,000"))
    assert (held.unit_text, held.min_value, held.max_value) == (None, None, None)
    assert held.raw_note.startswith("to confirm: ")
    plain = extract_and_guard("$45,000 - $55,000 per year")
    assert pay_to_save(plain) == plain
