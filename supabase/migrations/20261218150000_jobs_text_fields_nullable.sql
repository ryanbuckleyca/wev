-- The fields read from a posting's text may be NULL: NULL means "not read yet".
--
-- The scraper relies on that: when a job comes back with new text, it empties
-- the fields read from the text (summary, skills_raw, skills, language_required,
-- qualifications, benefits) so they are read again. For jobs.skills (the ESCO
-- tags) NULL means "not tagged yet": catch-up re-tags those jobs when skills
-- tagging is on (SHOULD_TAG_SKILLS), replacing their job_skills rows. The
-- tagger run on its own skips a job that still has job_skills rows, as a
-- reposted job does, so it does not re-tag them.
--
-- No migration made any of these NOT NULL, but production had that constraint
-- on skills, so those updates failed and the new text of a reposted job was
-- never saved. Postgres reports only the first violated column, so the others
-- are cleared too; DROP NOT NULL does nothing where a column already allows NULL.

ALTER TABLE public.jobs
  ALTER COLUMN summary DROP NOT NULL,
  ALTER COLUMN skills_raw DROP NOT NULL,
  ALTER COLUMN skills DROP NOT NULL,
  ALTER COLUMN language_required DROP NOT NULL,
  ALTER COLUMN qualifications DROP NOT NULL,
  ALTER COLUMN benefits DROP NOT NULL;

COMMENT ON COLUMN public.jobs.skills IS
  'ESCO skill tags. NULL = not tagged yet: catch-up re-tags it when SHOULD_TAG_SKILLS is on (the tagger run on its own skips jobs that still have job_skills rows).';
