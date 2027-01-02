import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ORG_ADMIN_FORM_COLUMNS } from './constants';
import { useOrgAdminFormState } from './use-org-admin-form-state';

describe('useOrgAdminFormState', () => {
  // A field that is saved but not loaded starts blank, so any edit erases it.
  it('only saves fields the edit page loads', () => {
    const { result } = renderHook(() => useOrgAdminFormState());
    expect(ORG_ADMIN_FORM_COLUMNS.split(', ')).toEqual(
      expect.arrayContaining(Object.keys(result.current.buildFormInput())),
    );
  });

  it('keeps the saved country when something else is edited', () => {
    const { result } = renderHook(() =>
      useOrgAdminFormState({ id: 1, name: 'Org', country: 'US' }),
    );
    expect(result.current.buildFormInput().country).toBe('US');
  });
});
