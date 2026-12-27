-- Publishing: make a hosted database's jobs and organizations match the SSE
-- part of the main local database (supabase/publish.ts).
--
--   publish_fingerprints  one hash per row, to find what differs
--   publish_docs          the full rows to send
--   publish_changes       holding table the changes are uploaded to
--   apply_publish         applies them in one transaction, and rolls back
--                         unless the result matches the local database exactly
--   publish_state         kept in the local database: what each target looked
--                         like after its last publish, to notice edits made there
--
-- User data (profiles, bookmarks, roles) is never published. Matches of removed
-- jobs are deleted, since they are computed from the jobs.

create table if not exists public.publish_changes (
  batch uuid not null,
  table_name text not null,
  row_key text not null,
  doc jsonb, -- null: remove the row
  primary key (batch, table_name, row_key)
);

create table if not exists public.publish_state (
  target text not null,
  table_name text not null,
  row_hashes jsonb not null,
  published_at timestamptz not null default now(),
  primary key (target, table_name)
);

comment on table public.publish_changes is
  'Changes uploaded by supabase/publish.ts, emptied by apply_publish(). Service role only.';
comment on table public.publish_state is
  'Row hashes of each publish target after its last publish. Service role only.';

alter table public.publish_changes enable row level security;
alter table public.publish_state enable row level security;
revoke all on public.publish_changes, public.publish_state from public, anon, authenticated;
grant select, insert, update, delete on public.publish_changes, public.publish_state to service_role;

-- What is published, in the order rows are written.
--   hash_skip   columns the database maintains itself, so they may differ
--   write_skip  columns not copied (each database numbers its own sightings)
--   removable   whether rows missing locally are removed from the target
--   sse_filter  which local rows are published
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
      't.is_sse is true and exists (select 1 from public.organizations o where o.id = t.organization_id and o.is_sse)'),
    (6, 'job_sightings', '{listing_url}', '{id}', '{id}', true,
      'exists (select 1 from public.jobs j join public.organizations o on o.id = j.organization_id where j.id = t.job_id and j.is_sse and o.is_sse)'),
    (7, 'job_skills', '{job_id,skill_id}', '{}', '{}', true,
      'exists (select 1 from public.jobs j join public.organizations o on o.id = j.organization_id where j.id = t.job_id and j.is_sse and o.is_sse)'),
    (8, 'job_skill_phrases', '{job_id,phrase}', '{}', '{}', true,
      'exists (select 1 from public.jobs j join public.organizations o on o.id = j.organization_id where j.id = t.job_id and j.is_sse and o.is_sse)'),
    (9, 'scrape_runs', '{id}', '{}', '{}', false, 'true')
$$;

create or replace function private.publish_columns(p_table text)
returns text[]
language sql
stable
set search_path = ''
as $$
  select array_agg(a.attname::text order by a.attname)
  from pg_catalog.pg_attribute a
  where a.attrelid = format('public.%I', p_table)::regclass
    and a.attnum > 0 and not a.attisdropped and a.attgenerated = ''
$$;

create or replace function private.publish_key(p_columns text[])
returns text
language sql
immutable
set search_path = ''
as $$
  select 'concat_ws(''|'', ' || string_agg(format('t.%I', c), ', ' order by n) || ')'
  from unnest(p_columns) with ordinality as k(c, n)
$$;

-- {"columns": [...], "digest": "...", "rows": {key: hash}}
create or replace function public.publish_fingerprints(p_table text, p_sse_only boolean)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
set timezone = 'UTC'
set statement_timeout = '10min'
as $$
declare
  spec record;
  cols text[] := private.publish_columns(p_table);
  result jsonb;
begin
  select * into strict spec from private.publish_spec() s where s.table_name = p_table;
  execute format(
    $q$
      with hashed as (
        select %s as k, md5((to_jsonb(t) - $1)::text) as h
        from public.%I t where %s
      )
      select jsonb_build_object(
        'columns', to_jsonb($2),
        'digest', md5(coalesce(string_agg(k || ':' || h, ',' order by k collate "C"), '')),
        'rows', coalesce(jsonb_object_agg(k, h), '{}'::jsonb))
      from hashed
    $q$,
    private.publish_key(spec.key_columns), p_table,
    case when p_sse_only then spec.sse_filter else 'true' end)
  into result
  using spec.hash_skip || array(
    select a.attname::text from pg_catalog.pg_attribute a
    where a.attrelid = format('public.%I', p_table)::regclass and a.attgenerated <> ''
  ), cols;
  return result;
end;
$$;

create or replace function public.publish_docs(p_table text, p_keys text[])
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
set timezone = 'UTC'
set statement_timeout = '10min'
as $$
declare
  spec record;
  result jsonb;
begin
  select * into strict spec from private.publish_spec() s where s.table_name = p_table;
  execute format(
    'select coalesce(jsonb_object_agg(%1$s, to_jsonb(t)), ''{}''::jsonb) from public.%2$I t where %1$s = any ($1)',
    private.publish_key(spec.key_columns), p_table)
  into result using p_keys;
  return result;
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

  -- A kept organization can take over the slug of one merged into it.
  update public.organizations o set slug = 'removed-' || o.id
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
  return counts;
end;
$$;

insert into private.restricted_rpc (function_name, allowed_roles, is_optional, rationale)
values
  ('publish_fingerprints', '{service_role}', false, 'Row hashes for supabase/publish.ts.'),
  ('publish_docs', '{service_role}', false, 'Rows to send, for supabase/publish.ts.'),
  ('apply_publish', '{service_role}', false, 'Applies one publish batch, for supabase/publish.ts.')
on conflict (function_name) do update
set allowed_roles = excluded.allowed_roles,
    is_optional = excluded.is_optional,
    rationale = excluded.rationale;

select private.apply_restricted_rpc_grants();
