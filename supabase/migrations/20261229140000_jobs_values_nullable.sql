-- jobs."values" may be NULL. A job's values are its employer's since
-- 20261211120000_job_values_from_employer.sql, so nothing reads this column and
-- the scraper no longer fills it.
--
-- No migration made it NOT NULL, but staging and production had that constraint
-- (as on skills, see 20261218150000_jobs_text_fields_nullable.sql), so publishing
-- a newly scraped job failed. DROP NOT NULL does nothing where it is allowed.

ALTER TABLE public.jobs
  ALTER COLUMN "values" DROP NOT NULL;

COMMENT ON COLUMN public.jobs."values" IS
  'Unused: a job''s values are its employer''s (organizations.values_list). NULL on jobs scraped since that change.';
