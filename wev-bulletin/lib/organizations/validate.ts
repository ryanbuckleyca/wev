import { generateSlug } from '@/lib/slug';
import { isValidSector, persistableSectorId } from '@/lib/sectors';
import { VALUES_LIST } from '@/lib/values';
import {
  MAX_ORG_DESCRIPTION_LENGTH,
  MAX_ORG_MISSION_LENGTH,
  MAX_ORG_VALUES,
  ORG_LANGUAGES,
  SLUG_PATTERN,
  type OrgLanguage,
} from './constants';
import { isCountryCode } from './country';
import { resolveGovernanceForSave } from './governance-labels';
import { isGovernanceSubtype } from './governance-taxonomy';
import { buildAdminSseFields } from './sse-admin-fields';
import type { GovernanceCategory, GovernanceSubtype } from './governance-taxonomy';

export interface OrgFormInput {
  name: string;
  slug?: string;
  description?: string | null;
  description_en?: string | null;
  description_fr?: string | null;
  mission_statement?: string | null;
  mission_statement_en?: string | null;
  mission_statement_fr?: string | null;
  website?: string | null;
  location?: string | null;
  municipality?: string | null;
  province?: string | null;
  country?: string | null;
  lat?: number | null;
  lng?: number | null;
  geocode_accuracy_type?: string | null;
  governance_subtype?: string | null;
  sector_id?: string | null;
  is_sse?: boolean;
  values_list?: string[] | null;
  language?: string | null;
}

export type OrgValidationError = { field: string; error: string };

const VALID_VALUE_IDS = new Set<string>(VALUES_LIST);

const VALID_ORG_LANGUAGES = new Set<string>(ORG_LANGUAGES);

/** Empty string means "unset" — the select's placeholder option submits it. */
export function normalizeOrgLanguage(raw: string | null | undefined): OrgLanguage | null {
  const value = raw?.trim();
  return value && VALID_ORG_LANGUAGES.has(value) ? (value as OrgLanguage) : null;
}

export function normalizeOrgValuesList(raw: string[] | null | undefined): string[] | null {
  if (!raw?.length) return null;
  const seen = new Set<string>();
  const values: string[] = [];
  for (const entry of raw) {
    const label = entry.trim();
    if (!label || !VALID_VALUE_IDS.has(label) || seen.has(label)) continue;
    seen.add(label);
    values.push(label);
    if (values.length >= MAX_ORG_VALUES) break;
  }
  return values.length > 0 ? values : null;
}

export function buildValuesRated(
  valuesList: string[] | null,
): { value: string; rank: number }[] | null {
  if (!valuesList?.length) return null;
  return valuesList.map((value, index) => ({ value, rank: index + 1 }));
}

function isValidWebsite(url: string | null | undefined): boolean {
  if (!url?.trim()) return true;
  return url.startsWith('http://') || url.startsWith('https://');
}

export function validateOrgInput(
  data: Partial<OrgFormInput>,
  // isUpdate: checking an update. An update saves the old single field only
  // when no English value is sent at all (see buildOrgUpdateFields).
  options: { requireName?: boolean; requireSlug?: boolean; isUpdate?: boolean } = {},
): OrgValidationError | null {
  const { requireName = true, requireSlug = true, isUpdate = false } = options;
  // The English text that will be saved: on create a blank English value falls
  // back to the old single field (buildOrgPayload); on update only a missing one does.
  const englishToSave = (en: string | null | undefined, legacy: string | null | undefined) =>
    isUpdate && en !== undefined ? (en?.trim() ?? '') : en?.trim() || legacy?.trim() || '';

  if (requireName && !data.name?.trim()) {
    return { field: 'name', error: 'name_required' };
  }
  if (!requireName && data.name !== undefined && !data.name.trim()) {
    return { field: 'name', error: 'name_required' };
  }

  const slug = data.slug?.trim() || (data.name ? generateSlug(data.name) : '');
  if (requireSlug && !slug) {
    return { field: 'slug', error: 'invalid_slug' };
  }
  if (slug && !SLUG_PATTERN.test(slug)) {
    return { field: 'slug', error: 'slug_invalid' };
  }

  if (data.website && !isValidWebsite(data.website)) {
    return { field: 'website', error: 'website_invalid' };
  }

  // Check the English text that will actually be saved, so a too-long old
  // value can't slip past and a value that won't be saved isn't checked.
  const descriptionEn = englishToSave(data.description_en, data.description);
  if (descriptionEn.length > MAX_ORG_DESCRIPTION_LENGTH) {
    return { field: 'description_en', error: 'description_too_long' };
  }
  const descriptionFr = data.description_fr?.trim() ?? '';
  if (descriptionFr.length > MAX_ORG_DESCRIPTION_LENGTH) {
    return { field: 'description_fr', error: 'description_too_long' };
  }

  const missionEn = englishToSave(data.mission_statement_en, data.mission_statement);
  if (missionEn.length > MAX_ORG_MISSION_LENGTH) {
    return { field: 'mission_statement_en', error: 'mission_too_long' };
  }
  const missionFr = data.mission_statement_fr?.trim() ?? '';
  if (missionFr.length > MAX_ORG_MISSION_LENGTH) {
    return { field: 'mission_statement_fr', error: 'mission_too_long' };
  }

  if (data.governance_subtype?.trim() && !isGovernanceSubtype(data.governance_subtype)) {
    return { field: 'governance_subtype', error: 'invalid_governance' };
  }

  if (data.sector_id?.trim()) {
    const trimmed = data.sector_id.trim();
    // Ambiguous legacy residual is allowed through validation so builders can
    // persist null (NULL-only reassessment eligibility); other unknowns error.
    if (trimmed !== 'community-civic-infrastructure' && !isValidSector(trimmed)) {
      return { field: 'sector_id', error: 'invalid_sector' };
    }
  }

  if (data.language?.trim() && !VALID_ORG_LANGUAGES.has(data.language.trim())) {
    return { field: 'language', error: 'invalid_language' };
  }

  if (data.country?.trim() && !isCountryCode(data.country.trim())) {
    return { field: 'country', error: 'invalid_country' };
  }

  if (data.values_list?.length) {
    const normalized = normalizeOrgValuesList(data.values_list);
    if (!normalized || normalized.length !== data.values_list.length) {
      return { field: 'values_list', error: 'invalid_values' };
    }
    if (data.values_list.length > MAX_ORG_VALUES) {
      return { field: 'values_list', error: 'too_many_values' };
    }
  }

  return null;
}

export interface NormalizedOrgPayload {
  name: string;
  slug: string;
  description: string | null;
  description_en: string | null;
  description_fr: string | null;
  mission_statement: string | null;
  mission_statement_en: string | null;
  mission_statement_fr: string | null;
  website: string | null;
  location: string | null;
  municipality: string | null;
  province: string | null;
  country: string | null;
  lat: number | null;
  lng: number | null;
  geocode_accuracy_type: string | null;
  governance_subtype: GovernanceSubtype | null;
  governance_category: GovernanceCategory | null;
  governance_confidence: number | null;
  governance_reasoning: string | null;
  sector_id: string | null;
  is_sse: boolean;
  language: OrgLanguage | null;
  values: string | null;
  values_list: string[] | null;
  values_rated: { value: string; rank: number }[] | null;
  sse_rating: 'weak_yes' | 'no';
  sse_details: ReturnType<typeof buildAdminSseFields>['sse_details'];
}

function applyValuesFields(
  valuesList: string[] | null,
): Pick<NormalizedOrgPayload, 'values' | 'values_list' | 'values_rated'> {
  return {
    values_list: valuesList,
    values: valuesList?.join(', ') ?? null,
    values_rated: buildValuesRated(valuesList),
  };
}

function applyLocationFields(
  data: Pick<
    OrgFormInput,
    'location' | 'municipality' | 'province' | 'lat' | 'lng' | 'geocode_accuracy_type'
  >,
): Pick<
  NormalizedOrgPayload,
  'location' | 'municipality' | 'province' | 'lat' | 'lng' | 'geocode_accuracy_type'
> {
  const location = data.location?.trim() || null;
  const municipality = data.municipality?.trim() || null;
  const province = data.province?.trim() || null;
  const lat = typeof data.lat === 'number' && Number.isFinite(data.lat) ? data.lat : null;
  const lng = typeof data.lng === 'number' && Number.isFinite(data.lng) ? data.lng : null;
  const hasCoords = lat != null && lng != null;

  return {
    location,
    municipality,
    province,
    lat,
    lng,
    geocode_accuracy_type: hasCoords ? data.geocode_accuracy_type?.trim() || 'city' : null,
  };
}

export function buildOrgPayload(data: OrgFormInput): NormalizedOrgPayload {
  const name = data.name.trim();
  const slug = data.slug?.trim() || generateSlug(name);
  const valuesList = normalizeOrgValuesList(data.values_list);
  const isSse = data.is_sse ?? false;
  const sseFields = buildAdminSseFields(isSse);
  const governance = resolveGovernanceForSave({
    governance_subtype: data.governance_subtype,
    is_sse: isSse,
  });

  const descriptionEn = data.description_en?.trim() || data.description?.trim() || null;
  const descriptionFr = data.description_fr?.trim() || null;
  const missionEn = data.mission_statement_en?.trim() || data.mission_statement?.trim() || null;
  const missionFr = data.mission_statement_fr?.trim() || null;

  return {
    name,
    slug,
    description_en: descriptionEn,
    description_fr: descriptionFr,
    description: descriptionEn || descriptionFr,
    mission_statement_en: missionEn,
    mission_statement_fr: missionFr,
    mission_statement: missionEn || missionFr,
    website: data.website?.trim() || null,
    ...applyLocationFields(data),
    governance_subtype: governance.governance_subtype,
    governance_category: governance.governance_category,
    // Admin creates/edits don't carry model confidence/reasoning.
    governance_confidence: null,
    governance_reasoning: null,
    sector_id: persistableSectorId(data.sector_id),
    is_sse: isSse,
    language: normalizeOrgLanguage(data.language),
    country: data.country?.trim() || null,
    ...applyValuesFields(valuesList),
    ...sseFields,
  };
}

export function buildOrgUpdateFields(
  data: Partial<OrgFormInput>,
  options: {
    previousIsSse?: boolean | null;
    previousGovernanceSubtype?: string | null;
    // The English and French text already saved. When a save changes only one
    // language, the other one comes from here, so the combined field keeps
    // preferring English instead of being rebuilt from the French alone.
    previousDescriptionEn?: string | null;
    previousDescriptionFr?: string | null;
    previousMissionEn?: string | null;
    previousMissionFr?: string | null;
  } = {},
): Partial<NormalizedOrgPayload> {
  const updates: Partial<NormalizedOrgPayload> = {};

  if (data.name !== undefined) updates.name = data.name.trim();
  if (data.slug !== undefined) updates.slug = data.slug.trim();

  const descriptionTouched =
    data.description !== undefined ||
    data.description_en !== undefined ||
    data.description_fr !== undefined;
  if (descriptionTouched) {
    let descriptionEn: string | null | undefined;
    let descriptionFr: string | null | undefined;
    if (data.description_en !== undefined) {
      descriptionEn = data.description_en?.trim() || null;
    } else if (data.description !== undefined) {
      descriptionEn = data.description?.trim() || null;
    }
    if (data.description_fr !== undefined) {
      descriptionFr = data.description_fr?.trim() || null;
    }
    if (descriptionEn !== undefined) updates.description_en = descriptionEn;
    if (descriptionFr !== undefined) updates.description_fr = descriptionFr;
    // Fill in whichever language this save left out with the saved value.
    const finalDescriptionEn =
      descriptionEn !== undefined ? descriptionEn : options.previousDescriptionEn?.trim() || null;
    const finalDescriptionFr =
      descriptionFr !== undefined ? descriptionFr : options.previousDescriptionFr?.trim() || null;
    updates.description = finalDescriptionEn || finalDescriptionFr;
  }

  const missionTouched =
    data.mission_statement !== undefined ||
    data.mission_statement_en !== undefined ||
    data.mission_statement_fr !== undefined;
  if (missionTouched) {
    let missionEn: string | null | undefined;
    let missionFr: string | null | undefined;
    if (data.mission_statement_en !== undefined) {
      missionEn = data.mission_statement_en?.trim() || null;
    } else if (data.mission_statement !== undefined) {
      missionEn = data.mission_statement?.trim() || null;
    }
    if (data.mission_statement_fr !== undefined) {
      missionFr = data.mission_statement_fr?.trim() || null;
    }
    if (missionEn !== undefined) updates.mission_statement_en = missionEn;
    if (missionFr !== undefined) updates.mission_statement_fr = missionFr;
    const finalMissionEn =
      missionEn !== undefined ? missionEn : options.previousMissionEn?.trim() || null;
    const finalMissionFr =
      missionFr !== undefined ? missionFr : options.previousMissionFr?.trim() || null;
    updates.mission_statement = finalMissionEn || finalMissionFr;
  }
  if (data.website !== undefined) updates.website = data.website?.trim() || null;

  const locationTouched =
    data.location !== undefined ||
    data.municipality !== undefined ||
    data.province !== undefined ||
    data.lat !== undefined ||
    data.lng !== undefined ||
    data.geocode_accuracy_type !== undefined;
  if (locationTouched) {
    Object.assign(updates, applyLocationFields(data));
  }

  if (data.sector_id !== undefined) updates.sector_id = persistableSectorId(data.sector_id);
  if (data.values_list !== undefined) {
    const valuesList = normalizeOrgValuesList(data.values_list);
    Object.assign(updates, applyValuesFields(valuesList));
  }
  if (data.language !== undefined) updates.language = normalizeOrgLanguage(data.language);
  if (data.country !== undefined) updates.country = data.country?.trim() || null;

  let nextIsSse: boolean | undefined;
  if (data.is_sse !== undefined) {
    const isSse = Boolean(data.is_sse);
    nextIsSse = isSse;
    updates.is_sse = isSse;
    if (isSse !== options.previousIsSse) {
      Object.assign(updates, buildAdminSseFields(isSse));
    }
  }

  // Write governance when the form sent a subtype, or when the SSE gate changes:
  // false → force EXCLUDED; true ← false with no subtype → clear EXCLUDED so a
  // partial promotion cannot leave EXCLUDED_NON_SSE on an SSE-yes row. Do not
  // wipe an existing subtype just because is_sse stayed true and governance
  // was omitted from a partial update.
  const effectiveIsSse = nextIsSse ?? options.previousIsSse ?? false;
  const sseGateChanged =
    nextIsSse !== undefined && Boolean(nextIsSse) !== Boolean(options.previousIsSse);
  if (data.governance_subtype !== undefined || nextIsSse === false || sseGateChanged) {
    const governance = resolveGovernanceForSave({
      governance_subtype: data.governance_subtype,
      is_sse: effectiveIsSse,
    });
    updates.governance_subtype = governance.governance_subtype;
    updates.governance_category = governance.governance_category;
    const previousSubtype = options.previousGovernanceSubtype ?? null;
    if (governance.governance_subtype !== previousSubtype) {
      // Drop model metadata that described the previous subtype.
      updates.governance_confidence = null;
      updates.governance_reasoning = null;
    }
  }

  return updates;
}
