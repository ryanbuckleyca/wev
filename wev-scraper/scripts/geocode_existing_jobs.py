#!/usr/bin/env python
"""Batch geocoder for existing jobs in Supabase.

Re-parses location strings for jobs already in the database using LLM-based location extraction.
"""

import argparse
import sys
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from utils.prod_env import bootstrap_prod_from_argv, confirm_prod_run

# Load .env from the project root (wev-scraper/), not the scripts/ directory.
load_dotenv(find_dotenv())

# --prod must load .env.production before utils.db is imported, or the
# client is built from the local .env settings.
if "--prod" in sys.argv[1:]:
    confirm_prod_run(full_prod=True)
    bootstrap_prod_from_argv(sys.argv[1:], Path(__file__))
    print("🔥 Using PRODUCTION database")
else:
    print("🧪 Using TEST database")

# USE_PROD_DB must be set before importing utils.db, which creates the Supabase client at module load time.
from utils.db import fetch_all_rows, supabase  # noqa: E402
from utils.env import is_truthy_env  # noqa: E402
from utils.llm_location_extractor import extract_locations_for_jobs  # noqa: E402


def geocode_existing_jobs(limit: int = 100, verbose: bool = True) -> dict:
    counts = {
        "geocoded": 0,
        "skipped": 0,
        "errors": 0,
    }

    try:
        if verbose:
            print("Fetching jobs from Supabase...")

        # Fetch jobs with location info
        columns = "id, location, municipality, province, is_remote, work_type, listing_url"
        if limit and limit > 0:
            resp = (
                supabase.table("jobs")
                .select(columns)
                .order("id", desc=True)
                .range(0, limit - 1)
                .execute()
            )
            jobs = resp.data or []
        else:
            jobs = fetch_all_rows("jobs", columns)

        if not jobs:
            if verbose:
                print("No jobs found in database.")
            return counts

        if verbose:
            print(f"Found {len(jobs)} jobs to process.")
            print("Extracting locations using LLM (batch processing)...\n")

        # Filter out jobs with no location
        jobs_to_process = []
        for job in jobs:
            location = job.get("location")
            if not location or not location.strip():
                if verbose:
                    job_url = job.get('listing_url', 'no URL')
                    print(f"Skipped job ({job_url}) - no location")
                counts["skipped"] += 1
            else:
                jobs_to_process.append(job)

        if not jobs_to_process:
            if verbose:
                print("\nNo jobs to process.")
            return counts

        # Extract locations using LLM in batches
        if verbose:
            print(f"Processing {len(jobs_to_process)} jobs with LLM...")

        try:
            extract_locations_for_jobs(jobs_to_process)
        except Exception as e:
            if verbose:
                print(f"Error during LLM extraction: {e}")
            counts["errors"] = len(jobs_to_process)
            return counts

        # Update database for each job
        if verbose:
            print("\nUpdating database...")

        for i, job in enumerate(jobs_to_process, 1):
            job_id = job.get("id")

            try:
                # Update database
                update_data = {
                    "work_type": job.get("work_type", "office"),
                    "municipality": job.get("municipality"),
                    "province": job.get("province"),
                    "is_remote": job.get("is_remote", False),
                }

                supabase.table("jobs").update(update_data).eq("id", job_id).execute()

                if verbose:
                    muni = job.get('municipality') or 'None'
                    prov = job.get('province') or 'None'
                    work_type = job.get('work_type', 'office')
                    work_tag = f" [{work_type.upper()}]" if work_type != 'office' else ""
                    location_display = f"{muni}, {prov}{work_tag}"
                    print(f"{i}/{len(jobs_to_process)}: {job.get('location', '')} → {location_display}")

                counts["geocoded"] += 1

            except Exception as e:
                if verbose:
                    print(f"{i}/{len(jobs_to_process)}: Error updating - {e}")
                counts["errors"] += 1

        if verbose:
            print("\nGeocoding complete:")
            print(f"  Geocoded: {counts['geocoded']}")
            print(f"  Skipped: {counts['skipped']}")
            print(f"  Errors: {counts['errors']}")

        return counts

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Re-geocode locations for existing jobs in Supabase."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum jobs to process (0 for all jobs). Default: 100"
    )
    parser.add_argument("--prod", action="store_true", help="Use production database (confirmed at startup).")

    args = parser.parse_args()

    if not is_truthy_env("SHOULD_GEOCODE"):
        print("⚠️  SHOULD_GEOCODE is not set.")
        print("Run with: SHOULD_GEOCODE=1 python -m scripts.geocode_existing_jobs")
        sys.exit(1)

    print("Starting geocoding of existing jobs...\n")
    geocode_existing_jobs(limit=args.limit, verbose=True)


if __name__ == "__main__":
    main()
