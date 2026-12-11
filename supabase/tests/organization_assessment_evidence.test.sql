-- organization_assessment_evidence: what the model read for each organization
-- assessment. Third-party snippets kept for review, never for display, so only
-- the service role may touch it.
-- Run with: supabase test db

begin;

select plan(5);

select ok(
  (select relrowsecurity from pg_class where oid = 'public.organization_assessment_evidence'::regclass),
  'row level security is on'
);

select ok(
  not has_table_privilege('anon', 'public.organization_assessment_evidence', 'SELECT')
  and not has_table_privilege('authenticated', 'public.organization_assessment_evidence', 'SELECT'),
  'anon/authenticated cannot read the evidence'
);

select ok(
  not has_table_privilege('anon', 'public.organization_assessment_evidence', 'INSERT')
  and not has_table_privilege('authenticated', 'public.organization_assessment_evidence', 'INSERT'),
  'anon/authenticated cannot write evidence'
);

select ok(
  has_table_privilege('service_role', 'public.organization_assessment_evidence', 'SELECT')
  and has_table_privilege('service_role', 'public.organization_assessment_evidence', 'INSERT'),
  'service_role can read and write evidence'
);

-- Deleting an organization deletes its evidence.
insert into public.organizations (id, name, slug)
values (900010, 'pgTAP Evidence Org', 'pgtap-evidence-org-900010');
insert into public.organization_assessment_evidence (organization_id, search_text, sources)
values (900010, 'snippet', '[{"url": "https://example.org"}]');
delete from public.organizations where id = 900010;

select is(
  (select count(*)::int from public.organization_assessment_evidence where organization_id = 900010),
  0,
  'evidence is deleted with its organization'
);

select * from finish();
rollback;
