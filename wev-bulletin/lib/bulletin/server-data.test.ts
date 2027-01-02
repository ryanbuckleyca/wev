import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('next/cache', () => ({
  unstable_cache: <T extends (...args: never[]) => unknown>(fn: T) => fn,
}));

import {
  fetchLastScrapeTime,
  fetchServerMatchData,
  fetchServerBookmarks,
  fetchServerProfile,
  fetchBulletinFacetRows,
  fetchBulletinQueryPayload,
  fetchServerBulletinJobs,
} from './server-data';

const { mockQuery, mockSupabase } = vi.hoisted(() => {
  const query: any = {
    select: vi.fn(),
    filter: vi.fn(),
    textSearch: vi.fn(),
    gte: vi.fn(),
    or: vi.fn(),
    neq: vi.fn(),
    in: vi.fn(),
    overlaps: vi.fn(),
    is: vi.fn(),
    eq: vi.fn(),
    order: vi.fn(),
    range: vi.fn(),
    limit: vi.fn(),
    maybeSingle: vi.fn(),
  };

  const setupChain = () => {
    query.select.mockReturnValue(query);
    query.filter.mockReturnValue(query);
    query.textSearch.mockReturnValue(query);
    query.gte.mockReturnValue(query);
    query.or.mockReturnValue(query);
    query.in.mockReturnValue(query);
    query.overlaps.mockReturnValue(query);
    query.is.mockReturnValue(query);
    query.eq.mockReturnValue(query);
    query.order.mockReturnValue(query);
    query.range.mockReturnValue(query);
    query.limit.mockReturnValue(query);
    query.maybeSingle.mockReturnValue(query);

    // Default resolve for any awaited query
    query.then = vi.fn((onFulfilled: any) => {
      return Promise.resolve({ data: [], error: null, count: 0 }).then(onFulfilled);
    });
  };

  setupChain();

  const supabase = {
    from: vi.fn(() => query),
    auth: { getUser: vi.fn() },
  };

  return { mockQuery: query, mockSupabase: supabase as any, setupChain };
});

vi.mock('@/lib/supabase-server', () => ({
  supabaseServer: mockSupabase,
}));

vi.mock('@/lib/supabase/server', () => ({
  createClient: vi.fn(() => Promise.resolve(mockSupabase)),
}));

vi.mock('@/lib/resolve-skill-labels', () => ({
  resolveSkillLabels: vi.fn().mockResolvedValue(new Map()),
}));

describe('server-data', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockQuery.select.mockReturnValue(mockQuery);
    mockQuery.filter.mockReturnValue(mockQuery);
    mockQuery.textSearch.mockReturnValue(mockQuery);
    mockQuery.gte.mockReturnValue(mockQuery);
    mockQuery.or.mockReturnValue(mockQuery);
    mockQuery.neq.mockReturnValue(mockQuery);
    mockQuery.in.mockReturnValue(mockQuery);
    mockQuery.overlaps.mockReturnValue(mockQuery);
    mockQuery.is.mockReturnValue(mockQuery);
    mockQuery.eq.mockReturnValue(mockQuery);
    mockQuery.order.mockReturnValue(mockQuery);
    mockQuery.range.mockReturnValue(mockQuery);
    mockQuery.limit.mockReturnValue(mockQuery);
    mockQuery.maybeSingle.mockReturnValue(mockQuery);
    mockQuery.then.mockImplementation((onFulfilled: any) => {
      return Promise.resolve({ data: [], error: null, count: 0 }).then(onFulfilled);
    });
  });

  describe('fetchBulletinQueryPayload', () => {
    const defaultInput = {
      locale: 'en' as const,
      page: 1,
      limit: 20,
      searchQuery: '',
      sortBy: 'date-desc',
      postedWithin: 'all',
      orgs: [],
      governanceCategories: [],
      sectors: [],
      provs: [],
      munis: [],
      emps: [],
      srcs: [],
      works: [],
      langs: [],
      onlySse: false,
      includeUnlistedPay: false,
      orgBase: 'all' as const,
    };

    it('successfully fetches bulletin payload', async () => {
      const result = await fetchBulletinQueryPayload(defaultInput);
      expect(result).toHaveProperty('jobs');
      expect(result).toHaveProperty('total');
    });

    it('reads filter options past the 1,000-row response cap', async () => {
      const page = Array.from({ length: 1000 }, () => ({ organization: 'First page' }));
      const query: any = { select: () => query, gte: () => query, or: () => query };
      query.order = vi.fn(() => query);
      query.range = vi.fn((from: number) =>
        Promise.resolve({
          data: from === 0 ? page : [{ organization: 'Second page' }],
          error: null,
        }),
      );

      const rows = await fetchBulletinFacetRows({ from: () => query }, 'fts_en', {
        searchQuery: '',
        postedWithin: '1-month',
      });

      expect(rows).toHaveLength(1001);
      expect(rows.at(-1)).toEqual({ organization: 'Second page' });
      expect(query.order).toHaveBeenCalledWith('id', { ascending: true });
    });

    it('applies filters and search', async () => {
      await fetchBulletinQueryPayload({
        ...defaultInput,
        searchQuery: 'test',
        orgs: ['Org1'],
        onlySse: true,
      });
      expect(mockQuery.in).toHaveBeenCalledWith('organization', ['Org1']);
      expect(mockQuery.is).toHaveBeenCalledWith('is_sse', true);
      expect(mockQuery.order).toHaveBeenCalled();
    });

    it('keeps organizations with no country when showing Canadian ones only', async () => {
      const countryFilter = 'org_country.is.null,org_country.eq.CA';
      await fetchBulletinQueryPayload(defaultInput);
      expect(mockQuery.or).not.toHaveBeenCalledWith(countryFilter);
      await fetchBulletinQueryPayload({ ...defaultInput, orgBase: 'canadian' });
      expect(mockQuery.or).toHaveBeenCalledWith(countryFilter);
    });

    it('shows only organizations known to be foreign', async () => {
      await fetchBulletinQueryPayload({ ...defaultInput, orgBase: 'foreign' });
      expect(mockQuery.neq).toHaveBeenCalledWith('org_country', 'CA');
    });

    it('expands branded Source filters to both board source names', async () => {
      await fetchBulletinQueryPayload({
        ...defaultInput,
        srcs: ['WorkInNonProfits', 'Ma Communauté'],
      });

      const sourceInCalls = mockQuery.in.mock.calls.filter(
        (call: unknown[]) => call[0] === 'source',
      );
      expect(sourceInCalls).toHaveLength(1);
      expect((sourceInCalls[0][1] as string[]).sort()).toEqual([
        'Ma Communauté (bénévolat)',
        'Ma Communauté (emplois)',
        'Ma Communauté Bénévolat',
        'Ma Communauté Emplois',
        'Work In NonProfits Jobs',
        'Work In NonProfits Volunteer',
        'WorkInNonProfits Jobs',
        'WorkInNonProfits Volunteer',
      ]);
    });

    it('applies governance category and sector filters on matched_jobs join columns', async () => {
      await fetchBulletinQueryPayload({
        ...defaultInput,
        governanceCategories: ['GOV_4'],
        sectors: ['housing-collective-real-estate'],
      });

      expect(mockQuery.in).toHaveBeenCalledWith('org_governance_category', ['GOV_4']);
      expect(mockQuery.in).not.toHaveBeenCalledWith('org_type', expect.anything());
      expect(mockQuery.in).toHaveBeenCalledWith('org_sector_id', [
        'housing-collective-real-estate',
      ]);
      expect(mockSupabase.from).not.toHaveBeenCalledWith('organizations');
    });

    it('throws migration guidance when locale FTS columns are missing during search', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({
          data: null,
          error: { code: '42703', message: 'column fts_en does not exist' },
        }).then(onFulfilled);
      });

      await expect(
        fetchBulletinQueryPayload({
          ...defaultInput,
          searchQuery: 'engineer',
        }),
      ).rejects.toThrow('20260419160000_add_locale_aware_job_fts.sql');
    });

    it('finds a job by any of its places', async () => {
      await fetchBulletinQueryPayload({ ...defaultInput, provs: ['Alberta'], munis: ['Montréal'] });
      expect(mockQuery.overlaps).toHaveBeenCalledWith('search_provinces', ['alberta']);
      expect(mockQuery.overlaps).toHaveBeenCalledWith('search_municipalities', ['montreal']);
    });

    it('throws error if jobs fetch fails', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: { message: 'Jobs Error' } }).then(onFulfilled);
      });
      await expect(fetchBulletinQueryPayload(defaultInput)).rejects.toThrow('Jobs Error');
    });

    it('throws error if filter options fetch fails', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        // Inspect query to target filter options fetch
        const isFilterQuery = mockQuery.select.mock.calls.some((call: any) =>
          call[0]?.includes(
            'organization, province, municipality, location_municipalities, location_provinces',
          ),
        );

        if (isFilterQuery) {
          return Promise.resolve({ data: null, error: { message: 'Filter Error' } }).then(
            onFulfilled,
          );
        }
        return Promise.resolve({ data: [], error: null }).then(onFulfilled);
      });
      await expect(fetchBulletinQueryPayload(defaultInput)).rejects.toThrow('Filter Error');
    });
  });

  describe('fetchServerBulletinJobs', () => {
    it('fetches initial jobs', async () => {
      const result = await fetchServerBulletinJobs('en');
      expect(result).toHaveProperty('jobs');
    });
  });

  describe('fetchLastScrapeTime', () => {
    it('returns run_at', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: { run_at: '2024-01-01' }, error: null }).then(onFulfilled);
      });
      const result = await fetchLastScrapeTime();
      expect(result).toBe('2024-01-01');
    });

    it('returns null on failure', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: { message: 'Error' } }).then(onFulfilled);
      });
      const result = await fetchLastScrapeTime();
      expect(result).toBeNull();
    });
  });

  describe('fetchServerMatchData', () => {
    it('returns matches', async () => {
      const mockData = [{ job_id: 'j1', score: 1 }];
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: mockData, error: null }).then(onFulfilled);
      });
      const result = await fetchServerMatchData('u1');
      expect(result['j1']).toBeDefined();
    });

    it('returns empty object on error or no data', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: { message: 'Error' } }).then(onFulfilled);
      });
      expect(await fetchServerMatchData('u1')).toEqual({});

      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: null }).then(onFulfilled);
      });
      expect(await fetchServerMatchData('u1')).toEqual({});
    });
  });

  describe('fetchServerBookmarks', () => {
    it('returns job ids', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: [{ job_id: 'j1' }], error: null }).then(onFulfilled);
      });
      const result = await fetchServerBookmarks('u1');
      expect(result).toEqual(['j1']);
    });

    it('returns empty array on error or no data', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: { message: 'Error' } }).then(onFulfilled);
      });
      expect(await fetchServerBookmarks('u1')).toEqual([]);

      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: null }).then(onFulfilled);
      });
      expect(await fetchServerBookmarks('u1')).toEqual([]);
    });
  });

  describe('fetchServerProfile', () => {
    it('returns profile', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: { id: 'u1' }, error: null }).then(onFulfilled);
      });
      const result = await fetchServerProfile('u1');
      expect(result?.id).toBe('u1');
    });

    it('returns null on error or no data', async () => {
      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: { message: 'Error' } }).then(onFulfilled);
      });
      expect(await fetchServerProfile('u1')).toBeNull();

      mockQuery.then.mockImplementation((onFulfilled: any) => {
        return Promise.resolve({ data: null, error: null }).then(onFulfilled);
      });
      expect(await fetchServerProfile('u1')).toBeNull();
    });

    it('returns null on catch block', async () => {
      mockQuery.then.mockImplementation(() => {
        throw new Error('Unexpected error');
      });
      const result = await fetchServerProfile('u1');
      expect(result).toBeNull();
    });
  });
});
