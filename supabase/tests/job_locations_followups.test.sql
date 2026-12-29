-- Follow-ups to job_locations (issue #330): search, re-scoring, two saves at
-- once, and removing a copy of a job in one call.
-- Run with: supabase test db

begin;

select plan(20);

insert into public.sources (id, name, url)
values ('00000000-0000-0000-0000-00000000a301', 'pgTAP board 330', 'https://board330.example');
insert into public.jobs (id, source_id, job_title, organization, listing_url, date_posted,
                         location, municipality, province, lat, lng, geocode_accuracy_type,
                         skill_details)
values
  -- Scored from skill_details only: no employer, no ESCO skills.
  ('00000000-0000-0000-0000-00000000b301', '00000000-0000-0000-0000-00000000a301',
   'pgTAP Planner', 'pgTAP Org 330', 'https://board330.example/jobs/301', '2026-12-01',
   'Vancouver, BC', 'Vancouver', 'BC', 49.28, -123.12, 'place',
   '[{"skill": "planning"}]'::jsonb),
  -- Its main place is the one that gets coordinates later.
  ('00000000-0000-0000-0000-00000000b302', '00000000-0000-0000-0000-00000000a301',
   'pgTAP Ranger', 'pgTAP Org 330', 'https://board330.example/jobs/302', '2026-12-01',
   'Pgtapburg, AB', 'Pgtapburg', 'AB', null, null, null,
   '[{"skill": "hiking"}]'::jsonb),
  -- Scores on nothing, so it is never queued.
  ('00000000-0000-0000-0000-00000000b303', '00000000-0000-0000-0000-00000000a301',
   'pgTAP Idle', 'pgTAP Org 330', 'https://board330.example/jobs/303', '2026-12-01',
   'Vancouver, BC', 'Vancouver', 'BC', 49.28, -123.12, 'place', null);

-- ---------------------------------------------------------------------------
-- Keyword search
-- ---------------------------------------------------------------------------
select public.add_job_location('00000000-0000-0000-0000-00000000b301', 'Edmonton', 'AB');

select ok(
  (select fts_en @@ plainto_tsquery('english', 'Edmonton')
   from public.jobs where id = '00000000-0000-0000-0000-00000000b301'),
  'an English keyword search finds the job at an extra office'
);
select ok(
  (select fts_fr @@ plainto_tsquery('french', 'Edmonton')
   from public.jobs where id = '00000000-0000-0000-0000-00000000b301'),
  'a French keyword search finds the job at an extra office'
);
select ok(
  (select fts_en @@ plainto_tsquery('english', 'Vancouver')
   from public.jobs where id = '00000000-0000-0000-0000-00000000b301'),
  'the main place is still found'
);

-- ---------------------------------------------------------------------------
-- Match queue
-- ---------------------------------------------------------------------------
delete from public.job_match_recalc_queue;

select public.add_job_location('00000000-0000-0000-0000-00000000b301', 'Calgary', 'AB');
select public.add_job_location('00000000-0000-0000-0000-00000000b303', 'Calgary', 'AB');

select is(
  (select array_agg(job_id order by job_id) from public.job_match_recalc_queue),
  array['00000000-0000-0000-0000-00000000b301'::uuid],
  'a job scored from skill_details alone is re-scored when it gains a place'
);

-- Pgtapburg has no coordinates yet. Two jobs have an extra office there.
select public.add_job_location('00000000-0000-0000-0000-00000000b301', 'Pgtapburg', 'AB');
select public.add_job_location('00000000-0000-0000-0000-00000000b303', 'Pgtapburg', 'AB');
delete from public.job_match_recalc_queue;

-- Another posting there brings coordinates.
select public.add_job_location('00000000-0000-0000-0000-00000000b303', 'Pgtapburg', 'AB',
  53.0, -113.0, 'place');

select is(
  (select lat from public.places where key = 'AB/pgtapburg'),
  53.0::float8,
  'the place gets its coordinates'
);
select is(
  (select array_agg(job_id order by job_id) from public.job_match_recalc_queue),
  array['00000000-0000-0000-0000-00000000b301'::uuid],
  'jobs with an extra office there are re-scored, not the main-place job nor one that scores on nothing'
);

delete from public.job_match_recalc_queue;
update public.places set municipality = municipality where key = 'AB/pgtapburg';
select is(
  (select count(*)::int from public.job_match_recalc_queue),
  0,
  'an update that leaves the coordinates alone re-scores nothing'
);

-- ---------------------------------------------------------------------------
-- Removing a copy of a job
-- ---------------------------------------------------------------------------
insert into auth.users (id, email, encrypted_password)
values
  ('00000000-0000-0000-0000-00000000c301', 'pgtap330a@example.com', 'x'),
  ('00000000-0000-0000-0000-00000000c302', 'pgtap330b@example.com', 'x');

insert into public.jobs (id, source_id, job_title, organization, listing_url, date_posted,
                         location, municipality, province)
values
  ('00000000-0000-0000-0000-00000000b311', '00000000-0000-0000-0000-00000000a301',
   'pgTAP Keeper', 'pgTAP Org 330', 'https://board330.example/jobs/311', '2026-12-05',
   'Halifax, NS', 'Halifax', 'NS'),
  ('00000000-0000-0000-0000-00000000b312', '00000000-0000-0000-0000-00000000a301',
   'pgTAP Keeper', 'pgTAP Org 330', 'https://board330.example/jobs/312', '2026-12-01',
   'Halifax, NS', 'Halifax', 'NS');

insert into public.bookmarks (user_id, job_id, notes, tags)
values
  ('00000000-0000-0000-0000-00000000c301', '00000000-0000-0000-0000-00000000b311', null, '{b,a}'),
  ('00000000-0000-0000-0000-00000000c301', '00000000-0000-0000-0000-00000000b312', 'call Sam', '{c,a}'),
  ('00000000-0000-0000-0000-00000000c302', '00000000-0000-0000-0000-00000000b312', 'apply', '{x}');

select is(
  public.remove_job_copy('00000000-0000-0000-0000-00000000b311', '00000000-0000-0000-0000-00000000b312',
    'https://board330.example/jobs/312', '2026-12-02'),
  false,
  'a copy whose date moved since it was checked is left'
);
select is(
  (select count(*)::int from public.bookmarks where job_id = '00000000-0000-0000-0000-00000000b312'),
  2,
  'and its bookmarks stay on it'
);

select is(
  public.remove_job_copy('00000000-0000-0000-0000-00000000b311', '00000000-0000-0000-0000-00000000b312',
    'https://board330.example/jobs/312', '2026-12-01'),
  true,
  'the copy is removed when its link and date are the ones checked'
);
select is(
  (select count(*)::int from public.jobs where id = '00000000-0000-0000-0000-00000000b312'),
  0,
  'the copy is gone'
);
select is(
  (select array_agg(listing_url order by listing_url) from public.job_sightings
   where job_id = '00000000-0000-0000-0000-00000000b311'),
  array['https://board330.example/jobs/311', 'https://board330.example/jobs/312'],
  'the copy''s link now belongs to the kept job'
);
select is(
  (select row(notes, tags)::text from public.bookmarks
   where user_id = '00000000-0000-0000-0000-00000000c301'
     and job_id = '00000000-0000-0000-0000-00000000b311'),
  row('call Sam', '{a,b,c}'::text[])::text,
  'someone who saved both keeps one bookmark, with the copy''s notes and both sets of tags'
);
select is(
  (select array_agg(job_id::text || ' ' || coalesce(notes, '') order by user_id) from public.bookmarks
   where user_id in ('00000000-0000-0000-0000-00000000c301', '00000000-0000-0000-0000-00000000c302')),
  array['00000000-0000-0000-0000-00000000b311 call Sam', '00000000-0000-0000-0000-00000000b311 apply'],
  'every bookmark follows the job, none left on the deleted copy'
);
select is(
  (select count(*)::int from public.bookmarks where job_title is not null
   and user_id in ('00000000-0000-0000-0000-00000000c301', '00000000-0000-0000-0000-00000000c302')),
  0,
  'no moved bookmark is shown as an expired listing'
);

-- ---------------------------------------------------------------------------
-- Two saves adding places to one job at once
-- ---------------------------------------------------------------------------
-- Two real sessions, through dblink: their rows are committed, so they are
-- removed by hand at the end.
create extension if not exists dblink;

-- Local and CI test databases use the user's own name as its password.
select dblink_connect('pgtap330a', format(
  'host=%s port=%s dbname=%s user=%s password=%s',
  host(inet_server_addr()), inet_server_port(), current_database(), current_user, current_user));
select dblink_connect('pgtap330b', format(
  'host=%s port=%s dbname=%s user=%s password=%s',
  host(inet_server_addr()), inet_server_port(), current_database(), current_user, current_user));


-- Each connection's backend, to see when it waits on a lock.
create temp table conn_pid (conn text primary key, pid int);

-- True once that backend waits on a lock (at most 5 s).
create function pg_temp.waits_on_lock(p_conn text) returns boolean
language plpgsql as $f$
begin
  for i in 1..50 loop
    if exists (select 1 from pg_stat_activity a join conn_pid c on c.pid = a.pid
               where c.conn = p_conn and a.wait_event_type = 'Lock') then
      return true;
    end if;
    perform pg_sleep(0.1);
  end loop;
  return false;
end;
$f$;

insert into conn_pid
select 'pgtap330b', pid from dblink('pgtap330b', 'select pg_backend_pid()') as t(pid int);

-- A run that stopped part-way may have left these.
select dblink_exec('pgtap330a', $q$
  delete from public.job_match_recalc_queue where job_id = '00000000-0000-0000-0000-00000000b399';
  delete from public.jobs where id = '00000000-0000-0000-0000-00000000b399';
  delete from public.places where key in ('BC/raceville', 'AB/racetown', 'ON/racecity');
  delete from public.sources where id = '00000000-0000-0000-0000-00000000a399';
  insert into public.sources (id, name, url)
  values ('00000000-0000-0000-0000-00000000a399', 'pgTAP race board', 'https://race330.example');
  insert into public.jobs (id, source_id, job_title, organization, listing_url, date_posted,
                           location, municipality, province)
  values ('00000000-0000-0000-0000-00000000b399', '00000000-0000-0000-0000-00000000a399',
    'pgTAP Racer', 'pgTAP Org 330', 'https://race330.example/jobs/399', '2026-12-01',
    'Raceville, BC', 'Raceville', 'BC');
$q$);

select dblink_exec('pgtap330a', 'begin');
select dblink_exec('pgtap330a', $q$
  do $d$ begin perform public.add_job_location('00000000-0000-0000-0000-00000000b399', 'Racetown', 'AB'); end $d$
$q$);
select dblink_exec('pgtap330b', 'begin');
select dblink_send_query('pgtap330b', $q$
  do $d$ begin perform public.add_job_location('00000000-0000-0000-0000-00000000b399', 'Racecity', 'ON'); end $d$
$q$);
select ok(pg_temp.waits_on_lock('pgtap330b'),
  'the second save waits for the first, so the two really overlap');
select dblink_exec('pgtap330a', 'commit');
select * from dblink_get_result('pgtap330b') as t(status text);
select * from dblink_get_result('pgtap330b') as t(status text);
select dblink_exec('pgtap330b', 'commit');

select is(
  (select location_municipalities from public.jobs where id = '00000000-0000-0000-0000-00000000b399'),
  array['Raceville', 'Racetown', 'Racecity'],
  'two saves at once both keep their place in the job''s lists'
);

select dblink_exec('pgtap330a', $q$
  delete from public.job_match_recalc_queue where job_id = '00000000-0000-0000-0000-00000000b399';
  delete from public.jobs where id = '00000000-0000-0000-0000-00000000b399';
  delete from public.places where key in ('BC/raceville', 'AB/racetown', 'ON/racecity');
  delete from public.sources where id = '00000000-0000-0000-0000-00000000a399';
$q$);

-- ---------------------------------------------------------------------------
-- A bookmark saved on the kept job while a copy is removed
-- ---------------------------------------------------------------------------
select dblink_exec('pgtap330a', $q$
  delete from public.bookmarks where user_id = '00000000-0000-0000-0000-00000000c399';
  delete from public.jobs where id in ('00000000-0000-0000-0000-00000000b397', '00000000-0000-0000-0000-00000000b398');
  delete from auth.users where id = '00000000-0000-0000-0000-00000000c399';
  delete from public.places where key = 'NS/bookmarkton';
  delete from public.sources where id = '00000000-0000-0000-0000-00000000a398';
  insert into public.sources (id, name, url)
  values ('00000000-0000-0000-0000-00000000a398', 'pgTAP bookmark board', 'https://bm330.example');
  insert into auth.users (id, email, encrypted_password)
  values ('00000000-0000-0000-0000-00000000c399', 'pgtap330race@example.com', 'x');
  insert into public.jobs (id, source_id, job_title, organization, listing_url, date_posted,
                           location, municipality, province)
  values
    ('00000000-0000-0000-0000-00000000b397', '00000000-0000-0000-0000-00000000a398',
     'pgTAP Saver', 'pgTAP Org 330', 'https://bm330.example/jobs/397', '2026-12-05',
     'Bookmarkton, NS', 'Bookmarkton', 'NS'),
    ('00000000-0000-0000-0000-00000000b398', '00000000-0000-0000-0000-00000000a398',
     'pgTAP Saver', 'pgTAP Org 330', 'https://bm330.example/jobs/398', '2026-12-01',
     'Bookmarkton, NS', 'Bookmarkton', 'NS');
  insert into public.bookmarks (user_id, job_id, notes, tags)
  values ('00000000-0000-0000-0000-00000000c399', '00000000-0000-0000-0000-00000000b398', 'from copy', '{c}');
$q$);

-- The user bookmarks the kept job, not yet committed, while the copy is removed.
select dblink_exec('pgtap330a', 'begin');
select dblink_exec('pgtap330a', $q$
  insert into public.bookmarks (user_id, job_id, notes, tags)
  values ('00000000-0000-0000-0000-00000000c399', '00000000-0000-0000-0000-00000000b397', null, '{k}')
$q$);
select dblink_send_query('pgtap330b', $q$
  select public.remove_job_copy('00000000-0000-0000-0000-00000000b397', '00000000-0000-0000-0000-00000000b398',
    'https://bm330.example/jobs/398', '2026-12-01')::text
$q$);
select ok(pg_temp.waits_on_lock('pgtap330b'), 'the removal and the bookmark save really overlap');
select dblink_exec('pgtap330a', 'commit');

select is(
  (select array_agg(r) from dblink_get_result('pgtap330b') as t(r text)),
  array['true'],
  'the copy is still removed'
);
select * from dblink_get_result('pgtap330b') as t(r text);

select is(
  (select array_agg(row(job_id, notes, tags)::text) from public.bookmarks
   where user_id = '00000000-0000-0000-0000-00000000c399'),
  array[row('00000000-0000-0000-0000-00000000b397'::uuid, 'from copy', '{c,k}'::text[])::text],
  'and the new bookmark and the copy''s become one'
);

select dblink_exec('pgtap330a', $q$
  delete from public.bookmarks where user_id = '00000000-0000-0000-0000-00000000c399';
  delete from public.jobs where id in ('00000000-0000-0000-0000-00000000b397', '00000000-0000-0000-0000-00000000b398');
  delete from auth.users where id = '00000000-0000-0000-0000-00000000c399';
  delete from public.places where key = 'NS/bookmarkton';
  delete from public.sources where id = '00000000-0000-0000-0000-00000000a398';
$q$);
select dblink_disconnect('pgtap330a');
select dblink_disconnect('pgtap330b');

select * from finish();
rollback;
