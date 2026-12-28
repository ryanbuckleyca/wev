import { describe, expect, it } from 'vitest';
import { jobPlaces, jobWhere } from './job-places';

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
