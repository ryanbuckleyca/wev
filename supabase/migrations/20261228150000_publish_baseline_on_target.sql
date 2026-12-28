-- Publish safety follow-ups (issue #324).
--
-- 1. What a publish left on the target is now recorded on the target itself, by
--    apply_publish, in the same transaction and under its lock. The edit check
--    compares with that record. It used to live in main (publish_state), saved
--    after the publish: if saving it failed, a restore of main rewound it, or
--    two publishes ran at once, a later publish could report edits nobody made.
-- 2. When a job's skills or skill wording change, its match scores are queued
--    for a fresh pass. Only changes to the jobs row itself did that before.
-- 3. publish_expired_jobs: of the jobs a publish removes, those that are only
--    closed or too old. A job whose date cannot be read is not one of them, so
--    removing many of those still needs --remove.

create table if not exists public.publish_baseline (
  table_name text primary key,
  row_hashes jsonb not null,
  published_at timestamptz not null default now()
);

comment on table public.publish_baseline is
  'Row hashes of each published table after the last publish to this database, '
  'saved by apply_publish(). Service role only.';
comment on table public.publish_state is
  'Superseded by publish_baseline on each target; read only for a target '
  'that has not been published to since.';

alter table public.publish_baseline enable row level security;
revoke all on public.publish_baseline from public, anon, authenticated;
grant select on public.publish_baseline to service_role;

-- Security definer: it reads private.published_job_ids(), and service_role has
-- no access to the private schema. Only service_role may call it.
create or replace function public.publish_expired_jobs(p_ids uuid[])
returns integer
language sql
stable
security definer
set search_path = ''
as $$
  select count(*)::int
  from public.jobs j
  join public.organizations o on o.id = j.organization_id
  where j.id = any(p_ids)
    and j.is_sse and o.is_sse
    and public.try_parse_job_date_posted(j.date_posted) is not null
    and j.id not in (select private.published_job_ids())
$$;

create or replace function public.apply_publish(
  p_batch uuid, p_expected jsonb, p_before jsonb default '{}'::jsonb
)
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
  before record;
  current_rows jsonb;
  result jsonb;
  moved bigint;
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

  -- Hold off other writers to the published tables until this commits, so no
  -- edit can land between the check below and the writes. Reads still work.
  for spec in select * from private.publish_spec() s order by s.ord loop
    execute format('lock table public.%I in share row exclusive mode', spec.table_name);
  end loop;

  -- 0. Every row this publish replaces or removes must still be as it was when
  --    the publish compared it. An edit made since then (during the
  --    confirmation, backup or upload) would otherwise be overwritten unseen.
  --    A repeat of a call that already committed (after a gateway timeout) has
  --    an empty batch: it skips this and only checks the result in step 4.
  for before in
    select key as table_name, value as rows from jsonb_each(p_before)
    where exists (select 1 from public.publish_changes c where c.batch = p_batch)
  loop
    current_rows := public.publish_fingerprints(before.table_name, false) -> 'rows';
    select count(*) into moved from jsonb_each(before.rows) b
    where (current_rows ->> b.key) is distinct from (b.value #>> '{}');
    if moved > 0 then
      raise exception '% % rows changed on this database while publishing; nothing was changed. Publish again.',
        moved, before.table_name;
    end if;
  end loop;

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
  -- (organizations_identity_key), of one merged into it, and two kept ones can
  -- swap them. Free them all first; step 2 writes the real values back.
  -- The placeholder has a space, a tilde and this batch's id, which no real
  -- slug (letters, digits, hyphens) or name will ever match.
  update public.organizations o
  set slug = '~publishing ' || p_batch || ' ' || o.id,
      name = '~publishing ' || p_batch || ' ' || o.id
  from public.publish_changes c
  where c.batch = p_batch and c.table_name = 'organizations' and c.row_key = o.id::text;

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

  -- Matching reads a job's skills and skill wording, which the jobs trigger
  -- does not see. Queue a fresh pass for every kept job whose skills changed.
  -- Their keys start with the job's id (publish_key joins key columns with |).
  perform public.enqueue_job_match_recalc(j.id)
  from public.jobs j
  where j.id::text in (
    select split_part(c.row_key, '|', 1) from public.publish_changes c
    where c.batch = p_batch and c.table_name in ('job_skills', 'job_skill_phrases'));

  -- 4. The result must be exactly what was asked for. Then record it, so the
  --    next publish can tell an edit made here from what this one wrote.
  for spec in select * from private.publish_spec() s order by s.ord loop
    result := public.publish_fingerprints(spec.table_name, false);
    if p_expected ? spec.table_name
       and result ->> 'digest' <> p_expected ->> spec.table_name then
      raise exception 'After publishing, % does not match the local database; nothing was changed',
        spec.table_name;
    end if;
    insert into public.publish_baseline (table_name, row_hashes, published_at)
    values (spec.table_name, result -> 'rows', now())
    on conflict (table_name) do update
    set row_hashes = excluded.row_hashes, published_at = excluded.published_at;
  end loop;

  perform setval(pg_get_serial_sequence('public.organizations', 'id'),
    greatest((select max(id) from public.organizations), 1));
  delete from public.publish_changes c where c.batch = p_batch;
  perform set_config('wev.applying_publish', '', true);
  return counts;
end;
$$;

insert into private.restricted_rpc (function_name, allowed_roles, is_optional, rationale)
values
  ('publish_expired_jobs', '{service_role}', false,
   'Counts removed jobs that only expired, for supabase/publish.ts.')
on conflict (function_name) do update
set allowed_roles = excluded.allowed_roles,
    is_optional = excluded.is_optional,
    rationale = excluded.rationale;

select private.apply_restricted_rpc_grants();
