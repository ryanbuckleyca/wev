-- pgTAP tests: the match worker stands aside while apply_publish works.

begin;

select plan(4);

create extension if not exists dblink with schema extensions;

-- The queue takes any id: one pass re-scores every job.
select public.enqueue_job_match_recalc('00000000-0000-0000-0000-0000000b2001');

-- Another connection holds the lock apply_publish takes.
select extensions.dblink_connect('publisher', format(
  'host=%s port=%s dbname=%s user=postgres password=postgres',
  host(inet_server_addr()), inet_server_port(), current_database()));
select extensions.dblink_exec('publisher', 'begin');
select * from extensions.dblink('publisher',
  $$select pg_advisory_xact_lock(hashtextextended('apply_publish', 87201401))::text$$) as t(locked text);

select results_eq(
  'select * from public.process_job_match_recalc_queue(1000)', 'values (0, 0)',
  'does nothing while a publish is being applied');
select is(
  (select attempts from public.job_match_recalc_queue where job_id = '00000000-0000-0000-0000-0000000b2001'),
  0, 'the queued job is not claimed');

select extensions.dblink_exec('publisher', 'rollback');
select extensions.dblink_disconnect('publisher');
select ok(
  (select processed_jobs > 0 from public.process_job_match_recalc_queue(1000)),
  'catches up once the publish is done');

select ok(
  (select 'lock_timeout=2min' = any (proconfig) from pg_proc where oid = 'public.apply_publish(uuid,jsonb,jsonb)'::regprocedure),
  'a publish waits for a matching pass that is already running');

select * from finish();
rollback;
