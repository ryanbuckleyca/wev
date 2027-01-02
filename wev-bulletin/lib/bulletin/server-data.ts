import 'server-only';

import { unstable_cache } from 'next/cache';
import { supabaseServer } from '@/lib/supabase-server';
import { createClient } from '@/lib/supabase/server';
import { PRODUCT_DEFAULT_POSTED_WITHIN } from './constants';
import { applyBulletinAgeFilter, applyBulletinAvailabilityFilters } from './age-filter';
import { resolveSkillLabels, type SkillLabel } from '@/lib/resolve-skill-labels';
import type { JobMatchData, JobPosting } from '@/lib/supabase';
import type { Profile } from '@/lib/supabase/profiles';

import { buildFilterOptions, type BulletinFilterOptions } from './filter-options';
import { throwBulletinQueryError } from './fts-errors';
import { resolveOrgSlugs } from './resolve-org-slugs';
import { formatSearchQuery, normalizeLocation } from './search-utils';
import { expandSourceFilterSelection } from './source-brands';
import { expandSectorFilterIds } from '@/lib/sectors';
import { MATCHED_JOB_VALUES_COLUMN, withMatchedJobValues } from '@/lib/jobs/employer-values';
import { CACHE_DATABASE } from '@/lib/supabase/cache-database';
import { fetchAllPagedRows } from '@/lib/supabase/fetch-all-rows';
import type { OrgBase } from '@/lib/organizations/country';

// Re-exported for callers that historically imported these from server-data.
export {
  applyBulletinAgeFilter,
  applyBulletinAvailabilityFilters,
  postedWithinToDays,
} from './age-filter';

export const BULLETIN_CACHE_TAG = 'bulletin-jobs';
// `values` is the employer's values (a job's values are its employer's).
export const BULLETIN_JOB_SELECT = `id, job_title, organization, organization_id, org_country, location, municipality, province, location_municipalities, location_provinces, location_links, work_type, date_posted, close_date, wage, listing_url, employment_type, summary, is_sse, has_compensation, source, ${MATCHED_JOB_VALUES_COLUMN}, skills, unit_text, min_value, max_value, hours_per_week, language, language_needed, language_required`;

/**
 * Jobs "X of Y" denominator (`totalAvailable`):
 * matched_jobs in the **current** `postedWithin` window + SSE scope + compensation scope.
 * Search / geo / source / work / language chips affect `total`, not this denominator.
 *
 * Org index "X of Y" (see `lib/organizations/server-data.ts`) is intentionally different:
 * orgs with ≥1 active job under the **hard 6-week** bulletin ceiling + SSE scope;
 * it does **not** apply the jobs-board 2-week `postedWithin` product default.
 */
export type BulletinQueryInput = {
  locale: 'en' | 'fr';
  page: number;
  limit: number;
  searchQuery: string;
  sortBy: string;
  postedWithin: string;
  orgs: string[];
  governanceCategories: string[];
  sectors: string[];
  provs: string[];
  munis: string[];
  emps: string[];
  srcs: string[];
  works: string[];
  langs: string[];
  onlySse: boolean;
  /** Opt back into jobs without listed compensation (default hides them). */
  includeUnlistedPay: boolean;
  /** Leave out jobs at organizations known to be based outside Canada. */
  orgBase: OrgBase;
};

type BulletinSupabase = Awaited<ReturnType<typeof createClient>>;

type BulletinQueryResult = {
  jobs: JobPosting[];
  total: number;
  totalAvailable: number;
  lastScrapeTime: string | null;
  skillLabels: Record<string, SkillLabel>;
  filterOptions: BulletinFilterOptions;
};

function applySearchFilter(query: any, vectorColumn: string, searchQuery: string) {
  if (searchQuery.length > 0) {
    const { formatted, type } = formatSearchQuery(searchQuery);
    if (type === 'fts') {
      return query.filter(vectorColumn, 'fts', formatted);
    }
    return query.textSearch(vectorColumn, formatted, { type: type as any });
  }
  return query;
}

/** Columns used to build facet option lists (search + age window only). */
export const BULLETIN_FACET_SELECT =
  'organization, province, municipality, location_municipalities, location_provinces, employment_type, source, language, language_needed';

/**
 * Facet rows for the current search/age window.
 * Intentionally omits SSE/salary/work/language filters so multi-select options stay visible.
 * Paged, since one response stops at 1,000 rows and would drop options.
 */
export async function fetchBulletinFacetRows(
  supabase: any,
  vectorColumn: string,
  opts: { searchQuery: string; postedWithin: string },
): Promise<any[]> {
  return fetchAllPagedRows<any>(async (from, to) => {
    let query = supabase.from('matched_jobs').select(BULLETIN_FACET_SELECT);
    query = applySearchFilter(query, vectorColumn, opts.searchQuery);
    query = applyBulletinAgeFilter(query, opts.postedWithin);

    const { data, error } = await query.order('id', { ascending: true }).range(from, to);
    if (error) {
      throwBulletinQueryError(error, {
        searchQuery: opts.searchQuery,
        searchColumn: vectorColumn,
      });
    }

    return { data, error: null };
  });
}

function applyNonFacetFilters(query: any, input: BulletinQueryInput) {
  if (input.works.length) query = query.in('work_type', input.works);
  // The language(s) the job needs (generated column), not the posting's own language.
  if (input.langs.length) query = query.in('language_needed', input.langs);
  return applyBulletinAvailabilityFilters(query, {
    onlySse: input.onlySse,
    includeUnlistedPay: input.includeUnlistedPay,
  });
}

function applyBulletinFilters(query: any, input: BulletinQueryInput) {
  if (input.orgs.length) query = query.in('organization', input.orgs);
  // Governance category/sector live on matched_jobs via JOIN
  // (org_governance_category / org_sector_id) — expand canonical sector IDs
  // with legacy stored IDs so filters match both during the v2.5 rollout window.
  if (input.governanceCategories.length) {
    query = query.in('org_governance_category', input.governanceCategories);
  }
  if (input.sectors.length) {
    query = query.in('org_sector_id', expandSectorFilterIds(input.sectors));
  }
  if (input.provs.length) {
    const normalizedProvs = input.provs.map(normalizeLocation);
    // Any of the job's places.
    query = query.overlaps('search_provinces', normalizedProvs);
  }
  if (input.munis.length) {
    const normalizedMunis = input.munis.map(normalizeLocation);
    query = query.overlaps('search_municipalities', normalizedMunis);
  }
  // An organization with no country set has not been checked, so it stays in.
  if (input.orgBase === 'canadian') query = query.or('org_country.is.null,org_country.eq.CA');
  // `neq` leaves out organizations with no country.
  if (input.orgBase === 'foreign') query = query.neq('org_country', 'CA');
  if (input.emps.length) query = query.in('employment_type', input.emps);
  if (input.srcs.length) {
    query = query.in('source', expandSourceFilterSelection(input.srcs));
  }
  return applyNonFacetFilters(query, input);
}

async function fetchBulletinFacets(
  supabase: any,
  vectorColumn: string,
  input: BulletinQueryInput,
): Promise<BulletinFilterOptions> {
  const rows = await fetchBulletinFacetRows(supabase, vectorColumn, {
    searchQuery: input.searchQuery,
    postedWithin: input.postedWithin,
  });
  return buildFilterOptions((rows ?? []) as any[]);
}

/**
 * Shared bulletin list query used by `/api/bulletin` and unit tests.
 * Pass `supabaseClient` from the request to keep RLS/cookie auth consistent.
 */
export async function fetchBulletinQueryPayload(
  input: BulletinQueryInput,
  supabaseClient?: BulletinSupabase,
): Promise<BulletinQueryResult> {
  const supabase = supabaseClient ?? (await createClient());
  const start = (input.page - 1) * input.limit;
  const end = start + input.limit - 1;
  const searchColumn = input.locale === 'fr' ? 'fts_fr' : 'fts_en';

  const buildJobsQuery = (vectorColumn: string) => {
    let query = supabase.from('matched_jobs').select(BULLETIN_JOB_SELECT, { count: 'exact' });
    query = applySearchFilter(query, vectorColumn, input.searchQuery);
    query = applyBulletinFilters(query, input);
    query = applyBulletinAgeFilter(query, input.postedWithin);

    switch (input.sortBy) {
      case 'date-asc':
        query = query.order('date_posted', { ascending: true, nullsFirst: false });
        break;
      case 'match-desc':
        query = query.order('match_score', { ascending: false });
        break;
      case 'value-match-desc':
        query = query.order('value_score', { ascending: false });
        break;
      case 'skill-match-desc':
        query = query.order('skill_score', { ascending: false });
        break;
      case 'salary-desc':
        query = query.order('min_value', { ascending: false, nullsFirst: false });
        break;
      case 'salary-asc':
        query = query.order('min_value', { ascending: true, nullsFirst: false });
        break;
      case 'org-asc':
        query = query.order('organization', { ascending: true });
        break;
      case 'org-desc':
        query = query.order('organization', { ascending: false });
        break;
      case 'date-desc':
      default:
        query = query.order('date_posted', { ascending: false, nullsFirst: false });
        break;
    }

    return query;
  };

  // Universe for empty-state / "X of Y": current posted window + SSE/compensation scope.
  let totalAvailableQuery = supabase
    .from('matched_jobs')
    .select('id', { count: 'exact', head: true });
  totalAvailableQuery = applyBulletinAgeFilter(totalAvailableQuery, input.postedWithin);
  totalAvailableQuery = applyBulletinAvailabilityFilters(totalAvailableQuery, {
    onlySse: input.onlySse,
    includeUnlistedPay: input.includeUnlistedPay,
  });

  const [jobsResult, finalFilterOptions, scrapeTime, totalAvailableResult] = await Promise.all([
    buildJobsQuery(searchColumn).range(start, end),
    fetchBulletinFacets(supabase, searchColumn, input),
    fetchLastScrapeTime(),
    totalAvailableQuery,
  ]);

  if (jobsResult.error) {
    throwBulletinQueryError(jobsResult.error, {
      searchQuery: input.searchQuery,
      searchColumn,
    });
  }
  if (totalAvailableResult.error) {
    console.error('Error fetching total available jobs:', totalAvailableResult.error.message);
  }

  // An employer with no published values comes back as null; cards expect [].
  const jobs = withMatchedJobValues(
    (Array.isArray(jobsResult.data) ? jobsResult.data : []) as {
      values?: string[] | null;
      skills?: string[] | null;
    }[],
  );
  await resolveOrgSlugs(supabase, jobs);
  const labelMap = await resolveSkillLabels(supabase, jobs, input.locale);

  return {
    jobs: jobs as JobPosting[],
    total: jobsResult.count ?? 0,
    totalAvailable: totalAvailableResult.count ?? 0,
    lastScrapeTime: scrapeTime,
    skillLabels: Object.fromEntries(labelMap),
    filterOptions: finalFilterOptions,
  };
}

/** Product landing baseline (SSE-only, listed pay, default posted window). */
function productBaselineInput(locale: 'en' | 'fr'): BulletinQueryInput {
  return {
    locale,
    page: 1,
    limit: 20,
    searchQuery: '',
    sortBy: 'date-desc',
    postedWithin: PRODUCT_DEFAULT_POSTED_WITHIN,
    orgs: [],
    governanceCategories: [],
    sectors: [],
    provs: [],
    munis: [],
    emps: [],
    srcs: [],
    works: [],
    langs: [],
    onlySse: true,
    includeUnlistedPay: false,
    orgBase: 'all',
  };
}

/**
 * Fetches and returns the last scrape time.
 * Returns null gracefully if the table is inaccessible (e.g. missing RLS grant in local dev).
 */
export async function fetchLastScrapeTime(): Promise<string | null> {
  const { data, error } = await supabaseServer
    .from('scrape_runs')
    .select('run_at')
    .order('run_at', { ascending: false })
    .limit(1)
    .maybeSingle();

  if (error) {
    // Non-fatal — missing scrape time shouldn't break the page
    console.warn('[fetchLastScrapeTime]', error.message);
    return null;
  }
  return data?.run_at ?? null;
}

/**
 * Fetches the initial page of bulletin jobs for SSR.
 * Uses the same query builder as `/api/bulletin` (service-role client, no user)
 * so SSR and client fetches can never drift.
 *
 * Cached + tagged so scrape revalidation and ISR share one data path.
 */
export const fetchServerBulletinJobs = unstable_cache(
  /** Loads the anonymous product-baseline jobs payload for SSR/ISR. */
  async (locale: 'en' | 'fr') => {
    return fetchBulletinQueryPayload(productBaselineInput(locale), supabaseServer);
  },
  [...CACHE_DATABASE, 'bulletin-jobs-ssr'],
  { revalidate: 60, tags: [BULLETIN_CACHE_TAG] },
);

/**
 * Serializable match data shape for Server → Client Component prop transfer.
 * Maps are not JSON-serializable; we use Record instead.
 */
export type SerializedMatchData = Record<string, JobMatchData>;

/**
 * Fetches ALL job_match rows for a user (no job_id filter) so this can run
 * in parallel with the jobs fetch. The caller filters to relevant job IDs.
 */
export async function fetchServerMatchData(userId: string): Promise<SerializedMatchData> {
  try {
    const { data, error } = await supabaseServer
      .from('job_matches')
      .select(
        'job_id, score, value_score, skill_score, work_type_score, location_score, shared_values, shared_skills',
      )
      .eq('user_id', userId);

    if (error || !data) return {};

    const result: SerializedMatchData = {};
    for (const row of data as Array<{
      job_id: string;
      score: number;
      value_score: number | null;
      skill_score: number | null;
      work_type_score: number | null;
      location_score: number | null;
      shared_values: string[];
      shared_skills: string[] | null;
    }>) {
      result[row.job_id] = {
        score: row.score,
        value_score: row.value_score,
        skill_score: row.skill_score,
        work_type_score: row.work_type_score,
        location_score: row.location_score,
        shared_values: row.shared_values ?? [],
        shared_skills: row.shared_skills ?? [],
      };
    }
    return result;
  } catch {
    return {};
  }
}

/**
 * Fetches ALL bookmarks for a user so this can run in parallel with the jobs fetch.
 * Returns bookmark job IDs as a plain string array (serializable).
 */
export async function fetchServerBookmarks(userId: string): Promise<string[]> {
  try {
    const { data, error } = await supabaseServer
      .from('bookmarks')
      .select('job_id')
      .eq('user_id', userId);

    if (error || !data) return [];
    return (data as Array<{ job_id: string }>).map((b) => b.job_id);
  } catch {
    return [];
  }
}

/**
 * Fetches a user's profile via the service-role client (bypasses RLS).
 * Used server-side in the page Server Component.
 */
export async function fetchServerProfile(userId: string): Promise<Profile | null> {
  try {
    const { data, error } = await supabaseServer
      .from('profiles')
      .select(
        'id, full_name, bio, values, values_rated, skills, skills_rated, work_types, lat, lng, municipality, province, location_display_name, profile_photo_url, created_at, updated_at',
      )
      .eq('id', userId)
      .maybeSingle();

    if (error || !data) return null;
    return data as Profile;
  } catch {
    return null;
  }
}
