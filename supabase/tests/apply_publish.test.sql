-- pgTAP tests for apply_publish.

begin;

select plan(3);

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

select * from finish();
rollback;
