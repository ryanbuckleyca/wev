import { describe, expect, it } from 'vitest';
import {
  parseActivityWindow,
  parseOrgIndexSearchParams,
  parseOrgJobsActivityWindow,
} from './params';

describe('parseOrgIndexSearchParams', () => {
  it('shows foreign organizations unless canadian=true', () => {
    const parse = (query: string) =>
      parseOrgIndexSearchParams(new URLSearchParams(query), false).canadianOnly;
    expect(parse('')).toBe(false);
    expect(parse('canadian=true')).toBe(true);
  });

  it('canonicalizes legacy sector URL values and preserves unknowns', () => {
    const params = new URLSearchParams();
    params.append('sector', 'care-health-social-services');
    params.append('sector', '  arts-culture-information  ');
    params.append('sector', 'not-a-real-sector');
    params.append('sector', 'social-health-care-services');

    const parsed = parseOrgIndexSearchParams(params, false);
    expect(parsed.sectors).toEqual([
      'social-health-care-services',
      'arts-culture-media',
      'not-a-real-sector',
    ]);
  });
});

describe('activity window links from before the 6-week window', () => {
  it('reads an old 28d link as the 6-week window, not all organizations', () => {
    expect(parseActivityWindow('28d')).toBe('42d');
    expect(parseOrgJobsActivityWindow('28d')).toBe('42d');
    expect(parseActivityWindow('bogus')).toBe('all');
  });
});
