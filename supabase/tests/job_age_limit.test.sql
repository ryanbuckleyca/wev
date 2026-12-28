-- pgTAP tests for the 6-week job limit and closing dates.

begin;

select plan(4);

delete from public.jobs;
delete from public.organizations;
insert into public.sources (id, name, url)
values ('00000000-0000-0000-0000-0000000000e1', 'pgTAP Limit', 'https://limit.example.com');
insert into public.organizations (id, name, slug, is_sse)
values (990001, 'pgTAP Limit Org', 'pgtap-limit-org', true),
       (990002, 'pgTAP Closed Org', 'pgtap-closed-org', true);

create function pg_temp.add_job(p_title text, p_org int, p_days_old int, p_closes_in int, p_sse boolean default true)
returns void language sql as $$
  insert into public.jobs (source_id, job_title, organization, organization_id, listing_url, is_sse, date_posted, close_date)
  values ('00000000-0000-0000-0000-0000000000e1', p_title, 'pgTAP', p_org,
    'https://limit.example.com/' || p_title, p_sse,
    to_char((now() at time zone 'UTC') - make_interval(days => p_days_old), 'YYYY-MM-DD'),
    (now() at time zone 'America/Vancouver')::date + p_closes_in);
$$;

select pg_temp.add_job('no-closing-date', 990001, 42, null);
select pg_temp.add_job('closes-today', 990001, 10, 0);
select pg_temp.add_job('closed-yesterday', 990001, 10, -1);
select pg_temp.add_job('too-old', 990001, 43, 30);
select pg_temp.add_job('not-sse', 990001, 1, null, false);
select pg_temp.add_job('only-closed', 990002, 10, -1);

select results_eq(
  $$select job_title from public.jobs where id in (select private.published_job_ids()) order by 1$$,
  $$values ('closes-today'), ('no-closing-date')$$,
  'publishes open SSE jobs from the last 6 weeks');
select is((select count(*)::int from public.jobs), 6, 'and removes nothing locally');
select is(
  (select active_job_count::int from public.get_active_organizations(null) where id = 990002),
  0, 'closed jobs do not count as active');
select results_eq(
  $$select id::int from public.get_active_organizations(now() - interval '42 days') order by 1$$,
  $$values (990001)$$,
  'an organization with only closed jobs is not hiring');

select * from finish();
rollback;
