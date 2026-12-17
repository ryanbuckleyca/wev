"""Annual Salary by sector, for postings that state pay per year.

Volunteer postings are left out. Every sector with at least one such posting is
shown; those with fewer than
settings.MIN_SAMPLE_SIZE such postings are labelled small sample. Salaries outside
settings.PAY_RANGE (an hourly rate stored as a salary) are left out, and boxes
leave out outliers; sectors with few postings show each one as a dot.

Run from the repo root: .venv/bin/python wev-data/visuals/annual_salary_by_sector.py
"""

import common


def main() -> None:
    rows = (
        (common.job_sector(j), common.plausible_pay(j, "YEAR"))
        for j in common.sse_jobs()
        if common.plausible_pay(j, "YEAR") is not None
        and common.employment_type(j) != "volunteer"
    )
    common.box_chart(
        common.by_group(rows),
        title="Annual Salary in SSE Job Listings by Sector",
        xlabel="Annual salary (CAD; midpoint of the stated range)",
        filename="annual_salary_by_sector.png",
    )


if __name__ == "__main__":
    main()
