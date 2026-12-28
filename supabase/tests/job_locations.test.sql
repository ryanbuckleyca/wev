-- job_locations: a job can be in several places, each stored once in places.
-- Run with: supabase test db

begin;

select plan(13);

insert into public.sources (id, name, url)
values ('00000000-0000-0000-0000-00000000a101', 'pgTAP board', 'https://board.example');
insert into public.jobs (id, source_id, job_title, organization, listing_url, date_posted,
                         location, municipality, province, lat, lng, geocode_accuracy_type)
values
  ('00000000-0000-0000-0000-00000000b101', '00000000-0000-0000-0000-00000000a101',
   'pgTAP Engineer', 'pgTAP Org', 'https://board.example/jobs/101', '2026-12-01',
   'Vancouver, BC', 'Vancouver', 'BC', 49.28, -123.12, 'place'),
  ('00000000-0000-0000-0000-00000000b102', '00000000-0000-0000-0000-00000000a101',
   'pgTAP Analyst', 'pgTAP Org', 'https://board.example/jobs/102', '2026-12-01',
   'Vancouver, BC', 'Vancouver', 'BC', 49.26, -123.10, 'place');

select is(
  (select count(*)::int from public.places where key = 'BC/vancouver'),
  1,
  'two jobs in one city share one place'
);

select is(
  (select array_agg(place_key) from public.job_locations
   where job_id = '00000000-0000-0000-0000-00000000b101' and is_primary),
  array['BC/vancouver'],
  'a new job gets its main place'
);

select is(
  public.add_job_location('00000000-0000-0000-0000-00000000b101', 'Edmonton', 'ab', 53.55, -113.49, 'place'),
  'AB/edmonton',
  'another office is added by name'
);
select public.add_job_location('00000000-0000-0000-0000-00000000b101', null, 'AB');

select public.add_job_location('00000000-0000-0000-0000-00000000b101', 'Edmonton', 'AB',
  p_listing_url => 'https://board.example/jobs/101-edmonton');

select is(
  (select location_links from public.jobs where id = '00000000-0000-0000-0000-00000000b101'),
  array[null, 'https://board.example/jobs/101-edmonton', null],
  'each place keeps its own posting; the main place uses the job''s'
);

select is(
  (select location_municipalities from public.jobs where id = '00000000-0000-0000-0000-00000000b101'),
  array['Vancouver', 'Edmonton', null],
  'the job lists every place, main first'
);

select is(
  (select location_provinces from public.jobs where id = '00000000-0000-0000-0000-00000000b101'),
  array['BC', 'AB', 'AB'],
  'provinces line up with municipalities'
);

select is(
  (select array_agg(id order by id) from public.jobs
   where search_municipalities && array['edmonton'] and id::text like '00000000-0000-0000-0000-00000000b1%'),
  array['00000000-0000-0000-0000-00000000b101'::uuid],
  'searching any office finds the job'
);

select is(
  public.place_key(' Montréal ', 'qc'),
  public.place_key('Montreal', 'QC'),
  'accents, case and spaces do not make another place'
);

update public.jobs set municipality = 'Surrey', lat = 49.19, lng = -122.85
where id = '00000000-0000-0000-0000-00000000b101';

select is(
  (select array_agg(place_key order by place_key) from public.job_locations
   where job_id = '00000000-0000-0000-0000-00000000b101'),
  array['AB/', 'AB/edmonton', 'BC/surrey'],
  'moving the main place replaces it and keeps the other offices'
);

select is(
  public.job_location_score('Edmonton', 'AB', 53.55, -113.49, array['office'],
    '00000000-0000-0000-0000-00000000b101', 'Surrey', 'BC', 49.19, -122.85, 'place', 'office'),
  1.0::float8,
  'a job scores on its best place'
);

select is(
  public.job_location_score('Edmonton', 'AB', 53.55, -113.49, array['office'],
    '00000000-0000-0000-0000-00000000b102', 'Vancouver', 'BC', 49.26, -123.10, 'place', 'office'),
  0.0::float8,
  'a job in one far city still scores on it'
);

select is(
  (select array_agg(distinct tablename::text || ':' || cmd order by tablename::text || ':' || cmd)
   from pg_policies where schemaname = 'public' and tablename in ('places', 'job_locations')),
  array['job_locations:SELECT', 'places:SELECT'],
  'anyone can read places, only the service role writes'
);

delete from public.jobs where id = '00000000-0000-0000-0000-00000000b101';

select is(
  (select count(*)::int from public.job_locations where job_id = '00000000-0000-0000-0000-00000000b101'),
  0,
  'a deleted job takes its places with it'
);

select * from finish();
rollback;
