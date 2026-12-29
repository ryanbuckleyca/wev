-- Bookmarks outlive their job. When a job is deleted, each bookmark of it keeps
-- the title, employer and link, so the user sees an "Expired listing" they can
-- remove. Everything else about the job goes.

alter table public.bookmarks
  add column if not exists job_title text,
  add column if not exists organization text,
  add column if not exists listing_url text;

comment on column public.bookmarks.job_title is
  'Filled in when the job is deleted, like organization and listing_url.';

create or replace function public.keep_expired_bookmarks()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.bookmarks b
  set job_title = gone.job_title,
      organization = gone.organization,
      listing_url = gone.listing_url
  from gone
  where b.job_id = gone.id;
  return null;
end;
$$;

insert into private.restricted_rpc (function_name, allowed_roles, is_optional, rationale)
values ('keep_expired_bookmarks', '{}', false, 'Trigger body only — never a callable RPC.')
on conflict (function_name) do update
set allowed_roles = excluded.allowed_roles,
    is_optional = excluded.is_optional,
    rationale = excluded.rationale;

select private.apply_restricted_rpc_grants();

drop trigger if exists jobs_keep_expired_bookmarks on public.jobs;
create trigger jobs_keep_expired_bookmarks
  after delete on public.jobs
  referencing old table as gone
  for each statement execute function public.keep_expired_bookmarks();

-- Left by the first version of 20261227160000, on staging and local databases.
select cron.unschedule(jobname) from cron.job where jobname = 'expire-old-jobs';
drop function if exists public.expire_old_jobs();
drop function if exists public.mark_published_copy();
drop table if exists private.published_copy;
delete from private.restricted_rpc
where function_name in ('expire_old_jobs', 'mark_published_copy');
