-- pgTAP tests for what apply_publish records and queues, and publish_expired_jobs.

begin;

select plan(8);

delete from public.jobs;
delete from public.organizations;
delete from public.job_match_recalc_queue;
delete from public.publish_baseline;
insert into public.sources (id, name, url)
values ('00000000-0000-0000-0000-0000000000e2', 'pgTAP Baseline', 'https://baseline.example.com');
insert into public.organizations (id, name, slug, is_sse)
values (990201, 'pgTAP Baseline Org', 'pgtap-baseline-org', true);

create function pg_temp.add_job(p_title text, p_date_posted text, p_closes_in int default null)
returns uuid language sql as $$
  insert into public.jobs (source_id, job_title, organization, organization_id, listing_url, is_sse, date_posted, close_date)
  values ('00000000-0000-0000-0000-0000000000e2', p_title, 'pgTAP', 990201,
    'https://baseline.example.com/' || p_title, true, p_date_posted,
    (now() at time zone 'America/Vancouver')::date + p_closes_in)
  returning id;
$$;

select pg_temp.add_job('open', to_char(now() - interval '3 days', 'YYYY-MM-DD'));
select pg_temp.add_job('too-old', to_char(now() - interval '60 days', 'YYYY-MM-DD'));
select pg_temp.add_job('closed', to_char(now() - interval '3 days', 'YYYY-MM-DD'), -1);
select pg_temp.add_job('no-date', 'sometime last spring');

select is(
  public.publish_expired_jobs(array(select id from public.jobs)),
  2, 'only closed or too-old jobs count as expired, not one whose date cannot be read');

set local role service_role;
select is(
  public.publish_expired_jobs(array(select id from public.jobs)),
  2, 'publish.ts can call it with the service key');
reset role;

-- An empty batch only checks the result, and records it.
select lives_ok(
  $$select public.apply_publish('00000000-0000-0000-0000-00000000b001', '{}')$$,
  'a publish with nothing to change succeeds');
select is(
  (select count(*)::int from public.publish_baseline),
  (select count(*)::int from private.publish_spec()),
  'it records every published table');
select is(
  (select row_hashes from public.publish_baseline where table_name = 'jobs'),
  public.publish_fingerprints('jobs', false) -> 'rows',
  'as the rows the database holds');

-- New skill wording for a job queues its match scores.
delete from public.job_match_recalc_queue;
insert into public.publish_changes (batch, table_name, row_key, doc)
select '00000000-0000-0000-0000-00000000b002', 'job_skill_phrases', j.id || '|pgtap phrase',
  jsonb_build_object('job_id', j.id, 'phrase', 'pgtap phrase', 'kind', 'specialized')
from public.jobs j where j.job_title = 'open';
select lives_ok(
  $$select public.apply_publish('00000000-0000-0000-0000-00000000b002', '{}')$$,
  'publishes a new skill phrase');
select results_eq(
  $$select j.job_title from public.job_match_recalc_queue q join public.jobs j on j.id = q.job_id$$,
  $$values ('open'::text)$$,
  'the job whose skill wording changed is queued for new match scores');
select ok(
  (select row_hashes from public.publish_baseline where table_name = 'job_skill_phrases') <> '{}'::jsonb,
  'and the record now includes the new phrase');

select * from finish();
rollback;
