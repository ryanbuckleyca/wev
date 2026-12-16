-- jobs.language_needed: the language(s) a person needs to do the job, for the
-- job board's Required Language filter: 'en' (English only), 'fr' (French
-- only) or 'bilingual' (both). Worked out by Postgres from two columns, so the
-- site filters on it in the database and the data report reads the same value:
--
--   * jobs.language_required: the languages the posting states. Only "required"
--     counts; "an asset" never makes a job bilingual (a French speaker can still
--     do a job asking "français requis; anglais, un atout").
--   * jobs.language: the language the posting is written in. That language is
--     needed too (an English posting asking for French recruits in English, so
--     it needs both), unless the posting is written in both languages.
--
-- When the posting states nothing, the written language alone decides (a
-- French posting that never mentions language is French only). A posting
-- written in both languages that requires neither stays 'bilingual'.
--
-- Depends on 20261217120000_jobs_language_required.sql.

ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS language_needed text
  GENERATED ALWAYS AS (
    CASE
      WHEN (language_required @> '[{"language": "fr", "level": "required"}]' OR language = 'fr')
       AND (language_required @> '[{"language": "en", "level": "required"}]' OR language = 'en')
        THEN 'bilingual'
      WHEN language_required @> '[{"language": "fr", "level": "required"}]' OR language = 'fr'
        THEN 'fr'
      WHEN language_required @> '[{"language": "en", "level": "required"}]' OR language = 'en'
        THEN 'en'
      ELSE language
    END
  ) STORED;

CREATE INDEX IF NOT EXISTS jobs_language_needed_idx ON public.jobs (language_needed);

-- matched_jobs selects every jobs column: rebuild it and the column grants.
SELECT public.maintain_jobs_public_column_grants();

COMMENT ON COLUMN jobs.language_needed IS
  'Language(s) needed to do the job: en (English only), fr (French only) or bilingual. Generated from language_required (required items only) and language (the posting''s written language, needed unless written in both).';
