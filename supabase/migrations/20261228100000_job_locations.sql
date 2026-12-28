-- A job can be in several places, like a Greenhouse or Lever posting with many
-- offices. Each place is stored once in public.places, and jobs point at their
-- places through public.job_locations.
--
-- jobs.location / municipality / province / lat / lng stay the job's main
-- place. A trigger keeps the main job_locations row in step with them, so code
-- that only writes those columns keeps working. jobs.location_municipalities
-- and location_provinces list every place, main first, for the job board's
-- filters and cards, and location_links each place's own posting; a trigger
-- on job_locations keeps them current.
--
-- A place's key is built from its name, so main and hosted databases give the
-- same city the same key.

-- ---------------------------------------------------------------------------
-- 1. Places
-- ---------------------------------------------------------------------------
create or replace function public.place_key(p_municipality text, p_province text)
returns text
language sql
immutable
set search_path = ''
as $$
  select coalesce(upper(nullif(btrim(p_province), '')), '') || '/'
    || coalesce(public.f_unaccent(lower(nullif(btrim(p_municipality), ''))), '')
$$;

create table if not exists public.places (
  key text primary key,
  municipality text,
  province text,
  lat float8,
  lng float8,
  geocode_accuracy_type text,
  constraint places_key_matches_name check (key = public.place_key(municipality, province)),
  constraint places_named check (municipality is not null or province is not null)
);

comment on table public.places is
  'One row per place a job can be in. Shared by every job there; see job_locations.';

create table if not exists public.job_locations (
  job_id uuid not null references public.jobs(id) on delete cascade,
  place_key text not null references public.places(key),
  is_primary boolean not null default false,
  -- The posting for this place, when it has its own; else the job's listing_url.
  listing_url text,
  primary key (job_id, place_key),
  -- Deferred: a publish can move a job's main place in one statement.
  constraint job_locations_one_primary exclude using btree (job_id with =)
    where (is_primary) deferrable initially deferred
);

create index if not exists job_locations_place_key on public.job_locations (place_key);

comment on table public.job_locations is
  'The places a job is in. is_primary is the place in jobs.municipality / province.';

alter table public.places enable row level security;
alter table public.job_locations enable row level security;

drop policy if exists "Public read places" on public.places;
create policy "Public read places" on public.places for select using (true);
drop policy if exists "Public read job_locations" on public.job_locations;
create policy "Public read job_locations" on public.job_locations for select using (true);

grant select on public.places, public.job_locations to anon, authenticated;
grant all on public.places, public.job_locations to service_role;

-- ---------------------------------------------------------------------------
-- 2. Every place on the job row, for filters and cards
-- ---------------------------------------------------------------------------
create or replace function public.search_terms(p_values text[])
returns text[]
language sql
immutable
set search_path = ''
as $$
  select coalesce(array_agg(public.f_unaccent(lower(v)) order by n), '{}')
  from unnest(p_values) with ordinality as t(v, n)
$$;

alter table public.jobs
  add column if not exists location_municipalities text[] not null default '{}',
  add column if not exists location_provinces text[] not null default '{}',
  add column if not exists location_links text[] not null default '{}';

alter table public.jobs
  add column if not exists search_municipalities text[]
    generated always as (public.search_terms(location_municipalities)) stored,
  add column if not exists search_provinces text[]
    generated always as (public.search_terms(location_provinces)) stored;

create index if not exists idx_jobs_search_municipalities on public.jobs using gin (search_municipalities);
create index if not exists idx_jobs_search_provinces on public.jobs using gin (search_provinces);

comment on column public.jobs.location_municipalities is
  'Every place''s municipality, main place first; null for a province-wide place. '
  'Lines up with location_provinces and location_links. Kept current from job_locations.';

comment on column public.jobs.location_links is
  'Each place''s own posting, or null to use listing_url. Lines up with location_municipalities.';

-- ---------------------------------------------------------------------------
-- 3. Existing jobs: one place each, their current one
-- ---------------------------------------------------------------------------
insert into public.places (key, municipality, province, lat, lng, geocode_accuracy_type)
select distinct on (public.place_key(j.municipality, j.province))
  public.place_key(j.municipality, j.province),
  nullif(btrim(j.municipality), ''),
  upper(nullif(btrim(j.province), '')),
  j.lat, j.lng, j.geocode_accuracy_type
from public.jobs j
where nullif(btrim(j.municipality), '') is not null or nullif(btrim(j.province), '') is not null
order by public.place_key(j.municipality, j.province), j.lat is null, j.id
on conflict (key) do nothing;

insert into public.job_locations (job_id, place_key, is_primary)
select j.id, public.place_key(j.municipality, j.province), true
from public.jobs j
where nullif(btrim(j.municipality), '') is not null or nullif(btrim(j.province), '') is not null
on conflict (job_id, place_key) do nothing;

create or replace function private.refresh_job_places(p_job_id uuid)
returns void
language sql
security definer
set search_path = ''
as $$
  update public.jobs j
  set location_municipalities = x.municipalities, location_provinces = x.provinces,
    location_links = x.links
  from (
    select
      coalesce(array_agg(p.municipality order by l.is_primary desc, p.province, p.municipality), '{}') as municipalities,
      coalesce(array_agg(p.province order by l.is_primary desc, p.province, p.municipality), '{}') as provinces,
      coalesce(array_agg(l.listing_url order by l.is_primary desc, p.province, p.municipality), '{}') as links
    from public.job_locations l
    join public.places p on p.key = l.place_key
    where l.job_id = p_job_id
  ) x
  where j.id = p_job_id
    and (j.location_municipalities is distinct from x.municipalities
      or j.location_provinces is distinct from x.provinces
      or j.location_links is distinct from x.links)
$$;

-- Before the triggers below exist, so this does not queue every job for re-scoring.
update public.jobs j
set location_municipalities = x.municipalities, location_provinces = x.provinces,
  location_links = x.links
from (
  select
    l.job_id,
    array_agg(l.listing_url order by l.is_primary desc, p.province, p.municipality) as links,
    array_agg(p.municipality order by l.is_primary desc, p.province, p.municipality) as municipalities,
    array_agg(p.province order by l.is_primary desc, p.province, p.municipality) as provinces
  from public.job_locations l
  join public.places p on p.key = l.place_key
  group by l.job_id
) x
where j.id = x.job_id;

-- ---------------------------------------------------------------------------
-- 4. Keeping places, job_locations and the job row in step
-- ---------------------------------------------------------------------------
create or replace function private.upsert_place(
  p_municipality text, p_province text, p_lat float8, p_lng float8, p_accuracy text
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_key text;
begin
  if nullif(btrim(p_municipality), '') is null and nullif(btrim(p_province), '') is null then
    return null;
  end if;
  v_key := public.place_key(p_municipality, p_province);
  insert into public.places as p (key, municipality, province, lat, lng, geocode_accuracy_type)
  values (v_key, nullif(btrim(p_municipality), ''), upper(nullif(btrim(p_province), '')),
    p_lat, p_lng, p_accuracy)
  on conflict (key) do update
    set lat = excluded.lat, lng = excluded.lng, geocode_accuracy_type = excluded.geocode_accuracy_type
    where p.lat is null and excluded.lat is not null;
  return v_key;
end;
$$;

-- A publish copies job_locations and the job row from main as they are.
create or replace function private.sync_job_main_place()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_key text;
begin
  if current_setting('wev.applying_publish', true) = 'on' then
    return null;
  end if;
  if tg_op = 'UPDATE'
     and (old.municipality, old.province, old.lat, old.lng, old.geocode_accuracy_type)
       is not distinct from (new.municipality, new.province, new.lat, new.lng, new.geocode_accuracy_type) then
    return null;
  end if;

  v_key := private.upsert_place(new.municipality, new.province, new.lat, new.lng, new.geocode_accuracy_type);
  -- The job moved: its old main place was a mistake, not another office.
  delete from public.job_locations l
  where l.job_id = new.id and l.is_primary and l.place_key is distinct from v_key;
  if v_key is not null then
    insert into public.job_locations as l (job_id, place_key, is_primary)
    values (new.id, v_key, true)
    -- An extra place that becomes the main one uses jobs.listing_url, not its old link.
    on conflict (job_id, place_key) do update set is_primary = true, listing_url = null
      where not l.is_primary;
  end if;
  return null;
end;
$$;

drop trigger if exists trg_jobs_main_place on public.jobs;
create trigger trg_jobs_main_place
after insert or update of municipality, province, lat, lng, geocode_accuracy_type
on public.jobs
for each row execute function private.sync_job_main_place();

create or replace function private.job_locations_changed()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if current_setting('wev.applying_publish', true) = 'on' then
    return null;
  end if;
  if tg_op in ('UPDATE', 'DELETE') then
    perform private.refresh_job_places(old.job_id);
  end if;
  if tg_op = 'INSERT' or (tg_op = 'UPDATE' and new.job_id <> old.job_id) then
    perform private.refresh_job_places(new.job_id);
  end if;
  return null;
end;
$$;

drop trigger if exists trg_job_locations_changed on public.job_locations;
create trigger trg_job_locations_changed
after insert or update or delete on public.job_locations
for each row execute function private.job_locations_changed();

-- The scraper adds another office to a job it already has.
create or replace function public.add_job_location(
  p_job_id uuid,
  p_municipality text,
  p_province text,
  p_lat float8 default null,
  p_lng float8 default null,
  p_accuracy text default null,
  p_listing_url text default null
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_key text;
begin
  v_key := private.upsert_place(p_municipality, p_province, p_lat, p_lng, p_accuracy);
  if v_key is not null then
    insert into public.job_locations as l (job_id, place_key, listing_url)
    values (p_job_id, v_key, p_listing_url)
    on conflict (job_id, place_key) do update
      set listing_url = coalesce(excluded.listing_url, l.listing_url)
      where not l.is_primary and excluded.listing_url is distinct from l.listing_url;
  end if;
  return v_key;
end;
$$;

insert into private.restricted_rpc (function_name, allowed_roles, is_optional, rationale)
values ('add_job_location', '{service_role}', false, 'Adds a place to a job, for the scraper.')
on conflict (function_name) do update
set allowed_roles = excluded.allowed_roles,
    is_optional = excluded.is_optional,
    rationale = excluded.rationale;

select private.apply_restricted_rpc_grants();
select public.maintain_jobs_public_column_grants();

-- ---------------------------------------------------------------------------
-- 5. Publishing
-- ---------------------------------------------------------------------------
-- Places are shared and tiny, so all of them are published and none removed.
create or replace function private.publish_spec()
returns table (
  ord int,
  table_name text,
  key_columns text[],
  hash_skip text[],
  write_skip text[],
  removable boolean,
  sse_filter text
)
language sql
immutable
set search_path = ''
as $$
  values
    (1, 'sources', '{id}'::text[], '{}'::text[], '{}'::text[], false, 'true'),
    (2, 'esco_skills', '{concept_uri}', '{updated_at}', '{}', false, 'true'),
    (3, 'organizations', '{id}', '{}', '{}', true, 't.is_sse is true'),
    (4, 'organization_assessment_evidence', '{id}', '{}', '{}', true,
      'exists (select 1 from public.organizations o where o.id = t.organization_id and o.is_sse)'),
    (5, 'jobs', '{id}', '{updated_at}', '{}', true,
      't.id in (select private.published_job_ids())'),
    (6, 'job_sightings', '{listing_url}', '{id}', '{id}', true,
      't.job_id in (select private.published_job_ids())'),
    (7, 'job_skills', '{job_id,skill_id}', '{}', '{}', true,
      't.job_id in (select private.published_job_ids())'),
    (8, 'job_skill_phrases', '{job_id,phrase}', '{}', '{}', true,
      't.job_id in (select private.published_job_ids())'),
    (9, 'scrape_runs', '{id}', '{}', '{}', false, 'true'),
    (10, 'places', '{key}', '{}', '{}', false, 'true'),
    (11, 'job_locations', '{job_id,place_key}', '{}', '{}', true,
      't.job_id in (select private.published_job_ids())')
$$;

-- ---------------------------------------------------------------------------
-- 6. Matching: a job scores on its best place
-- ---------------------------------------------------------------------------
create or replace function public.job_location_score(
  p_user_municipality text,
  p_user_province text,
  p_user_lat float8,
  p_user_lng float8,
  p_user_work_types text[],
  p_job_id uuid,
  p_job_municipality text,
  p_job_province text,
  p_job_lat float8,
  p_job_lng float8,
  p_job_accuracy_type text,
  p_job_work_type text
)
returns float8
language sql
stable
set search_path = public, pg_temp
as $$
  select max(s) from (
    select location_score_for_pair(
      p_user_municipality, p_user_province, p_user_lat, p_user_lng, p_user_work_types,
      p_job_municipality, p_job_province, p_job_lat, p_job_lng, p_job_accuracy_type, p_job_work_type) as s
    union all
    select location_score_for_pair(
      p_user_municipality, p_user_province, p_user_lat, p_user_lng, p_user_work_types,
      p.municipality, p.province, p.lat, p.lng, p.geocode_accuracy_type, p_job_work_type)
    from public.job_locations l
    join public.places p on p.key = l.place_key
    where l.job_id = p_job_id and not l.is_primary
  ) scores
$$;

revoke all on function public.job_location_score(
  text, text, float8, float8, text[], uuid, text, text, float8, float8, text, text
) from public, anon, authenticated;
grant execute on function public.job_location_score(
  text, text, float8, float8, text[], uuid, text, text, float8, float8, text, text
) to service_role;

-- Another place re-scores the job.
create or replace function public.trigger_recalculate_job_matches()
returns trigger language plpgsql security definer
set search_path = public
as $func$
declare
  v_match_cols_changed boolean := false;
  v_has_values boolean := false;
begin
  if tg_op = 'INSERT' then
    -- Do not read the employer here: its values may change in a transaction
    -- that cannot see this job yet. A job with an employer may score on that
    -- employer's values, so it is always queued; the worker's pass decides.
    if new.organization_id is not null
       or (new.skills is not null and array_length(new.skills, 1) is not null)
       or (new.skill_details is not null and jsonb_typeof(new.skill_details) = 'array'
           and jsonb_array_length(new.skill_details) > 0) then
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
      or old.location_municipalities is distinct from new.location_municipalities
      or old.location_provinces is distinct from new.location_provinces
      or old.is_sse is distinct from new.is_sse
    );
    if not v_match_cols_changed then
      return new;
    end if;

    -- The job row already exists, so a concurrent employer values change sees
    -- it and queues it: reading the employer here is safe.
    if new.organization_id is not null then
      select o.values_list is not null and array_length(o.values_list, 1) is not null
        into v_has_values
      from public.organizations o
      where o.id = new.organization_id;
    end if;

    -- The old employer may have had values even if the new one has none, so a
    -- change of employer always re-scores.
    if coalesce(v_has_values, false)
       or old.organization_id is distinct from new.organization_id
       or (new.skills is not null and array_length(new.skills, 1) is not null)
       or (old.skills is not null and array_length(old.skills, 1) is not null) then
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
  lat, lng, municipality, province, geocode_accuracy_type, is_sse,
  location_municipalities, location_provinces
on public.jobs
for each row execute function public.trigger_recalculate_job_matches();

-- Unchanged from 20261211120000_job_values_from_employer.sql except that the
-- location score is the job's best place (job_location_score).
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
        job_location_score(
          v_user_muni, v_user_province, v_user_lat, v_user_lng, v_user_work_types,
          vj.id, vj.job_muni, vj.job_province, vj.job_lat, vj.job_lng,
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
        job_location_score(
          v_user_muni, v_user_province, v_user_lat, v_user_lng, v_user_work_types,
          vj.id, vj.job_muni, vj.job_province, vj.job_lat, vj.job_lng,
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
