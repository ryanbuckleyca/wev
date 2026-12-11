-- What the model read when it assessed an organization.
--
-- The assessment (utils/organization_assessment.py) fills in an employer's
-- name, website, mission, description, sector, governance and SSE rating from
-- web search results, and its values from the employer's own pages. Until now
-- those search results were thrown away after the call, so a wrong answer could
-- not be traced back to what the model saw.
--
-- One row per assessment that wrote to the organization, newest last:
--   fields_written              the organizations columns this run actually set.
--                               Catch-up only fills fields that are still empty,
--                               so a field is backed by the newest row that
--                               lists it, not simply the newest row.
--   search_query / search_text  the web search sent and the exact snippet text
--                               given to the model (already capped in length)
--   sources                     [{url, title, preferred}] for each snippet kept,
--                               in the order the model saw them
--   model / backend             the model id that answered (e.g. Ollama's local
--                               model) and the fallback backend it ran on
--   prompt_truncated            the prompt was cut to fit the backend's limit, so
--                               the middle of search_text may not have been read
--   values_evidence             the values step's own evidence: status, source
--                               page, heading, items dropped as not verbatim,
--                               review flags, the page text around the first
--                               item, and headed statements (mission, vision)
--                               found verbatim on the same pages
--
-- Service role only: snippets come from third-party sites and are kept for
-- review and measurement, not for display.

create table if not exists public.organization_assessment_evidence (
  id bigint generated always as identity primary key,
  organization_id bigint not null references public.organizations (id) on delete cascade,
  created_at timestamptz not null default now(),
  fields_written text[] not null default '{}'::text[],
  model text,
  backend text,
  prompt_truncated boolean,
  search_query text,
  search_text text,
  sources jsonb not null default '[]'::jsonb,
  values_evidence jsonb
);

comment on table public.organization_assessment_evidence is
  'What the model read for each organization assessment (search snippets, their URLs, values evidence). Service role only.';

create index if not exists organization_assessment_evidence_org_idx
  on public.organization_assessment_evidence (organization_id, created_at desc);

alter table public.organization_assessment_evidence enable row level security;

revoke all on public.organization_assessment_evidence from public, anon, authenticated;
grant select, insert, delete on public.organization_assessment_evidence to service_role;
