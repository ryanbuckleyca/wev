/**
 * What a job asks of a person in languages.
 *
 * `language_needed` (a generated database column, see
 * supabase/migrations/20261217130000_jobs_language_needed.sql) is what the
 * job board filters on: 'en' (English only), 'fr' (French only) or
 * 'bilingual'. `language` is the language the posting is written in, and
 * `language_required` lists what the posting itself states, with its words.
 */

export interface LanguageRequirement {
  language: string;
  level: 'required' | 'asset';
  quote: string;
}

interface JobLanguageFields {
  language?: string | null;
  language_needed?: string | null;
}

/** The language(s) needed for the job; falls back to the written language if the column is empty. */
export function jobNeededLanguage(job: JobLanguageFields): string | null {
  return job.language_needed ?? job.language ?? null;
}

/** The posting's own words, split into required and asset, each quote once. */
export function requirementQuotes(requirements?: LanguageRequirement[] | null): {
  required: string[];
  asset: string[];
} {
  const required = new Set<string>();
  const asset = new Set<string>();
  for (const item of requirements ?? []) {
    if (!item?.quote) continue;
    (item.level === 'required' ? required : asset).add(item.quote);
  }
  // A quote that states a requirement is not repeated as an asset.
  for (const quote of required) asset.delete(quote);
  return { required: [...required], asset: [...asset] };
}

/** Pill tooltips are rendered as HTML; quotes are the posting's own words. */
export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

type Translate = (key: string, values?: Record<string, string>) => string;

function quoteList(quotes: string[]): string {
  return quotes.map((quote) => `«${escapeHtml(quote)}»`).join('; ');
}

/**
 * The language pill's tooltip on a job: what the job needs, then why. "Why"
 * is the posting's own words when it states a requirement; otherwise the
 * language it is written in, which decided what it needs. Returns HTML.
 */
export function describeJobLanguage(
  input: {
    needed: string;
    neededLabel: string;
    postingLanguage?: string | null;
    requirements?: LanguageRequirement[] | null;
  },
  t: Translate,
): string {
  const lines = [t('filters.language.tooltip.needed', { lang: input.neededLabel })];
  const { required, asset } = requirementQuotes(input.requirements);
  // Only English and French requirements decide English only / French only / bilingual.
  const decidingQuote = (input.requirements ?? []).some(
    (item) => item?.level === 'required' && (item.language === 'en' || item.language === 'fr'),
  );
  if (required.length > 0) {
    lines.push(t('filters.language.tooltip.asks', { quotes: quoteList(required) }));
  } else if (Array.isArray(input.requirements)) {
    // Read, and nothing required: the written language decided.
    lines.push(t('filters.language.tooltip.notStated'));
  }
  const written = input.postingLanguage;
  if (written && (!decidingQuote || written !== input.needed)) {
    lines.push(
      t('filters.language.tooltip.written', {
        lang: t(`filters.language.written.${written}`),
      }),
    );
  }
  if (asset.length > 0) {
    lines.push(t('filters.language.tooltip.asset', { quotes: quoteList(asset) }));
  }
  return lines.join(' ');
}
