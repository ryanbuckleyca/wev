import { describe, expect, it } from 'vitest';
import { jobPlaces, jobWhere, shownPlaces } from './job-places';

describe('jobPlaces', () => {
  it('lists every place, main first, without a province it names a city in', () => {
    expect(
      jobPlaces({
        municipality: 'Vancouver',
        province: 'BC',
        location_municipalities: ['Vancouver', 'Edmonton', null],
        location_provinces: ['BC', 'AB', 'AB'],
      }),
    ).toEqual([
      { municipality: 'Vancouver', province: 'BC', link: null },
      { municipality: 'Edmonton', province: 'AB', link: null },
    ]);
  });

  it('keeps a whole province when no city in it is listed', () => {
    expect(
      jobPlaces({
        location_municipalities: ['Vancouver', null],
        location_provinces: ['BC', 'AB'],
      }),
    ).toEqual([
      { municipality: 'Vancouver', province: 'BC', link: null },
      { municipality: null, province: 'AB', link: null },
    ]);
  });

  it('falls back to the job columns without place lists', () => {
    expect(jobPlaces({ municipality: 'Halifax', province: 'NS' })).toEqual([
      { municipality: 'Halifax', province: 'NS' },
    ]);
    expect(jobPlaces({ location: 'Remote' })).toEqual([]);
  });
});

describe('jobWhere', () => {
  it('keeps the location text for one place', () => {
    expect(
      jobWhere({
        location: 'Hamilton, ON (hybrid)',
        location_municipalities: ['Hamilton'],
        location_provinces: ['ON'],
      }),
    ).toBe('Hamilton, ON (hybrid)');
  });

  it('names every place when there are several', () => {
    expect(
      jobWhere({
        location: 'Hamilton, ON',
        location_municipalities: ['Hamilton', 'Ottawa', 'Toronto'],
        location_provinces: ['ON', 'ON', 'ON'],
      }),
    ).toBe('Hamilton, ON · Ottawa, ON · Toronto, ON');
  });
});

describe('shownPlaces', () => {
  it('shows the city left after dropping its province, not the old location text', () => {
    const job = {
      location: 'BC',
      municipality: null,
      province: 'BC',
      location_municipalities: [null, 'Vancouver'],
      location_provinces: ['BC', 'BC'],
      location_links: [null, 'https://example.org/vancouver'],
    };
    expect(shownPlaces(job)).toEqual([
      { municipality: 'Vancouver', province: 'BC', link: 'https://example.org/vancouver' },
    ]);
    expect(jobWhere(job)).toBe('Vancouver, BC');
  });

  it('shows a linked office on a job with no place of its own', () => {
    const job = {
      location: 'Remote',
      municipality: null,
      province: null,
      location_municipalities: ['Vancouver'],
      location_provinces: ['BC'],
      location_links: ['https://example.org/vancouver'],
    };
    expect(jobWhere(job)).toBe('Vancouver, BC');
  });

  it('leaves a one-place job to its location text', () => {
    expect(
      shownPlaces({
        location: 'Remote',
        location_municipalities: ['Toronto'],
        location_provinces: ['ON'],
      }),
    ).toBeNull();
  });
});
