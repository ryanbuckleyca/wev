-- A bookmark saved after its job was deleted (from a page left open across a
-- publish) would be an expired listing with no title, employer or link, so
-- saving one is refused. Locking the job also makes a delete running at the
-- same time wait, so keep_expired_bookmarks sees the new bookmark.

create or replace function private.bookmark_needs_job()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform 1 from public.jobs j where j.id = new.job_id for key share;
  if not found then
    raise exception 'This job is no longer listed' using errcode = 'foreign_key_violation';
  end if;
  return new;
end;
$$;

revoke execute on function private.bookmark_needs_job() from public, anon, authenticated;

drop trigger if exists bookmarks_need_a_job on public.bookmarks;
create trigger bookmarks_need_a_job
  before insert on public.bookmarks
  for each row execute function private.bookmark_needs_job();
