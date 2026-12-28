-- pgTAP tests: a bookmark keeps the title, employer and link of a deleted job.

begin;

select plan(5);

insert into public.sources (id, name, url)
values ('00000000-0000-0000-0000-0000000000e1', 'pgTAP Expiry', 'https://expiry.example.com');
insert into public.jobs (id, source_id, job_title, organization, listing_url)
values
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000000e1', 'Old job', 'Co-op', 'https://expiry.example.com/1'),
  ('00000000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000000e1', 'Kept job', 'Co-op', 'https://expiry.example.com/2');
insert into public.bookmarks (user_id, job_id, notes)
values
  ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-0000000000a1', 'my note'),
  ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-0000000000a2', null);

delete from public.jobs where id = '00000000-0000-0000-0000-0000000000a1';

select results_eq(
  $$select job_title, organization, listing_url from public.bookmarks where job_id = '00000000-0000-0000-0000-0000000000a1'$$,
  $$values ('Old job', 'Co-op', 'https://expiry.example.com/1')$$,
  'the bookmark keeps the title, employer and link');
select is((select notes from public.bookmarks where job_id = '00000000-0000-0000-0000-0000000000a1'),
  'my note', 'and the user''s own notes');
select is((select job_title from public.bookmarks where job_id = '00000000-0000-0000-0000-0000000000a2'),
  null, 'bookmarks of other jobs are unchanged');
select is((select count(*)::int from public.job_sightings where job_id = '00000000-0000-0000-0000-0000000000a1'),
  0, 'nothing else of the job is kept');
select throws_ok(
  $$insert into public.bookmarks (user_id, job_id)
    values ('00000000-0000-0000-0000-0000000000f2', '00000000-0000-0000-0000-0000000000a1')$$,
  '23503', 'This job is no longer listed',
  'a deleted job cannot be bookmarked');

select * from finish();
rollback;
