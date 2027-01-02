import { afterEach, describe, expect, it, vi } from 'vitest';
import { applyBulletinAgeFilter, postedWithinToDays } from './age-filter';
import { BULLETIN_MAX_AGE_DAYS, bulletinAgeCutoffIso, bulletinToday } from './constants';

describe('postedWithinToDays', () => {
  it('maps known windows, caps at the hard ceiling, and ignores any', () => {
    expect(postedWithinToDays('1-week')).toBe(7);
    expect(postedWithinToDays('2-weeks')).toBe(14);
    expect(postedWithinToDays('3-weeks')).toBe(21);
    expect(postedWithinToDays('1-month')).toBe(28);
    expect(postedWithinToDays('6-weeks')).toBe(BULLETIN_MAX_AGE_DAYS);
    expect(postedWithinToDays('any')).toBeNull();
    expect(postedWithinToDays('nonsense')).toBeNull();
  });
});

describe('applyBulletinAgeFilter', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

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

  it('drops every date limit for any when running locally', () => {
    vi.stubEnv('NODE_ENV', 'development');
    const query = makeQuery();

    expect(applyBulletinAgeFilter(query, 'any')).toBe(query);

    expect(query.gte).not.toHaveBeenCalled();
    expect(query.or).not.toHaveBeenCalled();
  });

  it('keeps the date limits for any on a deployed site', () => {
    vi.stubEnv('NODE_ENV', 'production');
    const query = makeQuery();

    applyBulletinAgeFilter(query, 'any');

    expect(query.gte).toHaveBeenCalledTimes(1);
    expect(query.or).toHaveBeenCalledTimes(1);
  });

  it('keeps jobs posted any time on the cutoff day, like the publisher', () => {
    const now = Date.parse('2026-12-28T23:30:00Z');
    const cutoff = bulletinAgeCutoffIso(now);
    expect(BULLETIN_MAX_AGE_DAYS).toBe(42);
    expect(cutoff).toBe('2026-11-16');
    // date_posted is text: both a bare day and an early timestamp that day pass.
    expect('2026-11-16' >= cutoff).toBe(true);
    expect('2026-11-16T00:05:00Z' >= cutoff).toBe(true);
    expect('2026-11-15T23:59:00Z' >= cutoff).toBe(false);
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

  it('uses only the whole-day ceiling for 6 weeks, so the cutoff day stays in', () => {
    const query = makeQuery();

    applyBulletinAgeFilter(query, '6-weeks');

    expect(query.gte.mock.calls).toEqual([['date_posted', bulletinAgeCutoffIso()]]);
  });

  it('applies a second tighter cutoff for a postedWithin window', () => {
    const query = makeQuery();

    applyBulletinAgeFilter(query, '1-week');

    expect(query.gte).toHaveBeenCalledTimes(2);
    expect(query.gte.mock.calls.every((call) => call[0] === 'date_posted')).toBe(true);
  });
});
