-- Organization-published values (source of truth for "what the org says it stands for").
--
-- values_raw: verbatim item labels copied from a titled values / principles section
--   on an employer-owned page (source language kept). Written by
--   wev-scraper/utils/org_values.py.
--     NULL  = never checked
--     '{}'  = checked; the organization publishes no values list
-- values_source_url: the employer-owned page the items were copied from.
--
-- values_list / values_rated (Knowdell) stay as optional, evidence-backed glue for
-- the user<->org matcher: filled only when a published phrase clearly matches a
-- Knowdell label, otherwise empty. The legacy text column `values` mirrors
-- values_raw joined with '; '.

ALTER TABLE public.organizations
  ADD COLUMN IF NOT EXISTS values_raw text[],
  ADD COLUMN IF NOT EXISTS values_source_url text;

COMMENT ON COLUMN public.organizations.values_raw IS
  'Verbatim published values/principles items from an employer-owned page. NULL = not checked; {} = none published.';
COMMENT ON COLUMN public.organizations.values_source_url IS
  'Employer-owned page that values_raw was copied from.';
