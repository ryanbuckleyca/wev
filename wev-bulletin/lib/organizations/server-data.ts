import 'server-only';

import { cache } from 'react';
import { unstable_cache } from 'next/cache';
import type { SupabaseClient } from '@supabase/supabase-js';
import { supabaseServer } from '@/lib/supabase-server';
import { applyOpenJobsFilter } from '@/lib/bulletin/age-filter';
import { BULLETIN_MAX_AGE_DAYS } from '@/lib/bulletin/constants';
import { attachSkillLabels, parseLocale, resolveSkillLabels } from '@/lib/resolve-skill-labels';
import { expandSectorFilterIds } from '@/lib/sectors';
import { isCanadianProvince } from './country';
import { ORG_INDEX_PAGE_SIZE, ORG_JOBS_PER_PAGE, ORG_CACHE_TAG } from './constants';
import { buildSectorIndexCards, type SectorIndexCard } from './sector-index';
import { buildGovernanceIndexCards, type GovernanceIndexCard } from './governance-index';
import { fetchAllPagedRows } from '@/lib/supabase/fetch-all-rows';
import type { OrgIndexEntry, OrgJobPosting, OrgRecord } from './types';
import { EMPLOYER_VALUES_EMBED, withEmployerValues } from '@/lib/jobs/employer-values';
import { CACHE_DATABASE } from '@/lib/supabase/cache-database';

export { ORG_CACHE_TAG };

// ---------------------------------------------------------------------------
// Activity-window helpers
// ---------------------------------------------------------------------------

/** Maps an activityDays value to the min_date RPC parameter. */
export function activityDaysToMinDate(
  activityDays: number | null | undefined,
  now: number = Date.now(),
): string | null {
  if (activityDays == null) return null; // "All organisations" — no date filter
  const d = new Date(now);
  d.setUTCDate(d.getUTCDate() - activityDays);
  d.setUTCHours(0, 0, 0, 0);
  return d.toISOString();
}

// ---------------------------------------------------------------------------
// fetchOrganizationIndex
// ---------------------------------------------------------------------------

export interface FetchOrganizationIndexOptions {
  page?: number;
  searchQuery?: string;
  sseOnly?: boolean;
  canadianOnly?: boolean;
  provinces?: string[];
  municipalities?: string[];
  languages?: string[];
  sectors?: string[];
  governanceCategories?: string[];
  userId?: string | null;
  sortBy?: string | null;
  /** null/undefined = all orgs (full directory), 42 = last 6 weeks, 90 = last 3 months */
  activityDays?: number | null;
}

/** Stable cache key payload for anonymous org-index queries (no userId). */
function serializeAnonymousOrgIndexOptions(options: FetchOrganizationIndexOptions): string {
  return JSON.stringify({
    page: Math.max(1, options.page ?? 1),
    searchQuery: options.searchQuery ?? '',
    sseOnly: options.sseOnly ?? true,
    canadianOnly: options.canadianOnly ?? false,
    provinces: options.provinces ?? [],
    municipalities: options.municipalities ?? [],
    languages: options.languages ?? [],
    sectors: options.sectors ?? [],
    governanceCategories: options.governanceCategories ?? [],
    sortBy: options.sortBy ?? null,
    activityDays: options.activityDays ?? null,
  });
}

async function fetchOrganizationIndexUncached(
  options: FetchOrganizationIndexOptions = {},
  /** User-scoped client so get_active_organizations can read auth.uid() for value scores. */
  authSupabase?: SupabaseClient,
): Promise<{ orgs: OrgIndexEntry[]; total: number; totalAvailable: number }> {
  const {
    page: rawPage = 1,
    searchQuery = '',
    sseOnly = true,
    canadianOnly = false,
    provinces = [],
    municipalities = [],
    languages = [],
    sectors = [],
    governanceCategories = [],
    userId = null,
    sortBy = null,
    activityDays = null,
  } = options;

  const page = Math.max(1, rawPage);
  const minDate = activityDaysToMinDate(activityDays);
  const limit = ORG_INDEX_PAGE_SIZE;
  const offset = (page - 1) * limit;
  const effectiveSortBy = sortBy ?? (userId ? 'value-match-desc' : 'org-asc');

  // Product default is SSE-only; that is the baseline universe, not a "filter".
  // Denominator matches the current SSE scope with no search/geo/governance/sector chips.
  const hasUserFilters =
    Boolean(searchQuery) ||
    canadianOnly ||
    provinces.length > 0 ||
    municipalities.length > 0 ||
    languages.length > 0 ||
    sectors.length > 0 ||
    governanceCategories.length > 0;

  // Run main query and baseline denominator count in parallel.
  // The denominator call uses p_limit:1 to return exactly one row carrying the
  // total_count scalar subquery result, with minimal data transfer.
  const denominatorParams = {
    min_date: minDate,
    p_search: null,
    p_sse_only: sseOnly,
    p_provinces: null,
    p_municipalities: null,
    p_languages: null,
    p_sectors: null,
    p_governance_categories: null,
    p_canadian_only: false,
    p_limit: 1,
    p_offset: 0,
    p_user_id: null,
    p_sort: 'org-asc' as const,
  };

  const mainParams = {
    min_date: minDate,
    p_search: searchQuery || null,
    p_sse_only: sseOnly,
    p_provinces: provinces.length > 0 ? provinces : null,
    p_municipalities: municipalities.length > 0 ? municipalities : null,
    p_languages: languages.length > 0 ? languages : null,
    p_sectors: sectors.length > 0 ? expandSectorFilterIds(sectors) : null,
    p_governance_categories: governanceCategories.length > 0 ? governanceCategories : null,
    p_canadian_only: canadianOnly,
    p_limit: limit,
    p_offset: offset,
    p_user_id: userId,
    p_sort: effectiveSortBy,
  };

  // RPC scores org value overlap via auth.uid(); service-role calls see no user.
  const mainRpcClient = userId && authSupabase ? authSupabase : supabaseServer;

  const [mainResult, denominatorResult] = await Promise.all([
    mainRpcClient.rpc('get_active_organizations', mainParams),
    hasUserFilters
      ? supabaseServer.rpc('get_active_organizations', denominatorParams)
      : Promise.resolve({ data: null, error: null }),
  ]);

  if (mainResult.error) {
    throw new Error(`fetchOrganizationIndex RPC error: ${mainResult.error.message}`);
  }
  if (denominatorResult.error) {
    throw new Error(
      `fetchOrganizationIndex totalAvailable RPC error: ${denominatorResult.error.message}`,
    );
  }

  const orgs = mainResult.data;
  const total = orgs && orgs.length > 0 ? Number(orgs[0].total_count) : 0;

  // When user filters are active the denominator is the baseline for this SSE scope.
  // When none are active, total IS that baseline count.
  const totalAvailable = hasUserFilters
    ? denominatorResult.data && denominatorResult.data.length > 0
      ? Number(denominatorResult.data[0].total_count)
      : total
    : total;

  // active_job_count should always be returned by the RPC (0 for no recent jobs),
  // regardless of min_date. If it's missing, the RPC shape is unexpected.
  if (orgs && orgs.length > 0 && orgs[0].active_job_count == null) {
    throw new Error(
      `fetchOrganizationIndex: RPC response missing active_job_count. First row: id=${orgs[0].id}, name=${orgs[0].name}`,
    );
  }

  return {
    orgs: (orgs || []) as OrgIndexEntry[],
    total,
    totalAvailable,
  };
}

const fetchAnonymousOrganizationIndexCached = unstable_cache(
  async (serializedOptions: string) => {
    const options = JSON.parse(serializedOptions) as FetchOrganizationIndexOptions;
    return fetchOrganizationIndexUncached(options);
  },
  [...CACHE_DATABASE, 'org-index-anonymous'],
  { revalidate: 60, tags: [ORG_CACHE_TAG] },
);

/**
 * Org index rows for the bulletin/orgs UI.
 * Anonymous queries (no userId / auth client) share a 60s Data Cache across
 * requests — `export const revalidate` alone does not cache dynamic searchParams pages.
 * Personalized match-score fetches bypass the shared cache.
 */
export async function fetchOrganizationIndex(
  options: FetchOrganizationIndexOptions = {},
  authSupabase?: SupabaseClient,
): Promise<{ orgs: OrgIndexEntry[]; total: number; totalAvailable: number }> {
  if (options.userId || authSupabase) {
    return fetchOrganizationIndexUncached(options, authSupabase);
  }
  return fetchAnonymousOrganizationIndexCached(serializeAnonymousOrgIndexOptions(options));
}

// ---------------------------------------------------------------------------
// getOrganizationBySlug
// ---------------------------------------------------------------------------

const getOrganizationBySlugCached = unstable_cache(
  async (slug: string): Promise<OrgRecord | null> => {
    const { data: org, error } = await supabaseServer
      .from('organizations')
      .select('*')
      .eq('slug', slug)
      .single();

    if (error) {
      if (error.code === 'PGRST116') {
        return null;
      }
      console.error('getOrganizationBySlug error:', error);
      throw new Error(`getOrganizationBySlug query error: ${error.message}`);
    }
    return org;
  },
  [...CACHE_DATABASE, 'org-by-slug'],
  { revalidate: 60, tags: [ORG_CACHE_TAG] },
);

/** Org profile by slug; request-deduped and cross-request cached for 60s. */
export const getOrganizationBySlug = cache(async (slug: string): Promise<OrgRecord | null> => {
  return getOrganizationBySlugCached(slug);
});

// ---------------------------------------------------------------------------
// getOrganizationJobs
// ---------------------------------------------------------------------------

export interface GetOrganizationJobsOptions {
  orgId: number;
  page: number;
  locale?: string;
  /**
   * Age window in days. `null` = all jobs (no date_posted filter).
   * Defaults to BULLETIN_MAX_AGE_DAYS. With a window, closed jobs are left out.
   */
  activityDays?: number | null;
}

const getOrganizationJobsCached = unstable_cache(
  async (
    orgId: number,
    page: number,
    locale: string,
    activityDaysKey: string,
  ): Promise<{ jobs: OrgJobPosting[]; total: number }> => {
    const activityDays = activityDaysKey === 'null' ? null : Number(activityDaysKey);
    const minDate = activityDaysToMinDate(activityDays);
    const limit = ORG_JOBS_PER_PAGE;
    const offset = (page - 1) * limit;

    let query = supabaseServer
      .from('jobs')
      .select(
        `id, job_title, listing_url, date_posted, employment_type, location, municipality, province, location_municipalities, location_provinces, location_links, work_type, skills, summary, wage, unit_text, min_value, max_value, hours_per_week, language, language_needed, language_required, ${EMPLOYER_VALUES_EMBED}`,
        {
          count: 'exact',
        },
      )
      .eq('organization_id', orgId);

    if (minDate) {
      // date_posted is text: compare from the cutoff's date, so a date-only
      // posting on the cutoff day counts, as it does in the directory.
      query = applyOpenJobsFilter(query).gte('date_posted', minDate.slice(0, 10));
    }

    const {
      data: jobs,
      error,
      count,
    } = await query
      .order('date_posted', { ascending: false, nullsFirst: false })
      .range(offset, offset + limit - 1);

    if (error) {
      throw new Error(`getOrganizationJobs query error: ${error.message}`);
    }

    const rows = withEmployerValues(jobs || []);
    const labelMap = await resolveSkillLabels(supabaseServer, rows, parseLocale(locale));

    return {
      jobs: attachSkillLabels(rows, labelMap) as OrgJobPosting[],
      total: count ?? 0,
    };
  },
  [...CACHE_DATABASE, 'org-jobs'],
  { revalidate: 60, tags: [ORG_CACHE_TAG] },
);

/** Paginated org jobs; cached per orgId/page/locale/activity window for 60s. */
export async function getOrganizationJobs({
  orgId,
  page: rawPage,
  locale = 'en',
  activityDays = BULLETIN_MAX_AGE_DAYS,
}: GetOrganizationJobsOptions): Promise<{ jobs: OrgJobPosting[]; total: number }> {
  const page = Math.max(1, rawPage);
  const activityDaysKey = activityDays == null ? 'null' : String(activityDays);
  return getOrganizationJobsCached(orgId, page, locale, activityDaysKey);
}

// ---------------------------------------------------------------------------
// fetchOrganizationFilterOptions
// ---------------------------------------------------------------------------

export interface OrganizationFilterOptions {
  governanceCategories: string[];
  provinces: string[];
  municipalitiesByProvince: Record<string, string[]>;
  languages: string[];
  sectors: string[];
  availableGovernanceCategories: string[];
  availableProvinces: string[];
  availableMunicipalitiesByProvince: Record<string, string[]>;
  availableLanguages: string[];
  availableSectors: string[];
}

const fetchOrganizationFilterOptionsCached = unstable_cache(
  async (activityDaysKey: string): Promise<OrganizationFilterOptions> => {
    const activityDays = activityDaysKey === 'null' ? null : Number(activityDaysKey);
    if (Number.isNaN(activityDays)) {
      throw new Error(
        `fetchOrganizationFilterOptions: invalid activityDays provided (got ${activityDaysKey})`,
      );
    }

    const { data, error } = await supabaseServer.rpc('get_organization_filter_options', {
      p_activity_days: activityDays,
    });

    if (error) {
      throw new Error(`fetchOrganizationFilterOptions error: ${error.message}`);
    }

    // Helper to format the RPC response (handling the municipality mapping)
    const formatOptions = (raw: any) => {
      const governanceCategories = Array.isArray(raw?.governance_categories)
        ? (raw.governance_categories as string[])
        : [];
      const provinces = (Array.isArray(raw?.provinces) ? raw.provinces : []).filter(
        isCanadianProvince,
      );
      const languages = Array.isArray(raw?.languages) ? raw.languages : [];
      const sectors = Array.isArray(raw?.sectors) ? raw.sectors : [];
      const rawMunicipalities = Array.isArray(raw?.municipalities) ? raw.municipalities : [];

      const municipalitiesByProv: Record<string, Set<string>> = {};
      for (const m of rawMunicipalities) {
        if (!isCanadianProvince(m.province)) continue;
        if (!municipalitiesByProv[m.province]) {
          municipalitiesByProv[m.province] = new Set();
        }
        municipalitiesByProv[m.province].add(m.municipality);
      }

      const finalMunicipalities: Record<string, string[]> = {};
      // Sort municipalities within each province
      for (const prov in municipalitiesByProv) {
        finalMunicipalities[prov] = Array.from(municipalitiesByProv[prov]).sort();
      }

      return {
        governanceCategories: [...governanceCategories].sort(),
        provinces: provinces.sort(),
        languages: languages.sort(),
        sectors: sectors.sort(),
        municipalitiesByProvince: finalMunicipalities,
      };
    };

    const globalOptions = formatOptions(data?.global ?? {});
    const availableOptions = formatOptions(data?.available ?? {});

    return {
      governanceCategories: globalOptions.governanceCategories,
      provinces: globalOptions.provinces,
      municipalitiesByProvince: globalOptions.municipalitiesByProvince,
      languages: globalOptions.languages,
      sectors: globalOptions.sectors,
      availableGovernanceCategories: availableOptions.governanceCategories,
      availableProvinces: availableOptions.provinces,
      availableMunicipalitiesByProvince: availableOptions.municipalitiesByProvince,
      availableLanguages: availableOptions.languages,
      availableSectors: availableOptions.sectors,
    };
  },
  [...CACHE_DATABASE, 'org-filter-options'],
  { revalidate: 60, tags: [ORG_CACHE_TAG] },
);

/**
 * Returns the filter options (governance categories, provinces, municipalities, languages)
 * for the org index. When activityDays is null (full directory / "All
 * organisations"), options are derived from all orgs. When activityDays is
 * set, options are scoped to orgs with jobs in that window.
 */
export const fetchOrganizationFilterOptions = cache(
  async (activityDays?: number | null): Promise<OrganizationFilterOptions> => {
    if (Number.isNaN(activityDays)) {
      throw new Error(
        `fetchOrganizationFilterOptions: invalid activityDays provided (got ${activityDays})`,
      );
    }
    const activityDaysKey = activityDays == null ? 'null' : String(activityDays);
    return fetchOrganizationFilterOptionsCached(activityDaysKey);
  },
);

// ---------------------------------------------------------------------------
// fetchSectorIndexStats
// ---------------------------------------------------------------------------

const fetchSectorIndexStatsCached = unstable_cache(
  async (sseOnlyKey: string): Promise<SectorIndexCard[]> => {
    const sseOnly = sseOnlyKey !== 'false';

    let rows: Array<{
      name: string | null;
      governance_category: string | null;
      sector_id: string | null;
    }>;
    try {
      rows = await fetchAllPagedRows(async (from, to) => {
        let query = supabaseServer
          .from('organizations')
          .select('name, governance_category, sector_id')
          .not('sector_id', 'is', null)
          .order('id', { ascending: true });

        if (sseOnly) {
          query = query.eq('is_sse', true);
        }

        return query.range(from, to);
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new Error(`fetchSectorIndexStats error: ${message}`);
    }

    return buildSectorIndexCards(rows);
  },
  [...CACHE_DATABASE, 'org-sector-index'],
  { revalidate: 60, tags: [ORG_CACHE_TAG] },
);

/**
 * Sector-card front door for the org index.
 * Counts match the product default universe (SSE-only unless `sseOnly` is false).
 * Pages past PostgREST `max_rows` so counts stay complete as the catalog grows.
 */
export const fetchSectorIndexStats = cache(
  async (opts: { sseOnly?: boolean } = {}): Promise<SectorIndexCard[]> => {
    const sseOnly = opts.sseOnly ?? true;
    return fetchSectorIndexStatsCached(sseOnly ? 'true' : 'false');
  },
);

// ---------------------------------------------------------------------------
// fetchGovernanceIndexStats
// ---------------------------------------------------------------------------

const fetchGovernanceIndexStatsCached = unstable_cache(
  async (sseOnlyKey: string): Promise<GovernanceIndexCard[]> => {
    const sseOnly = sseOnlyKey !== 'false';

    let rows: Array<{ name: string | null; governance_category: string | null }>;
    try {
      rows = await fetchAllPagedRows(async (from, to) => {
        let query = supabaseServer
          .from('organizations')
          .select('name, governance_category')
          .not('governance_category', 'is', null)
          .neq('governance_category', 'EXCLUDED')
          .order('id', { ascending: true });

        if (sseOnly) {
          query = query.eq('is_sse', true);
        }

        return query.range(from, to);
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new Error(`fetchGovernanceIndexStats error: ${message}`);
    }

    return buildGovernanceIndexCards(rows);
  },
  [...CACHE_DATABASE, 'org-governance-index'],
  { revalidate: 60, tags: [ORG_CACHE_TAG] },
);

/** Governance-category front door for the org index (SSE-only by default). */
export const fetchGovernanceIndexStats = cache(
  async (opts: { sseOnly?: boolean } = {}): Promise<GovernanceIndexCard[]> => {
    const sseOnly = opts.sseOnly ?? true;
    return fetchGovernanceIndexStatsCached(sseOnly ? 'true' : 'false');
  },
);
