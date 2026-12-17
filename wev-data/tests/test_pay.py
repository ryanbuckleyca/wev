"""Mis-read pay (a yearly salary stored as hourly) stays out of pay figures."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from visuals import common  # noqa: E402
from measures.pay import median_pay  # noqa: E402
from settings import PAY_RANGE  # noqa: E402

# Stored in cents. "$78-$80,000" read as hourly: believable minimum, impossible top.
MISREAD = {"unit_text": "HOUR", "min_value": 7800, "max_value": 8_000_000}
HOURLY = {"unit_text": "HOUR", "min_value": 2500, "max_value": 2800}
YEARLY = {"unit_text": "YEAR", "min_value": 6_000_000, "max_value": 7_000_000}


def test_chart_pay_leaves_out_a_range_with_an_impossible_end():
    assert common.plausible_pay(MISREAD, "HOUR") is None


def test_chart_pay_is_the_midpoint_of_a_plausible_range():
    assert common.plausible_pay(HOURLY, "HOUR") == 26.5
    assert common.plausible_pay(YEARLY, "YEAR") == 65_000


def test_chart_pay_needs_the_asked_unit():
    assert common.plausible_pay(YEARLY, "HOUR") is None


def test_report_median_leaves_out_a_range_with_an_impossible_end():
    frame = pd.DataFrame([MISREAD, HOURLY, {"unit_text": "HOUR", "min_value": 3000, "max_value": None}])
    median, kept, seen = median_pay(frame, "HOUR", *PAY_RANGE["HOUR"])
    assert (kept, seen) == (2, 3)
    assert median == 27.5
