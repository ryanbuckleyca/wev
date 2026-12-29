-- Follow-ups to 20261228100000_job_locations.sql (issue #330).
--
-- 1. Keyword search finds a job at any of its places, not only the main one.
-- 2. Two saves adding places to one job at once both stay in its lists.
-- 3. A job scored only from skill_details is re-queued when it gains a place.
-- 4. A place that gets coordinates later re-scores the jobs with an extra office there.
-- 5. Removing a copy of a job moves its links and bookmarks and deletes it in
--    one call, so a stop part-way never leaves bookmarks on a deleted job.

-- ---------------------------------------------------------------------------
-- 1. Every place in both search vectors
-- ---------------------------------------------------------------------------
-- array_to_string is only stable (it formats any element type); for text it
-- never changes, which a generated column needs.
create or replace function public.join_words(p_values text[])
returns text
language sql
immutable
set search_path = ''
as $$
  select coalesce(array_to_string(p_values, ' '), '')
$$;

alter table public.jobs alter column fts_en set expression as (
  setweight(to_tsvector('english', coalesce(job_title, '')), 'A') ||
  setweight(to_tsvector('english', coalesce(organization, '')), 'A') ||
  setweight(to_tsvector('english', coalesce(location, '')), 'B') ||
  setweight(to_tsvector('english', coalesce(municipality, '')), 'B') ||
  setweight(to_tsvector('english', coalesce(province, '')), 'B') ||
  setweight(to_tsvector('english', public.join_words(location_municipalities)), 'B') ||
  setweight(to_tsvector('english', public.join_words(location_provinces)), 'B') ||
  setweight(to_tsvector('english', coalesce(summary, '')), 'C')
),
-- One statement for both columns, so the table is rewritten once, not twice.
alter column fts_fr set expression as (
  setweight(to_tsvector('french', coalesce(job_title, '')), 'A') ||
  setweight(to_tsvector('french', coalesce(organization, '')), 'A') ||
  setweight(to_tsvector('french', coalesce(location, '')), 'B') ||
  setweight(to_tsvector('french', coalesce(municipality, '')), 'B') ||
  setweight(to_tsvector('french', coalesce(province, '')), 'B') ||
  setweight(to_tsvector('french', public.join_words(location_municipalities)), 'B') ||
  setweight(to_tsvector('french', public.join_words(location_provinces)), 'B') ||
  setweight(to_tsvector('french', coalesce(summary, '')), 'C')
);

-- ---------------------------------------------------------------------------
-- 2. Rebuild a job's lists only while holding that job
-- ---------------------------------------------------------------------------
-- Without the lock, a second save reads the places before the first commits,
-- then waits on the job row and writes lists without the first save's place.
-- Taking the lock in its own statement means the rebuild below starts after
-- the other save has committed, and sees its place. NO KEY UPDATE, so it does
-- not wait on (or block) inserts that only reference the job.
create or replace function private.refresh_job_places(p_job_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform 1 from public.jobs j where j.id = p_job_id for no key update;

  update public.jobs j
  set location_municipalities = x.municipalities, location_provinces = x.provinces,
    location_links = x.links
  from (
    select
      coalesce(array_agg(p.municipality order by l.is_primary desc, p.province, p.municipality), '{}') as municipalities,
      coalesce(array_agg(p.province order by l.is_primary desc, p.province, p.municipality), '{}') as provinces,
      coalesce(array_agg(l.listing_url order by l.is_primary desc, p.province, p.municipality), '{}') as links
    from public.job_locations l
    join public.places p on p.key = l.place_key
    where l.job_id = p_job_id
  ) x
  where j.id = p_job_id
    and (j.location_municipalities is distinct from x.municipalities
      or j.location_provinces is distinct from x.provinces
      or j.location_links is distinct from x.links);
end;
$$;

-- ---------------------------------------------------------------------------
-- 3 and 4. Which jobs the match queue gets
-- ---------------------------------------------------------------------------
-- The jobs the scorer scores: an employer (its values may count), ESCO skills,
-- or skill_details. The queue trigger's INSERT branch already used this.
create or replace function private.job_may_score(
  p_organization_id bigint, p_skills text[], p_skill_details jsonb
)
returns boolean
language sql
immutable
set search_path = ''
as $$
  select p_organization_id is not null
    or (p_skills is not null and array_length(p_skills, 1) is not null)
    or (p_skill_details is not null and jsonb_typeof(p_skill_details) = 'array'
        and jsonb_array_length(p_skill_details) > 0)
$$;

create or replace function public.trigger_recalculate_job_matches()
returns trigger language plpgsql security definer
set search_path = public
as $func$
declare
  v_match_cols_changed boolean := false;
  v_has_values boolean := false;
begin
  if tg_op = 'INSERT' then
    -- Do not read the employer here: its values may change in a transaction
    -- that cannot see this job yet. A job with an employer may score on that
    -- employer's values, so it is always queued; the worker's pass decides.
    if private.job_may_score(new.organization_id, new.skills, new.skill_details) then
      perform public.enqueue_job_match_recalc(new.id);
    end if;
    return new;
  end if;

  if tg_op = 'UPDATE' then
    v_match_cols_changed := (
      old.organization_id is distinct from new.organization_id
      or old.skills is distinct from new.skills
      or old.work_type is distinct from new.work_type
      or old.lat is distinct from new.lat
      or old.lng is distinct from new.lng
      or old.municipality is distinct from new.municipality
      or old.province is distinct from new.province
      or old.geocode_accuracy_type is distinct from new.geocode_accuracy_type
      or old.location_municipalities is distinct from new.location_municipalities
      or old.location_provinces is distinct from new.location_provinces
      or old.is_sse is distinct from new.is_sse
    );
    if not v_match_cols_changed then
      return new;
    end if;

    -- The job row already exists, so a concurrent employer values change sees
    -- it and queues it: reading the employer here is safe.
    if new.organization_id is not null then
      select o.values_list is not null and array_length(o.values_list, 1) is not null
        into v_has_values
      from public.organizations o
      where o.id = new.organization_id;
    end if;

    -- The old employer may have had values even if the new one has none, so a
    -- change of employer always re-scores. A job scored from skill_details
    -- alone is scored too, so it is queued like one with skills.
    if coalesce(v_has_values, false)
       or old.organization_id is distinct from new.organization_id
       or private.job_may_score(null, new.skills, new.skill_details)
       or (old.skills is not null and array_length(old.skills, 1) is not null) then
      perform public.enqueue_job_match_recalc(new.id);
    end if;
    return new;
  end if;

  return new;
end;
$func$;

-- A place can get its coordinates after jobs already point at it (from another
-- posting there, or a publish). That changes the location score of every job
-- with an extra office there. A job's main place scores from the job's own
-- lat/lng, so only extra offices are queued here.
create or replace function private.place_coordinates_changed()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform public.enqueue_job_match_recalc(s.job_id)
  from (
    select distinct l.job_id
    from new_places n
    join old_places o on o.key = n.key
    join public.job_locations l on l.place_key = n.key and not l.is_primary
    join public.jobs j on j.id = l.job_id
    where (o.lat, o.lng, o.geocode_accuracy_type)
        is distinct from (n.lat, n.lng, n.geocode_accuracy_type)
      and private.job_may_score(j.organization_id, j.skills, j.skill_details)
  ) s;
  return null;
end;
$$;

revoke execute on function private.place_coordinates_changed() from public, anon, authenticated;

drop trigger if exists trg_places_coordinates_changed on public.places;
create trigger trg_places_coordinates_changed
after update on public.places
referencing old table as old_places new table as new_places
for each statement execute function private.place_coordinates_changed();

-- ---------------------------------------------------------------------------
-- 5. Removing a copy of a job, in one call
-- ---------------------------------------------------------------------------
-- For scripts/remove_reposts.py and scripts/merge_job_offices.py. The copy is
-- removed only if its link and date are still the ones checked (a scrape may
-- have moved it meanwhile). Its links (job_sightings) and bookmarks move to
-- the kept job first, all in one transaction. Someone who saved both keeps
-- one bookmark, with the kept job's notes (or the copy's when it had none)
-- and both sets of tags. True when the copy was removed.
create or replace function public.remove_job_copy(
  p_keep_id uuid,
  p_remove_id uuid,
  p_listing_url text,
  p_date_posted text
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_keep_id is null or p_remove_id is null or p_keep_id = p_remove_id then
    return false;
  end if;
  -- The kept job must stay while its copy's links and bookmarks move to it.
  -- FOR UPDATE, not KEY SHARE: saving a bookmark takes KEY SHARE on its job
  -- (bookmark_needs_job), so a bookmark on the kept job saved meanwhile waits
  -- until this commits, or this waits for it and then sees it. Either way the
  -- move below cannot collide with it.
  perform 1 from public.jobs j where j.id = p_keep_id for update;
  if not found then
    return false;
  end if;
  perform 1 from public.jobs j
  where j.id = p_remove_id
    and j.listing_url is not distinct from p_listing_url
    and j.date_posted is not distinct from p_date_posted
  for update;
  if not found then
    return false;
  end if;

  update public.job_sightings set job_id = p_keep_id where job_id = p_remove_id;

  update public.bookmarks k
  set notes = coalesce(nullif(k.notes, ''), r.notes),
      tags = array(select distinct t from unnest(k.tags || r.tags) as t order by t)
  from public.bookmarks r
  where k.job_id = p_keep_id and r.job_id = p_remove_id and r.user_id = k.user_id;
  delete from public.bookmarks r
  using public.bookmarks k
  where r.job_id = p_remove_id and k.job_id = p_keep_id and k.user_id = r.user_id;
  update public.bookmarks set job_id = p_keep_id where job_id = p_remove_id;

  delete from public.jobs where id = p_remove_id;
  return true;
end;
$$;

insert into private.restricted_rpc (function_name, allowed_roles, is_optional, rationale)
values ('remove_job_copy', '{service_role}', false,
  'Moves a copy''s links and bookmarks to the kept job and deletes the copy, for the clean-up scripts.')
on conflict (function_name) do update
set allowed_roles = excluded.allowed_roles,
    is_optional = excluded.is_optional,
    rationale = excluded.rationale;

select private.apply_restricted_rpc_grants();
