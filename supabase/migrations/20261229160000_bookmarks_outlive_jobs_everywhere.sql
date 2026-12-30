-- Prod still had a foreign key, made before these migrations, that deleted a
-- bookmark along with its job, before keep_expired_bookmarks could save its
-- title, employer and link. A publish removed all 8 bookmarks that way.
-- bookmarks_need_a_job still refuses a bookmark of a job that does not exist.
alter table public.bookmarks drop constraint if exists bookmarks_job_id_fkey;
