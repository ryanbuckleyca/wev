-- job_sightings: every board link a job has been seen at.
--
-- jobs holds each job once. When the same job turns up again (reposted under
-- a new listing id, or the same ad on another board), the scraper updates that
-- one row instead of adding a copy, and the link it came in on is recorded
-- here. So everything that reads jobs (the site, matching, skills, charts)
-- counts the job once with no extra filtering, and "how many jobs did a board
-- have" is a count of that board's sightings.
--
-- One row per link:
--   job_id       the job the link belongs to (moved when copies are merged)
--   source_id    the board the link is on
--   listing_url  the link; unique, so a link already seen is recognised
--   date_posted  the board's date for this link, as scraped (text, like jobs)
--   first_seen   when the scraper first saw the link
--
-- A trigger records the job's own link on insert and whenever its link
-- changes, so no writer has to remember. The scraper adds the others (an older
-- copy that changed nothing on the row).
--
-- jobs.posting_rounds counts hiring rounds: 1 when first saved, plus 1 each
-- time the job comes back more than 60 days after its last posting (the
-- employer hiring again rather than refreshing the same ad).
--
-- Service role only, like the other scraper bookkeeping.

-- Quoted so supabase/backup.ts finds the table and backs it up.
CREATE TABLE IF NOT EXISTS "public"."job_sightings" (
  id bigint generated always as identity primary key,
  job_id uuid not null references public.jobs (id) on delete cascade,
  source_id uuid references public.sources (id) on delete set null,
  listing_url text not null,
  date_posted text,
  first_seen timestamptz not null default now(),
  constraint job_sightings_listing_url_key unique (listing_url)
);

comment on table public.job_sightings is
  'Every board link a job has been seen at (one row per link). Count jobs per board here; jobs holds each job once. Service role only.';

create index if not exists job_sightings_job_idx on public.job_sightings (job_id);
create index if not exists job_sightings_source_idx on public.job_sightings (source_id);

alter table public.job_sightings enable row level security;

revoke all on public.job_sightings from public, anon, authenticated;
grant select, insert, update, delete on public.job_sightings to service_role;

-- Every job's current link is a sighting. scraped_at is the closest record of
-- when it was first seen.
insert into public.job_sightings (job_id, source_id, listing_url, date_posted, first_seen)
select id, source_id, listing_url, date_posted, scraped_at
from public.jobs
where listing_url is not null and btrim(listing_url) <> ''
order by scraped_at
on conflict (listing_url) do nothing;

-- Definer: the writer may not be allowed to touch job_sightings itself, and a
-- missing sighting must never block saving a job.
create or replace function public.record_job_sighting() returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.listing_url is not null and btrim(new.listing_url) <> '' then
    insert into public.job_sightings (job_id, source_id, listing_url, date_posted)
    values (new.id, new.source_id, new.listing_url, new.date_posted)
    on conflict (listing_url) do nothing;
  end if;
  return null;
end;
$$;

revoke all on function public.record_job_sighting() from public, anon, authenticated;

-- Classified like the other trigger bodies: callable by no role.
insert into private.restricted_rpc (function_name, allowed_roles, is_optional, rationale)
values ('record_job_sighting', '{}', false, 'Trigger body only — never a callable RPC.')
on conflict (function_name) do update
set allowed_roles = excluded.allowed_roles,
    is_optional = excluded.is_optional,
    rationale = excluded.rationale;

select private.apply_restricted_rpc_grants();

drop trigger if exists jobs_record_sighting on public.jobs;
create trigger jobs_record_sighting
  after insert or update of listing_url on public.jobs
  for each row execute function public.record_job_sighting();

alter table public.jobs add column if not exists posting_rounds integer not null default 1;

comment on column public.jobs.posting_rounds is
  'Hiring rounds: 1 when first saved, +1 each time the job is posted again more than 60 days after its last posting. A refresh within 60 days is the same round.';

-- jobs is readable column by column (extra stays private); a new column needs
-- its grant, and matched_jobs selects every jobs column.
select public.maintain_jobs_public_column_grants();
