"""Canadian SSE labour market report. Run with ./run_data.sh.

Where things are:

    dataset.py      loads the postings and organizations, merges skill wordings
    settings.py     the thresholds every statistic uses
    naming.py       how skills are named, and spelled out on first mention
    measures/       one file per statistical measurement (the math, no printing)
    sections/       one file per report part (the explanations and tables)

This file only runs the parts in order and hands each one what the earlier
parts found.
"""

# Bootstrap before any Python-3-only imports: `python` on PATH may be MAMP's
# Python 2.7, which cannot even parse later lines (e.g. pathlib, *unpacking).
# The imports below the bootstrap are therefore not at the top of the file.
# ruff: noqa: E402
import os
import sys

_venv_python = os.path.normpath(
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", ".venv", "bin", "python"
    )
)
if os.path.isfile(_venv_python) and os.path.realpath(
    sys.executable
) != os.path.realpath(_venv_python):
    try:
        import pandas  # noqa: F401
    except ImportError:
        # Re-run this script with the repo venv's Python (a fixed path, not user input).
        os.execv(_venv_python, [_venv_python] + sys.argv)  # nosec B606

import dataset
from naming import SkillNamer
from sections import (
    closing,
    data_quality,
    governance,
    intro,
    job_titles,
    patterns,
    sectors,
    skill_demand,
    skill_families,
    skill_merging,
    skill_pairs,
    sources,
    work_terms,
)


def main() -> None:
    data = dataset.load()
    namer = SkillNamer(data.canonicalizer)

    intro.run(data)
    data_quality.run(data)
    cross_language_skills = skill_merging.run(data, namer)
    skill_freq = skill_demand.run(data, namer)
    skill_pairs.run(data, namer, skill_freq)
    families, min_pattern_count = skill_families.run(data, namer, skill_freq)
    jobs_with_sector, n_jobs_with_sector, sector_counts = sectors.run(data, namer)
    jobs_with_gov, n_jobs_with_gov, gov_counts = governance.run(data, namer)
    patterns.run(
        data,
        namer,
        skill_freq,
        families,
        jobs_with_sector,
        n_jobs_with_sector,
        sector_counts,
        jobs_with_gov,
        n_jobs_with_gov,
        gov_counts,
    )
    work_terms.run(data)
    job_titles.run(data)
    sources.run(data)
    closing.run(data, cross_language_skills, min_pattern_count, gov_counts)


if __name__ == "__main__":
    main()
