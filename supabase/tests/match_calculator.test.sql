-- pgTAP tests for recalculate_matches_for_user RPC
-- Run with: supabase test db
--
-- Matcher v2 scores skills via profile_skills / job_skills junctions and pooled
-- skill_embedding fingerprints (not the legacy skills text[] alone).

begin;

select plan(29);

-- ─── Fixtures ────────────────────────────────────────────────────────────────

\set test_user_id  '''00000000-0000-0000-0000-000000000001'''
\set test_job_id   '''00000000-0000-0000-0000-000000000002'''
\set test_source_id '''00000000-0000-0000-0000-000000000003'''

-- Source
insert into public.sources (id, name, url)
values (:test_source_id, 'pgTAP Test Source', 'https://pgtap-test.example.com')
on conflict (id) do nothing;

-- ESCO skills (1024-dim vectors: identical zeros → cosine similarity 1.0)
insert into public.esco_skills (concept_uri, preferred_label_en, embedding)
values
  ('pgtap-skill-exact',      'Exact Skill',  (select array_fill(0::float, array[1024])::vector)),
  ('pgtap-skill-semantic-1', 'Management',   (select array_fill(0::float, array[1024])::vector)),
  ('pgtap-skill-semantic-2', 'Leadership',   (select array_fill(0::float, array[1024])::vector))
on conflict (concept_uri) do update
set embedding = excluded.embedding,
    preferred_label_en = excluded.preferred_label_en;

-- A job's work values are its employer's (organizations.values_list).
\set values_org_id 900005
insert into public.organizations (id, name, slug, values_list, values_rated)
values (
  :values_org_id, 'pgTAP Values Org', 'pgtap-values-org-900005',
  array['community', 'care'],
  '[{"value": "community", "rank": 1}, {"value": "care", "rank": 2}]'::jsonb
) on conflict (id) do update
set values_list = excluded.values_list, values_rated = excluded.values_rated;

-- Job: remote, Ottawa, employer values=[community,care], skills=[exact, semantic-2]
insert into public.jobs (
  id, source_id, job_title, organization, organization_id, listing_url,
  skills, work_type, lat, lng, municipality, province
) values (
  :test_job_id, :test_source_id, 'pgTAP Test Job', 'pgTAP Values Org', :values_org_id,
  'https://example.com/pgtap-job',
  array['pgtap-skill-exact', 'pgtap-skill-semantic-2'],
  'remote', 45.4215, -75.6972, 'Ottawa', 'ON'
) on conflict (id) do nothing;

-- Junction rows drive semantic skill scoring (triggers pool skill_embedding).
insert into public.job_skills (job_id, skill_id, score, source)
values
  (:test_job_id, 'pgtap-skill-exact', 1.0, 'pgtap'),
  (:test_job_id, 'pgtap-skill-semantic-2', 1.0, 'pgtap')
on conflict (job_id, skill_id) do update set score = excluded.score;

-- ─── Test 1: exact match produces a high score ───────────────────────────────

insert into public.profiles (id, skills, values, work_types, lat, lng, municipality, province)
values (
  :test_user_id,
  array['pgtap-skill-exact'],
  array['community', 'care'],
  array['remote'],
  45.4247, -75.6950, 'Ottawa', 'ON'
) on conflict (id) do nothing;

insert into public.profile_skills (user_id, skill_id, score, source)
values (:test_user_id, 'pgtap-skill-exact', 1.0, 'pgtap')
on conflict (user_id, skill_id) do update set score = excluded.score;

select recalculate_matches_for_user(:test_user_id);

select ok(
  (select score from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id) > 0.7,
  'exact match: score > 0.7'
);

select ok(
  (select 'community' = any(shared_values) from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id),
  'exact match: shared_values contains community'
);

select ok(
  (select location_score = 1.0 from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id),
  'exact match: Ottawa-to-Ottawa location_score = 1.0'
);

-- ─── Test 2: value mismatch drops score ──────────────────────────────────────

update public.profiles
set values = array['growth']  -- no overlap with job values
where id = :test_user_id;

select recalculate_matches_for_user(:test_user_id);

select ok(
  (select score from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id) < 0.5,
  'value mismatch: score < 0.5'
);

select ok(
  (select value_score = 0 from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id),
  'value mismatch: value_score = 0'
);

-- ─── Test 3: remote job + onsite user → location_score is NULL ───────────────

update public.profiles
set work_types = array['onsite'], lat = 49.2827, lng = -123.1207,
    municipality = 'Vancouver', province = 'BC'
where id = :test_user_id;

select recalculate_matches_for_user(:test_user_id);

select ok(
  (select location_score is null from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id),
  'remote job + onsite user: location_score is NULL'
);

-- ─── Test 4: semantic similarity produces a score ──────────────────────────────
-- User has Management, Job has Leadership. Fixtures share identical embeddings.

delete from public.profile_skills where user_id = :test_user_id;
update public.profiles
set skills = array['pgtap-skill-semantic-1']
where id = :test_user_id;
insert into public.profile_skills (user_id, skill_id, score, source)
values (:test_user_id, 'pgtap-skill-semantic-1', 1.0, 'pgtap')
on conflict (user_id, skill_id) do update set score = excluded.score;

select recalculate_matches_for_user(:test_user_id);

select ok(
  (select skill_score > 0.5 from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id),
  'semantic match: skill_score > 0.5 (Management vs Leadership)'
);

-- ─── Test 5: trigger automatically recalculates matches ──────────────────────
-- Junction first (pools skill_embedding), then profiles.skills UPDATE fires
-- recalculate_matches_for_user without an explicit RPC call.

delete from public.profile_skills where user_id = :test_user_id;
insert into public.profile_skills (user_id, skill_id, score, source)
values (:test_user_id, 'pgtap-skill-exact', 1.0, 'pgtap')
on conflict (user_id, skill_id) do update set score = excluded.score;

update public.profiles
set skills = array['pgtap-skill-exact']
where id = :test_user_id;

select ok(
  (select skill_score = 1.0 from public.job_matches
   where user_id = :test_user_id and job_id = :test_job_id),
  'trigger: profile update automatically updates job_matches skill_score'
);

-- ─── Test 6: job-initiated matching via async queue worker ────────────────────
-- Previously this test relied on a synchronous jobs trigger; the canonical
-- path is now enqueue_job_match_recalc() + process_job_match_recalc_queue().
-- This test also verifies the trigger has been narrowed: a pure summary-only
-- UPDATE must NOT enqueue match recalculation.

\set test_job_id_2 '''00000000-0000-0000-0000-000000000004'''
\set test_org_id 900004

-- An SSE job needs an SSE org (job_sse_org_gate).
insert into public.organizations (id, name, slug, is_sse, values_list)
values (:test_org_id, 'pgTAP SSE Org', 'pgtap-sse-org-900004', true, array['community'])
on conflict (id) do update
set is_sse = excluded.is_sse, values_list = excluded.values_list;

insert into public.jobs (
  id, source_id, job_title, organization, organization_id, listing_url,
  skills, work_type, lat, lng, municipality, province, is_sse
) values (
  :test_job_id_2, :test_source_id, 'pgTAP Test Job 2', 'pgTAP SSE Org', :test_org_id,
  'https://example.com/pgtap-job-2',
  array['pgtap-skill-exact'],
  'remote', 45.4215, -75.6972, 'Ottawa', 'ON', true
) on conflict (id) do nothing;

insert into public.job_skills (job_id, skill_id, score, source)
values (:test_job_id_2, 'pgtap-skill-exact', 1.0, 'pgtap')
on conflict (job_id, skill_id) do update set score = excluded.score;

-- Confirm INSERT enqueues because the row has match-relevant data.
select ok(
  exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :test_job_id_2 and processed_at is null
  ),
  'async job recalc: INSERT of qualified job enqueues recalc'
);

-- Drain the queue manually (pg_cron schedules are not active inside tests).
select ok(
  (select processed_jobs >= 0 from public.process_job_match_recalc_queue(
    p_batch_size => 25, p_claim_owner => 'pgtap'
  )),
  'async job recalc: process_job_match_recalc_queue runs without error'
);

select ok(
  exists(select 1 from public.job_matches where user_id = :test_user_id and job_id = :test_job_id_2),
  'async job recalc: worker creates match for existing user'
);

-- Narrow-trigger check: UPDATE only summary/description (not in the watchlist)
-- and confirm no new queue row appeared for test_job_id.
delete from public.job_match_recalc_queue where job_id = :test_job_id;

update public.jobs
set summary = 'summary-only update should not trigger match recalc',
    description = 'description-only update'
where id = :test_job_id;

select ok(
  not exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :test_job_id and enqueued_at > now() - interval '10s'
  ),
  'async job recalc: summary/description UPDATE does not enqueue recalc'
);

-- is_sse-only false→true must fire trg_job_values_changed (UPDATE OF includes is_sse).
\set sse_promote_job_id '''00000000-0000-0000-0000-000000000007'''

insert into public.jobs (
  id, source_id, job_title, organization, organization_id, listing_url,
  skills, work_type, is_sse
) values (
  :sse_promote_job_id, :test_source_id, 'pgTAP SSE Promote Job', 'pgTAP SSE Org',
  :test_org_id, 'https://example.com/pgtap-sse-promote',
  array['pgtap-skill-exact'], 'remote', false
) on conflict (id) do nothing;

delete from public.job_match_recalc_queue where job_id = :sse_promote_job_id;

update public.jobs
set is_sse = true
where id = :sse_promote_job_id;

select ok(
  exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :sse_promote_job_id and processed_at is null
  ),
  'async job recalc: is_sse false→true enqueues recalc'
);

-- ─── Test 7: weighted path + job outside the skill candidate set ─────────────
-- Regression for the null-shared_skills prod failure. The weighted path (ranked
-- values_rated) read ts.shared_skills without COALESCE, so any job with no row
-- in _temp_skill_scores inserted NULL and violated job_matches.shared_skills.
-- Here the profile has skills (so skill scoring runs), but the value-only job
-- has no job_skills and no embeddings, so it never enters _temp_skill_scores.

\set weighted_user_id '''00000000-0000-0000-0000-000000000005'''
\set value_only_job_id '''00000000-0000-0000-0000-000000000006'''

-- Value-only job: matchable on its employer's values, but absent from every
-- skill candidate set.
\set value_only_org_id 900006
insert into public.organizations (id, name, slug, values_list)
values (:value_only_org_id, 'pgTAP Value-Only Org', 'pgtap-value-only-org-900006', array['community'])
on conflict (id) do update set values_list = excluded.values_list;

insert into public.jobs (
  id, source_id, job_title, organization, organization_id, listing_url
) values (
  :value_only_job_id, :test_source_id, 'pgTAP Value-Only Job', 'pgTAP Value-Only Org',
  :value_only_org_id, 'https://example.com/pgtap-value-only-job'
) on conflict (id) do nothing;

-- Weighted profile: ranked values_rated flips v_use_weighted on; a real skill
-- makes the skill-scoring branch run so the value-only job is a true miss.
insert into public.profiles (id, skills, values, values_rated)
values (
  :weighted_user_id,
  array['pgtap-skill-exact'],
  array['community'],
  '[{"value": "community", "rank": 1}]'::jsonb
) on conflict (id) do nothing;

insert into public.profile_skills (user_id, skill_id, score, source)
values (:weighted_user_id, 'pgtap-skill-exact', 1.0, 'pgtap')
on conflict (user_id, skill_id) do update set score = excluded.score;

select recalculate_matches_for_user(:weighted_user_id);

select ok(
  exists(
    select 1 from public.job_matches
     where user_id = :weighted_user_id and job_id = :value_only_job_id
  ),
  'weighted path: value-only job outside skill candidate set still inserts a match'
);

select ok(
  (select shared_skills is not null from public.job_matches
   where user_id = :weighted_user_id and job_id = :value_only_job_id),
  'weighted path: shared_skills is coalesced, never null'
);

-- ─── Test 8: values follow the employer ──────────────────────────────────────

-- Shared values come from the employer, not the job row.
update public.jobs set values = array['Advancement'] where id = :value_only_job_id;
select recalculate_matches_for_user(:weighted_user_id);

select ok(
  (select shared_values = array['community'] from public.job_matches
   where user_id = :weighted_user_id and job_id = :value_only_job_id),
  'employer values: shared values come from the employer, not jobs.values'
);

-- Editing jobs.values no longer enqueues anything: it is not read.
delete from public.job_match_recalc_queue where job_id = :test_job_id_2;
update public.jobs set values = array['Advancement'] where id = :test_job_id_2;

select ok(
  not exists(select 1 from public.job_match_recalc_queue where job_id = :test_job_id_2),
  'employer values: editing jobs.values does not enqueue recalc'
);

-- Changing an employer's values enqueues each of its SSE jobs.
update public.organizations set values_list = array['community', 'care'] where id = :test_org_id;

select ok(
  exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :test_job_id_2 and processed_at is null
  ),
  'employer values: changing an organization''s values enqueues its SSE jobs'
);

-- A value-only SSE job whose employer clears its values stops qualifying. The
-- employer trigger queues it, and the worker's pass deletes its old match
-- instead of leaving a stale score.
\set sse_value_org_id 900007
\set sse_value_job_id '''00000000-0000-0000-0000-000000000009'''
insert into public.organizations (id, name, slug, is_sse, values_list)
values (:sse_value_org_id, 'pgTAP SSE Value Org', 'pgtap-sse-value-org-900007', true, array['community'])
on conflict (id) do update
set is_sse = excluded.is_sse, values_list = excluded.values_list;

insert into public.jobs (
  id, source_id, job_title, organization, organization_id, listing_url, is_sse
) values (
  :sse_value_job_id, :test_source_id, 'pgTAP SSE Value-Only Job', 'pgTAP SSE Value Org',
  :sse_value_org_id, 'https://example.com/pgtap-sse-value-only-job', true
) on conflict (id) do nothing;

select process_job_match_recalc_queue(p_batch_size => 1000, p_claim_owner => 'pgtap');

select ok(
  exists(
    select 1 from public.job_matches
     where user_id = :weighted_user_id and job_id = :sse_value_job_id
  ),
  'employer values: value-only SSE job is matched on its employer''s values'
);

update public.organizations set values_list = '{}' where id = :sse_value_org_id;

select ok(
  exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :sse_value_job_id and processed_at is null
  ),
  'employer values: clearing an employer''s values queues its SSE job'
);

select process_job_match_recalc_queue(p_batch_size => 1000, p_claim_owner => 'pgtap');

select ok(
  not exists(
    select 1 from public.job_matches
     where user_id = :weighted_user_id and job_id = :sse_value_job_id
  ),
  'employer values: a job that no longer qualifies loses its old match'
);

-- Non-SSE jobs are scored and shown too, so their employer's value changes
-- queue them as well (value_only_org is not SSE).
delete from public.job_match_recalc_queue where job_id = :value_only_job_id;
update public.organizations set values_list = '{}' where id = :value_only_org_id;

select ok(
  exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :value_only_job_id and processed_at is null
  ),
  'employer values: changing an employer''s values queues its non-SSE jobs'
);

select process_job_match_recalc_queue(p_batch_size => 1000, p_claim_owner => 'pgtap');

select ok(
  not exists(
    select 1 from public.job_matches
     where user_id = :weighted_user_id and job_id = :value_only_job_id
  ),
  'employer values: a non-SSE job whose employer clears its values loses its match'
);

-- A non-SSE job moving to another employer is queued.
delete from public.job_match_recalc_queue where job_id = :value_only_job_id;
update public.jobs set organization_id = :values_org_id where id = :value_only_job_id;

select ok(
  exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :value_only_job_id and processed_at is null
  ),
  'employer values: a non-SSE job changing employer is queued'
);

-- Insert/values race: a job insert is queued whenever it has an employer, even
-- one with no values yet, so it never depends on reading the employer.
\set race_job_id '''00000000-0000-0000-0000-00000000000a'''
insert into public.jobs (
  id, source_id, job_title, organization, organization_id, listing_url, is_sse
) values (
  :race_job_id, :test_source_id, 'pgTAP Race Job', 'pgTAP SSE Value Org',
  :sse_value_org_id, 'https://example.com/pgtap-race-job', true
) on conflict (id) do nothing;

select ok(
  exists(
    select 1 from public.job_match_recalc_queue
     where job_id = :race_job_id and processed_at is null
  ),
  'employer values: a job insert is queued even while its employer has no values'
);

-- ─── Test 9: the worker runs one pass per claimed batch ───────────────────────

-- Count scoring passes: swap in a stub that logs each call (rolled back with
-- the rest of this test).
create temporary table pgtap_pass_log (job_id uuid) on commit drop;
create or replace function public.recalculate_matches_for_job(p_job_id uuid)
returns void language plpgsql security definer
set search_path = public, pg_temp
as $stub$
begin
  insert into pg_temp.pgtap_pass_log values (p_job_id);
end;
$stub$;

delete from public.job_match_recalc_queue;
select public.enqueue_job_match_recalc(j)
from unnest(array[:test_job_id, :test_job_id_2, :value_only_job_id]::uuid[]) as j;

select is(
  (select processed_jobs from public.process_job_match_recalc_queue(
    p_batch_size => 25, p_claim_owner => 'pgtap'
  )),
  3,
  'coalesced worker: one pass reports every claimed job as processed'
);

select ok(
  not exists(select 1 from public.job_match_recalc_queue where processed_at is null),
  'coalesced worker: every claimed queue row is marked processed'
);

select is(
  (select count(*) from pg_temp.pgtap_pass_log),
  1::bigint,
  'coalesced worker: three queued jobs cost one scoring pass'
);

-- An employer value is weighted by its rank: 'care' is second of two for the
-- values org, so a profile wanting only 'care' scores 0.75 + 0.1 shared bonus.
\set rank_user_id '''00000000-0000-0000-0000-000000000008'''
insert into public.profiles (id, values)
values (:rank_user_id, array['care'])
on conflict (id) do nothing;
select recalculate_matches_for_user(:rank_user_id);

select is(
  (select round(value_score::numeric, 2) from public.job_matches
   where user_id = :rank_user_id and job_id = :test_job_id),
  0.85::numeric,
  'employer values: a second-ranked employer value is weighted by its rank'
);

-- ─── Cleanup ─────────────────────────────────────────────────────────────────

delete from public.job_match_recalc_queue
 where job_id in (:test_job_id, :test_job_id_2, :sse_promote_job_id, :value_only_job_id,
                  :sse_value_job_id, :race_job_id);
delete from public.job_matches where user_id in (:test_user_id, :weighted_user_id, :rank_user_id);
delete from public.profile_skills where user_id in (:test_user_id, :weighted_user_id);
delete from public.job_skills where job_id in (:test_job_id, :test_job_id_2);
delete from public.profiles    where id in (:test_user_id, :weighted_user_id, :rank_user_id);
delete from public.jobs
 where id in (:test_job_id, :test_job_id_2, :value_only_job_id, :sse_promote_job_id,
              :sse_value_job_id, :race_job_id);
delete from public.organizations
 where id in (:test_org_id, :values_org_id, :value_only_org_id, :sse_value_org_id);
delete from public.sources     where id = :test_source_id;
delete from public.esco_skills where concept_uri like 'pgtap-%';

select * from finish();

rollback;
