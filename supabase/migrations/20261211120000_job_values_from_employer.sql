-- A job's work values are its employer's.
--
-- Values describe what an organization stands for, so they come from the
-- employer's own website (organizations.values_list / values_rated, filled by
-- the organization assessment), not from an AI reading each posting.
--
-- 1. recalculate_matches_for_user scores values against the job's employer,
--    weighting each value by its rank in the employer's values_rated, and
--    deletes a user's matches for jobs that no longer qualify.
-- 2. matched_jobs exposes org_values_list / org_values_rated for job cards.
-- 3. Match recalculation follows the employer: a change to an organization's
--    values re-scores its SSE jobs, and a job moving to another employer is
--    re-scored. jobs."values" / values_rated no longer trigger anything.
-- 4. Re-scoring every profile is a post-deploy step (see the end of this file),
--    so the backfill does not hold this migration's locks.
--
-- jobs."values" and jobs.values_rated are left in place and unread; dropping
-- them is a later migration, once no deployed code writes them.

-- ---------------------------------------------------------------------------
-- 1. Match scoring reads the employer's values
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.recalculate_matches_for_user(p_user_id uuid)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 -- Pinned: privileged code must not resolve names through the caller's path.
 -- The scoring table is created and referenced as pg_temp._temp_skill_scores.
 SET search_path = public, pg_temp
AS $function$
DECLARE
  v_user_values     text[];
  v_values_rated    jsonb;
  v_user_skills     text[];
  v_user_work_types text[];
  v_user_lat        float8;
  v_user_lng        float8;
  v_user_muni       text;
  v_user_province   text;
  v_use_weighted    boolean;
  v_user_skill_embedding halfvec(1024);
  v_user_skills_sum_score float;
BEGIN
  -- 1. Fetch user profile data
  SELECT "values", values_rated, skills, work_types, lat, lng, municipality, province, skill_embedding
  INTO v_user_values, v_values_rated, v_user_skills, v_user_work_types,
       v_user_lat, v_user_lng, v_user_muni, v_user_province, v_user_skill_embedding
  FROM profiles
  WHERE id = p_user_id;

  -- 2. Fast exit if no matching criteria
  IF (
    (v_user_values IS NULL OR array_length(v_user_values, 1) IS NULL)
    AND (v_values_rated IS NULL OR jsonb_array_length(v_values_rated) = 0)
    AND (v_user_skills IS NULL OR array_length(v_user_skills, 1) IS NULL)
  ) THEN
    DELETE FROM job_matches WHERE user_id = p_user_id;
    RETURN;
  END IF;

  v_use_weighted := (
    v_values_rated IS NOT NULL
    AND jsonb_array_length(v_values_rated) > 0
    AND EXISTS (
      SELECT 1 FROM jsonb_array_elements(v_values_rated) AS elem
      WHERE (elem->>'rank') IS NOT NULL
    )
  );

  SELECT COALESCE(SUM(score), 0) INTO v_user_skills_sum_score FROM profile_skills WHERE user_id = p_user_id;

  -- 3. Drop matches for jobs that no longer qualify. Only qualifying jobs are
  --    upserted below, so without this a job whose employer cleared its values
  --    (and that has no skills) would keep its old score forever.
  DELETE FROM job_matches jm
  WHERE jm.user_id = p_user_id
    AND NOT EXISTS (
      SELECT 1
      FROM jobs j
      LEFT JOIN organizations o ON o.id = j.organization_id
      WHERE j.id = jm.job_id
        AND (
          (o.values_list IS NOT NULL AND array_length(o.values_list, 1) IS NOT NULL)
          OR (j.skills IS NOT NULL AND array_length(j.skills, 1) IS NOT NULL)
          OR (j.skill_details IS NOT NULL AND jsonb_typeof(j.skill_details) = 'array'
              AND jsonb_array_length(j.skill_details) > 0)
        )
    );

  -- 4. Calculate Semantic Scores (Skills)
  DROP TABLE IF EXISTS pg_temp._temp_skill_scores;
  CREATE TEMPORARY TABLE pg_temp._temp_skill_scores (
      job_id UUID PRIMARY KEY,
      skill_score FLOAT,
      shared_skills TEXT[]
  ) ON COMMIT DROP;

  IF v_user_skill_embedding IS NOT NULL AND v_user_skills_sum_score > 0 THEN
      -- Phrase path: person ESCO embedding × job raw-phrase embedding.
      INSERT INTO pg_temp._temp_skill_scores (job_id, skill_score, shared_skills)
      WITH top_jobs AS (
        SELECT id
        FROM jobs
        WHERE skill_phrase_embedding IS NOT NULL
        ORDER BY skill_phrase_embedding <=> v_user_skill_embedding
        LIMIT 300
      ),
      user_embs AS (
        SELECT ps.skill_id AS concept_uri, ps.score AS p_score, es.embedding,
               es.preferred_label_en
        FROM profile_skills ps
        JOIN esco_skills es ON es.concept_uri = ps.skill_id
        WHERE ps.user_id = p_user_id AND es.embedding IS NOT NULL
      ),
      phrase_pairs AS (
        SELECT p.job_id,
               p.phrase,
               p.kind,
               ue.concept_uri AS user_skill_uri,
               ue.p_score,
               word_similarity(
                 f_unaccent(p.phrase),
                 f_unaccent(ue.preferred_label_en)
               ) >= 0.35 AS word_ok,
               -- The phrase with its job title and source span is the sense check.
               -- A bare phrase can score higher, but only when that context still
               -- agrees (at least 0.35) or the wording is a close overlap (>= 0.50).
               -- Otherwise "conseil aux clients" matches "counsel clients".
               -- The passage vector still needs shared wording at 0.35; it drifts
               -- when the words do not overlap.
               GREATEST(
                 COALESCE(1 - (ue.embedding <=> p.embedding), 0),
                 CASE
                   WHEN word_similarity(
                     f_unaccent(p.phrase),
                     f_unaccent(ue.preferred_label_en)
                   ) >= 0.50
                     OR COALESCE(1 - (ue.embedding <=> p.embedding), 0) >= 0.35
                   THEN COALESCE(1 - (ue.embedding <=> p.embedding_query), 0)
                   ELSE 0
                 END,
                 CASE
                   WHEN p.embedding_phrase IS NULL THEN 0
                   WHEN word_similarity(
                     f_unaccent(p.phrase),
                     f_unaccent(ue.preferred_label_en)
                   ) < 0.35 THEN 0
                   WHEN word_similarity(
                     f_unaccent(p.phrase),
                     f_unaccent(ue.preferred_label_en)
                   ) >= 0.50
                     OR COALESCE(1 - (ue.embedding <=> p.embedding), 0) >= 0.35
                   THEN 1 - (ue.embedding <=> p.embedding_phrase)
                   ELSE 0
                 END
               ) AS sim
        FROM job_skill_phrases p
        JOIN top_jobs tj ON tj.id = p.job_id
        CROSS JOIN user_embs ue
        WHERE p.embedding IS NOT NULL OR p.embedding_phrase IS NOT NULL
      ),
      best_user AS (
        -- Query-space similarity counts from 0.48 with or without shared
        -- words. Unrelated catalog skills stay near 0.20 in that space.
        SELECT DISTINCT ON (job_id, user_skill_uri)
               job_id,
               user_skill_uri,
               phrase,
               sim,
               word_ok,
               p_score
                 * CASE WHEN kind = 'transversal' THEN 0.35 ELSE 1.0 END
                 * GREATEST(
                     0,
                     (sim - 0.48) / 0.52
                   ) AS weighted_sim
        FROM phrase_pairs
        ORDER BY job_id, user_skill_uri,
                 GREATEST(
                   0,
                   (sim - 0.48)
                 ) DESC,
                 sim DESC
      ),
      scored AS (
        SELECT * FROM best_user WHERE weighted_sim > 0
      ),
      breadth AS (
        -- A skill that clears the bar on several jobs is shared work.
        -- Its credit is split, so one generic overlap does not outrank
        -- a job that also matches a duty unique to that posting.
        SELECT user_skill_uri, COUNT(*)::float AS n_jobs
        FROM scored
        GROUP BY user_skill_uri
      ),
      phrase_results AS (
        SELECT s.job_id,
               LEAST(SUM(s.weighted_sim / b.n_jobs) / v_user_skills_sum_score, 1.0) AS skill_score,
               ARRAY(
                 SELECT DISTINCT s2.phrase
                 FROM scored s2
                 WHERE s2.job_id = s.job_id
               ) AS shared_skills
        FROM scored s
        JOIN breadth b ON b.user_skill_uri = s.user_skill_uri
        GROUP BY s.job_id
      )
      SELECT job_id, skill_score, COALESCE(shared_skills, '{}'::text[])
      FROM phrase_results;

      -- Fallback: jobs with no phrase embedding still use ESCO tags.
      INSERT INTO pg_temp._temp_skill_scores (job_id, skill_score, shared_skills)
      WITH top_jobs AS (
        SELECT id
        FROM jobs
        WHERE skill_embedding IS NOT NULL
        ORDER BY skill_embedding <=> v_user_skill_embedding
        LIMIT 300
      ),
      user_embs AS (
        SELECT ps.skill_id AS concept_uri, ps.score AS p_score, es.embedding
        FROM profile_skills ps
        JOIN esco_skills es ON es.concept_uri = ps.skill_id
        WHERE ps.user_id = p_user_id AND es.embedding IS NOT NULL
      ),
      job_embs AS (
        SELECT js.job_id, js.skill_id AS concept_uri, js.score AS j_score,
               es.embedding, es.reuse_level
        FROM job_skills js
        JOIN top_jobs tj ON tj.id = js.job_id
        JOIN esco_skills es ON es.concept_uri = js.skill_id
        WHERE es.embedding IS NOT NULL
          AND js.job_id NOT IN (SELECT job_id FROM pg_temp._temp_skill_scores)
          AND NOT EXISTS (
            SELECT 1 FROM jobs j
            WHERE j.id = js.job_id
              AND j.skill_phrase_embedding IS NOT NULL
          )
      ),
      pairs AS (
        SELECT je.job_id,
               ue.concept_uri AS user_skill_uri,
               je.concept_uri AS job_skill_uri,
               1 - (ue.embedding <=> je.embedding) AS sim,
               -- Transversal overlaps still count, at a lower weight than
               -- sector- or occupation-specific skills. Cross-sector sits between.
               -- Smooth curve: similarity 0.6 -> 0, 1.0 -> 1.
               ue.p_score * je.j_score
                 * CASE COALESCE(je.reuse_level, '')
                     WHEN 'transversal' THEN 0.35
                     WHEN 'cross-sector' THEN 0.6
                     ELSE 1.0
                   END
                 * GREATEST(0, ((1 - (ue.embedding <=> je.embedding)) - 0.6) / 0.4) AS weighted_sim
        FROM user_embs ue
        CROSS JOIN job_embs je
      ),
      best AS (
        SELECT DISTINCT ON (job_id, user_skill_uri)
               job_id, user_skill_uri, weighted_sim
        FROM pairs
        ORDER BY job_id, user_skill_uri, sim DESC
      ),
      semantic_results AS (
        SELECT b.job_id,
               SUM(b.weighted_sim) / v_user_skills_sum_score AS semantic_score,
               ARRAY(
                 SELECT DISTINCT p.job_skill_uri
                 FROM pairs p
                 WHERE p.job_id = b.job_id AND p.sim > 0.8
               ) AS semantic_shared
        FROM best b
        GROUP BY b.job_id
      )
      SELECT job_id,
             LEAST(semantic_score, 1.0) AS skill_score,
             semantic_shared AS shared_skills
      FROM semantic_results;
  END IF;

  -- 6. Execute Matching Loop
  IF v_use_weighted THEN
    INSERT INTO job_matches (
      user_id, job_id, score, value_score, skill_score, work_type_score, location_score,
      shared_values, shared_skills, updated_at
    )
    WITH valid_jobs AS (
      -- A job's values are its employer's (organizations.values_list, filled
      -- from the employer's own website), never guessed from the posting.
      SELECT j.id, o.values_list AS job_values, o.values_rated AS job_rated,
             j.skills AS job_skills,
             j.work_type, j.lat AS job_lat, j.lng AS job_lng,
             j.municipality AS job_muni, j.province AS job_province,
             j.geocode_accuracy_type
      FROM jobs j
      LEFT JOIN organizations o ON o.id = j.organization_id
      WHERE (o.values_list IS NOT NULL AND array_length(o.values_list, 1) IS NOT NULL)
         OR (j.skills IS NOT NULL AND array_length(j.skills, 1) IS NOT NULL)
         OR (j.skill_details IS NOT NULL AND jsonb_typeof(j.skill_details) = 'array'
             AND jsonb_array_length(j.skill_details) > 0)
    ),
    user_items AS (
      SELECT elem->>'value' AS val, (elem->>'rank')::int AS rnk
      FROM jsonb_array_elements(v_values_rated) AS elem
      WHERE (elem->>'value') IS NOT NULL
    ),
    total AS (SELECT count(*)::int AS n FROM user_items),
    user_weights AS (
      SELECT ui.val, rank_weight(ui.rnk, t.n) AS weight
      FROM user_items ui CROSS JOIN total t
    ),
    total_weight AS (SELECT COALESCE(SUM(weight), 0) AS total_w FROM user_weights),
    job_value_weights AS (
      SELECT vj.id AS job_id, x.val, MIN(x.job_w) AS job_w
      FROM valid_jobs vj
      CROSS JOIN LATERAL (
        SELECT elem->>'value' AS val,
               rank_weight((elem->>'rank')::int, jsonb_array_length(vj.job_rated)) AS job_w
        FROM jsonb_array_elements(vj.job_rated) AS elem
        WHERE (elem->>'value') IS NOT NULL
      ) x
      WHERE vj.job_rated IS NOT NULL AND jsonb_array_length(vj.job_rated) > 0
      GROUP BY vj.id, x.val
    ),
    weighted_value_base AS (
      SELECT vj.id AS job_id, vj.job_values,
        COALESCE(SUM(uw.weight * COALESCE(jvw.job_w, 1.0)) FILTER (WHERE uw.val = ANY(vj.job_values)), 0) AS overlap_num,
        COUNT(*) FILTER (WHERE uw.val = ANY(vj.job_values))::int AS shared_count,
        ARRAY(SELECT uw2.val FROM user_weights uw2 WHERE uw2.val = ANY(vj.job_values)) AS shared_values
      FROM valid_jobs vj
      CROSS JOIN user_weights uw
      LEFT JOIN job_value_weights jvw ON jvw.job_id = vj.id AND jvw.val = uw.val
      GROUP BY vj.id, vj.job_values
    ),
    value_computed AS (
      SELECT wb.job_id,
        CASE
          WHEN wb.job_values IS NULL OR array_length(wb.job_values, 1) IS NULL THEN NULL
          WHEN tw.total_w = 0 THEN 0.0
          ELSE LEAST((wb.overlap_num / tw.total_w) + LEAST(wb.shared_count * 0.1, 0.3), 1.0)
        END AS value_score,
        COALESCE(wb.shared_values, '{}'::text[]) AS shared_values
      FROM weighted_value_base wb CROSS JOIN total_weight tw
    ),
    combined AS (
      SELECT p_user_id AS user_id, vj.id AS job_id,
        vc.value_score, ts.skill_score,
        CASE
          WHEN v_user_work_types IS NULL OR array_length(v_user_work_types, 1) IS NULL THEN 1.0
          WHEN vj.work_type IS NULL THEN NULL
          WHEN vj.work_type = ANY(v_user_work_types) THEN 1.0
          ELSE 0.0
        END AS work_type_score,
        location_score_for_pair(
          v_user_muni, v_user_province, v_user_lat, v_user_lng, v_user_work_types,
          vj.job_muni, vj.job_province, vj.job_lat, vj.job_lng,
          vj.geocode_accuracy_type, vj.work_type
        ) AS location_score,
        COALESCE(vc.shared_values, '{}'::text[]) AS shared_values,
        COALESCE(ts.shared_skills, '{}'::text[]) AS shared_skills
      FROM valid_jobs vj
      LEFT JOIN value_computed vc ON vc.job_id = vj.id
      LEFT JOIN pg_temp._temp_skill_scores ts ON ts.job_id = vj.id
    ),
    scored AS (
      SELECT user_id, job_id,
        (
          (CASE WHEN value_score IS NOT NULL THEN value_score * 0.55 ELSE 0 END
           + CASE WHEN skill_score IS NOT NULL THEN skill_score * 0.35 ELSE 0 END
           + CASE WHEN work_type_score IS NOT NULL THEN work_type_score * 0.05 ELSE 0 END
           + CASE WHEN location_score IS NOT NULL THEN location_score * 0.05 ELSE 0 END)
          / GREATEST(
            (CASE WHEN value_score IS NOT NULL THEN 0.55 ELSE 0 END
             + CASE WHEN skill_score IS NOT NULL THEN 0.35 ELSE 0 END
             + CASE WHEN work_type_score IS NOT NULL THEN 0.05 ELSE 0 END
             + CASE WHEN location_score IS NOT NULL THEN 0.05 ELSE 0 END), 0.000001)
        ) AS score,
        value_score, skill_score, work_type_score, location_score, shared_values, shared_skills
      FROM combined
    )
    SELECT user_id, job_id, score, value_score, skill_score, work_type_score, location_score,
           shared_values, shared_skills, now()
    FROM scored WHERE score IS NOT NULL
    ON CONFLICT (user_id, job_id) DO UPDATE SET
      score = EXCLUDED.score, value_score = EXCLUDED.value_score,
      skill_score = EXCLUDED.skill_score, work_type_score = EXCLUDED.work_type_score,
      location_score = EXCLUDED.location_score, shared_values = EXCLUDED.shared_values,
      shared_skills = EXCLUDED.shared_skills, updated_at = EXCLUDED.updated_at
    WHERE (job_matches.score, job_matches.value_score, job_matches.skill_score,
           job_matches.work_type_score, job_matches.location_score,
           job_matches.shared_values, job_matches.shared_skills)
          IS DISTINCT FROM
          (EXCLUDED.score, EXCLUDED.value_score, EXCLUDED.skill_score,
           EXCLUDED.work_type_score, EXCLUDED.location_score,
           EXCLUDED.shared_values, EXCLUDED.shared_skills);

  ELSE
    -- Flat path
    INSERT INTO job_matches (
      user_id, job_id, score, value_score, skill_score, work_type_score, location_score,
      shared_values, shared_skills, updated_at
    )
    WITH valid_jobs AS (
      -- A job's values are its employer's (organizations.values_list, filled
      -- from the employer's own website), never guessed from the posting.
      SELECT j.id, o.values_list AS job_values, o.values_rated AS job_rated,
             j.skills AS job_skills,
             j.work_type, j.lat AS job_lat, j.lng AS job_lng,
             j.municipality AS job_muni, j.province AS job_province,
             j.geocode_accuracy_type
      FROM jobs j
      LEFT JOIN organizations o ON o.id = j.organization_id
      WHERE (o.values_list IS NOT NULL AND array_length(o.values_list, 1) IS NOT NULL)
         OR (j.skills IS NOT NULL AND array_length(j.skills, 1) IS NOT NULL)
         OR (j.skill_details IS NOT NULL AND jsonb_typeof(j.skill_details) = 'array'
             AND jsonb_array_length(j.skill_details) > 0)
    ),
    job_value_weights AS (
      SELECT vj.id AS job_id, x.val, MIN(x.job_w) AS job_w
      FROM valid_jobs vj
      CROSS JOIN LATERAL (
        SELECT elem->>'value' AS val,
               rank_weight((elem->>'rank')::int, jsonb_array_length(vj.job_rated)) AS job_w
        FROM jsonb_array_elements(vj.job_rated) AS elem
        WHERE (elem->>'value') IS NOT NULL
      ) x
      WHERE vj.job_rated IS NOT NULL AND jsonb_array_length(vj.job_rated) > 0
      GROUP BY vj.id, x.val
    ),
    value_computed AS (
      SELECT vj.id AS job_id,
        CASE
          WHEN v_user_values IS NULL OR array_length(v_user_values, 1) IS NULL
            OR vj.job_values IS NULL OR array_length(vj.job_values, 1) IS NULL THEN NULL
          ELSE LEAST(
            (COALESCE((
              SELECT SUM(COALESCE(jvw.job_w, 1.0))
              FROM unnest(shared_arr.v) AS sv
              LEFT JOIN job_value_weights jvw ON jvw.job_id = vj.id AND jvw.val = sv
            ), 0) / array_length(v_user_values, 1)::float)
            + LEAST(COALESCE(array_length(shared_arr.v, 1), 0) * 0.1, 0.3), 1.0)
        END AS value_score,
        shared_arr.v AS shared_values
      FROM valid_jobs vj
      CROSS JOIN LATERAL (
        SELECT ARRAY(
          SELECT unnest(COALESCE(v_user_values, '{}'::text[]))
          INTERSECT SELECT unnest(COALESCE(vj.job_values, '{}'::text[]))
        ) AS v
      ) shared_arr
    ),
    combined AS (
      SELECT p_user_id AS user_id, vj.id AS job_id,
        vc.value_score, ts.skill_score,
        CASE
          WHEN v_user_work_types IS NULL OR array_length(v_user_work_types, 1) IS NULL THEN 1.0
          WHEN vj.work_type IS NULL THEN NULL
          WHEN vj.work_type = ANY(v_user_work_types) THEN 1.0
          ELSE 0.0
        END AS work_type_score,
        location_score_for_pair(
          v_user_muni, v_user_province, v_user_lat, v_user_lng, v_user_work_types,
          vj.job_muni, vj.job_province, vj.job_lat, vj.job_lng,
          vj.geocode_accuracy_type, vj.work_type
        ) AS location_score,
        COALESCE(vc.shared_values, '{}'::text[]) AS shared_values,
        COALESCE(ts.shared_skills, '{}'::text[]) AS shared_skills
      FROM valid_jobs vj
      LEFT JOIN value_computed vc ON vc.job_id = vj.id
      LEFT JOIN pg_temp._temp_skill_scores ts ON ts.job_id = vj.id
    ),
    scored AS (
      SELECT user_id, job_id,
        (
          (CASE WHEN value_score IS NOT NULL THEN value_score * 0.55 ELSE 0 END
           + CASE WHEN skill_score IS NOT NULL THEN skill_score * 0.35 ELSE 0 END
           + CASE WHEN work_type_score IS NOT NULL THEN work_type_score * 0.05 ELSE 0 END
           + CASE WHEN location_score IS NOT NULL THEN location_score * 0.05 ELSE 0 END)
          / GREATEST(
            (CASE WHEN value_score IS NOT NULL THEN 0.55 ELSE 0 END
             + CASE WHEN skill_score IS NOT NULL THEN 0.35 ELSE 0 END
             + CASE WHEN work_type_score IS NOT NULL THEN 0.05 ELSE 0 END
             + CASE WHEN location_score IS NOT NULL THEN 0.05 ELSE 0 END), 0.000001)
        ) AS score,
        value_score, skill_score, work_type_score, location_score, shared_values, shared_skills
      FROM combined
    )
    SELECT user_id, job_id, score, value_score, skill_score, work_type_score, location_score,
           shared_values, shared_skills, now()
    FROM scored WHERE score IS NOT NULL
    ON CONFLICT (user_id, job_id) DO UPDATE SET
      score = EXCLUDED.score, value_score = EXCLUDED.value_score,
      skill_score = EXCLUDED.skill_score, work_type_score = EXCLUDED.work_type_score,
      location_score = EXCLUDED.location_score, shared_values = EXCLUDED.shared_values,
      shared_skills = EXCLUDED.shared_skills, updated_at = EXCLUDED.updated_at
    WHERE (job_matches.score, job_matches.value_score, job_matches.skill_score,
           job_matches.work_type_score, job_matches.location_score,
           job_matches.shared_values, job_matches.shared_skills)
          IS DISTINCT FROM
          (EXCLUDED.score, EXCLUDED.value_score, EXCLUDED.skill_score,
           EXCLUDED.work_type_score, EXCLUDED.location_score,
           EXCLUDED.shared_values, EXCLUDED.shared_skills);
  END IF;
END;
$function$;


-- ---------------------------------------------------------------------------
-- 2. matched_jobs carries the employer's values
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.maintain_jobs_public_column_grants()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
DECLARE
  cols text;
  view_cols text;
BEGIN
  SELECT string_agg(format('%I', c.column_name), ', ' ORDER BY c.ordinal_position)
    INTO cols
  FROM information_schema.columns c
  WHERE c.table_schema = 'public'
    AND c.table_name = 'jobs'
    AND c.column_name <> 'extra';

  IF cols IS NULL OR cols = '' THEN
    RAISE EXCEPTION 'maintain_jobs_public_column_grants: failed to list jobs columns';
  END IF;

  REVOKE SELECT ON TABLE public.jobs FROM anon, authenticated;
  EXECUTE format(
    'GRANT SELECT (%s) ON TABLE public.jobs TO anon, authenticated',
    cols
  );
  GRANT SELECT (extra), INSERT (extra), UPDATE (extra) ON TABLE public.jobs TO service_role;

  SELECT string_agg(format('j.%I', c.column_name), ', ' ORDER BY c.ordinal_position)
    INTO view_cols
  FROM information_schema.columns c
  WHERE c.table_schema = 'public'
    AND c.table_name = 'jobs'
    AND c.column_name <> 'extra';

  EXECUTE 'DROP VIEW IF EXISTS public.matched_jobs';
  EXECUTE format(
    $v$
    CREATE VIEW public.matched_jobs WITH (security_invoker = true) AS
    SELECT
      %s,
      s.name AS source,
      o.governance_category AS org_governance_category,
      o.governance_subtype AS org_governance_subtype,
      o.sector_id AS org_sector_id,
      o.values_list AS org_values_list,
      o.values_rated AS org_values_rated,
      coalesce(jm.score, 0) AS match_score,
      coalesce(jm.value_score, 0) AS value_score,
      coalesce(jm.skill_score, 0) AS skill_score
    FROM public.jobs j
    LEFT JOIN public.sources s ON j.source_id = s.id
    LEFT JOIN public.organizations o ON j.organization_id = o.id
    LEFT JOIN public.job_matches jm
      ON j.id = jm.job_id
      AND jm.user_id = auth.uid()
    $v$,
    view_cols
  );
  GRANT SELECT ON public.matched_jobs TO anon, authenticated, service_role;

  EXECUTE $c$
    COMMENT ON VIEW public.matched_jobs IS
      'Jobs with source name, match scores, org governance/sector, and the employer''s work values (a job''s values are its employer''s). Excludes jobs.extra (provider dump).'
  $c$;
END;
$fn$;

COMMENT ON FUNCTION public.maintain_jobs_public_column_grants() IS
  'Re-grant anon/authenticated SELECT on all public.jobs columns except extra, '
  'and rebuild matched_jobs without extra (governance columns, not legacy type). '
  'Call after ADD COLUMN on public.jobs.';

SELECT public.maintain_jobs_public_column_grants();

-- ---------------------------------------------------------------------------
-- 3. Re-score when the employer (or its values) change
-- ---------------------------------------------------------------------------
create or replace function public.trigger_recalculate_job_matches()
returns trigger language plpgsql security definer
set search_path = public
as $func$
declare
  v_match_cols_changed boolean := false;
  v_has_values boolean := false;
begin
  if new.organization_id is not null then
    select o.values_list is not null and array_length(o.values_list, 1) is not null
      into v_has_values
    from public.organizations o
    where o.id = new.organization_id;
  end if;

  if tg_op = 'INSERT' then
    if (coalesce(v_has_values, false)
        or (new.skills is not null and array_length(new.skills, 1) is not null))
       and new.is_sse is true then
      perform public.enqueue_job_match_recalc(new.id);
    end if;
    return new;
  end if;

  if tg_op = 'UPDATE' then
    v_match_cols_changed := (
      old.organization_id is distinct from new.organization_id
      or old.skills is distinct from new.skills
      or old.work_type is distinct from new.work_type
      or old.lat is distinct from new.lat
      or old.lng is distinct from new.lng
      or old.municipality is distinct from new.municipality
      or old.province is distinct from new.province
      or old.geocode_accuracy_type is distinct from new.geocode_accuracy_type
      or old.is_sse is distinct from new.is_sse
    );
    if not v_match_cols_changed then
      return new;
    end if;

    -- The old employer may have had values even if the new one has none, so a
    -- change of employer always re-scores.
    if (
      coalesce(v_has_values, false)
      or old.organization_id is distinct from new.organization_id
      or (new.skills is not null and array_length(new.skills, 1) is not null)
      or (old.skills is not null and array_length(old.skills, 1) is not null)
    ) and new.is_sse is true then
      perform public.enqueue_job_match_recalc(new.id);
    end if;
    return new;
  end if;

  return new;
end;
$func$;

drop trigger if exists trg_job_values_changed on public.jobs;

create trigger trg_job_values_changed
after insert or update of
  organization_id, skills, work_type,
  lat, lng, municipality, province, geocode_accuracy_type, is_sse
on public.jobs
for each row execute function public.trigger_recalculate_job_matches();

create or replace function public.trigger_recalculate_org_job_matches()
returns trigger language plpgsql security definer
set search_path = public
as $func$
declare
  v_job_id uuid;
begin
  if old.values_list is not distinct from new.values_list
     and old.values_rated is not distinct from new.values_rated then
    return new;
  end if;
  for v_job_id in
    select j.id from public.jobs j
    where j.organization_id = new.id and j.is_sse is true
  loop
    perform public.enqueue_job_match_recalc(v_job_id);
  end loop;
  return new;
end;
$func$;

comment on function public.trigger_recalculate_org_job_matches() is
  'A job''s values are its employer''s: when an organization''s values change, '
  're-score its SSE jobs.';

-- A trigger body, never a callable RPC: no role may execute it directly.
insert into private.restricted_rpc (function_name, allowed_roles, is_optional, rationale)
values (
  'trigger_recalculate_org_job_matches', '{}', false,
  'Trigger body only (trg_org_values_changed): never a callable RPC.'
);

select private.apply_restricted_rpc_grants();

drop trigger if exists trg_org_values_changed on public.organizations;

create trigger trg_org_values_changed
after update of values_list, values_rated
on public.organizations
for each row execute function public.trigger_recalculate_org_job_matches();

-- ---------------------------------------------------------------------------
-- 4. After this migration: re-score every profile, outside the migration
-- ---------------------------------------------------------------------------
-- Stored matches still carry value scores from the old per-posting values
-- until each profile is recalculated. Doing that here would hold the locks
-- taken above (matched_jobs, triggers) for the whole backfill, so it runs
-- after commit instead, one RPC per profile:
--
--   cd wev-scraper && python scripts/calculate_matches.py --all
