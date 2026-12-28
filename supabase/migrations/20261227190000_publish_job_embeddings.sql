-- apply_publish no longer recalculates jobs.skill_embedding on prod, so it is
-- copied from main and has to be compared like any other column. Otherwise a
-- job whose skills change keeps its old embedding on prod.
create or replace function private.publish_spec()
returns table (
  ord int,
  table_name text,
  key_columns text[],
  hash_skip text[],
  write_skip text[],
  removable boolean,
  sse_filter text
)
language sql
immutable
set search_path = ''
as $$
  values
    (1, 'sources', '{id}'::text[], '{}'::text[], '{}'::text[], false, 'true'),
    (2, 'esco_skills', '{concept_uri}', '{updated_at}', '{}', false, 'true'),
    (3, 'organizations', '{id}', '{}', '{}', true, 't.is_sse is true'),
    (4, 'organization_assessment_evidence', '{id}', '{}', '{}', true,
      'exists (select 1 from public.organizations o where o.id = t.organization_id and o.is_sse)'),
    (5, 'jobs', '{id}', '{updated_at}', '{}', true,
      't.id in (select private.published_job_ids())'),
    (6, 'job_sightings', '{listing_url}', '{id}', '{id}', true,
      't.job_id in (select private.published_job_ids())'),
    (7, 'job_skills', '{job_id,skill_id}', '{}', '{}', true,
      't.job_id in (select private.published_job_ids())'),
    (8, 'job_skill_phrases', '{job_id,phrase}', '{}', '{}', true,
      't.job_id in (select private.published_job_ids())'),
    (9, 'scrape_runs', '{id}', '{}', '{}', false, 'true')
$$;
