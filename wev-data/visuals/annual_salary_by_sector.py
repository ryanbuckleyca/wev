"""Annual Salary by sector, for postings that state pay per year.

Volunteer postings are left out. Sectors with fewer than
settings.MIN_SAMPLE_SIZE such postings are left out. Boxes leave out outliers,
which are mostly mis-read amounts (an hourly rate stored as a salary).

Run from the repo root: .venv/bin/python wev-data/visuals/annual_salary_by_sector.py
"""

import common


def main() -> None:
    rows = (
        (common.job_sector(j), common.pay_dollars(j))
        for j in common.sse_jobs()
        if j.get("unit_text") == "YEAR"
        and common.pay_dollars(j)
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
