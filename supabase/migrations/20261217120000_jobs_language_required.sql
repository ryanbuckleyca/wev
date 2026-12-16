-- jobs.language_required: the languages a job asks the person to speak or
-- write, kept apart from jobs.language (the language the posting is written
-- in). A French posting that asks for bilingualism, or an English one that
-- asks for French, is common; one column could not hold both facts.
--
-- Each item is {"language": ISO 639 code ("fr", "en", "es", "cr", ...; "mul" for
--                             other languages the posting does not name),
--               "level": "required" | "asset",
--               "quote": the posting's own words}.
-- NULL = not read yet; [] = read, the posting states no language.
-- "Not stated" is never filled in here: readers that want a default (e.g.
-- "a French posting needs French") infer it from jobs.language and say so.
--
-- jobs.language keeps its values ('en', 'fr', 'bilingual'), but from this
-- change on 'bilingual' means the posting itself is written in both
-- languages; the scraper sets it from the text, not from the job's
-- requirements.
--
-- matched_jobs selects every jobs column, so the view and the column grants
-- are rebuilt through the existing maintenance function.

ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS language_required jsonb;

ALTER TABLE public.jobs DROP CONSTRAINT IF EXISTS jobs_language_required_is_array;
ALTER TABLE public.jobs ADD CONSTRAINT jobs_language_required_is_array
  CHECK (language_required IS NULL OR jsonb_typeof(language_required) = 'array');

SELECT public.maintain_jobs_public_column_grants();

COMMENT ON COLUMN jobs.language IS
  'Language the posting is written in: en, fr, or bilingual (written in both). Set from the text. What the job asks the person to speak is in language_required.';

COMMENT ON COLUMN jobs.language_required IS
  'Languages the job asks for. Each item is {language (ISO 639 code), level (required | asset), quote (the posting''s words)}. NULL = not read yet; [] = the posting states none.';
