"""Chi-square test of independence on a 2×2 table.

Used to ask "is this difference real, or could chance produce it?". The table
counts postings two ways, for example:

                      has skill   doesn't have skill
    cooperatives          a               b
    nonprofits            c               d

If having the skill had nothing to do with the row, each cell would hold
roughly (its row total × its column total) / (all postings). The test adds up
how far each observed cell sits from that expectation and turns the total into
a p-value: the chance of seeing a gap at least this large if there were no
real relationship. The report calls a pattern significant when p < 0.05.

The test needs every expected count to be above zero; scipy raises ValueError
otherwise, and callers treat that skill as untestable.
"""

from __future__ import annotations

from typing import Any

from scipy.stats import chi2_contingency


def p_value(table) -> float:
    """p-value for a contingency table such as [[a, b], [c, d]].

    Raises ValueError when a cell's expected frequency is zero. scipy's type
    hints don't describe its result, hence the Any.
    """
    result: Any = chi2_contingency(table)
    return float(result.pvalue)
