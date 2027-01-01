// Letters NFKD leaves whole, which would otherwise be dropped ("cœur" → "cur").
// Same list as `_LETTERS` in `wev-scraper/utils/slug.py`.
const LETTERS: Record<string, string> = {
  œ: 'oe',
  Œ: 'OE',
  æ: 'ae',
  Æ: 'AE',
  ß: 'ss',
  ø: 'o',
  Ø: 'O',
  ł: 'l',
  Ł: 'L',
  đ: 'd',
  Đ: 'D',
  ƚ: 'l',
  Ƚ: 'L',
  ȼ: 'c',
  Ȼ: 'C',
  ⱦ: 't',
  Ⱦ: 'T',
  ⱥ: 'a',
  Ⱥ: 'A',
  '–': '-',
  '—': '-',
  '‐': '-',
  '‑': '-',
};

/**
 * Generates a URL-safe slug from an organization name.
 *
 * Mirrors the Python `generate_slug` logic exactly:
 * - spell out letters such as œ -> oe
 * - NFKD normalize (handles accents like é -> e)
 * - strip non-ASCII
 * - lowercase
 * - remove characters other than a-z, 0-9, and space
 * - replace spaces with hyphens
 * - collapse multiple hyphens
 * - strip leading/trailing hyphens
 */
export function generateSlug(name: string): string {
  return Array.from(name, (letter) => LETTERS[letter] ?? letter)
    .join('')
    .normalize('NFKD')
    .replace(/[^\x00-\x7F]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9 \-]/g, '')
    .replace(/\s+/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-+|-+$/g, '');
}
