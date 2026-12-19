-- jobs.updated_at: when a posting row last changed.
--
-- Set by the database on every update (a repost refreshing the link and date,
-- a backfill, a hand correction), so it can be trusted without each writer
-- remembering to set it. For "when did this change", not for ordering
-- listings: backfills touch thousands of rows, so the site keeps sorting by
-- date_posted (the board's date, refreshed when an ad is reposted).
--
-- Existing rows start at scraped_at, the last time the scraper wrote them,
-- rather than the migration time.

ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS updated_at timestamptz;

UPDATE public.jobs SET updated_at = scraped_at WHERE updated_at IS NULL;

ALTER TABLE public.jobs
  ALTER COLUMN updated_at SET DEFAULT now(),
  ALTER COLUMN updated_at SET NOT NULL;

-- jobs is readable column by column (extra stays private); a new column needs
-- its grant, and matched_jobs selects every jobs column.
SELECT public.maintain_jobs_public_column_grants();

COMMENT ON COLUMN public.jobs.updated_at IS
  'When the row last changed; set by trigger jobs_set_updated_at on every update. Not for ordering listings (backfills touch many rows): use date_posted.';

CREATE OR REPLACE FUNCTION public.set_updated_at() RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS jobs_set_updated_at ON public.jobs;
CREATE TRIGGER jobs_set_updated_at
  BEFORE UPDATE ON public.jobs
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();
