"""Thresholds the report's statistics use. Changing one changes the report."""

MIN_SAMPLE_SIZE = 30  # Minimum sample size for statistical claims

# Pay that can't be in the unit it is stored in, in dollars: a yearly salary
# saved as hourly (over $1,000 an hour), an hourly rate saved as yearly (under
# $10,000 a year), or a percentage or step number read as pay (under $10 an
# hour). Not a cap on real pay: there is no upper limit on salaries. Such
# figures are left out of every pay figure and chart.
PAY_RANGE = {"HOUR": (10, 1_000), "YEAR": (10_000, float("inf"))}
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
