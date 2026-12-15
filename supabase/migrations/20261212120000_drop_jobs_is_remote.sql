-- Drop jobs.is_remote: the work arrangement lives in jobs.work_type
-- ('office' | 'hybrid' | 'remote'), and remoteness is work_type = 'remote'.
-- Nothing reads is_remote (location_score_for_pair already derives it from
-- work_type), and keeping both let maintenance writers leave them disagreeing.
--
-- matched_jobs selects every jobs column (except extra), so it depends on
-- is_remote: drop the view first, drop the column (its column-level SELECT
-- grants go with it), then rebuild the view and re-grant through the existing
-- maintenance function.
--
-- Deploy order: roll out the scraper build that no longer writes is_remote
-- (and drain/stop previous-release workers) before applying this, or their
-- inserts and updates will fail once the column is gone.

DROP VIEW IF EXISTS public.matched_jobs;

ALTER TABLE public.jobs DROP COLUMN IF EXISTS is_remote;

SELECT public.maintain_jobs_public_column_grants();
