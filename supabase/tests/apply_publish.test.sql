-- pgTAP tests for apply_publish.

begin;

select plan(8);

insert into public.organizations (id, name, slug, location)
values (990101, 'pgTAP Alpha', 'pgtap-alpha', 'Ottawa'),
       (990102, 'pgTAP Beta', 'pgtap-beta', 'Ottawa');

-- Main removed Beta, then renamed Alpha to Beta's name and slug.
insert into public.publish_changes (batch, table_name, row_key, doc)
select '00000000-0000-0000-0000-00000000a001', 'organizations', id::text,
  case when id = 990101
    then to_jsonb(o) || '{"name": "pgTAP Beta", "slug": "pgtap-beta"}'
  end
from public.organizations o where id in (990101, 990102);

select lives_ok(
  $$select public.apply_publish('00000000-0000-0000-0000-00000000a001', '{}')$$,
  'publishes an organization that takes over a removed one''s name and slug');
select results_eq(
  $$select name, slug from public.organizations where id in (990101, 990102)$$,
  $$values ('pgTAP Beta'::text, 'pgtap-beta'::text)$$,
  'the removed organization is gone and the kept one has its name');
select is(
  (select count(*)::int from public.publish_changes where batch = '00000000-0000-0000-0000-00000000a001'),
  0, 'the batch is cleared');

-- Two kept organizations swap names and slugs.
insert into public.organizations (id, name, slug, location)
values (990103, 'pgTAP Gamma', 'pgtap-gamma', 'Ottawa');
insert into public.publish_changes (batch, table_name, row_key, doc)
select '00000000-0000-0000-0000-00000000a002', 'organizations', id::text,
  to_jsonb(o) || case when id = 990101
    then '{"name": "pgTAP Gamma", "slug": "pgtap-gamma"}'::jsonb
    else '{"name": "pgTAP Beta", "slug": "pgtap-beta"}'::jsonb end
from public.organizations o where id in (990101, 990103);
select lives_ok(
  $$select public.apply_publish('00000000-0000-0000-0000-00000000a002', '{}')$$,
  'publishes two organizations that swap names and slugs');

-- A real organization whose slug and name look like a placeholder is no obstacle.
insert into public.organizations (id, name, slug, location)
values (990104, 'publishing-990101', 'publishing-990101', 'Ottawa');
insert into public.publish_changes (batch, table_name, row_key, doc)
select '00000000-0000-0000-0000-00000000a004', 'organizations', id::text,
  to_jsonb(o) || '{"location": "Gatineau"}'::jsonb
from public.organizations o where id = 990101;
select lives_ok(
  $$select public.apply_publish('00000000-0000-0000-0000-00000000a004', '{}')$$,
  'publishes when another organization''s slug looks like a placeholder');

-- A repeat of a call that already committed only checks the result.
select lives_ok(
  $$select public.apply_publish('00000000-0000-0000-0000-00000000a002', '{}',
    '{"organizations": {"990101": "the hash before the first call"}}')$$,
  'a repeated call after the publish committed succeeds');

-- A row changed after the publish compared it is not overwritten.
insert into public.publish_changes (batch, table_name, row_key, doc)
select '00000000-0000-0000-0000-00000000a003', 'organizations', id::text,
  to_jsonb(o) || '{"name": "pgTAP From Main"}'::jsonb
from public.organizations o where id = 990101;
select throws_like(
  $$select public.apply_publish('00000000-0000-0000-0000-00000000a003', '{}',
    '{"organizations": {"990101": "a hash from before someone edited it"}}')$$,
  '%changed on this database while publishing%',
  'refuses when a row it would replace changed since the comparison');
select is(
  (select name from public.organizations where id = 990101), 'pgTAP Gamma',
  'the edited row is left as it was');

select * from finish();
rollback;
