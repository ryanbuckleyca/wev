import {
  BULLETIN_MAX_AGE_DAYS,
  POSTED_WITHIN_DAYS,
  allTimeJobsAllowed,
  bulletinAgeCutoffIso,
  bulletinToday,
} from './constants';

/**
 * Pure PostgREST query builders for the bulletin age + availability windows.
 * Kept out of the `server-only` data module so they stay unit-testable and
 * reusable from any runtime.
 */

/**
 * Days for a finite posted-within window, clamped to the hard ceiling.
 * Returns null for `'any'` / unknown values (no additional window applied).
 */
export function postedWithinToDays(postedWithin: string): number | null {
  const days = (POSTED_WITHIN_DAYS as Record<string, number>)[postedWithin];
  if (days == null) return null;
  return Math.min(days, BULLETIN_MAX_AGE_DAYS);
}

function daysAgoIso(days: number): string {
  return new Date(Date.now() - days * 24 * 60 * 60 * 1000).toISOString();
}

/** Leaves out jobs whose closing date has passed. Most jobs have none. */
export function applyOpenJobsFilter(query: any) {
  return query.or(`close_date.is.null,close_date.gte.${bulletinToday()}`);
}

/**
 * Open jobs only, under the {@link BULLETIN_MAX_AGE_DAYS} ceiling + optional tighter postedWithin window.
 * Running locally, `'any'` means all time: no ceiling, and closed jobs stay in.
 */
export function applyBulletinAgeFilter(query: any, postedWithin: string) {
  if (postedWithin === 'any' && allTimeJobsAllowed()) return query;

  query = applyOpenJobsFilter(query).gte('date_posted', bulletinAgeCutoffIso());

  const postedWithinDays = postedWithinToDays(postedWithin);
  // The widest window is the ceiling itself, already applied by whole day above.
  if (postedWithinDays != null && postedWithinDays < BULLETIN_MAX_AGE_DAYS) {
    query = query.gte('date_posted', daysAgoIso(postedWithinDays));
  }
  return query;
}

/**
 * Product baseline for the "available" job universe: SSE scope + listed pay.
 * `includeUnlistedPay` opts back into jobs without a wage / min_value.
 * (Age cutoff is applied separately via {@link applyBulletinAgeFilter}.)
 */
export function applyBulletinAvailabilityFilters(
  query: any,
  opts: { onlySse: boolean; includeUnlistedPay: boolean },
) {
  if (opts.onlySse) query = query.is('is_sse', true);
  if (!opts.includeUnlistedPay) query = query.eq('has_compensation', true);
  return query;
}
