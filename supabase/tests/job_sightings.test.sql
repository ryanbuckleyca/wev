-- job_sightings: every board link a job has been seen at. Service role only;
-- the trigger records a job's link on insert and when the link changes.
-- Run with: supabase test db

begin;

select plan(6);

select ok(
  (select relrowsecurity from pg_class where oid = 'public.job_sightings'::regclass),
  'row level security is on'
);

select ok(
  not has_table_privilege('anon', 'public.job_sightings', 'SELECT')
  and not has_table_privilege('authenticated', 'public.job_sightings', 'SELECT')
  and not has_table_privilege('anon', 'public.job_sightings', 'INSERT')
  and not has_table_privilege('authenticated', 'public.job_sightings', 'INSERT'),
  'anon/authenticated cannot read or write sightings'
);

insert into public.sources (id, name, url)
values ('00000000-0000-0000-0000-00000000a001', 'pgTAP board', 'https://board.example');
insert into public.jobs (id, source_id, job_title, organization, listing_url, date_posted)
values ('00000000-0000-0000-0000-00000000b001', '00000000-0000-0000-0000-00000000a001',
        'pgTAP Coordinator', 'pgTAP Org', 'https://board.example/jobs/1', '2026-11-01');

select is(
  (select count(*)::int from public.job_sightings where job_id = '00000000-0000-0000-0000-00000000b001'),
  1,
  'a new job records its link'
);

update public.jobs set listing_url = 'https://board.example/jobs/2', date_posted = '2026-12-01'
where id = '00000000-0000-0000-0000-00000000b001';

select is(
  (select array_agg(listing_url order by listing_url) from public.job_sightings
   where job_id = '00000000-0000-0000-0000-00000000b001'),
  array['https://board.example/jobs/1', 'https://board.example/jobs/2'],
  'a reposted link is added and the old one kept'
);

select is(
  (select posting_rounds from public.jobs where id = '00000000-0000-0000-0000-00000000b001'),
  1,
  'a new job is in its first hiring round'
);

delete from public.jobs where id = '00000000-0000-0000-0000-00000000b001';

select is(
  (select count(*)::int from public.job_sightings where job_id = '00000000-0000-0000-0000-00000000b001'),
  0,
  'sightings are deleted with their job'
);

select * from finish();
rollback;
