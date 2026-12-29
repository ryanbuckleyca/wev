import { describe, expect, it } from 'vitest';
import type { JobPosting } from '@/lib/supabase';
import {
  buildFilterOptions,
  getAllMunicipalities,
  getIndeterminateProvinces,
  toggleMunicipalitySelection,
  toggleProvinceSelection,
} from './filter-options';

function makeJob(overrides: Partial<JobPosting>): JobPosting {
  return {
    id: 'job-1',
    job_title: 'Community Organizer',
    organization: 'WEV',
    location: 'Ottawa, ON',
    municipality: 'Ottawa',
    province: 'Ontario',
    work_type: 'hybrid',
    date_posted: '2026-03-20T00:00:00',
    close_date: null,
    wage: '$25.00',
    listing_url: 'https://example.com/job',
    employment_type: 'Full-time',
    summary: 'Build community power.',
    is_sse: true,
    source: 'GoodWork',
    ...overrides,
  };
}

describe('bulletin filter option helpers', () => {
  it('builds sorted filter options from jobs', () => {
    const options = buildFilterOptions([
      makeJob({ organization: 'Zulu Org', province: 'Quebec', municipality: 'Montreal' }),
      makeJob({ organization: 'Alpha Org', province: 'Ontario', municipality: 'Ottawa' }),
      makeJob({ organization: 'Alpha Org', province: 'Ontario', municipality: 'Toronto' }),
    ]);

    expect(options.organizations).toEqual(['Alpha Org', 'Zulu Org']);
    expect(options.provinces).toEqual(['Ontario', 'Quebec']);
    expect(options.municipalitiesByProvince).toEqual({
      Ontario: ['Ottawa', 'Toronto'],
      Quebec: ['Montreal'],
    });
  });

  it('collapses paired source boards into one Source option', () => {
    const options = buildFilterOptions([
      makeJob({ source: 'WorkInNonProfits Jobs' }),
      makeJob({ id: 'job-2', source: 'WorkInNonProfits Volunteer' }),
      makeJob({ id: 'job-3', source: 'Ma Communauté Emplois' }),
      makeJob({ id: 'job-4', source: 'Ma Communauté Bénévolat' }),
      makeJob({ id: 'job-5', source: 'GoodWork' }),
    ]);

    expect(options.sources).toEqual(['GoodWork', 'Ma Communauté', 'WorkInNonProfits']);
  });

  it('toggles province selection alongside its municipalities', () => {
    const selected = toggleProvinceSelection({
      province: 'Ontario',
      selectedProvinces: [],
      selectedMunicipalities: ['Montreal'],
      municipalitiesByProvince: {
        Ontario: ['Ottawa', 'Toronto'],
        Quebec: ['Montreal'],
      },
    });

    expect(selected).toEqual({
      provinces: ['Ontario'],
      municipalities: ['Montreal', 'Ottawa', 'Toronto'],
    });

    const deselected = toggleProvinceSelection({
      province: 'Ontario',
      selectedProvinces: selected.provinces,
      selectedMunicipalities: selected.municipalities,
      municipalitiesByProvince: {
        Ontario: ['Ottawa', 'Toronto'],
        Quebec: ['Montreal'],
      },
    });

    expect(deselected).toEqual({
      provinces: [],
      municipalities: ['Montreal'],
    });
  });

  it('derives all municipalities and indeterminate provinces', () => {
    const municipalitiesByProvince = {
      Ontario: ['Ottawa', 'Toronto'],
      Quebec: ['Montreal'],
    };

    // All municipalities are always visible regardless of selected provinces —
    // hiding them on province filter would break multi-select UX.
    expect(getAllMunicipalities(municipalitiesByProvince)).toEqual([
      'Montreal',
      'Ottawa',
      'Toronto',
    ]);

    expect(
      getIndeterminateProvinces({
        provinces: ['Ontario', 'Quebec'],
        municipalitiesByProvince,
        selectedMunicipalities: ['Ottawa'],
      }),
    ).toEqual(new Set(['Ontario']));

    expect(toggleMunicipalitySelection(['Ottawa'], 'Ottawa')).toEqual([]);
  });
});

describe('buildFilterOptions with several places', () => {
  it('offers every place of a job', () => {
    const options = buildFilterOptions([
      {
        organization: 'PS Technologies',
        province: 'BC',
        municipality: 'Vancouver',
        location_municipalities: ['Vancouver', 'Edmonton'],
        location_provinces: ['BC', 'AB'],
      } as JobPosting,
    ]);
    expect(options.provinces).toEqual(['AB', 'BC']);
    expect(options.municipalitiesByProvince).toEqual({ AB: ['Edmonton'], BC: ['Vancouver'] });
  });
});
