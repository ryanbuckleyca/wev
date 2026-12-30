-- A large publish ran prod's 512 MB database out of memory. The match worker needs
-- about 80 MB more, so it must not run at the same time.

-- 1. The worker now does nothing while a publish is being applied, or waiting to
--    be. Its queue keeps, so matching catches up afterwards. The rest of the
--    function is as in 20261211180000_job_values_recalc_followup.sql.
create or replace function public.process_job_match_recalc_queue(p_batch_size integer DEFAULT 25, p_attempts_max integer DEFAULT 8, p_claim_owner text DEFAULT 'pg_cron-worker'::text, p_lease_seconds integer DEFAULT 180)
 RETURNS TABLE(processed_jobs integer, failed_jobs integer)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
declare
  v_rows uuid[];
  v_now timestamptz := now();
begin
  -- 0) Wait for the next run while apply_publish works, or waits to: together
  --    they need more memory than a 512 MB server has. Same key as apply_publish.
  if not pg_try_advisory_xact_lock_shared(hashtextextended('apply_publish', 87201401)) then
    return query select 0::int, 0::int;
    return;
  end if;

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
$function$;

-- 2. A publish now waits for a pass that is already running. That can take
--    about a minute, more than the API role's 8 second lock_timeout.
alter function public.apply_publish(uuid, jsonb, jsonb) set lock_timeout = '2min';
