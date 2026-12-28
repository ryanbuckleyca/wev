import { describe, expect, it, vi } from 'vitest';
import { applyBulletinAgeFilter, postedWithinToDays } from './age-filter';
import { bulletinToday } from './constants';

describe('postedWithinToDays', () => {
  it('maps known windows, caps at the hard ceiling, and ignores any', () => {
    expect(postedWithinToDays('1-week')).toBe(7);
    expect(postedWithinToDays('2-weeks')).toBe(14);
    expect(postedWithinToDays('3-weeks')).toBe(21);
    expect(postedWithinToDays('1-month')).toBe(28);
    expect(postedWithinToDays('any')).toBeNull();
    expect(postedWithinToDays('nonsense')).toBeNull();
  });
});

describe('applyBulletinAgeFilter', () => {
  function makeQuery() {
    const query = {
      gte: vi.fn((_column: string, _value: string) => query),
      or: vi.fn((_filters: string) => query),
    };
    return query;
  }

  it('always applies the hard max-age ceiling', () => {
    const query = makeQuery();

    applyBulletinAgeFilter(query, 'any');

    expect(query.gte).toHaveBeenCalledTimes(1);
    expect(query.gte.mock.calls[0]?.[0]).toBe('date_posted');
    expect(typeof query.gte.mock.calls[0]?.[1]).toBe('string');
  });

  it('leaves out jobs whose closing date has passed', () => {
    const query = makeQuery();

    applyBulletinAgeFilter(query, 'any');

    expect(query.or).toHaveBeenCalledWith(`close_date.is.null,close_date.gte.${bulletinToday()}`);
  });

  it('keeps a job open until its closing day ends in Vancouver', () => {
    // A summer date: time-zone data disagrees on B.C. winters from 2026 on.
    expect(bulletinToday(new Date('2026-07-15T06:59:00Z'))).toBe('2026-07-14');
    expect(bulletinToday(new Date('2026-07-15T07:01:00Z'))).toBe('2026-07-15');
  });

  it('applies a second tighter cutoff for a postedWithin window', () => {
    const query = makeQuery();

    applyBulletinAgeFilter(query, '1-week');

    expect(query.gte).toHaveBeenCalledTimes(2);
    expect(query.gte.mock.calls.every((call) => call[0] === 'date_posted')).toBe(true);
  });
});
