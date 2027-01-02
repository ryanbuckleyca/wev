import { describe, expect, it, vi } from 'vitest';
import enMessages from '@/messages/en.json';
import { buildActiveFilterChips, type ActiveFilterChipInputs } from './build-active-filter-chips';

function createInput(overrides: Partial<ActiveFilterChipInputs> = {}): ActiveFilterChipInputs {
  return {
    postedWithin: '2-weeks',
    showNonSse: false,
    showJobsWithoutSalary: false,
    orgBase: 'all',
    searchQuery: '',
    selectedWorkTypes: [],
    selectedProvinces: [],
    selectedMunicipalities: [],
    selectedOrganizations: [],
    selectedGovernanceCategories: [],
    selectedSectors: [],
    selectedEmploymentTypes: [],
    selectedSources: [],
    selectedLanguages: [],
    governanceCategoryLabel: (category) => category,
    sectorLabel: (sector) => sector,
    onPostedWithinChange: vi.fn(),
    onShowNonSseChange: vi.fn(),
    onShowJobsWithoutSalaryChange: vi.fn(),
    onOrgBaseChange: vi.fn(),
    onSearchChange: vi.fn(),
    onWorkTypesChange: vi.fn(),
    onProvincesChange: vi.fn(),
    onMunicipalitiesChange: vi.fn(),
    onOrganizationsChange: vi.fn(),
    onGovernanceCategoriesChange: vi.fn(),
    onSectorsChange: vi.fn(),
    onEmploymentTypesChange: vi.fn(),
    onSourcesChange: vi.fn(),
    onLanguagesChange: vi.fn(),
    ...overrides,
  };
}

const t = (key: string) => {
  const parts = key.split('.');
  let value: unknown = enMessages;
  for (const part of parts) {
    if (value && typeof value === 'object' && part in value) {
      value = (value as Record<string, unknown>)[part];
    } else {
      return key;
    }
  }
  return typeof value === 'string' ? value : key;
};

describe('buildActiveFilterChips', () => {
  it.each([
    ['canadian', 'Canadian only'],
    ['foreign', 'Foreign only'],
  ] as const)('adds a removable chip for %s organizations', (orgBase, label) => {
    const input = createInput({ orgBase });
    const chips = buildActiveFilterChips(input, t);
    expect(chips.map((chip) => chip.label)).toEqual([label]);
    chips[0].onRemove?.();
    expect(input.onOrgBaseChange).toHaveBeenCalledWith('all');
  });

  it('builds chips in stable order with remove handlers', () => {
    const input = createInput({
      postedWithin: '1-week',
      showNonSse: true,
      showJobsWithoutSalary: true,
      searchQuery: 'climate policy',
      selectedWorkTypes: ['remote'],
      selectedProvinces: ['Ontario'],
      selectedEmploymentTypes: ['Full-time'],
      selectedLanguages: ['en'],
    });

    const chips = buildActiveFilterChips(input, t);

    expect(chips.map((chip) => chip.id)).toEqual([
      'posted-within',
      'nonSse',
      'salary',
      'search',
      'work-type-remote',
      'province-Ontario',
      'employment-type-Full-time',
      'language-en',
    ]);

    chips.find((chip) => chip.id === 'posted-within')?.onRemove?.();
    expect(input.onPostedWithinChange).toHaveBeenCalledWith('2-weeks');

    chips.find((chip) => chip.id === 'search')?.onRemove?.();
    expect(input.onSearchChange).toHaveBeenCalledWith('');

    chips.find((chip) => chip.id === 'work-type-remote')?.onRemove?.();
    expect(input.onWorkTypesChange).toHaveBeenCalledWith([]);
  });

  it('does not chip the 2-weeks posted baseline', () => {
    const chips = buildActiveFilterChips(createInput({ postedWithin: '2-weeks' }), t);
    expect(chips.find((chip) => chip.id === 'posted-within')).toBeUndefined();
  });

  it('chips postedWithin=any and removes back to 2-weeks', () => {
    const input = createInput({ postedWithin: 'any' });
    const chips = buildActiveFilterChips(input, t);
    const postedChip = chips.find((chip) => chip.id === 'posted-within');

    expect(postedChip).toBeDefined();
    postedChip?.onRemove?.();
    expect(input.onPostedWithinChange).toHaveBeenCalledWith('2-weeks');
  });

  it('uses full search query in chip title when label is truncated', () => {
    const longQuery = 'a'.repeat(30);
    const input = createInput({ searchQuery: longQuery });
    const chips = buildActiveFilterChips(input, t);
    const searchChip = chips.find((chip) => chip.id === 'search');

    expect(searchChip?.label).toContain('…');
    expect(searchChip?.title).toContain(longQuery);
  });

  it('uses employment type labels verbatim', () => {
    const input = createInput({
      selectedEmploymentTypes: ['Contract'],
    });

    const chips = buildActiveFilterChips(input, t);
    const employmentChip = chips.find((chip) => chip.id === 'employment-type-Contract');

    expect(employmentChip?.label).toBe('Contract');
    expect(employmentChip?.title).toBe('Contract');
  });

  it('chips governance category and sector with labeled remove handlers', () => {
    const input = createInput({
      selectedGovernanceCategories: ['GOV_4'],
      selectedSectors: ['education'],
      governanceCategoryLabel: (category) =>
        category === 'GOV_4' ? 'Participatory Non-Profits & Social Enterprises' : category,
      sectorLabel: (sector) => (sector === 'education' ? 'Education' : sector),
    });

    const chips = buildActiveFilterChips(input, t);
    expect(chips.map((chip) => chip.id)).toEqual(
      expect.arrayContaining(['governance-GOV_4', 'sector-education']),
    );

    const governanceChip = chips.find((chip) => chip.id === 'governance-GOV_4');
    expect(governanceChip?.title).toBe('Participatory Non-Profits & Social Enterprises');
    governanceChip?.onRemove?.();
    expect(input.onGovernanceCategoriesChange).toHaveBeenCalledWith([]);

    chips.find((chip) => chip.id === 'sector-education')?.onRemove?.();
    expect(input.onSectorsChange).toHaveBeenCalledWith([]);
  });
});
