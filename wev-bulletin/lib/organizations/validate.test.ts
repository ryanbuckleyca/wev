import { describe, it, expect } from 'vitest';
import {
  normalizeOrgValuesList,
  validateOrgInput,
  buildOrgPayload,
  buildOrgUpdateFields,
} from './validate';
import { MAX_ORG_DESCRIPTION_LENGTH, MAX_ORG_MISSION_LENGTH } from './constants';

describe('normalizeOrgValuesList', () => {
  it('dedupes values', () => {
    expect(normalizeOrgValuesList(['Help Society', 'Help Society'])).toEqual(['Help Society']);
  });
});

describe('validateOrgInput', () => {
  it('accepts a minimal valid org', () => {
    expect(
      validateOrgInput({
        name: 'Example Co-op',
        slug: 'example-coop',
        is_sse: true,
        governance_subtype: 'GOV_1_1_WORKER_COOP',
      }),
    ).toBeNull();
  });

  it('rejects an invalid governance subtype', () => {
    expect(
      validateOrgInput({
        name: 'Example Co-op',
        slug: 'example-coop',
        governance_subtype: 'NOT_A_CODE',
      }),
    ).toEqual({ field: 'governance_subtype', error: 'invalid_governance' });
  });

  it('checks the old description length when the English one is blank', () => {
    // buildOrgPayload saves the old field when English is blank, so the
    // length check has to look at the same value.
    expect(
      validateOrgInput({
        name: 'Example Co-op',
        slug: 'example-coop',
        description_en: '   ',
        description: 'x'.repeat(MAX_ORG_DESCRIPTION_LENGTH + 1),
      }),
    ).toEqual({ field: 'description_en', error: 'description_too_long' });
  });

  it('checks the old mission length when the English one is blank', () => {
    expect(
      validateOrgInput({
        name: 'Example Co-op',
        slug: 'example-coop',
        mission_statement_en: '',
        mission_statement: 'x'.repeat(MAX_ORG_MISSION_LENGTH + 1),
      }),
    ).toEqual({ field: 'mission_statement_en', error: 'mission_too_long' });
  });

  it('on update, ignores an old field that will not be saved', () => {
    // An update with an English value (even blank) never saves the old field.
    const update = { isUpdate: true, requireName: false, requireSlug: false };
    expect(
      validateOrgInput(
        { description_en: '', description: 'x'.repeat(MAX_ORG_DESCRIPTION_LENGTH + 1) },
        update,
      ),
    ).toBeNull();
    expect(
      validateOrgInput(
        { mission_statement_en: '', mission_statement: 'x'.repeat(MAX_ORG_MISSION_LENGTH + 1) },
        update,
      ),
    ).toBeNull();
    // With no English value sent, the old field is saved, so it is checked.
    expect(
      validateOrgInput({ description: 'x'.repeat(MAX_ORG_DESCRIPTION_LENGTH + 1) }, update),
    ).toEqual({ field: 'description_en', error: 'description_too_long' });
  });
});

describe('country', () => {
  it('accepts a country code, and rejects anything else', () => {
    expect(validateOrgInput({ name: 'Org', country: 'US' })).toBeNull();
    expect(validateOrgInput({ name: 'Org', country: '' })).toBeNull();
    expect(validateOrgInput({ name: 'Org', country: 'Canada' })).toEqual({
      field: 'country',
      error: 'invalid_country',
    });
  });

  it('leaves the saved country alone unless the update sends one', () => {
    expect(buildOrgUpdateFields({ name: 'Org' })).not.toHaveProperty('country');
    expect(buildOrgUpdateFields({ country: 'US' }).country).toBe('US');
    expect(buildOrgUpdateFields({ country: null }).country).toBeNull();
  });
});

describe('buildOrgPayload', () => {
  it('leaves ambiguous community-civic unclassified instead of remapping', () => {
    const payload = buildOrgPayload({
      name: 'Legacy Civic Org',
      slug: 'legacy-civic-org',
      sector_id: 'community-civic-infrastructure',
    });
    expect(payload.sector_id).toBeNull();

    const updated = buildOrgUpdateFields({
      sector_id: 'community-civic-infrastructure',
    });
    expect(updated.sector_id).toBeNull();
  });

  it('stores city autocomplete fields with city accuracy', () => {
    const payload = buildOrgPayload({
      name: 'Co-op Example',
      slug: 'co-op-example',
      location: 'Montreal, QC',
      municipality: 'Montreal',
      province: 'QC',
      lat: 45.5,
      lng: -73.6,
    });

    expect(payload).toMatchObject({
      location: 'Montreal, QC',
      municipality: 'Montreal',
      province: 'QC',
      lat: 45.5,
      lng: -73.6,
      geocode_accuracy_type: 'city',
    });
  });

  it('persists governance without a legacy type field', () => {
    const payload = buildOrgPayload({
      name: 'Example Co-op',
      slug: 'example-coop',
      is_sse: true,
      governance_subtype: 'GOV_1_1_WORKER_COOP',
    });
    expect(payload).not.toHaveProperty('type');
    expect(payload.governance_subtype).toBe('GOV_1_1_WORKER_COOP');
    expect(payload.governance_category).toBe('GOV_1');
    expect(payload.is_sse).toBe(true);
  });
});

describe('buildOrgUpdateFields', () => {
  it('rewrites sse fields only when is_sse changes', () => {
    expect(buildOrgUpdateFields({ is_sse: true }, { previousIsSse: true })).toEqual({
      is_sse: true,
    });

    const changed = buildOrgUpdateFields(
      { is_sse: false },
      { previousIsSse: true, previousGovernanceSubtype: 'GOV_1_1_WORKER_COOP' },
    );
    expect(changed.sse_rating).toBe('no');
    expect(changed.sse_details).toMatchObject({ flags: ['admin_override'] });
    expect(changed.governance_subtype).toBe('EXCLUDED_NON_SSE');
    expect(changed.governance_category).toBe('EXCLUDED');
    expect(changed.governance_confidence).toBeNull();
    expect(changed.governance_reasoning).toBeNull();
  });

  it('clears EXCLUDED governance on partial SSE promotion without a new subtype', () => {
    const changed = buildOrgUpdateFields(
      { is_sse: true },
      {
        previousIsSse: false,
        previousGovernanceSubtype: 'EXCLUDED_NON_SSE',
      },
    );
    expect(changed.is_sse).toBe(true);
    expect(changed.governance_subtype).toBeNull();
    expect(changed.governance_category).toBeNull();
    expect(changed.governance_confidence).toBeNull();
    expect(changed.governance_reasoning).toBeNull();
  });

  it('clears stale confidence/reasoning when the subtype changes', () => {
    const changed = buildOrgUpdateFields(
      { governance_subtype: 'GOV_4_1_MEMBER_NPO' },
      {
        previousIsSse: true,
        previousGovernanceSubtype: 'EXCLUDED_NON_SSE',
      },
    );
    expect(changed.governance_subtype).toBe('GOV_4_1_MEMBER_NPO');
    expect(changed.governance_category).toBe('GOV_4');
    expect(changed.governance_confidence).toBeNull();
    expect(changed.governance_reasoning).toBeNull();
  });

  it('does not touch governance on a partial update that leaves SSE unchanged', () => {
    const changed = buildOrgUpdateFields(
      { sector_id: 'housing' },
      {
        previousIsSse: true,
        previousGovernanceSubtype: 'EXCLUDED_NON_SSE',
      },
    );
    expect(changed).not.toHaveProperty('governance_subtype');
    expect(changed).not.toHaveProperty('governance_confidence');
  });

  it('forces EXCLUDED governance when SSE is turned off', () => {
    const changed = buildOrgUpdateFields(
      { is_sse: false },
      { previousIsSse: true, previousGovernanceSubtype: 'GOV_4_1_MEMBER_NPO' },
    );
    expect(changed.is_sse).toBe(false);
    expect(changed.sse_rating).toBe('no');
    expect(changed.governance_subtype).toBe('EXCLUDED_NON_SSE');
  });

  it('clears EXCLUDED when promoting back to SSE without a subtype', () => {
    const changed = buildOrgUpdateFields(
      { is_sse: true },
      { previousIsSse: false, previousGovernanceSubtype: 'EXCLUDED_NON_SSE' },
    );
    expect(changed.is_sse).toBe(true);
    expect(changed.governance_subtype).toBeNull();
  });

  it('clears geo fields when location is cleared', () => {
    expect(
      buildOrgUpdateFields({
        location: null,
        municipality: null,
        province: null,
        lat: null,
        lng: null,
      }),
    ).toEqual({
      location: null,
      municipality: null,
      province: null,
      lat: null,
      lng: null,
      geocode_accuracy_type: null,
    });
  });

  it('keeps the saved English text when only the French text changes', () => {
    const changed = buildOrgUpdateFields(
      { description_fr: 'Nouvelle description', mission_statement_fr: 'Nouvelle mission' },
      {
        previousDescriptionEn: 'English description',
        previousDescriptionFr: 'Ancienne description',
        previousMissionEn: 'English mission',
        previousMissionFr: 'Ancienne mission',
      },
    );
    expect(changed).toEqual({
      description_fr: 'Nouvelle description',
      description: 'English description',
      mission_statement_fr: 'Nouvelle mission',
      mission_statement: 'English mission',
    });
  });

  it('falls back to the saved French text when English is cleared', () => {
    const changed = buildOrgUpdateFields(
      { description_en: '' },
      { previousDescriptionEn: 'Old English', previousDescriptionFr: 'Texte français' },
    );
    expect(changed.description_en).toBeNull();
    expect(changed.description).toBe('Texte français');
  });
});
