/** Where an organization is based: organizations.country, a two-letter code. */

export const HOME_COUNTRY = 'CA';

/** Every ISO 3166-1 code. Names come from the browser, in the page's language. */
export const COUNTRY_CODES: readonly string[] = (
  'AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM ' +
  'BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX ' +
  'CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG ' +
  'GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR ' +
  'IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV ' +
  'LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE ' +
  'NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO ' +
  'RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF ' +
  'TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF ' +
  'WS YE YT ZA ZM ZW'
).split(' ');

/** The "Organizations" filter: everyone, those based in Canada, or those based elsewhere. */
export const ORG_BASES = ['all', 'canadian', 'foreign'] as const;
export type OrgBase = (typeof ORG_BASES)[number];

export function parseOrgBase(raw: string | null): OrgBase {
  return ORG_BASES.find((base) => base === raw) ?? 'all';
}

const CANADIAN_PROVINCES = new Set('AB BC MB NB NL NS NT NU ON PE QC SK YT'.split(' '));

/** An organization abroad keeps its state in `province`; the filters list only Canadian ones. */
export function isCanadianProvince(value: string): boolean {
  return CANADIAN_PROVINCES.has(value);
}

const VALID_COUNTRY_CODES = new Set(COUNTRY_CODES);

export function isCountryCode(value: string): boolean {
  return VALID_COUNTRY_CODES.has(value);
}

/** False when no country is set: that means nobody checked, not "foreign". */
export function isForeignCountry(country: string | null | undefined): boolean {
  return Boolean(country) && country !== HOME_COUNTRY;
}
