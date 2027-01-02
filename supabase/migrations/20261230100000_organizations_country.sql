-- organizations.country: where the organization is based, so the site can tag
-- organizations outside Canada as "Foreign" and offer an All, Canadian or Foreign filter.
--
-- NULL means nobody has checked. It is never shown as foreign, and the
-- filter counts it as Canadian: most existing rows are Canadian and have no
-- country yet.
alter table public.organizations add column if not exists country text;

alter table public.organizations drop constraint if exists organizations_country_check;
alter table public.organizations
  add constraint organizations_country_check check (country ~ '^[A-Z]{2}$') not valid;
alter table public.organizations validate constraint organizations_country_check;

comment on column public.organizations.country is
  'Country the organization is based in, as a two-letter ISO 3166-1 code (CA, US, GB...). NULL = not checked, which is never treated as foreign.';

-- matched_jobs carries it as org_country, for the tag and filter on jobs.
CREATE OR REPLACE FUNCTION public.maintain_jobs_public_column_grants()
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
  cols text;
  view_cols text;
BEGIN
  SELECT string_agg(format('%I', c.column_name), ', ' ORDER BY c.ordinal_position)
    INTO cols
  FROM information_schema.columns c
  WHERE c.table_schema = 'public'
    AND c.table_name = 'jobs'
    AND c.column_name <> 'extra';

  IF cols IS NULL OR cols = '' THEN
    RAISE EXCEPTION 'maintain_jobs_public_column_grants: failed to list jobs columns';
  END IF;

  REVOKE SELECT ON TABLE public.jobs FROM anon, authenticated;
  EXECUTE format(
    'GRANT SELECT (%s) ON TABLE public.jobs TO anon, authenticated',
    cols
  );
  GRANT SELECT (extra), INSERT (extra), UPDATE (extra) ON TABLE public.jobs TO service_role;

  SELECT string_agg(format('j.%I', c.column_name), ', ' ORDER BY c.ordinal_position)
    INTO view_cols
  FROM information_schema.columns c
  WHERE c.table_schema = 'public'
    AND c.table_name = 'jobs'
    AND c.column_name <> 'extra';

  EXECUTE 'DROP VIEW IF EXISTS public.matched_jobs';
  EXECUTE format(
    $v$
    CREATE VIEW public.matched_jobs WITH (security_invoker = true) AS
    SELECT
      %s,
      s.name AS source,
      o.governance_category AS org_governance_category,
      o.governance_subtype AS org_governance_subtype,
      o.sector_id AS org_sector_id,
      o.values_list AS org_values_list,
      o.values_rated AS org_values_rated,
      o.country AS org_country,
      coalesce(jm.score, 0) AS match_score,
      coalesce(jm.value_score, 0) AS value_score,
      coalesce(jm.skill_score, 0) AS skill_score
    FROM public.jobs j
    LEFT JOIN public.sources s ON j.source_id = s.id
    LEFT JOIN public.organizations o ON j.organization_id = o.id
    LEFT JOIN public.job_matches jm
      ON j.id = jm.job_id
      AND jm.user_id = auth.uid()
    $v$,
    view_cols
  );
  GRANT SELECT ON public.matched_jobs TO anon, authenticated, service_role;

  EXECUTE $c$
    COMMENT ON VIEW public.matched_jobs IS
      'Jobs with source name, match scores, org governance/sector/country, and the employer''s work values (a job''s values are its employer''s). Excludes jobs.extra (provider dump).'
  $c$;
END;
$function$;

select public.maintain_jobs_public_column_grants();
