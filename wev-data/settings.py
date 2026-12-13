"""Thresholds the report's statistics use. Changing one changes the report."""

MIN_SAMPLE_SIZE = 30  # Minimum sample size for statistical claims
MIN_COOCCUR_COUNT = 5  # Minimum co-occurrences to consider a skill pair
SIGNIFICANCE_LEVEL = 0.05  # Alpha for statistical tests
MIN_LIFT = 1.5  # Minimum lift to consider a connection meaningful

# Frequent pattern mining: a skill group must appear in this share of postings.
MIN_PATTERN_SUPPORT = 0.005
MAX_PATTERN_LEN = 6  # Longest skill group worth mining
TOP_FAMILIES = 25  # Families listed in the report

# Turned-down translation pairs are spelled out above this many postings;
# quieter ones are summarised, since the full record is in the review file.
REJECTION_DETAIL_MIN = 5
