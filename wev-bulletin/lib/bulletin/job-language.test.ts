import { describe, expect, it } from 'vitest';
import en from '@/messages/en.json';
import {
  describeJobLanguage,
  escapeHtml,
  jobNeededLanguage,
  requirementQuotes,
  type LanguageRequirement,
} from './job-language';

/** A small stand-in for next-intl's t(), reading the real English messages. */
function t(key: string, values: Record<string, string> = {}): string {
  let text: unknown = en;
  for (const part of key.split('.')) text = (text as Record<string, unknown>)[part];
  if (typeof text !== 'string') throw new Error(`missing message ${key}`);
  return text.replace(/\{(\w+)\}/g, (_, name: string) => values[name] ?? `{${name}}`);
}

const required = (language: string, quote: string): LanguageRequirement => ({
  language,
  level: 'required',
  quote,
});
const asset = (language: string, quote: string): LanguageRequirement => ({
  language,
  level: 'asset',
  quote,
});

describe('jobNeededLanguage', () => {
  it('uses the generated column', () => {
    expect(jobNeededLanguage({ language: 'fr', language_needed: 'bilingual' })).toBe('bilingual');
  });

  it('falls back to the written language before the column exists', () => {
    expect(jobNeededLanguage({ language: 'fr' })).toBe('fr');
    expect(jobNeededLanguage({})).toBeNull();
  });
});

describe('requirementQuotes', () => {
  it('splits required from asset and lists a shared quote once', () => {
    const quote = 'Bilingue (français requis, anglais un atout)';
    expect(
      requirementQuotes([required('fr', quote), asset('en', quote), asset('es', 'Spanish a plus')]),
    ).toEqual({ required: [quote], asset: ['Spanish a plus'] });
  });

  it('handles nothing read', () => {
    expect(requirementQuotes(null)).toEqual({ required: [], asset: [] });
  });
});

describe('describeJobLanguage', () => {
  it('quotes what an English posting asks for', () => {
    const text = describeJobLanguage(
      {
        needed: 'bilingual',
        neededLabel: 'Bilingual',
        postingLanguage: 'en',
        requirements: [required('fr', 'Fluency in French is required')],
      },
      t,
    );
    expect(text).toContain('Language needed: Bilingual.');
    expect(text).toContain('«Fluency in French is required»');
    expect(text).toContain('written in English');
  });

  it('says when the posting states nothing, and what it is written in', () => {
    const text = describeJobLanguage(
      { needed: 'fr', neededLabel: 'French only', postingLanguage: 'fr', requirements: [] },
      t,
    );
    expect(text).toContain('states no language requirement');
    expect(text).toContain('written in French');
  });

  it('does not claim nothing was stated before the posting is read', () => {
    const text = describeJobLanguage(
      { needed: 'fr', neededLabel: 'French only', postingLanguage: 'fr', requirements: null },
      t,
    );
    expect(text).not.toContain('states no language requirement');
    expect(text).toContain('written in French');
  });

  it('lists an asset without making it needed', () => {
    const text = describeJobLanguage(
      {
        needed: 'fr',
        neededLabel: 'French only',
        postingLanguage: 'fr',
        requirements: [required('fr', 'Français requis'), asset('en', 'Anglais, un atout')],
      },
      t,
    );
    expect(text).toContain('Language needed: French only.');
    expect(text).toContain('An asset: «Anglais, un atout».');
    expect(text).not.toContain('written in');
  });

  it('still says the written language decided when only another language is required', () => {
    const text = describeJobLanguage(
      {
        needed: 'fr',
        neededLabel: 'French only',
        postingLanguage: 'fr',
        requirements: [required('es', 'Espagnol requis')],
      },
      t,
    );
    expect(text).toContain('«Espagnol requis»');
    expect(text).toContain('written in French');
  });

  it('escapes the posting’s words, since the tooltip is HTML', () => {
    const text = describeJobLanguage(
      {
        needed: 'en',
        neededLabel: 'English only',
        postingLanguage: 'en',
        requirements: [required('en', '<img src=x onerror=alert(1)>')],
      },
      t,
    );
    expect(text).not.toContain('<img');
    expect(text).toContain(escapeHtml('<img src=x onerror=alert(1)>'));
  });
});
