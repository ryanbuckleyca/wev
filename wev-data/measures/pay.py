"""Median advertised pay, after a range check.

min_value stores dollars with the decimal point removed (25,34$ an hour is
2534; $62,860 a year is 6286000), so every figure is divided by 100 first.
Figures outside a plausible range for their unit are dropped as mis-scaled,
and the median of the rest is reported. The median, not the mean, so a few
extreme salaries can't drag the figure.
"""

from __future__ import annotations

import pandas as pd


def median_pay(
    frame: pd.DataFrame, unit: str, low: float, high: float
) -> tuple[float | None, int, int]:
    """(median, figures kept, figures seen) for pay quoted per `unit` ("HOUR", "YEAR").

    The median is None when no figure survives the [low, high] range check.
    """
    amounts = (
        frame.loc[
            frame["unit_text"].eq(unit) & frame["min_value"].notna(), "min_value"
        ].astype(float)
        / 100
    )
    plausible = amounts[(amounts >= low) & (amounts <= high)]
    if plausible.empty:
        return None, 0, len(amounts)
    return float(plausible.median()), len(plausible), len(amounts)
