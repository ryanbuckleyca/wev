import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/cache', () => ({
  unstable_cache: <T extends (...args: never[]) => unknown>(fn: T) => fn,
}));

type QueryResult = {
  count?: number | null;
  data: any;
  error: any;
};

const { jobsQuery, organizationsQuery, mockFrom, mockRpc } = vi.hoisted(() => {
  const createQuery = () => {
    let result: QueryResult = { data: null, error: null, count: null };
    const query: any = {
      eq: vi.fn(() => query),
      gte: vi.fn(() => query),
      or: vi.fn(() => query),
      in: vi.fn(() => query),
      not: vi.fn(() => query),
      order: vi.fn(() => query),
      range: vi.fn(() => query),
      select: vi.fn(() => query),
      then: vi.fn(
        (onFulfilled: (value: QueryResult) => unknown, onRejected?: (reason: unknown) => unknown) =>
          Promise.resolve(result).then(onFulfilled, onRejected),
      ),
      setResult(nextResult: QueryResult) {
        result = nextResult;
      },
    };
    return query;
  };

  const jobs = createQuery();
  const organizations = createQuery();
  const from = vi.fn((table: string) => {
    if (table === 'jobs') return jobs;
    if (table === 'organizations') return organizations;
    throw new Error(`Unexpected table: ${table}`);
  });

  const rpc = vi.fn();

  return {
    jobsQuery: jobs,
    organizationsQuery: organizations,
    mockFrom: from,
    mockRpc: rpc,
  };
});

vi.mock('@/lib/supabase-server', () => ({
  supabaseServer: {
    from: mockFrom,
    rpc: mockRpc,
  },
}));

vi.mock('@/lib/resolve-skill-labels', () => ({
  parseLocale: (value: string | null) => ((value ?? '').toLowerCase() === 'fr' ? 'fr' : 'en'),
  resolveSkillLabels: vi.fn(async () => new Map()),
  attachSkillLabels: vi.fn((jobs: unknown[]) =>
    jobs.map((job) => ({ ...(job as object), skill_labels: {} })),
  ),
}));

import {
  fetchOrganizationIndex,
  fetchOrganizationFilterOptions,
  fetchSectorIndexStats,
  getOrganizationJobs,
} from './server-data';

function resetQuery(query: any) {
  query.select.mockClear().mockReturnValue(query);
  query.not.mockClear().mockReturnValue(query);
  query.gte.mockClear().mockReturnValue(query);
  query.or.mockClear().mockReturnValue(query);
  query.in.mockClear().mockReturnValue(query);
  query.eq.mockClear().mockReturnValue(query);
  query.order.mockClear().mockReturnValue(query);
  query.range.mockClear().mockReturnValue(query);
  query.then.mockClear();
  query.setResult({ data: null, error: null, count: null });
}

function makeRpcOrg(id: number, name: string, active_job_count: number) {
  return {
    id,
    created_at: '2026-06-01T00:00:00.000Z',
    name,
    values: null,
    slug: `${name.toLowerCase()}-${id}`,
    description: null,
    description_en: null,
    description_fr: null,
    website: null,
    location: null,
    sse_rating: null,
    sse_details: null,
    is_sse: false,
    logo_url: null,
    mission_statement: null,
    mission_statement_en: null,
    mission_statement_fr: null,
    values_list: null,
    values_rated: null,
    active_job_count,
    total_count: 3,
  };
}

describe('organizations/server-data', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-06-13T00:00:00.000Z'));
    vi.clearAllMocks();
    resetQuery(jobsQuery);
    resetQuery(organizationsQuery);
    mockRpc.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('uses the RPC to fetch organizations sorted with active job counts and pagination total (default: all orgs)', async () => {
    mockRpc.mockResolvedValue({
      data: [makeRpcOrg(2, 'Alpha Org', 1), makeRpcOrg(1, 'Zeta Org', 2)],
      error: null,
    });

    const result = await fetchOrganizationIndex({ page: 1, activityDays: null });

    // Default SSE-only view with no user filters: single RPC (totalAvailable === total).
    expect(mockRpc).toHaveBeenCalledTimes(1);
    expect(mockRpc).toHaveBeenCalledWith('get_active_organizations', {
      min_date: null,
      p_limit: 20,
      p_offset: 0,
      p_search: null,
      p_sse_only: true,
      p_provinces: null,
      p_municipalities: null,
      p_languages: null,
      p_sectors: null,
      p_governance_categories: null,
      p_org_base: 'all',
      p_user_id: null,
      p_sort: 'org-asc',
    });
    expect(result.total).toBe(3);
    expect(result.totalAvailable).toBe(3);
    expect(result.orgs.map((org) => org.name)).toEqual(['Alpha Org', 'Zeta Org']);
    expect(result.orgs.map((org) => org.active_job_count)).toEqual([1, 2]);
  });

  it('passes the computed min_date when an activity window is provided', async () => {
    mockRpc.mockResolvedValue({ data: [], error: null });

    await fetchOrganizationIndex({ activityDays: 28 });

    expect(mockRpc).toHaveBeenLastCalledWith(
      'get_active_organizations',
      expect.objectContaining({
        min_date: '2026-05-16T00:00:00.000Z',
      }),
    );

    await fetchOrganizationIndex({ activityDays: 90 });

    expect(mockRpc).toHaveBeenLastCalledWith(
      'get_active_organizations',
      expect.objectContaining({
        min_date: '2026-03-15T00:00:00.000Z',
      }),
    );
  });

  it('fetches a denominator scoped to the current SSE universe when user filters are set', async () => {
    mockRpc
      .mockResolvedValueOnce({
        data: [makeRpcOrg(2, 'Alpha Org', 1)],
        error: null,
      })
      .mockResolvedValueOnce({
        data: [{ ...makeRpcOrg(2, 'Alpha Org', 1), total_count: 10 }],
        error: null,
      });

    const result = await fetchOrganizationIndex({
      page: 1,
      searchQuery: 'alpha',
      sseOnly: true,
    });

    expect(mockRpc).toHaveBeenCalledTimes(2);
    expect(mockRpc).toHaveBeenNthCalledWith(
      1,
      'get_active_organizations',
      expect.objectContaining({
        p_search: 'alpha',
        p_sse_only: true,
      }),
    );
    expect(mockRpc).toHaveBeenNthCalledWith(
      2,
      'get_active_organizations',
      expect.objectContaining({
        p_search: null,
        p_sse_only: true,
        p_limit: 1,
        p_provinces: null,
        p_municipalities: null,
        p_languages: null,
        p_governance_categories: null,
      }),
    );
    expect(result.totalAvailable).toBe(10);
  });

  it('filters by where organizations are based but counts the total without it', async () => {
    mockRpc
      .mockResolvedValueOnce({ data: [makeRpcOrg(1, 'Alpha Org', 1)], error: null })
      .mockResolvedValueOnce({
        data: [{ ...makeRpcOrg(1, 'Alpha Org', 1), total_count: 10 }],
        error: null,
      });

    const result = await fetchOrganizationIndex({ orgBase: 'foreign' });

    expect(mockRpc.mock.calls.map(([, params]) => params.p_org_base)).toEqual(['foreign', 'all']);
    expect(result.totalAvailable).toBe(10);
  });

  it('passes selected sectors to the RPC as p_sectors', async () => {
    mockRpc
      .mockResolvedValueOnce({
        data: [makeRpcOrg(2, 'Alpha Org', 1)],
        error: null,
      })
      .mockResolvedValueOnce({
        data: [{ ...makeRpcOrg(2, 'Alpha Org', 1), total_count: 10 }],
        error: null,
      });

    await fetchOrganizationIndex({
      page: 1,
      sectors: ['arts-culture-media', 'community-development-philanthropy-volunteering'],
    });

    expect(mockRpc).toHaveBeenNthCalledWith(
      1,
      'get_active_organizations',
      expect.objectContaining({
        p_sectors: expect.arrayContaining([
          'arts-culture-media',
          'arts-culture-information',
          'community-development-philanthropy-volunteering',
          'community-civic-infrastructure',
        ]),
      }),
    );
    expect(mockRpc).toHaveBeenNthCalledWith(
      2,
      'get_active_organizations',
      expect.objectContaining({
        p_sectors: null,
      }),
    );
  });

  it('passes selected governance categories to the RPC and never sends org types', async () => {
    mockRpc
      .mockResolvedValueOnce({
        data: [makeRpcOrg(2, 'Alpha Org', 1)],
        error: null,
      })
      .mockResolvedValueOnce({
        data: [{ ...makeRpcOrg(2, 'Alpha Org', 1), total_count: 10 }],
        error: null,
      });

    await fetchOrganizationIndex({ page: 1, governanceCategories: ['GOV_1', 'GOV_4'] });

    expect(mockRpc).toHaveBeenNthCalledWith(
      1,
      'get_active_organizations',
      expect.objectContaining({
        p_governance_categories: ['GOV_1', 'GOV_4'],
      }),
    );
    expect(mockRpc).toHaveBeenNthCalledWith(
      2,
      'get_active_organizations',
      expect.objectContaining({
        p_governance_categories: null,
      }),
    );
  });

  it('fetches organization jobs using the date_posted age window and pagination', async () => {
    jobsQuery.setResult({
      data: [
        {
          id: 'job-1',
          job_title: 'Coordinator',
          listing_url: 'https://example.com/job-1',
          date_posted: '2026-06-10T00:00:00.000Z',
          employment_type: 'full-time',
          location: 'Montreal',
          work_type: 'hybrid',
        },
      ],
      error: null,
      count: 1,
    });

    const result = await getOrganizationJobs({ orgId: 42, page: 2 });

    expect(mockFrom).toHaveBeenCalledWith('jobs');
    expect(jobsQuery.eq).toHaveBeenCalledWith('organization_id', 42);
    expect(jobsQuery.gte).toHaveBeenCalledWith('date_posted', '2026-05-02');
    expect(jobsQuery.or).toHaveBeenCalledWith(
      expect.stringMatching(/^close_date\.is\.null,close_date\.gte\.\d{4}-\d{2}-\d{2}$/),
    );
    expect(jobsQuery.order).toHaveBeenCalledWith('date_posted', {
      ascending: false,
      nullsFirst: false,
    });
    expect(jobsQuery.range).toHaveBeenCalledWith(20, 39);
    expect(result.total).toBe(1);
    expect(result.jobs).toHaveLength(1);
  });

  it('omits the date_posted filter when activityDays is null (all jobs)', async () => {
    jobsQuery.setResult({
      data: [],
      error: null,
      count: 0,
    });

    await getOrganizationJobs({ orgId: 42, page: 1, activityDays: null });

    expect(jobsQuery.eq).toHaveBeenCalledWith('organization_id', 42);
    expect(jobsQuery.gte).not.toHaveBeenCalled();
    expect(jobsQuery.or).not.toHaveBeenCalled();
  });

  it('applies a custom activityDays window', async () => {
    jobsQuery.setResult({
      data: [],
      error: null,
      count: 0,
    });

    await getOrganizationJobs({ orgId: 42, page: 1, activityDays: 90 });

    expect(jobsQuery.gte).toHaveBeenCalledWith('date_posted', '2026-03-15');
  });

  describe('fetchOrganizationFilterOptions', () => {
    it('queries the rpc when activityDays is null', async () => {
      mockRpc.mockResolvedValueOnce({
        data: {
          global: {
            governance_categories: ['GOV_4'],
            provinces: ['QC'],
            municipalities: [{ province: 'QC', municipality: 'Montreal' }],
            languages: ['fr'],
          },
          available: {
            governance_categories: ['GOV_4'],
            provinces: ['QC'],
            municipalities: [{ province: 'QC', municipality: 'Montreal' }],
            languages: ['fr'],
          },
        },
        error: null,
      });

      const options = await fetchOrganizationFilterOptions(null);

      expect(mockRpc).toHaveBeenCalledWith('get_organization_filter_options', {
        p_activity_days: null,
      });

      expect(options.governanceCategories).toEqual(['GOV_4']);
      expect(options.provinces).toEqual(['QC']);
      expect(options.municipalitiesByProvince).toEqual({ QC: ['Montreal'] });
      expect(options.languages).toEqual(['fr']);
    });

    it('queries the rpc when activityDays is set', async () => {
      mockRpc.mockResolvedValueOnce({
        data: {
          global: {
            governance_categories: ['GOV_4', 'GOV_1'],
            provinces: ['ON'],
            municipalities: [{ province: 'ON', municipality: 'Toronto' }],
            languages: ['en'],
          },
          available: {
            governance_categories: ['GOV_1'],
            provinces: ['ON'],
            municipalities: [{ province: 'ON', municipality: 'Toronto' }],
            languages: ['en'],
          },
        },
        error: null,
      });

      const options = await fetchOrganizationFilterOptions(28);

      expect(mockRpc).toHaveBeenCalledWith('get_organization_filter_options', {
        p_activity_days: 28,
      });

      expect(options.governanceCategories).toEqual(['GOV_1', 'GOV_4']);
      expect(options.availableGovernanceCategories).toEqual(['GOV_1']);
    });

    it('leaves out states and cities outside Canada', async () => {
      const raw = {
        provinces: ['WA', 'QC', 'NY'],
        municipalities: [
          { province: 'WA', municipality: 'Seattle' },
          { province: 'QC', municipality: 'Montreal' },
        ],
      };
      mockRpc.mockResolvedValueOnce({ data: { global: raw, available: raw }, error: null });

      const options = await fetchOrganizationFilterOptions(7);

      expect(options.provinces).toEqual(['QC']);
      expect(options.availableProvinces).toEqual(['QC']);
      expect(options.municipalitiesByProvince).toEqual({ QC: ['Montreal'] });
      expect(options.availableMunicipalitiesByProvince).toEqual({ QC: ['Montreal'] });
    });
  });

  describe('fetchSectorIndexStats', () => {
    it('pages SSE orgs with sectors and builds index cards', async () => {
      organizationsQuery.setResult({
        data: [
          {
            name: 'Alpha Farm',
            sector_id: 'agriculture-food-systems',
          },
          {
            name: 'Radio Co-op',
            sector_id: 'arts-culture-media',
          },
        ],
        error: null,
      });

      const cards = await fetchSectorIndexStats({ sseOnly: true });

      expect(organizationsQuery.eq).toHaveBeenCalledWith('is_sse', true);
      expect(organizationsQuery.not).toHaveBeenCalledWith('sector_id', 'is', null);
      expect(organizationsQuery.order).toHaveBeenCalledWith('id', { ascending: true });
      expect(organizationsQuery.range).toHaveBeenCalledWith(0, 999);
      expect(cards.map((c) => c.id)).toEqual(['arts-culture-media', 'agriculture-food-systems']);
      expect(cards[0].orgCount).toBe(1);
    });
  });
});
