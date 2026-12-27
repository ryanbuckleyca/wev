/**
 * Helpers for the organization assessment review queue.
 *
 * The scraper parks an organization by writing `assessment_skip_reason` when an
 * assessment attempt fails to complete it. A parked org is never re-assessed
 * until the reason is cleared, so these helpers decide when an admin edit earns
 * the org another attempt.
 *
 * Keep `isOrgAssessmentComplete` in sync with `find_missing_org_fields` in
 * wev-scraper/utils/catch_up.py.
 */

import { ORG_LANGUAGES } from './constants';
import { EXCLUDED_SUBTYPE } from './governance-taxonomy';

/** Parked and hidden from the default Needs review filter. */
export const ORG_SKIP_REASON_IGNORED = 'ignored';

/**
 * PostgREST `.or()` filter that keeps parked orgs out of Needs review once they
 * were assessed as not social economy: the scraper spends no assessments on
 * them (is_non_sse_org in wev-scraper/utils/catch_up.py), so they would stay
 * in the queue for good. Orgs with no governance yet are kept: a plain
 * `.neq()` would drop them, since NULL is never "not equal".
 */
export const NEEDS_REVIEW_GOVERNANCE_FILTER = `governance_subtype.is.null,governance_subtype.neq.${EXCLUDED_SUBTYPE}`;

/**
 * Whether a saved org belongs in Needs review: the same rule as the admin list
 * query (parked, not ignored, not assessed as non-SSE). The edit page uses it
 * so its review banner agrees with the queue.
 */
export function needsAdminReview(
  skipReason: string | null | undefined,
  governanceSubtype: string | null | undefined,
): boolean {
  return (
    Boolean(skipReason) &&
    skipReason !== ORG_SKIP_REASON_IGNORED &&
    governanceSubtype !== EXCLUDED_SUBTYPE
  );
}

const VALID_ORG_LANGUAGES = new Set<string>(ORG_LANGUAGES);

/** Fields that decide whether an org still needs assessment. */
export interface OrgAssessmentSnapshot {
  sector_id?: string | null;
  governance_subtype?: string | null;
  description?: string | null;
  description_en?: string | null;
  description_fr?: string | null;
  language?: string | null;
  values_list?: string[] | null;
}

/**
 * Which assessed fields an org is still missing, in form order.
 *
 * Drives both the completeness check and the review banner, so the reason an
 * org is parked always matches what the banner tells the admin to fix.
 * Keep in sync with find_missing_org_fields in wev-scraper/utils/catch_up.py.
 */
export type OrgMissingField =
  | 'sector'
  | 'governance'
  | 'descriptionEn'
  | 'descriptionFr'
  | 'language'
  | 'values';

/** Assessed fields in form / checklist order. */
export const ORG_ASSESSMENT_FIELDS: readonly OrgMissingField[] = [
  'sector',
  'governance',
  'descriptionEn',
  'descriptionFr',
  'language',
  'values',
] as const;

export function findMissingOrgFields(org: OrgAssessmentSnapshot): OrgMissingField[] {
  const missing: OrgMissingField[] = [];
  if (!org.sector_id?.trim()) missing.push('sector');
  // EXCLUDED_NON_SSE counts as classified (non-SSE orgs are complete).
  if (!org.governance_subtype?.trim()) missing.push('governance');
  // description_en falls back to the legacy description column, as the scraper does.
  if (!(org.description_en?.trim() || org.description?.trim())) missing.push('descriptionEn');
  if (!org.description_fr?.trim()) missing.push('descriptionFr');
  if (!org.language || !VALID_ORG_LANGUAGES.has(org.language)) missing.push('language');
  if (!org.values_list?.length) missing.push('values');
  return missing;
}

export function isOrgAssessmentComplete(org: OrgAssessmentSnapshot): boolean {
  return findMissingOrgFields(org).length === 0;
}

/**
 * Fields that change who the organization *is*, and therefore change what the
 * assessor would search for. Editing these is the fix path for a
 * `location_mismatch` park.
 */
export const ORG_IDENTITY_FIELDS = [
  'name',
  'website',
  'municipality',
  'province',
  'location',
] as const;

function normalizeIdentityValue(value: unknown): string | null {
  if (typeof value !== 'string') return value == null ? null : String(value);
  return value.trim() || null;
}

/**
 * True when an identity field is present in *updates* with a different
 * non-empty value.
 *
 * Compares values rather than key presence: the admin form submits the whole
 * location group on every save, so key presence alone would treat every
 * cosmetic edit as an identity change.
 *
 * A change *to* null/blank does not count. The form sends municipality and
 * province as null whenever the picker has no coordinates, which would
 * otherwise unpark every incomplete org that has a city name but no lat/lng.
 * Clearing a website is also not a corrected identity — Retry is the path
 * for "try again with less information."
 */
export function identityFieldsChanged(
  existing: Record<string, unknown>,
  updates: Record<string, unknown>,
): boolean {
  return ORG_IDENTITY_FIELDS.some((field) => {
    if (!(field in updates)) return false;
    const next = normalizeIdentityValue(updates[field]);
    if (next == null) return false;
    return next !== normalizeIdentityValue(existing[field]);
  });
}

/**
 * What to write to `assessment_skip_reason` after an admin save.
 *
 * Returns `null` to clear the reason (unparking the org) or `undefined` to leave
 * the column untouched.
 */
export function resolveSkipReasonAfterSave({
  previousReason,
  merged,
  identityChanged,
}: {
  previousReason: string | null | undefined;
  merged: OrgAssessmentSnapshot;
  identityChanged: boolean;
}): null | undefined {
  if (previousReason == null) return undefined;

  // Complete orgs are never queued, so a leftover reason is just misleading.
  if (isOrgAssessmentComplete(merged)) return null;

  // An explicit Ignore outranks an incidental identity edit; the admin can still
  // press Retry to bring the org back.
  if (previousReason === ORG_SKIP_REASON_IGNORED) return undefined;

  // Corrected identity means the next attempt has new information to work with.
  if (identityChanged) return null;

  return undefined;
}
