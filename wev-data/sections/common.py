"""Helpers shared by the report sections."""

from __future__ import annotations

import warnings

from settings import MIN_SAMPLE_SIZE


def validate_sample_size(n, context="analysis"):
    """
    Validate that sample size is sufficient for statistical inference.

    Returns True if sufficient, False otherwise. Issues warning if insufficient.
    """
    if n < MIN_SAMPLE_SIZE:
        warnings.warn(
            f"Sample size ({n}) for {context} is below recommended minimum "
            f"({MIN_SAMPLE_SIZE}). Results may not be statistically reliable.",
            UserWarning,
            stacklevel=2,
        )
        return False
    return True
