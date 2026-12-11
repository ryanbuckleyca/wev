-- Follow-up to 20261211120000_job_values_from_employer.sql (issue #260).
--
-- 1. Insert/values race. A job insert used to read its employer's values to
--    decide whether to queue. If a values-only employer update ran at the same
--    time, neither side saw the other: the insert read the old (empty) values,
--    and the employer trigger could not see the uncommitted job. Now any job
--    insert that could ever score (it has an employer or skills) is queued
--    without reading the employer.
-- 2. Non-SSE jobs. Scoring stores matches for every job, SSE or not, and the
--    bulletin shows non-SSE jobs (opt-in) ranked by match score. The triggers
--    now queue non-SSE jobs too, so their matches no longer go stale when their
--    employer's values change or they move to another employer.
-- 3. Coalesced recalculation. recalculate_matches_for_job ignores its job id
--    and re-scores every profile against every job, so the worker used to run
--    that same global pass once per queued job. It now runs one pass per
--    claimed batch. A request that arrives during a pass stays queued for the
--    next one.
--
-- No new functions, so private.restricted_rpc and grants are unchanged.

-- ---------------------------------------------------------------------------
-- 1 + 2. Job trigger: queue inserts without the employer read; include non-SSE
-- ---------------------------------------------------------------------------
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

-- ---------------------------------------------------------------------------
-- 2. Employer trigger: queue all of the employer's jobs, not only SSE ones
-- ---------------------------------------------------------------------------
create or replace function public.trigger_recalculate_org_job_matches()
returns trigger language plpgsql security definer
set search_path = public
as $func$
begin
  if old.values_list is not distinct from new.values_list
     and old.values_rated is not distinct from new.values_rated then
    return new;
  end if;
  perform public.enqueue_job_match_recalc(j.id)
  from public.jobs j
  where j.organization_id = new.id;
  return new;
end;
$func$;

comment on function public.trigger_recalculate_org_job_matches() is
  'A job''s values are its employer''s: when an organization''s values change, '
  're-score its jobs (SSE or not; all are scored and shown).';

-- ---------------------------------------------------------------------------
-- 3. Worker: one scoring pass per claimed batch
-- ---------------------------------------------------------------------------
create or replace function public.process_job_match_recalc_queue(
  p_batch_size int default 25,
  p_attempts_max int default 8,
  p_claim_owner text default 'pg_cron-worker',
  p_lease_seconds int default 180
)
returns table (
  processed_jobs int,
  failed_jobs int
)
language plpgsql security definer
set search_path = public
as $func$
declare
  v_rows uuid[];
  v_now timestamptz := now();
begin
  -- 1) reset stale claims (prevents a crashed worker from permanently holding rows)
  update public.job_match_recalc_queue q
  set claimed_at = null, claimed_by = null, last_error = 'stale claim released'
  where q.claimed_at is not null
    and q.processed_at is null
    and q.claimed_at < (v_now - (p_lease_seconds::text || 's')::interval);

  -- 2) claim a batch of ready, unprocessed rows, preferring oldest first
  with candidates as (
    select q.job_id
    from public.job_match_recalc_queue q
    where q.processed_at is null
      and q.run_after <= v_now
      and (q.claimed_at is null
           or q.claimed_at < (v_now - (p_lease_seconds::text || 's')::interval))
      and q.attempts < p_attempts_max
    order by q.enqueued_at asc, q.job_id
    limit greatest(p_batch_size, 1)
    for update skip locked
  ),
  claimed as (
    update public.job_match_recalc_queue q
       set claimed_at = v_now,
           claimed_by = p_claim_owner,
           attempts = attempts + 1
      from candidates c
     where q.job_id = c.job_id
     returning q.job_id
  )
  select array_agg(job_id) into strict v_rows from claimed;

  if v_rows is null then
    return query select 0::int, 0::int;
    return;
  end if;

  -- 3) One pass covers the whole batch: recalculate_matches_for_job re-scores
  --    every profile against every job, whichever job id it is given.
  begin
    perform public.recalculate_matches_for_job(v_rows[1]);

    -- Only rows still held by this claim. A request re-queued during the pass
    -- (enqueue clears claimed_at) stays pending for the next pass.
    update public.job_match_recalc_queue q
       set processed_at = now(),
           last_error = null
     where q.job_id = any(v_rows)
       and q.claimed_at = v_now
       and q.claimed_by = p_claim_owner;

    return query select cardinality(v_rows), 0;
  exception when others then
    update public.job_match_recalc_queue q
       set last_error = sqlerrm,
           -- exponential-ish backoff capped at ~1h
           run_after  = now() + least((2^least(attempts, 6))::text || 's', '3600s')::interval
     where q.job_id = any(v_rows);

    return query select 0, cardinality(v_rows);
  end;
end;
$func$;

comment on function public.process_job_match_recalc_queue(int, int, text, int) is
  'Queue drain worker: claims up to p_batch_size job ids and runs one global '
  'match re-score for the whole batch.';
