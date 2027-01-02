/**
 * A job's work values are its employer's.
 *
 * Values describe what an organization stands for, so they come from the
 * employer's own website (organizations.values_list), never from the posting.
 * Job cards still read `job.values`; these helpers fill it from the employer.
 */

/** PostgREST embed for a query on `jobs`: the employer's values and country. */
export const EMPLOYER_VALUES_EMBED = 'employer:organizations(values_list, country)';

/** PostgREST column for a query on `matched_jobs`, returned as `values`. */
export const MATCHED_JOB_VALUES_COLUMN = 'values:org_values_list';

type EmployerValues = { values_list?: string[] | null; country?: string | null };
// PostgREST returns a single related row; untyped clients type it as a list.
export type EmployerEmbed = EmployerValues | EmployerValues[] | null;

function employerRow(employer: EmployerEmbed | undefined): EmployerValues | null {
  return (Array.isArray(employer) ? employer[0] : employer) ?? null;
}

/**
 * Replace the embedded employer with `values` = the employer's values, and
 * `org_country` = its country (the name matched_jobs uses).
 * Rows without an employer, or whose employer publishes none, get [].
 */
export function withEmployerValues<T extends { employer?: EmployerEmbed }>(
  rows: T[],
): (Omit<T, 'employer'> & { values: string[]; org_country: string | null })[] {
  return rows.map(({ employer, ...rest }) => ({
    ...rest,
    values: employerRow(employer)?.values_list ?? [],
    org_country: employerRow(employer)?.country ?? null,
  }));
}

/**
 * Rows read from `matched_jobs` with `MATCHED_JOB_VALUES_COLUMN`: the view
 * returns null when the employer publishes no values. Normalize it to [].
 */
export function withMatchedJobValues<T extends { values?: string[] | null }>(
  rows: T[],
): (Omit<T, 'values'> & { values: string[] })[] {
  return rows.map((row) => ({ ...row, values: row.values ?? [] }));
}
