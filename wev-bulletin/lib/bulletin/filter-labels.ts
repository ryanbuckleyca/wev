type TranslateFn = (key: string) => string;

export function labelize(label: string): string {
  const s = label.replace(/_/g, ' ').trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : label;
}

export const JOB_LANGUAGE_VALUES = ['en', 'fr', 'bilingual'] as const;

export function getWorkTypeLabel(workType: string, t: TranslateFn): string {
  if (workType === 'remote') return t('filters.workType.remote');
  if (workType === 'hybrid') return t('filters.workType.hybrid');
  if (workType === 'office') return t('filters.workType.office');
  return workType.charAt(0).toUpperCase() + workType.slice(1);
}

/** An employer's public language: plain names, not job requirements. */
export function getOrganizationLanguageLabel(lang: string, t: TranslateFn): string {
  if (lang === 'en') return t('filters.language.en');
  if (lang === 'fr') return t('filters.language.fr');
  if (lang === 'bilingual') return t('filters.language.bilingual');
  return lang;
}

export function getJobLanguageLabel(lang: string, t: TranslateFn): string {
  // A job's language is what it needs: English only, French only, or both.
  if (lang === 'en') return t('filters.language.only.en');
  if (lang === 'fr') return t('filters.language.only.fr');
  if (lang === 'bilingual') return t('filters.language.bilingual');
  return lang;
}

/** Language filter options scoped to languages present in facet data (or all known values). */
export function buildJobLanguageOptions(
  facetLanguages: string[],
  t: TranslateFn,
): { value: string; label: string }[] {
  const visible =
    facetLanguages.length > 0
      ? JOB_LANGUAGE_VALUES.filter((lang) => facetLanguages.includes(lang))
      : [...JOB_LANGUAGE_VALUES];

  return visible.map((value) => ({
    value,
    label: getJobLanguageLabel(value, t),
  }));
}
