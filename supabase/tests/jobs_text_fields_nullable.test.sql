-- The fields read from a posting's text may be NULL ("not read yet"): a repost
-- with new text empties them so they are read again.
-- Run with: supabase test db

begin;

select plan(8);

select col_is_null('public', 'jobs', 'summary', 'jobs.summary may be NULL');
select col_is_null('public', 'jobs', 'skills_raw', 'jobs.skills_raw may be NULL');
select col_is_null('public', 'jobs', 'skills', 'jobs.skills may be NULL (not tagged yet)');
select col_is_null('public', 'jobs', 'language_required', 'jobs.language_required may be NULL');
select col_is_null('public', 'jobs', 'qualifications', 'jobs.qualifications may be NULL');
select col_is_null('public', 'jobs', 'benefits', 'jobs.benefits may be NULL');
-- Not read from the text: unused since a job's values are its employer's.
select col_is_null('public', 'jobs', 'values', 'jobs.values may be NULL (unused)');

insert into public.sources (id, name, url)
values ('00000000-0000-0000-0000-00000000a101', 'pgTAP board', 'https://board.example');
insert into public.jobs (id, source_id, job_title, organization, listing_url, date_posted, skills)
values ('00000000-0000-0000-0000-00000000b101', '00000000-0000-0000-0000-00000000a101',
        'Cook', 'Co-op', 'https://board.example/cook', '2026-12-01', array['cooking']);

select lives_ok(
  $$update public.jobs
    set description = 'new text', summary = null, skills_raw = null, skills = null,
        language_required = null, qualifications = null, benefits = null
    where id = '00000000-0000-0000-0000-00000000b101'$$,
  'a repost with new text can empty every field read from the text'
);

select * from finish();
rollback;
