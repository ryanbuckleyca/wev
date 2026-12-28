-- Social handles for the organizations and artists the newsletter tags
-- (wev-newsletter/newsletter_social.py).
--
-- Kept apart from organizations on purpose: that table is publicly readable and
-- feeds the directory, the analysis and the assessor, and most rows here (artists,
-- funders, initiatives) are not employers. organization_id links the ones that are.
--
--   instagram / linkedin / facebook   profile URL, null when none was found
--   searched_at                       set once searched, so a miss is not re-searched
--   *_tagged_at                       last published post that tagged this handle

create table if not exists public.social_handles (
  id bigint generated always as identity primary key,
  name_key text not null unique,
  name text not null,
  organization_id bigint references public.organizations (id) on delete set null,
  instagram text,
  linkedin text,
  facebook text,
  searched_at timestamptz,
  instagram_tagged_at timestamptz,
  linkedin_tagged_at timestamptz,
  facebook_tagged_at timestamptz,
  created_at timestamptz not null default now()
);

comment on table public.social_handles is
  'Instagram, LinkedIn and Facebook profiles of those the newsletter tags. Service role only.';

alter table public.social_handles enable row level security;

revoke all on public.social_handles from public, anon, authenticated;
grant select, insert, update, delete on public.social_handles to service_role;
