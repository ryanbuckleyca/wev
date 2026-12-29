-- Who a saved social profile was checked for (wev-newsletter, issue #325).
--
-- social_handles is keyed by the shortened name, so two subjects can share a row
-- ("CAP" the charity and "CAP" the band). checked_for records the evidence the
-- search used, and a later mention whose evidence disagrees does not reuse it:
--
--   {"kind": "artist" | "organization",
--    "organization_id": 123 | null,
--    "website": "coco-net.org" | null,
--    "set_by_hand": ["instagram", ...]}   -- optional
--
-- Profiles set by hand (--set) are used for whoever has the name; the others
-- only for the subject searched for. Null for rows saved before this column;
-- only set_by_hand for a row set by hand and not searched yet.

alter table public.social_handles
  add column if not exists checked_for jsonb;

comment on column public.social_handles.checked_for is
  'The subject the profiles were searched for: kind, organization_id, website host.';
