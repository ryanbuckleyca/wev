-- skills_raw keeps, for each skill, the posting's words it came from.
-- Before: text[] of labels. After: jsonb array of
--   {"label": skill name, "quote": the posting's words or null, "verified": bool}
-- "verified" is true when the quote was found in the posting (or a person kept
-- the skill in review). Skills extracted before this change keep their label,
-- with no quote, unverified, until the job is processed again.
-- NULL (never extracted) and [] (extracted, no skills) keep their meaning.
--
-- matched_jobs selects every jobs column, so it depends on skills_raw: drop
-- the view, change the column, then rebuild the view and its grants through
-- the existing maintenance function (as 20261212120000_drop_jobs_is_remote).
--
-- Deploy order: stop the scraper workers, apply this, deploy the build that
-- reads and writes objects, then restart. The previous build cannot run
-- against this column: its tagger would embed each object's text as a skill
-- phrase. If it ran in between, re-tag those jobs with
-- `scripts.tag_esco_skills_vector --retag --job-ids ...`.

-- ALTER COLUMN ... USING cannot contain a subquery, so the conversion goes
-- through a function; altering the type in place keeps the column's grants.
CREATE FUNCTION pg_temp.skills_raw_to_objects(labels text[]) RETURNS jsonb
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE
    WHEN labels IS NULL THEN NULL
    ELSE COALESCE(
      (SELECT jsonb_agg(jsonb_build_object('label', btrim(l), 'quote', NULL, 'verified', false) ORDER BY n)
         FROM unnest(labels) WITH ORDINALITY AS t(l, n)
        WHERE btrim(l) <> ''),
      '[]'::jsonb)
  END
$$;

DROP VIEW IF EXISTS public.matched_jobs;

ALTER TABLE jobs
  ALTER COLUMN skills_raw TYPE jsonb USING pg_temp.skills_raw_to_objects(skills_raw);

SELECT public.maintain_jobs_public_column_grants();

COMMENT ON COLUMN jobs.qualifications IS
  'Education, experience and credential (licence or certification) requirements the posting explicitly states. Each item is {kind, label, quote}. Empty array when none are stated.';

COMMENT ON COLUMN jobs.skills_raw IS
  'Skills the posting asks for. Each item is {label, quote, verified}: the skill name made from the posting''s own words, the words it came from (null for skills extracted before 2026-12-15), and whether that quote was found in the posting or kept by a person. NULL = not extracted yet; [] = extracted, none.';
