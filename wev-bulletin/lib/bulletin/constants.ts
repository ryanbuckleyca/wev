/** Product default posted window (URL/API/SSR/Clear/Suggested). */
export const PRODUCT_DEFAULT_POSTED_WITHIN = '2-weeks' as const;

/**
 * Whether "Any" (jobs from all time, closed ones too) is offered. Only under
 * `next dev`, on a developer's own computer; deployed sites are production builds.
 */
export function allTimeJobsAllowed(): boolean {
  return process.env.NODE_ENV === 'development';
}

/** Hard ceiling: jobs older than this never appear, except under {@link allTimeJobsAllowed}. */
export const BULLETIN_MAX_AGE_DAYS = 42;

/**
 * Day count for each finite posted-within window. `'any'` has no entry.
 * Single source of truth for both the server age filter and client-side
 * `filterJobs`; values are clamped to {@link BULLETIN_MAX_AGE_DAYS} at use.
 */
export const POSTED_WITHIN_DAYS = {
  '1-week': 7,
  '2-weeks': 14,
  '3-weeks': 21,
  '1-month': 28,
  '6-weeks': BULLETIN_MAX_AGE_DAYS,
} as const;

export const PRODUCT_DEFAULT_POSTED_WITHIN_DAYS = POSTED_WITHIN_DAYS[PRODUCT_DEFAULT_POSTED_WITHIN];

/** Today's date where the day ends last in Canada, so no job closes early. */
export function bulletinToday(now: Date = new Date()): string {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/Vancouver',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(now);
}

/**
 * The oldest posting day still shown, as YYYY-MM-DD: the whole UTC day
 * {@link BULLETIN_MAX_AGE_DAYS} days ago, like private.published_job_ids() and
 * the organization pages. A date, not a timestamp, so a job whose
 * `date_posted` is that bare day (text, compared as text) is kept too.
 */
export function bulletinAgeCutoffIso(now: number = Date.now()): string {
  const day = new Date(now);
  day.setUTCDate(day.getUTCDate() - BULLETIN_MAX_AGE_DAYS);
  return day.toISOString().slice(0, 10);
}
