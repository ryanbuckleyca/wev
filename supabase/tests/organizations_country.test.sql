-- organizations.country: returned by the directory, filtered by
-- p_org_base, and carried onto matched_jobs.
-- Run with: supabase test db

begin;

select plan(6);

insert into public.sources (id, name, url)
values ('00000000-0000-4000-8000-0000000000cc', 'Country Test Source', 'https://example.test');

insert into public.organizations (id, name, slug, is_sse, created_at, country)
values
  (990301, 'Country Test Canadian', 'country-test-canadian', true, now(), 'CA'),
  (990302, 'Country Test Foreign', 'country-test-foreign', true, now(), 'US'),
  (990303, 'Country Test Unknown', 'country-test-unknown', true, now(), null);

insert into public.jobs
  (id, source_id, organization, organization_id, job_title, listing_url, date_posted, work_type)
values
  ('00000000-0000-4000-8000-0000000000e1', '00000000-0000-4000-8000-0000000000cc',
   'Country Test Foreign', 990302, 'Foreign Role', 'https://example.test/foreign', '2026-06-01', 'remote');

select is(
  (select string_agg(name || ':' || coalesce(country, '-'), ',' order by name)
   from public.get_active_organizations(null, p_search => 'Country Test')),
  'Country Test Canadian:CA,Country Test Foreign:US,Country Test Unknown:-',
  'the directory lists every organization, with its country, by default'
);

select is(
  (select string_agg(name, ',' order by name)
   from public.get_active_organizations(null, p_search => 'Country Test', p_org_base => 'canadian')),
  'Country Test Canadian,Country Test Unknown',
  'canadian drops foreign organizations and keeps unchecked ones'
);

select is(
  (select max(total_count)
   from public.get_active_organizations(null, p_search => 'Country Test', p_org_base => 'canadian')),
  2::bigint,
  'the total counts only the organizations kept'
);

select is(
  (select string_agg(name, ',' order by name)
   from public.get_active_organizations(null, p_search => 'Country Test', p_org_base => 'foreign')),
  'Country Test Foreign',
  'foreign keeps only organizations known to be based elsewhere'
);

select is(
  (select org_country from public.matched_jobs where id = '00000000-0000-4000-8000-0000000000e1'),
  'US',
  'matched_jobs carries the employer''s country'
);

select throws_ok(
  $$update public.organizations set country = 'Canada' where id = 990301$$,
  '23514',
  null,
  'country only takes a two-letter code'
);

select * from finish();

rollback;
