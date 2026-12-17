"""Part 9: what the jobs are called - titles folded into role families."""

from __future__ import annotations

from dataset import Dataset
from measures.role_families import role_family
from sector_names import sector_name, with_count
from settings import MIN_SAMPLE_SIZE


def run(data: Dataset) -> None:
    n_jobs = data.n_jobs
    jobs_with_orgs = data.jobs_with_orgs

    print("\n\n" + "=" * 80)
    print("PART 9: WHAT THE JOBS ARE CALLED")
    print("=" * 80)
    print("""
Job titles are a second way to see how the work is organized. The same role
arrives as "coordinator" and "coordonnateur·trice", so titles are folded into
role families before they are counted. A title that matches none of the
families below is left as "other" rather than forced into one.
""")

    if "job_title" in jobs_with_orgs.columns:
        roles = jobs_with_orgs["job_title"].map(role_family)
        print("Role families across SSE postings")
        print("-" * 80)
        for family, count in roles.value_counts().items():
            print(f"  {family:<28} {count:5d}  ({100 * count / n_jobs:4.1f}%)")

        print("\nMost common role families in each sector")
        print("-" * 80)
        print(f"Sectors with fewer than {MIN_SAMPLE_SIZE} postings are marked small sample.")
        titled = jobs_with_orgs.assign(_role=roles)
        for sector, count in titled["sector_id"].value_counts().items():
            sector_roles = titled.loc[titled["sector_id"] == sector, "_role"]
            top = sector_roles.value_counts().head(3)
            listed = ", ".join(
                f"{name} {100 * n / len(sector_roles):.0f}%" for name, n in top.items()
            )
            print(f"  {with_count(str(sector_name(sector)), int(count))}")
            print(f"      {listed}")
