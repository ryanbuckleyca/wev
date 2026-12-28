-- Hosted databases only get jobs posted in the last 4 weeks. The local database
-- keeps every job. Organizations are published whatever the age of their jobs.
--
-- 28 days matches BULLETIN_MAX_AGE_DAYS in wev-bulletin/lib/bulletin/constants.ts.
-- Jobs without a readable date are left out: the job board never shows them.

create or replace function private.published_job_ids()
returns setof uuid
language sql
stable
set search_path = ''
as $$
  select j.id
  from public.jobs j
  join public.organizations o on o.id = j.organization_id
  where j.is_sse and o.is_sse
    and public.try_parse_job_date_posted(j.date_posted)
      >= date_trunc('day', now() at time zone 'UTC') at time zone 'UTC' - interval '28 days'
$$;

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
    (5, 'jobs', '{id}', '{updated_at,skill_embedding}', '{}', true,
      't.id in (select private.published_job_ids())'),
    (6, 'job_sightings', '{listing_url}', '{id}', '{id}', true,
      't.job_id in (select private.published_job_ids())'),
    (7, 'job_skills', '{job_id,skill_id}', '{}', '{}', true,
      't.job_id in (select private.published_job_ids())'),
    (8, 'job_skill_phrases', '{job_id,phrase}', '{}', '{}', true,
      't.job_id in (select private.published_job_ids())'),
    (9, 'scrape_runs', '{id}', '{}', '{}', false, 'true')
$$;

-- A publish adds thousands of skills, and this trigger recalculated a whole
-- job's embedding, and its search index entry, for each one.
create or replace function public.trg_job_skills_update_embedding()
returns trigger
language plpgsql
security definer
set search_path to 'public'
as $$
begin
  if current_setting('wev.applying_publish', true) = 'on' then
    return null;
  end if;
  if tg_op = 'DELETE' then
    perform compute_job_skill_embedding(old.job_id);
  else
    perform compute_job_skill_embedding(new.job_id);
  end if;
  return null;
end;
$$;

-- p_expected: {table: digest}, checked before committing.
create or replace function public.apply_publish(p_batch uuid, p_expected jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
set timezone = 'UTC'
set statement_timeout = '10min'
as $$
declare
  spec record;
  cols text[];
  updates text;
  affected bigint;
  counts jsonb := '{}'::jsonb;
  expected record;
begin
  -- The embeddings arrive finished, so trg_job_skills_update_embedding skips them.
  perform set_config('wev.applying_publish', 'on', true);

  -- One publish at a time.
  perform pg_advisory_xact_lock(hashtextextended('apply_publish', 87201401));

  if exists (
    select 1 from public.publish_changes c
    left join private.publish_spec() s on s.table_name = c.table_name
    where c.batch = p_batch and (s.table_name is null or (c.doc is null and not s.removable))
  ) then
    raise exception 'The batch changes a table, or removes a row, that is not published';
  end if;

  -- 1. Remove jobs and what hangs off them, before writing: a link can move
  --    from a removed job to a kept one.
  delete from public.job_matches m using public.publish_changes c
  where c.batch = p_batch and c.table_name = 'jobs' and c.doc is null and m.job_id::text = c.row_key;

  for spec in
    select * from private.publish_spec() s
    where s.removable and s.table_name <> 'organizations'
    order by s.ord = 5 desc, s.ord
  loop
    execute format(
      'delete from public.%I t using public.publish_changes c
        where c.batch = $1 and c.table_name = $2 and c.doc is null and c.row_key = %s',
      spec.table_name, private.publish_key(spec.key_columns))
    using p_batch, spec.table_name;
  end loop;

  -- A kept organization can take over the slug, or the name and location
  -- (organizations_identity_key), of one merged into it.
  update public.organizations o set slug = 'removed-' || o.id, name = 'removed-' || o.id
  from public.publish_changes c
  where c.batch = p_batch and c.table_name = 'organizations' and c.doc is null and c.row_key = o.id::text;

  -- 2. Write new and changed rows.
  for spec in select * from private.publish_spec() s order by s.ord loop
    cols := array(
      select c from unnest(private.publish_columns(spec.table_name)) c
      where c <> all (spec.write_skip));
    select string_agg(format('%1$I = excluded.%1$I', c), ', ') into updates
    from unnest(cols) c where c <> all (spec.key_columns);

    execute format(
      'insert into public.%1$I (%2$s) overriding system value
       select %3$s from public.publish_changes c, jsonb_populate_record(null::public.%1$I, c.doc) r
       where c.batch = $1 and c.table_name = $2 and c.doc is not null
       on conflict (%4$s) do update set %5$s',
      spec.table_name,
      (select string_agg(format('%I', c), ', ') from unnest(cols) c),
      (select string_agg(format('r.%I', c), ', ') from unnest(cols) c),
      (select string_agg(format('%I', c), ', ') from unnest(spec.key_columns) c),
      updates)
    using p_batch, spec.table_name;
    get diagnostics affected = row_count;
    counts := counts || jsonb_build_object(spec.table_name, affected);
  end loop;

  -- 3. Remove organizations, now that no kept job points at them.
  delete from public.organizations o using public.publish_changes c
  where c.batch = p_batch and c.table_name = 'organizations' and c.doc is null and c.row_key = o.id::text;

  -- 4. The result must be exactly what was asked for.
  for expected in select key as table_name, value as digest from jsonb_each_text(p_expected) loop
    if public.publish_fingerprints(expected.table_name, false) ->> 'digest' <> expected.digest then
      raise exception 'After publishing, % does not match the local database; nothing was changed',
        expected.table_name;
    end if;
  end loop;

  perform setval(pg_get_serial_sequence('public.organizations', 'id'),
    greatest((select max(id) from public.organizations), 1));
  delete from public.publish_changes c where c.batch = p_batch;
  perform set_config('wev.applying_publish', '', true);
  return counts;
end;
$$;

select private.apply_restricted_rpc_grants();
