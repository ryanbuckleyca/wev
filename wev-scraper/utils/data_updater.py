"""
General data normalizer for existing database records.

Can re-run normalization on existing jobs to update standardized fields.
"""

import sys
from pathlib import Path

# Ensure wev-scraper root is on sys.path when run directly
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.db import PAGE_SIZE, supabase  # noqa: E402
from utils.normalize import normalize_job_data  # noqa: E402


def _work_type_fields(stored: str | None, normalized: str) -> dict:
    """work_type to write.

    A stored hybrid or remote value (e.g. given by a job-board API) is kept;
    a stored office or missing value takes the re-normalized one, which also
    reads the posting text.
    """
    return {"work_type": stored if stored in ("hybrid", "remote") else normalized}


def _fetch_jobs_to_update(job_ids, force_update) -> list[dict]:
    """Every job to re-normalize, read a page at a time.

    The database returns at most 1,000 rows per request, so one request alone
    would quietly leave the rest unfixed. All pages are read before any job is
    updated, so updating a job cannot shift which rows a later page returns.
    """
    jobs: list[dict] = []
    offset = 0
    while True:
        query = supabase.table("jobs").select(
            "id, job_title, organization, location, date_posted, close_date, "
            "employment_type, wage, description, listing_url, work_type"
        )
        if job_ids:
            query = query.in_("id", job_ids)
        elif not force_update:
            # Only jobs where municipality and province are null. Remote jobs
            # have no place to find, so they would be picked up on every run.
            query = (
                query.is_("municipality", "null")
                .is_("province", "null")
                .neq("work_type", "remote")
            )
        page = query.order("id").range(offset, offset + PAGE_SIZE - 1).execute().data or []
        jobs.extend(page)
        if len(page) < PAGE_SIZE:
            return jobs
        offset += PAGE_SIZE


def update_jobs_data(job_ids=None, force_update=False):
    """
    Re-normalize data for jobs in the database.
    
    Args:
        job_ids: Optional list of job IDs to update. If None, updates all jobs.
        force_update: If True, re-normalizes all jobs. If False, only updates jobs
                     where municipality and province are null (remote jobs excluded).
    
    Returns:
        dict with counts: {"updated": int, "failed": int, "skipped": int}
    """
    jobs = _fetch_jobs_to_update(job_ids, force_update)
    
    if not jobs:
        print("No jobs to update.")
        return {"updated": 0, "failed": 0, "skipped": 0}
    
    print(f"Normalizing data for {len(jobs)} job(s)...")
    
    updated = 0
    failed = 0
    skipped = 0
    
    for job in jobs:
        job_id = job["id"]
        
        try:
            # Normalize all fields (includes Geocodio call with rate limiting).
            # The stored work type is left out so normalization re-reads the
            # location and posting text; see stored_work_type below.
            stored_work_type = job.pop("work_type", None)
            normalized = normalize_job_data(job)
            if normalized is None:
                print(f"⊘ Job {job_id} skipped (US-only location)")
                skipped += 1
                continue

            # Update job in database
            update_data = {
                "job_title": normalized["job_title"],
                "organization": normalized["organization"],
                "location": normalized["location"],
                "municipality": normalized["municipality"],
                "province": normalized["province"],
                **_work_type_fields(stored_work_type, normalized["work_type"]),
                "date_posted": normalized["date_posted"],
                "close_date": normalized["close_date"],
                "employment_type": normalized["employment_type"],
                "wage": normalized["wage"],
                "description": normalized["description"],
            }
            
            supabase.table("jobs").update(update_data).eq("id", job_id).execute()
            
            print(f"✓ Job {job_id} normalized")
            updated += 1
            
        except Exception as e:
            print(f"✗ Failed to update job {job_id}: {e}")
            failed += 1
    
    print(f"\nData normalization complete: {updated} updated, {failed} failed, {skipped} skipped")
    return {"updated": updated, "failed": failed, "skipped": skipped}


if __name__ == "__main__":
    # Check for command line arguments
    force_update = "--force" in sys.argv or "-f" in sys.argv
    
    if force_update:
        print("Force updating all jobs (re-normalizing all fields)...")
    else:
        print("Updating jobs where municipality and province are null...")
    
    result = update_jobs_data(force_update=force_update)
    
    if result["failed"] > 0:
        exit(1)
    else:
        exit(0)
