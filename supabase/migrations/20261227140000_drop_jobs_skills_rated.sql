-- Drop jobs.skills_rated: an early migration added it, but staging and prod
-- never kept it, nothing reads or writes it, and it is empty in main.
-- Publishing needs the same columns on both sides. profiles.skills_rated stays.
--
-- matched_jobs selects every jobs column, so drop it first and rebuild it, with
-- its grants, as 20261212120000_drop_jobs_is_remote does.

DROP VIEW IF EXISTS public.matched_jobs;

ALTER TABLE public.jobs DROP COLUMN IF EXISTS skills_rated;

SELECT public.maintain_jobs_public_column_grants();
