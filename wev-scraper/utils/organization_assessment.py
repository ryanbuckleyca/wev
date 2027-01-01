"""Single grounded LLM call for organization assessment.

Replaces OrganizationIdentifier + OrganizationSSEClassifier with one call that:
- Identifies the org (canonical name, slug, website, description, governance)
- Extracts mission statement
- Attaches organization-published values (utils.org_values; optional Knowdell glue)
- Produces SSE rating

Requirements: 4.1, 4.2, 4.4, 4.5, 5.1, 5.2, 5.3
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, List, TypedDict
from urllib.parse import urlparse

from llm.base import LLMProviderError
from llm.factory import get_sse_provider
from llm.tavily_grounding import entity_require_terms
from utils.base_grounded_classifier import BaseGroundedClassifier, SSEClassificationError
from utils.governance_taxonomy import (
    EXCLUDED_CATEGORY,
    EXCLUDED_SUBTYPE,
    GOVERNANCE_TAXONOMY_VERSION,
    format_governance_taxonomy_prompt,
    normalize_category,
    normalize_operational_tags,
    normalize_subtype,
    resolve_governance,
)
from utils.job_values_prompts import get_taxonomy, get_work_values_set
from utils.location_parser import is_province_like_municipality, parse_address_with_geocodio
from utils.organization_cache import (
    clean_organization_display_name,
    evidence_domain,
    extract_domain,
    make_cache_key,
    split_official_initials,
)
from utils.organization_language import (
    VALID_ORG_LANGUAGES,
    _detect_text_language,
    classify_org_language,
)
from utils.sector_prompts import (
    get_formatted_sector_taxonomy,
    sector_id_from_model_answer,
)
from utils.slug import generate_slug, nfkd_to_ascii, spell_out_letters
from utils.sse_prompts import (
    JSON_INSTRUCTIONS,
    LENGTH_LIMITED_FIELD_RULES,
    ORG_EVALUATION_CRITERIA,
    ORG_RATING_GUIDELINES,
    ORG_TYPE_RULES_RECAP,
    SSE_PRINCIPLES,
)

logger = logging.getLogger(__name__)

_DISTRICT_INDICATORS = [
    # French directions (with/without hyphen)
    'centre-', 'nord', 'sud', 'est', 'ouest',
    '-nord', '-sud', '-est', '-ouest',
    # English directions
    'north', 'south', 'east', 'west', 'downtown', 'uptown',
    # Saint/Ste- prefixes (French + English forms)
    'saint-', 'ste-', 'st-',
    'saint ', 'ste ', 'st ',
    # --- Montréal boroughs / common neighborhoods (expanded) ---
    'rosemont', 'plateau', 'verdun', 'villeray', 'hochelaga',
    'petite-patrie', 'ahuntsic', 'cartierville',
    'saint-leonard', 'st-leonard', 'saint-léonard',
    'mile-end', 'mile end', 'outremont', 'cote-des-neiges',
    'côte-des-neiges', 'ndg', 'notre-dame-de-grace',
    'pointe-aux-trembles', 'riviere-des-prairies',
    'rivière-des-prairies', 'lasalle', 'pierrefonds',
    'roxboro', 'dollard', 'dorval', 'pointe-claire',
    'kirkland', 'beaconsfield', 'senneville', 'montreal-est',
    'montreal-nord', 'st-laurent', 'saint-laurent',
    'ahuntsic', 'cartierville',
    # --- Québec city / other QC cities known boroughs ---
    'sainte-foy', 'st-foy', 'sillery', 'charlesbourg',
    'beauport', 'vanier', 'limoilou',
    'lachine', 'lasalle', 'dorval',
    # --- Toronto districts (expanded) ---
    'scarborough', 'etobicoke', 'north york', 'east york',
    'york', 'danforth', 'high-park', 'parkdale',
    'liberty village', 'riverdale', 'leslieville',
    'cabbagetown', 'regent park', 'st-jamestown',
    'kensington-market', 'annex', 'yonge-eglinton',
    # --- Ottawa / Gatineau ---
    'hull', 'aylmer', 'gatineau', 'nepean', 'kanata',
    'orleans', 'barrhaven', 'bells corners',
    # --- Vancouver / BC lower mainland ---
    'burnaby', 'surrey', 'richmond', 'coquitlam',
    'new westminster', 'north vancouver', 'west vancouver',
    'east van', 'strathcona', 'mount pleasant',
    'commercial drive', 'kerrisdale', 'shaughnessy',
    # --- Calgary / Edmonton ---
    'beltline', 'kensington', 'inglewood', 'marda loop',
    'whyte ave', 'old strathcona',
    # --- Halifax ---
    'dartmouth', 'bedford', 'sackville', 'spryfield',
    # --- Winnipeg ---
    'saint boniface', 'st-boniface', 'transcona',
    'st-vital', 'fort garry', 'river heights',
    # --- Hamilton ---
    'dundurn', 'westdale', 'mcmaster', 'stoney creek',
    'ancaster', 'burlington',
]

# Compile pattern with word boundaries (allowing standard word chars or hyphens)
DISTRICT_INDICATORS_PATTERN = re.compile(
    r'(?:^|\s|\b)(' + '|'.join(re.escape(i) for i in _DISTRICT_INDICATORS) + r')(?=$|\s|\b)'
)

# Boroughs / inner suburbs that org websites and search results describe by the
# parent city. The location check also accepts the parent city's name.
_MUNICIPALITY_PARENT_CITY: dict[str, str] = {
    "york": "toronto",
    "north york": "toronto",
    "east york": "toronto",
    "etobicoke": "toronto",
    "scarborough": "toronto",
    "saint leonard": "montreal",
    "montreal nord": "montreal",
    "saint laurent": "montreal",
    "lasalle": "montreal",
    "verdun": "montreal",
    "lachine": "montreal",
    "anjou": "montreal",
    "outremont": "montreal",
    "lemoyne": "longueuil",
    "saint hubert": "longueuil",
    "greenfield park": "longueuil",
    "burnaby": "vancouver",
    "north vancouver": "vancouver",
    "west vancouver": "vancouver",
    "esquimalt": "victoria",
    "saanich": "victoria",
    "oak bay": "victoria",
}


def _parent_city_terms(municipality: str | None) -> tuple[str, ...]:
    key = re.sub(r"[\s\-]+", " ", nfkd_to_ascii(municipality or "").lower()).strip()
    parent = _MUNICIPALITY_PARENT_CITY.get(key)
    return (parent,) if parent else ()


# Hard length limits for stored LLM fields. Keep in sync with
# wev-bulletin/lib/organizations/constants.ts (description/mission).
# Prompt asks the model to paraphrase within the limit. If it overshoots,
# assess() truncates with _smart_truncate (sentence-aware).
_ORG_DESCRIPTION_MAX_CHARS = 500
_ORG_MISSION_MAX_CHARS = 500
_ORG_VALUES_RAW_MAX_CHARS = 1000
# Short evidence summary only — criterion lists live in must_haves_met / nice_to_haves_met.
_SSE_REASONING_MAX_CHARS = 400

# Truncate job-listing notes fed into the prompt only (not stored org fields).
_PROMPT_DESC_MAX_CHARS = 1000

_JSON_FIELDS = """{
  "canonical_name": "Name the organization uses for itself on its own website (required), with initials it uses: Name (ABC). No unused Inc./Ltd, bracketed place/type, parent/project note or page text",
  "slug": "url-safe-kebab-case (string, required)",
  "website": "Employer's own homepage URL (https://...), or null — see WEBSITE RULES",
  "description_en": "What the organization says about itself, in English: one or two consecutive sentences copied WORD FOR WORD from its own website or its own profile page (About / Who we are / home page), strictly under 400 chars. Never compose, summarize or reword. If it only says it in French, translate that French text. null if the organization publishes no description of itself in the evidence. Record provenance in flags as 'description via=extracted|absent'",
  "description_fr": "Same, in French: copied word for word if the organization publishes it in French; otherwise an accurate translation of description_en. null when description_en is null",
  "mission_statement_en": "Organization mission/purpose in English (strictly under 400 chars / ~45 words — ONLY extract if the organization explicitly states their mission/purpose on their own website or materials. Copy the sentence that states the mission (\"Our mission is…\", \"The mission of X…\", \"La mission de X est…\"), not the page's introduction, and leave out taglines or slogans shown above it (\"Listen · Support · Accompany\"). Do NOT infer or compose a mission statement. If not found, use null. Record provenance in flags as 'mission via=extracted|absent'), or null",
  "mission_statement_fr": "Same mission/purpose in French (strictly under 400 chars / ~45 words — translate accurately if found in English, or extract if present in French on source. If not found, use null), or null",
  "governance_subtype_code": "One subtype code from the GOVERNANCE TAXONOMY above, or EXCLUDED_NON_SSE, or null. Classify by ownership/voting control, not sector or platform. Governance is a filter, not a Yes by itself.",
  "governance_category_id": "Parent category of that subtype (GOV_1..GOV_5 or EXCLUDED).",
  "governance_confidence": "0.0 to 1.0",
  "governance_reasoning": "1–2 sentences (<300 chars) on the governance/ownership structure.",
  "operational_tags": ["Optional delivery-mode tags (platform_coop, ...); NOT governance. [] if none."],
  "membership": "For non-profits (GOV_4_*): open | closed | unconfirmed, per MEMBERSHIP RULES. null for other governance types.",
  "membership_evidence": "The passage (strictly under 300 chars) copied WORD FOR WORD from the organization's own pages that shows who its voting members are, or null. Required for open or closed.",
  "sector_id": "Slug ID from the ALLOWED SECTORS list below (e.g. housing-collective-real-estate — not SSE_SEC_* codes, labels, or facet IDs), or null if none fit well",
  "sse_rating": "strong_yes or weak_yes or no",
  "sse_confidence": "0.0 to 1.0",
  "sse_reasoning_en": "2–3 concise English sentences citing the key evidence for the rating (strictly under 320 chars / ~35 words — paraphrase to fit completely). Do NOT restate must_haves_met or nice_to_haves_met — those belong only in their arrays",
  "sse_reasoning_fr": "Same reasoning in French (strictly under 320 chars / ~35 words — paraphrase to fit completely)",
  "must_haves_met": ["ONLY org must-have labels from ORG MUST-HAVES 1–3 below — never job/posting criteria"],
  "nice_to_haves_met": ["ONLY org nice-to-have labels from ORG NICE-TO-HAVES below — never job/posting criteria"],
  "flags": ["REQUIRED — see FLAGS RULES below"],
  "public_language": "Primary language of the organization's own public materials (website, postings, documents, reports) observed during research. Use only: en, fr, bilingual, or null. Do not use the language of this response as evidence. Prefer bilingual when the organization publishes substantial public materials in both English and French (or both EN and FR sites).",
  "geographic_scope": "Geographic reach of the organization based on evidence from their website and materials. Use: local (serves a single city/town/region), provincial (serves a single province), national (serves all or most of Canada), international (operates in multiple countries), or null if unclear. Base this on service area, chapters/locations, or mission statement, not just the organization name.",
  "headquarters_municipality": "The primary municipality (city, town, etc.) where the organization is headquartered or based, according to their website. If fully remote or no specific headquarters can be found, use null.",
  "headquarters_province": "The province or territory (e.g. 'ON', 'QC', 'BC') where the organization is headquartered or based. Use standard 2-letter abbreviation. If fully remote or unknown, use null."
}"""

_ORG_CRITERION_LABEL_RULES = """ORG MUST-HAVES / NICE-TO-HAVES LABELS (strict — org assessment only):
- must_haves_met may ONLY list short labels for org must-haves 1–3 from ORG EVALUATION CRITERIA:
  1) Clear purpose beyond profit
  2) Impact described intentionally
  3) Organization's work contributes to social/community/environmental good
- nice_to_haves_met may ONLY list short labels from org nice-to-haves 4–8
  (solidarity culture, participatory governance, SSE governance model, investment in people,
  mission reinvestment).
- NEVER include job-posting criteria such as: "Transparent compensation", salary disclosure,
  "Clear job expectations", posting language, remote/hybrid, or other employment-ad must-haves.
  Those belong ONLY to job classification — they are stale if copied into org must_haves_met.
- If evidence is only about a job ad (pay, duties, location), do not invent org must-haves from that alone."""

_FLAGS_RULES = """FLAGS RULES (mandatory — same shape as language provenance):
For EACH of description and mission include exactly one flag:
  description via=extracted|absent  (NEVER inferred — only use extracted or absent)
  mission via=extracted|absent  (NEVER inferred — only use extracted or absent)

Use:
- via=extracted — ONLY when you found the text on the organization's OWN official website or materials (not third-party descriptions, not news articles, not directories). If the supporting web evidence does NOT include the organization's own domain, you MUST return null with via=absent, NOT via=extracted.
- via=inferred — never valid: do not compose a description or mission from secondary sources or third-party descriptions; use null and via=absent instead.
- via=absent — you returned null/empty for that field

CRITICAL: If neither the organization's own website nor its own profile page is in the search results, description and mission MUST be null with via=absent, NEVER via=extracted.

CRITICAL: Mission statements MUST ONLY be extracted from the organization's own explicit statement of mission/purpose. Do NOT compose, infer, or synthesize mission statements. If no explicit mission statement is found, use null and flag as 'mission via=absent'.

MISSION OVER MANDATE: always take the text the organization itself labels "Mission", "Mission statement", "Our mission", "Notre mission" or "Énoncé de mission", wherever it is on its own site (including its own PDFs such as a strategic plan or annual report). Use a "Mandate" / "Mandat" only when it publishes no mission anywhere, and then add the flag 'mission_from=mandate'.

Language provenance is added by code after your response (language:… via=… /
language_reason:…). Do not invent language flags yourself.

Also add when relevant:
- website_unavailable — when the org's own website was unreachable or not found in search results
- any other short concern labels

Most organizations do NOT explicitly publish a mission statement.
Use mission via=absent when their own site does not state one.
(Published values are extracted in a separate step — do not output them.)"""

_MEMBERSHIP_RULES = """MEMBERSHIP RULES (non-profits, GOV_4_*):
A Member-Governed Non-Profit needs democratic governance BY ITS MEMBERS (Quebec
Loi sur l'économie sociale, art. 3): a membership wider than the board, which
elects the board. Many non-profits and charities are legally "member-based"
only because their directors are their only members and choose their own
successors; that is a self-perpetuating board, not member governance.
- membership "open": the organization's OWN pages show people beyond the board
  can become voting members: a "become a member" / "devenir membre" page or
  membership fee, members invited to vote at an AGM / assemblée générale,
  members electing the board, or board seats elected by participants or staff.
  A supporter, donor or "friends" membership the page calls non-voting (or that
  only gives perks, newsletters or discounts) is NOT open.
- membership "closed": its OWN pages say its members are its directors, or
  that it has no members (e.g. a foundation run by appointed trustees).
- membership "unconfirmed": anything else. "Non-profit", "charity",
  "community-based", volunteers, donors or "our community" are NOT evidence of
  voting members. Most organizations are unconfirmed; that is fine.
For open or closed, copy the passage that shows it into membership_evidence.
Governance: for a non-profit, ALWAYS return its GOV_4 subtype and judge
sse_rating as you would for a member-governed one, whatever the membership.
Never choose EXCLUDED_NON_SSE because of its board or membership: a closed
membership is excluded by code, only after your quote is found on its pages."""

_BILINGUAL_COPY_RULES = """BILINGUAL PUBLIC COPY (required):
- Always provide BOTH English and French for description_*, mission_statement_*, and sse_reasoning_* when the field is not null.
- If you can write the English version, also write the French version (and vice versa) — do not leave one locale null when the other is present.
- description_* and mission_statement_*: copy the organization's own version in each language when it publishes one; only when it publishes none in a language, translate its own words accurately.
- sse_reasoning_*: write natural French (not word-for-word calque) and natural English.
- must_haves_met / nice_to_haves_met / flags stay in English short labels.
- must_haves_met / nice_to_haves_met must follow ORG CRITERION LABEL RULES (org criteria only — never compensation)."""

_WEBSITE_RULES = """WEBSITE RULES for the "website" field:
- Extract the BEST AVAILABLE URL from research/search results.
- ACCEPT any URL that identifies this specific organization, including:
  * Official homepages (preferred)
  * Marketplace/directory pages (acceptable fallback)
  * Social media pages - these are VALID if they have organization info
- Social media and marketplace pages are LEGITIMATE web presences for small organizations.
- ALWAYS PREFER the organization's OWN homepage over directory/umbrella listings.
  If the best search result is a directory page (e.g., rmjq.org/maison/...,
  reflexerosemont.org/organismes/..., macommunaute.ca/..., yellowpages.ca/...),
  look for the org's OWN website within that evidence:
  * Check contact email domains — e.g., coordination@adozone.org → https://www.adozone.org/
  * Check outbound "Website" or "Site web" links on the directory page
  * Check any URL that uses the organization's name or acronym as the domain
  Return the org's own homepage if found; use the directory URL only as a last resort.
- If ORGANIZATION DATA lists a Known website that looks wrong (different location/name),
  REPLACE IT with any better URL you find in the grounding evidence.
- Do NOT use job-board or ATS URLs (Greenhouse, Lever, Workday, Indeed, CharityVillage).
- Do NOT use link aggregators (Linktree, bit.ly).
- Do NOT use the scraped job listing URL itself.
- If you cannot find ANY URL in research/grounding evidence, return null.
- Prefer https:// and prefer homepages over deep paths."""

_PUBLIC_LANGUAGE_RULES = """PUBLIC_LANGUAGE RULES:
Priority for public_language (en | fr | bilingual | null):
1. Actual public-facing website language in materials you observed
2. Explicit website language metadata
3. hreflang or URL locale hints (/en/, /fr/, lang=, locale=)
4. Organization name only as weak evidence
- Verify name leaning against the organization's own materials you observed.
- Do not infer from the language of this JSON response.
- Return bilingual when materials show substantial English AND French
  (or an explicit bilingual claim) — including Canadian charities/foundations with
  an EN site plus FR pages, FR toggle, /fr/ paths, or French program materials in
  the research evidence. Prefer bilingual over en-only in those cases.
- Do NOT upgrade to bilingual merely from a French or English legal name,
  accented characters in the name, or a .ca domain alone.
- Canadian / multinational engineering or environmental consultancies whose primary
  corporate site is English → en. A thin FR landing page, careers locale, or
  translated brochure does NOT make them bilingual.
- If you only observed one locale and no bilingual signals, return that locale.
- If there is insufficient evidence, return null."""

_SECTOR_PRIORITY_RULES = """SECTOR PRIORITY (when multiple sectors could fit):
- Score the organization's primary activity / service line, not a secondary theme.
- Fossil fuels are never environment-circular-economy (its scope excludes fossil
  fuel extraction and non-renewable utilities). Producers of fossil oil, natural
  gas, bitumen, synthetic crude or coal, and firms whose core line serves their
  extraction, processing or transport (oilfield / well-site field services,
  measurement and regulatory compliance for producing oil and gas sites,
  pipelines) → other-nec (the decided placement: not
  production-construction-transportation), even when a job posting or a
  secondary program mentions carbon capture, emissions, or environmental
  compliance.
  Not fossil fuels: renewable natural gas, biogas and renewable hydrogen.
  Cleanup after extraction stays environment-circular-economy when it is the
  core line: orphan / abandoned well decommissioning, site reclamation, and
  contaminated-site remediation.
- Private environmental / water / geoscience / engineering consultancies
  (including multi-discipline firms whose core line is environmental science,
  water resources, remediation, or environmental engineering) →
  environment-circular-economy (not community-development-philanthropy-volunteering),
  unless their core line serves fossil-fuel extraction (rule above).
- Broad multi-cause, regional, or community foundations (e.g., Centraide, United Way, community foundations) →
  community-development-philanthropy-volunteering. Auxiliary foundations dedicated to supporting a specific
  institutional service or single cause domain (e.g., hospital foundations, university endowments, arts foundations,
  wildlife conservation trust funds) → their operational domain sector (e.g., social-health-care-services,
  education-knowledge, arts-culture-media, environment-circular-economy).
- Formal accredited schools, colleges, and degree/diploma programs → education-knowledge.
  Environmental nonprofits delivering climate awareness workshops, eco-certifications, youth eco-clubs,
  or green skills training → environment-circular-economy.
- Arts marketing, audience development, cultural fundraising, ticketing /
  subscription services for arts organizations, or arts-information services →
  arts-culture-media (not social-health-care-services; not
  community-development-philanthropy-volunteering merely because clients are
  nonprofits or "community" appears in marketing copy).
- WISEs / entreprises d'insertion / adapted enterprises →
  employment-workforce-integration (not business-professional-services).
- Tourist lodging / ecotourism → recreation-tourism-hospitality;
  emergency shelters / HLMs → housing-collective-real-estate.
- Legal defense clinics, public interest litigation, and rights advocacy
  (including environmental law organizations, tenant rights associations, and
  Indigenous legal defense funds) → advocacy-rights-representation (primary legal/court
  modality takes precedence over domain cause; do not map to environment or housing
  unless direct physical stewardship or housing management is the core operation).
- other-nec is residual/catch-all — prefer a more specific sector whenever one applies.
- Never use facet IDs (role/function, population/cause, employer type) as sector_id.
- Return the slug ID shown as ID `...` in ALLOWED SECTORS (not MASTER codes like SSE_SEC_01)."""

_SOURCE_DESCRIPTION_RULES = """SOURCE DESCRIPTION vs INTERPRETIVE FIELDS (mandatory):
- ENTITY IDENTITY ANCHOR: The organization name, Known website, and SOURCE DESCRIPTION define WHICH specific entity is being evaluated. If supporting search results describe a DIFFERENT organization that merely shares the same acronym or name (e.g., matching a doctors' union when the source describes a women's enterprise network), DO NOT hijack the organization. Reject mismatched search results and assess the actual named entity.
- is_sse / sse_rating, sector_id, public_language, governance_subtype_code, website,
  mission_statement_*, and values MUST come from official-website / supporting web
  research of THAT specific organization.
- NEVER use SOURCE DESCRIPTION (stored org blurb or job-listing body) to decide those
  interpretive fields — listing copy is often wrong, stale, or about a related brand.
- description_* is ALSO never taken from SOURCE DESCRIPTION: it may have been written
  by an earlier model and be wrong. Copy description_* word for word from the
  organization's own pages in the web evidence (its website, or its own profile page),
  or return null (via=absent).
- WHICH SENTENCES, when the About page is long:
  • Take the opening of its "Who we are" / "About us" / "Qui sommes-nous" section (or
    the page's opening if it has no such heading): the sentence or two in which the
    organization says what it IS. Whole sentences only, under 400 characters; one
    sentence is enough when it already says what the organization is and does.
  • Stop before history, statistics and location detail (founding year, counts,
    geography): true, but not a description.
  • Use a "What we do" section only when there is no "Who we are"-style text.
  • A mission, mandate or purpose statement goes in mission_statement_*, never in
    description_*.
  Example: "Who We Are — Pelee Island Bird Observatory (PIBO) is an internationally
  recognized NGO devoted to the study and observation of migratory birds and the
  preservation of their natural habitats on Pelee Island. PIBO was founded in 2004 after
  a migration-monitoring pilot study…" → description_en is the first sentence only.
- LISTING / IDENTITY HINTS (job title, listing notes) are for disambiguating which
  employer is meant — not for interpretive fields (never for SSE rating, sector,
  language, governance_subtype_code, or values)."""

_combined_prompt = """You are evaluating an ORGANIZATION (employer), not a job posting.
Identify the organization, extract its mission from research about the org itself,
and assess its Solidarity Economy (SSE) alignment.

{SSE_PRINCIPLES}

{ORG_EVALUATION_CRITERIA}

{ORG_RATING_GUIDELINES}

{org_criterion_label_rules}

{source_description_rules}

ALLOWED SECTORS for the "sector_id" field:
{sector_taxonomy_formatted}

{sector_priority_rules}

{governance_taxonomy}

{membership_rules}

{website_rules}

{bilingual_copy_rules}

{public_language_rules}

{length_limited_field_rules}

{JSON_INSTRUCTIONS}

ORGANIZATION DATA:
  Raw name:    {raw_name}
  Municipality: {municipality}
  Province:     {province}
  Known website: {known_website}
  Job title (identity hint only): {job_title}
  Listing notes (identity hint only — not for interpretive fields):
{listing_notes}

SOURCE DESCRIPTION (identity hint only — may be wrong; never copy it into description_*):
{source_description}

{ORG_TYPE_RULES_RECAP}

Evaluate the organization in ORGANIZATION DATA above. Return one JSON object
with exactly these fields:
{json_fields}
"""


class _AssessedOrgResultExtras(TypedDict, total=False):
    # What the model read (not a column): saved to
    # organization_assessment_evidence by save_assessment_evidence().
    # (total=False rather than NotRequired: the scraper still supports 3.10.)
    evidence: dict
    # Who the voting members are (non-profits): open | closed | unconfirmed,
    # and the org's own words that show it. Checked by verify_membership().
    membership: str | None
    membership_evidence: str | None


class AssessedOrgResult(_AssessedOrgResultExtras):
    canonical_name: str
    slug: str
    website: str | None
    description_en: str | None
    description_fr: str | None
    mission_statement_en: str | None
    mission_statement_fr: str | None
    sector_id: str | None
    # Published values come from utils.org_values, not the main prompt.
    # values_raw: None = not checked yet; [] = checked, none published.
    values_raw: List[str] | None
    values: List[str]  # optional evidence-backed Knowdell labels
    values_source_url: str | None
    sse_rating: str
    sse_confidence: float
    sse_reasoning_en: str | None
    sse_reasoning_fr: str | None
    must_haves_met: List[str]
    nice_to_haves_met: List[str]
    flags: List[str]
    public_language: str | None
    geographic_scope: str | None
    headquarters_municipality: str | None
    headquarters_province: str | None
    # Governance taxonomy (persisted source of truth; see governance_taxonomy.py).
    # Raw model picks here are reconciled against the SSE gate in
    # _result_to_db_fields before they reach the DB.
    governance_subtype: str | None
    governance_category: str | None
    governance_confidence: float | None
    governance_reasoning: str | None
    operational_tags: List[str]


# ── Skip reasons written by the assessor ────────────────────────────────────
# These end up in organizations.assessment_skip_reason. Any non-null reason
# parks the org: catch-up will not re-assess it until an admin clears it.
SKIP_REASON_PRIVATE_RESIDENCE = "private_residence"
SKIP_REASON_LLM_ERROR = "llm_error"
SKIP_REASON_EMPTY_RESPONSE = "empty_response"
SKIP_REASON_PARSE_FAILED = "parse_failed"
SKIP_REASON_LOCATION_MISMATCH = "location_mismatch"


@dataclass(frozen=True)
class AssessmentOutcome:
    """An assessment attempt plus, when it failed, why.

    ``assess()`` discards ``skip_reason`` so existing callers keep their
    result-or-None contract; catch-up uses it to park the organization.
    """

    result: AssessedOrgResult | None
    skip_reason: str | None


_TAXONOMY_STR: str | None = None


def _format_taxonomy() -> str:
    global _TAXONOMY_STR
    if _TAXONOMY_STR is None:
        lines: list[str] = []
        for v in get_taxonomy():
            lines.append(f'{v.label}: {v.definition}')
        _TAXONOMY_STR = "\n".join(lines)
    return _TAXONOMY_STR


def _build_assessment_prompt(
    raw_name: str,
    municipality: str | None,
    province: str | None,
    job_title: str,
    description: str = "",
    known_website: str | None = None,
    *,
    existing_description: str | None = None,
    listing_notes: str | None = None,
) -> str:
    """Build the org-assessor prompt.

    *description* is legacy: treated as listing notes unless *existing_description*
    is passed. Listing notes never gate Tavily and must not drive interpretive fields.
    """
    known = ""
    if known_website and evidence_domain(known_website):
        known = known_website.strip()
    source = (existing_description if existing_description is not None else "") or ""
    notes = (listing_notes if listing_notes is not None else description) or ""
    source_block = source.strip()[:_PROMPT_DESC_MAX_CHARS] or "(none)"
    notes_block = notes.strip()[:_PROMPT_DESC_MAX_CHARS] or "(none)"
    return _combined_prompt.format(
        SSE_PRINCIPLES=SSE_PRINCIPLES,
        ORG_EVALUATION_CRITERIA=ORG_EVALUATION_CRITERIA,
        ORG_RATING_GUIDELINES=ORG_RATING_GUIDELINES,
        org_criterion_label_rules=_ORG_CRITERION_LABEL_RULES,
        source_description_rules=_SOURCE_DESCRIPTION_RULES,
        raw_name=raw_name,
        municipality=municipality or "",
        province=province or "",
        known_website=known or "(none — discover the employer-owned homepage)",
        job_title=job_title,
        listing_notes=notes_block,
        source_description=source_block,
        json_fields=_JSON_FIELDS,
        sector_taxonomy_formatted=get_formatted_sector_taxonomy(),
        governance_taxonomy=format_governance_taxonomy_prompt(),
        membership_rules=_MEMBERSHIP_RULES,
        website_rules=_WEBSITE_RULES,
        bilingual_copy_rules=_BILINGUAL_COPY_RULES,
        public_language_rules=_PUBLIC_LANGUAGE_RULES,
        sector_priority_rules=_SECTOR_PRIORITY_RULES,
        JSON_INSTRUCTIONS=JSON_INSTRUCTIONS,
        ORG_TYPE_RULES_RECAP=ORG_TYPE_RULES_RECAP,
        length_limited_field_rules=LENGTH_LIMITED_FIELD_RULES,
    )


def _build_search_query(
    raw_name: str,
    municipality: str | None = None,
    province: str | None = None,
    known_website: str | None = None,
    context_hint: str | None = None,
) -> str:
    """Grounding query aimed at finding the organization's web presence.

    Includes location prominently to avoid matching organizations with similar
    names in different regions/countries. Does NOT include "official website"
    since that biases search toward generic content and misses marketplace/social pages.
    """
    # Start with quoted name
    parts = [f'"{raw_name}"']

    # Add location BEFORE other terms to make it prominent in search
    if municipality and province:
        parts.append(f"{municipality}, {province}, Canada")
    elif province:
        parts.append(f"{province}, Canada")
    elif municipality:
        parts.append(f"{municipality}, Canada")
    else:
        parts.append("Canada")

    # If known_website is evidence-grade (not social/shared), include it
    if known_website and evidence_domain(known_website):
        parts.append(known_website.strip())
    elif context_hint and (len(raw_name.strip()) <= 6 or raw_name.isupper()):
        # For short acronyms / names without a known website, extract 2-3 distinctive keywords
        # to avoid ambiguous acronym collisions on search engines.
        tokens = [
            t for t in entity_require_terms(context_hint)
            if len(t) > 3 and t not in raw_name.lower()
        ]
        if tokens:
            parts.extend(tokens[:3])

    return " ".join(parts)


def _normalize_values(raw_values: Any, valid_set: set[str]) -> list[str]:
    if not isinstance(raw_values, list):
        return []
    seen: set[str] = set()
    values: list[str] = []
    for v in raw_values:
        label = str(v).strip() if v else ""
        if label in valid_set and label not in seen:
            seen.add(label)
            values.append(label)
    return values[:5]


def _validate_sse_rating(raw: Any) -> str:
    rating = str(raw or "").lower().strip()
    return rating if rating in ("strong_yes", "weak_yes", "no") else "no"


def _validate_public_language(raw: Any) -> str | None:
    """Accept only en | fr | bilingual; everything else → None."""
    if not raw:
        return None
    value = str(raw).strip().lower()
    return value if value in VALID_ORG_LANGUAGES else None


def _validate_geographic_scope(raw: Any) -> str | None:
    """Accept only local | provincial | national | international; everything else → None."""
    if not raw:
        return None
    value = str(raw).strip().lower()
    valid_scopes = {"local", "provincial", "national", "international"}
    return value if value in valid_scopes else None


# Province/territory name → canonical two-letter code for CA plus common US state
# entries we might encounter. Anything not mapped is rejected by _validate_province_code.
_PROVINCE_NAME_TO_CODE: dict[str, str] = {
    # Canada
    "alberta": "AB",
    "british columbia": "BC",
    "colombie britannique": "BC",
    "colombie-britannique": "BC",
    "manitoba": "MB",
    "new brunswick": "NB",
    "nouveau brunswick": "NB",
    "newfoundland and labrador": "NL",
    "newfoundland": "NL",
    "terre-neuve": "NL",
    "terre-neuve-et-labrador": "NL",
    "northwest territories": "NT",
    "territoires du nord-ouest": "NT",
    "nova scotia": "NS",
    "nouvelle-ecosse": "NS",
    "nouvelle-écosse": "NS",
    "nunavut": "NU",
    "ontario": "ON",
    "prince edward island": "PE",
    "ile-du-prince-edouard": "PE",
    "île-du-prince-édouard": "PE",
    "quebec": "QC",
    "québec": "QC",
    "saskatchewan": "SK",
    "yukon": "YT",
    # US border states occasionally seen as "province"
    "maine": "ME",
    "new york": "NY",
    "michigan": "MI",
    "washington": "WA",
    "minnesota": "MN",
    "north dakota": "ND",
    "montana": "MT",
    "vermont": "VT",
    "new hampshire": "NH",
}


def _validate_province_code(raw: Any) -> str | None:
    """Normalize a province/territory value to a canonical two-letter code.

    Accepts either a raw full name (English/French) or the code itself. Returns
    the canonical uppercase code, or None for unrecognized / too-long values.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if len(s) <= 2:
        code = s.upper()
        if code in frozenset(_PROVINCE_NAME_TO_CODE.values()):
            return code
        return None
    key = s.lower()
    mapped = _PROVINCE_NAME_TO_CODE.get(key)
    if mapped:
        return mapped
    # Cap length: prevent arbitrarily long free-text from being persisted as-is.
    if len(s) > 64:
        return None
    return None


_CONTENT_PROVENANCE_FIELDS = ("description", "mission", "values")
_CONTENT_VIA_STATUSES = frozenset({"extracted", "inferred", "absent"})


def _is_content_provenance_flag(flag: str) -> bool:
    """True for ``description via=…`` / legacy ``description_inferred`` style flags."""
    fl = flag.strip().lower()
    for field in _CONTENT_PROVENANCE_FIELDS:
        if fl.startswith(f"{field} via="):
            return True
        if fl in {
            f"{field}_extracted",
            f"{field}_inferred",
            f"{field}_absent",
        }:
            return True
    return False


def _content_via_from_flags(flags: list[str], field: str) -> str | None:
    """Return extracted|inferred|absent if already present (new or legacy form)."""
    field_l = field.lower()
    for raw in flags:
        if not isinstance(raw, str):
            continue
        fl = raw.strip().lower()
        prefix = f"{field_l} via="
        if fl.startswith(prefix):
            status = fl[len(prefix):].strip()
            if status in _CONTENT_VIA_STATUSES:
                return status
        for status in _CONTENT_VIA_STATUSES:
            if fl == f"{field_l}_{status}":
                return status
    return None


def _ensure_content_provenance_flags(result: AssessedOrgResult) -> AssessedOrgResult:
    """Ensure description/mission/values each have a ``field via=…`` flag.

    Matches language provenance shape (``language:en via=web_text``). If the
    model omitted provenance for a populated field, default to via=inferred
    (or via=absent for mission, which should never be inferred).
    """
    original = list(result.get("flags") or [])
    kept = [f for f in original if isinstance(f, str) and not _is_content_provenance_flag(f)]
    flags = list(kept)

    has_description = bool(
        result.get("description_en") or result.get("description_fr")
    )
    has_mission = bool(
        result.get("mission_statement_en") or result.get("mission_statement_fr")
    )
    has_values = bool(result.get("values") or result.get("values_raw"))
    present = {
        "description": has_description,
        "mission": has_mission,
        "values": has_values,
    }

    for field in _CONTENT_PROVENANCE_FIELDS:
        status = _content_via_from_flags(original, field)
        if status is None:
            # Mission and values are never inferred. A missing flag on a
            # populated values list is treated as absent and cleared below.
            if field in ("mission", "values"):
                status = "absent"
            else:
                status = "inferred" if present[field] else "absent"
        if field == "mission" and status == "inferred":
            status = "absent"
            flags.append("mission_inferred_downgraded_to_absent")
        if field == "values" and status == "inferred":
            status = "absent"
            flags.append("values_inferred_downgraded_to_absent")
        flags.append(f"{field} via={status}")

    if flags == original:
        return result
    return AssessedOrgResult(**{**result, "flags": flags})


def _enforce_provenance_nulls(result: AssessedOrgResult) -> AssessedOrgResult:
    """Null out mission_statement and values_raw when not genuinely extracted.

    - mission_statement must ONLY come from the org's own explicit statement.
      If provenance is anything other than 'extracted', null it out.
    - values and values_raw are kept only when the organization published
      them. An inferred Knowdell mapping is cleared, not stored.
    """
    flags = result.get("flags") or []
    updates: dict = {}

    mission_via = _content_via_from_flags(flags, "mission")
    if mission_via != "extracted":
        if result.get("mission_statement_en") or result.get("mission_statement_fr"):
            updates["mission_statement_en"] = None
            updates["mission_statement_fr"] = None
            logger.debug(
                "Nulled mission_statement (provenance=%s) for %s",
                mission_via, result.get("canonical_name"),
            )

    values_via = _content_via_from_flags(flags, "values")
    if values_via != "extracted":
        if result.get("values_raw"):
            updates["values_raw"] = None
        if result.get("values"):
            updates["values"] = []
        if result.get("values_raw") or result.get("values"):
            logger.debug(
                "Cleared values (provenance=%s) for %s",
                values_via, result.get("canonical_name"),
            )

    if updates:
        return AssessedOrgResult(**{**result, **updates})
    return result


def values_evidence(extraction: Any) -> dict:
    """What the values step found and checked, kept for review.

    The values columns only hold the verbatim items and one source URL; this
    keeps the rest: the heading, explanations, items dropped because they were
    not on the page, review flags, the page text around the first item, and
    mission/vision statements found verbatim on the same pages.
    """
    from utils.org_values import described_as

    return {
        "status": extraction.status,
        "reason": extraction.reason or None,
        "source_url": extraction.source_url,
        "kind": extraction.kind,
        # What the employer calls the list, word for word ("What We Stand For").
        "described_as": described_as(extraction.heading, "values"),
        "heading": extraction.heading,
        "language": extraction.language,
        "items": list(extraction.items),
        "definitions": list(extraction.definitions),
        "dropped": list(extraction.dropped),
        "review_flags": list(extraction.flags),
        "page_excerpt": extraction.evidence,
        "statements": list(extraction.statements),
    }


def apply_values_extraction(result: AssessedOrgResult, extraction: Any) -> AssessedOrgResult:
    """Copy a utils.org_values.ValuesExtraction onto *result*.

    extracted → values_raw = verbatim items, values = Knowdell matches (may be []).
    absent    → values_raw = [] (checked, nothing published), values = [].
    error     → values_raw = None (unchecked; retried later), values = [].
    """
    flags = [
        f for f in (result.get("flags") or [])
        if not (isinstance(f, str) and f.strip().lower().startswith(("values via=", "values_")))
    ]
    flags.append(extraction.flag)
    result = AssessedOrgResult(**{**result, "evidence": {
        **(result.get("evidence") or {}),
        "values": values_evidence(extraction),
    }})
    if extraction.status == "extracted":
        flags.append(f"values_source={extraction.source_url}")
        from utils.org_values_knowdell import knowdell_labels

        mapped = knowdell_labels(extraction.items)
        if mapped is None:
            # Knowdell mapping could not run: leave the values group unchecked
            # (values_raw None) so nothing is written and a later run retries,
            # rather than saving a list beside labels from a different list.
            flags.append("values_absent_reason=knowdell_mapping_failed")
            return AssessedOrgResult(**{**result, "values_raw": None, "values": [],
                                        "values_source_url": None, "flags": flags})
        labels = [v for v in mapped if v in get_work_values_set()]
        updates = {
            "values_raw": list(extraction.items),
            "values": labels,
            "values_source_url": extraction.source_url,
        }
    else:
        if extraction.reason:
            flags.append(f"values_absent_reason={extraction.reason}")
        updates = {
            "values_raw": [] if extraction.checked else None,
            "values": [],
            "values_source_url": None,
        }
    return AssessedOrgResult(**{**result, **updates, "flags": flags})


# The stored mission is the org's mandate: it publishes no mission.
MISSION_FROM_MANDATE = "mission_from=mandate"

# A vision is where an organization wants the world to be, not what it does.
_VISION_LEAD = re.compile(r"^\s*(?:our|notre)\s+vision\b", re.IGNORECASE)


def _set_mission_flags(flags: list, via: str, *extra: str) -> list:
    kept = [
        f for f in flags
        if not (isinstance(f, str) and f.strip().lower().startswith(("mission via=", "mission_")))
    ]
    return [*kept, f"mission via={via}", *extra]


def _in_read_text(mission: str, read_text: str) -> bool:
    """*mission* appears word for word in *read_text* (case, accents and
    punctuation aside; a trailing "…" or "." is ignored)."""
    from utils.org_values import normalize_for_match

    needle = normalize_for_match(mission.strip().rstrip("…").rstrip("."))
    return bool(needle) and f" {needle} " in f" {normalize_for_match(read_text or '')} "


_TAGLINE_SEPARATORS = re.compile(r"\s[·•|]\s")


def _without_tagline(text: str) -> str:
    """*text* without a slogan shown above the mission under its heading
    ("Écouter · Soutenir · Accompagner Un lieu sécuritaire… La mission de …")."""
    m = re.search(r"(?i)\b(?:(?:our|the|notre|la|sa)\s+mission|[\w’'-]+[’']s?\s+mission)\b", text)
    if not m or m.start() == 0:
        return text
    lead = text[:m.start()]
    # A slogan is a few words joined by separators, then at most one short
    # line: "Écouter · Soutenir · Accompagner Un lieu sécuritaire… ".
    first_sentence = re.split(r"(?<=[.!?])\s", lead, maxsplit=1)[0]
    # ...and the mission starts a sentence of its own after it.
    if (len(_TAGLINE_SEPARATORS.findall(first_sentence)) < 2 or len(lead) > 120
            or not re.search(r"[.!?:]\s*$", lead)):
        return text
    rest = text[m.start():]
    return rest[0].upper() + rest[1:] if len(rest) >= 40 else text


def _mission_key(text: str) -> str:
    from utils.org_values import normalize_for_match

    return normalize_for_match(text.strip().rstrip("…").rstrip("."))


def _model_mission_beats_mandate(current: dict, mandates: set[str], flags: list, read_text: str, is_vision) -> bool:
    """The model's mission is not a mandate (by its own flag, or its text matches
    one the site published, in either language), is not a vision, and is word
    for word in what it read."""
    if MISSION_FROM_MANDATE in flags:
        return False
    return any(
        isinstance(m, str) and m.strip() and not is_vision(m) and _in_read_text(m, read_text)
        and _mission_key(m) not in mandates
        for m in current.values())


def verify_mission(result: AssessedOrgResult, read_text: str) -> AssessedOrgResult:
    """Keep a mission only if the organization's own words back it.

    1. A mission (or purpose / mandate) the values step found word for word
       under its own heading on the employer's site wins over the model's.
       When the site has it in both languages, both are kept as published.
    2. Otherwise the model's mission (English or French) must appear word for
       word in *read_text*, the evidence the model read.
    3. Otherwise it is dropped (``mission via=absent``, ``mission_unverified``).
    A "vision" is never stored as the mission. A language whose text was not
    found on the site or in the evidence (the model's translation, or one made
    here) is flagged ``mission_translated=<lang>``.
    """
    from utils.org_values import MISSION_KINDS, normalize_for_match

    values_step = (result.get("evidence") or {}).get("values") or {}
    found_on_site = [st for st in values_step.get("statements") or [] if isinstance(st, dict) and st.get("text")]
    statements = [st for st in found_on_site if st.get("kind") in MISSION_KINDS
                  and _about_page(st.get("url"), allow_documents=True)]
    # Text the values step found under a vision heading is a vision, however
    # it is worded ("A city without hunger." under "Our Vision").
    site_visions = {
        normalize_for_match(str(st["text"]).rstrip("…").rstrip("."))
        for st in found_on_site if st.get("kind") == "vision"
    }

    def is_vision(text: str) -> bool:
        return bool(_VISION_LEAD.match(text)) or (
            normalize_for_match(text.strip().rstrip("…").rstrip(".")) in site_visions)

    flags = list(result.get("flags") or [])
    current = {"en": result.get("mission_statement_en"), "fr": result.get("mission_statement_fr")}

    # Every mandate the site published, in each language it published it.
    mandates = {_mission_key(str(st["text"])) for st in statements if st.get("kind") == "mandate"}
    primary = min(statements, key=lambda st: MISSION_KINDS.index(st["kind"])) if statements else None
    if primary and primary["kind"] == "mandate" and _model_mission_beats_mandate(
            current, mandates, flags, read_text, is_vision):
        # The site's pages had only a mandate, but the model found a labelled
        # mission elsewhere in its own evidence (e.g. a strategic plan): the
        # mission wins (checked word for word below), and a language that
        # holds the mandate gets the mission instead.
        primary = None
    else:
        mandates = set()

    def not_a_mission(text: str) -> bool:
        return is_vision(text) or _mission_key(text) in mandates
    if primary:
        text = _without_tagline(str(primary["text"]).strip())
        # Short texts are too short to detect: fall back to the language the
        # values step recorded for the employer's pages.
        lang = primary.get("lang") or _detect_text_language(text).language
        if lang not in ("en", "fr"):
            lang = values_step.get("language") if values_step.get("language") in ("en", "fr") else "en"
        other = "fr" if lang == "en" else "en"
        published = next(
            (str(st["text"]).strip() for st in statements
             if st is not primary and st.get("kind") == primary["kind"] and st.get("lang") == other),
            None,
        )
        extra = [f"mission_source={primary.get('url')}"]
        term = primary.get("described_as")
        if term:
            # Not headed "Mission": record the employer's own term for it.
            extra.append(f"mission_described_as={term}")
        if primary["kind"] == "mandate":
            # No mission was found: this one is a mandate (fallback).
            extra.append(MISSION_FROM_MANDATE)
        if published:
            other_text = _without_tagline(published)
        else:
            # The model's other-language copy is a version of the same
            # statement when its own copy matches the site (never a vision);
            # it was read, not translated, when the evidence contains it.
            same = normalize_for_match(current[lang] or "") == normalize_for_match(text)
            counterpart = current[other] if same and current[other] else None
            if counterpart and is_vision(counterpart):
                counterpart = None
            other_text = counterpart or _translate_text(text, other)
            if other_text and not (counterpart and _in_read_text(counterpart, read_text)):
                extra.append(f"mission_translated={other}")
        updates = {f"mission_statement_{lang}": text, f"mission_statement_{other}": other_text or None}
        return AssessedOrgResult(**{**result, **updates, "flags": _set_mission_flags(
            flags, "extracted", *extra)})

    candidates = {lang: m for lang, m in current.items() if isinstance(m, str) and m.strip()}
    if not candidates:
        return result

    # A vision (or a mandate a mission beat) is never kept; a mission in the
    # other language still may be.
    missions = {lang: m for lang, m in candidates.items() if not not_a_mission(m)}
    found = {lang for lang, m in missions.items() if _in_read_text(m, read_text)}
    if found:
        updates: dict = {}
        source_lang = min(found)
        for lang in ("en", "fr"):
            if lang not in candidates or lang in missions:
                continue
            # This language held a vision or the mandate: translate the verified mission.
            updates[f"mission_statement_{lang}"] = _translate_text(missions[source_lang], lang)
        translated = [
            f"mission_translated={lang}" for lang in ("en", "fr")
            if lang not in found and (updates.get(f"mission_statement_{lang}") or lang in missions)
        ]
        from_mandate = [MISSION_FROM_MANDATE] if MISSION_FROM_MANDATE in flags else []
        return AssessedOrgResult(**{**result, **updates, "flags": _set_mission_flags(
            flags, "extracted", "mission_source=search", *translated, *from_mandate)})

    logger.info("Dropped mission not found word for word in the evidence for %s",
                result.get("canonical_name"))
    return AssessedOrgResult(**{**result, "mission_statement_en": None, "mission_statement_fr": None,
                                "flags": _set_mission_flags(flags, "absent", "mission_unverified")})


def _set_description_flags(flags: list, via: str, *extra: str) -> list:
    kept = [
        f for f in flags
        if not (isinstance(f, str) and f.strip().lower().startswith(("description via=", "description_")))
    ]
    return [*kept, f"description via={via}", *extra]


# Query parameters that name the profile itself on a shared host
# (facebook.com/profile.php?id=111); every other parameter is tracking.
_PROFILE_ID_PARAMS = frozenset({"id"})


def _norm_url(url: str | None) -> str:
    u = re.sub(r"^https?://(www\.)?", "", (url or "").strip().lower())
    base, _, query = u.split("#", 1)[0].partition("?")
    ids = sorted(p for p in query.split("&") if p.split("=", 1)[0] in _PROFILE_ID_PARAMS)
    return base.rstrip("/") + ("?" + "&".join(ids) if ids else "")


# Path parts that still mean the site's front page (language or home).
_HOME_PATH_PARTS = frozenset({"en", "fr", "en-ca", "fr-ca", "home", "accueil", "index.html", "index.php"})


def _is_listing_page(website: str) -> bool:
    """The website is a page deep in another site (a directory listing such as
    rmjq.org/maison/one), not an employer's own site: only that page is its own."""
    # With or without a scheme ("org.ca/about" is the same site as "https://org.ca/about").
    path = re.sub(r"^(?:https?://)?[^/]+", "", (website or "").strip().lower()).split("?", 1)[0].split("#", 1)[0]
    parts = [p for p in path.split("/") if p and p not in _HOME_PATH_PARTS]
    return len(parts) >= 2


def _owned_by_org(url: str | None, website: str | None) -> bool:
    """*url* is the organization's own: on its website's host, or under its
    profile URL when its website is a page on a shared host (e.g. Facebook)."""
    from utils.org_values import employer_hosts, host_allowed

    if not url or not website:
        return False
    hosts = employer_hosts(website)
    if hosts and not _is_listing_page(website):
        return host_allowed(url, hosts)
    profile = _norm_url(website)
    return bool(profile) and (_norm_url(url) + "/").startswith(profile + "/")


def org_owned_text(read_text: str, sources: list, website: str | None) -> list[tuple[str, str]]:
    """(url, text) for each search result in *read_text* from the org's own pages."""
    return [(url, text) for url, text in _result_blocks(read_text, sources) if _owned_by_org(url, website)]


def mission_evidence(read_text: str, sources: list) -> str:
    """*read_text* without the search results from policy, careers or legal
    pages (``_about_page``), where a sentence is not the organization's mission."""
    read_text = read_text or ""
    for _url, text in (b for b in _result_blocks(read_text, sources) if not _about_page(b[0], allow_documents=True)):
        read_text = read_text.replace(text, "\n", 1)
    return read_text


def _result_blocks(read_text: str, sources: list) -> list[tuple[str, str]]:
    """(url, text) for each search result in *read_text*.

    The search text is one block per result, each starting with its
    "title | url" header line, in the order of *sources*.
    """
    read_text = read_text or ""
    starts = []
    pos = 0
    for src in sources or []:
        url = (src or {}).get("url") if isinstance(src, dict) else None
        if not url:
            continue
        # The block's own header line, never a mention of the URL inside
        # another result's text (a directory's "Website: …" or a bare link):
        # "title | url" when the result has a title, the URL alone when not.
        title = str(src.get("title") or "").strip()
        leads = [rf"{re.escape(title)} \| "] if title else [r"[^\n]* \| ", ""]
        header = next((m for lead in leads
                       if (m := re.compile(rf"(?m)^{lead}{re.escape(url)}[ \t]*$").search(read_text, pos))), None)
        if header:
            starts.append((header.start(), url))
            pos = header.end()
    return [(url, read_text[start:(starts[i + 1][0] if i + 1 < len(starts) else len(read_text))])
            for i, (start, url) in enumerate(starts)]


# URL path parts of pages that are not where an organization says who it is or
# what its mission is (policies, legal notices, job postings).
# A whole path segment ("/careers/", "/terms-of-use"), a policy-page word in
# one ("/conflict-of-interest-policy", "/safeguarding-policy"); never a topic
# such as "/policy-advocacy", "/public-policy" or "/aide-a-lemploi".
_NOT_ABOUT_PATH_RE = re.compile(
    r"(?i)(?:^|/)(?:"
    r"(?:careers?|jobs?|emplois|carri[eè]res?|recrutement|hiring|join-our-team|work-with-us"
    r"|offres?-d-emploi|terms|terms-of-(?:use|service)|terms-and-conditions|conditions-d-utilisation"
    r"|conditions-generales(?:-d-utilisation)?|legal|mentions-legales|policies|politiques|cookies?)"
    r"|(?:careers?|jobs?|offres?-d-emploi)-[^/]*"
    r"|[^/]*(?:privacy|confidentialit|cookie-policy|conflict-of-interest|conflits?-d-interets?"
    r"|safeguarding|code-of-conduct|codes?-de-conduite|data-protection|refund-policy|disclaimer"
    r"|accessibility-policy|harassment|harcelement|whistleblow)[^/]*"
    # Any other "<thing>-policy" page, except a policy area the org works on.
    r"|(?!(?:public|social|food|health|housing|climate|energy|economic|environmental|drug|fiscal|tax"
    r"|education|transit|transport)-polic)[^/]*-polic(?:y|ies)"
    r")(?:/|$)")


def _about_page(url: str | None, *, allow_documents: bool) -> bool:
    """*url* can hold the org's own description / mission (not a policy or job page)."""
    path = re.sub(r"^(?:https?://)?[^/]*", "", (url or "").strip()).split("?", 1)[0].split("#", 1)[0]
    if not allow_documents and re.search(r"(?i)\.(?:pdf|docx?)$", path):
        return False
    return not _NOT_ABOUT_PATH_RE.search(path)


def verify_description(result: AssessedOrgResult, owned: list[tuple[str, str]]) -> AssessedOrgResult:
    """Keep a description only if it is the organization's own words.

    *owned* is (url, text) for pages that belong to the organization (its
    website, its own profile page, the pages the values step read there). The
    model's description in English or French must appear there word for word.
    The other language, when not found there too, is the model's translation
    (or one made here) and is flagged ``description_translated=<lang>``.
    Otherwise both are dropped (``description via=absent``,
    ``description_unverified``): no description beats one the model wrote.
    """
    flags = list(result.get("flags") or [])
    # Who the org says it is, on its own site: not boilerplate repeated on a
    # privacy policy or job posting, or in a PDF.
    read_any = bool(owned)
    owned = [(u, page) for u, page in owned if _about_page(u, allow_documents=False)]
    # Only such pages were read: nothing was checked, so an earlier verified
    # description is kept (as for OWN_PAGES_UNREAD).
    unread = [DESCRIPTION_PAGES_UNREAD] if read_any and not owned else []
    current = {"en": result.get("description_en"), "fr": result.get("description_fr")}
    candidates = {lang: d.strip() for lang, d in current.items() if isinstance(d, str) and d.strip()}
    found: dict[str, str] = {}
    for lang, text in candidates.items():
        url = next((u for u, page in owned if _in_read_text(text, page)), None)
        if url:
            found[lang] = url
    if not found:
        if candidates:
            logger.info("Dropped description not found word for word on %s's own pages",
                        result.get("canonical_name"))
        return AssessedOrgResult(**{**result, "description_en": None, "description_fr": None,
                                    "flags": _set_description_flags(
                                        flags, "absent", *(["description_unverified"] if candidates else []),
                                        *unread)})
    source_lang = "en" if "en" in found else "fr"
    updates: dict = {}
    extra = [f"description_source={found[source_lang]}"]
    for lang in ("en", "fr"):
        if lang in found:
            continue
        if lang not in candidates:
            updates[f"description_{lang}"] = _translate_text(candidates[source_lang], lang)
        if updates.get(f"description_{lang}", candidates.get(lang)):
            extra.append(f"description_translated={lang}")
    return AssessedOrgResult(**{**result, **updates, "flags": _set_description_flags(
        flags, "extracted", *extra)})


def use_own_initials(result: AssessedOrgResult, owned: list[tuple[str, str]], raw_name: str) -> AssessedOrgResult:
    """Name the organization with its initials when its own pages do.

    "Ontario Turtle Conservation Centre (OTCC)" on a page in *owned* gives that
    name. Initials only the model wrote are dropped: they must be on one of
    those pages or in *raw_name*.
    """
    name = result["canonical_name"]
    base, initials = split_official_initials(name)
    if initials is None and name.endswith((")", "]")):
        return result  # "(COCo)", "(Horizon Carrière)": already has a short name
    words = r"\s+".join(re.sub("['’]", "['’]", re.escape(word)) for word in base.split())
    written = re.compile(rf"(?<!\w)(?i:{words})\s*\(\s*[\"“«]?\s*([A-Z][A-Za-z0-9.&/-]{{1,14}})\s*[\"”»]?\s*\)")
    for _url, page in owned:
        for match in written.finditer(page):
            found = split_official_initials(f"{base} ({match.group(1)})")[1]
            if found and not _within_longer_name(page[: match.start()]):
                return _renamed(result, f"{base} ({found})")
    if initials and not any(
        re.search(rf"(?<!\w){re.escape(initials)}(?!\w)", text)
        for text in [raw_name or "", *(page for _url, page in owned)]
    ):
        return _renamed(result, base)
    return result


# Words that start a sentence or heading and are not part of the name after them.
_WORDS_BEFORE_A_NAME = frozenset("the le la les at about join welcome to our in from chez à au".split())


_ABBREVIATIONS = frozenset("st ste sts mt ft dr mr mrs ms".split())


def _within_longer_name(before: str) -> bool:
    """The text before a name ends in a capitalized word: "Ontario" Arts Council."""
    word = re.search(r"(\w[\w'’.-]*)(?:[ \t]+|[ \t]*\r?\n[ \t]*)$", before[-60:])
    if not word or not word[1][0].isupper():
        return False
    # A heading on the line above ("## About Us") is not a wrapped sentence.
    if "\n" in word[0] and before.rstrip().rsplit("\n", 1)[-1].lstrip().startswith("#"):
        return False
    # "We work in BC. Arts Council…" starts a new sentence; "St." and "J." do not.
    bare = word[1].rstrip(".").lower()
    ends_sentence = word[1].endswith(".") and len(bare) > 1 and "." not in bare and bare not in _ABBREVIATIONS
    return not ends_sentence and word[1].lower() not in _WORDS_BEFORE_A_NAME


def name_with_found_initials(name: str, result: AssessedOrgResult) -> str:
    """A saved *name*, plus the initials this run found for the same name."""
    found = result.get("canonical_name") or ""
    initials = split_official_initials(found)[1]
    if initials and not name.endswith((")", "]")) and make_cache_key(found) == make_cache_key(name):
        return f"{name} ({initials})"
    return name


def _renamed(result: AssessedOrgResult, name: str) -> AssessedOrgResult:
    if name == result["canonical_name"]:
        return result
    return AssessedOrgResult(**{**result, "canonical_name": name, "slug": generate_slug(name)})


# This run read none of the organization's own pages (search found none and
# nothing was prefetched), so it cannot overrule text verified there before.
OWN_PAGES_UNREAD = "own_pages_unread"
# Of its own pages, it read only policy / careers pages or documents, where a
# description is not looked for: the same, for the description only.
DESCRIPTION_PAGES_UNREAD = "description_pages_unread"


def _text_flag(flag: object, field: str) -> bool:
    return isinstance(flag, str) and flag.startswith((f"{field} via=", f"{field}_"))


def _stored_verified(org: dict, field: str) -> set[str]:
    """The languages of the stored description / mission found on the org's own pages.

    ``<field>_source=<url>`` covers the stored text except a language flagged
    ``<field>_translated=<lang>``; ``<field>_source_<lang>=<url>`` covers that
    language only. A page link, not "search": a match somewhere in the search
    results may have been another site's text.
    """
    details = org.get("sse_details")
    flags = [f for f in (details.get("flags") if isinstance(details, dict) else None) or [] if isinstance(f, str)]

    def on_page(prefix: str) -> bool:
        return any(f.startswith(prefix) and "://" in f for f in flags)

    langs = {lang for lang in ("en", "fr") if on_page(f"{field}_source_{lang}=")}
    if on_page(f"{field}_source="):
        langs |= {lang for lang in ("en", "fr") if f"{field}_translated={lang}" not in flags}
    return langs


def _restore_stored_text_flags(details: dict, org: dict, kept: dict[str, set[str]]) -> dict:
    """Put back the stored provenance flags of the texts kept from the row
    (*kept*: field → languages kept), without those of a cleared language."""
    stored = (org.get("sse_details") or {}).get("flags") or []
    flags = [f for f in details.get("flags") or [] if not any(_text_flag(f, x) for x in kept)]
    for f in stored:
        field = next((x for x in kept if _text_flag(f, x)), None)
        if field is None:
            continue
        cleared = [lang for lang in ("en", "fr") if lang not in kept[field]]
        if any(f.startswith((f"{field}_source_{lang}=", f"{field}_translated={lang}")) for lang in cleared):
            continue
        flags.append(f)
    return {**details, "flags": flags}
MEMBERSHIP_STATES = ("open", "closed", "unconfirmed")
# A non-profit's strong_yes lowered to weak_yes: its members are not shown to vote.
RATING_CAPPED_FLAG = "rating_capped: membership not confirmed open"
MEMBERSHIP_FLAG = "membership="
MEMBER_GOVERNED_CATEGORY = "GOV_4"


def _parse_membership(raw: Any) -> str | None:
    value = str(raw or "").strip().lower()
    return value if value in MEMBERSHIP_STATES else None


def membership_flag(flags: list[str] | None) -> str | None:
    """The stored membership state (open / closed / unconfirmed), if any."""
    for flag in flags or []:
        if isinstance(flag, str) and flag.startswith(MEMBERSHIP_FLAG):
            state = flag[len(MEMBERSHIP_FLAG):].strip()
            if state in MEMBERSHIP_STATES:
                return state
    return None


def verify_membership(result: AssessedOrgResult, owned: list[tuple[str, str]]) -> AssessedOrgResult:
    """Record who a non-profit's voting members are, on its own word only.

    Member-Governed Non-Profit (GOV_4) means governance by members wider than
    the board (Quebec Loi sur l'économie sociale, art. 3). The model's "open"
    or "closed" stands only if its quoted evidence appears word for word on the
    organization's own pages (*owned*); otherwise it is ``unconfirmed`` and the
    org stays in its GOV_4 subtype until someone checks. ``closed`` with
    evidence (directors are the only members) moves it to EXCLUDED_NON_SSE.
    Flags: ``membership=<state>``, ``membership_source=<url>``, and
    ``membership_unverified`` when a claim had no evidence on its pages.
    """
    flags = [f for f in (result.get("flags") or [])
             if not (isinstance(f, str) and f.startswith(("membership=", "membership_source=",
                                                           "membership_unverified")))]
    subtype = result.get("governance_subtype") or ""
    state = result.get("membership") or "unconfirmed"
    quote = (result.get("membership_evidence") or "").strip()
    if subtype == EXCLUDED_SUBTYPE and state == "closed":
        # The model excluded a non-profit for its membership itself, against
        # MEMBERSHIP RULES. With its quote on the org's pages that is the
        # verified closed case: record it. Without, the exclusion stays (its
        # GOV_4 subtype and SSE rating cannot be restored without inventing
        # them) but reads unconfirmed, so membership_review lists it to check.
        source = _membership_source(quote, owned)
        if not source:
            flags += ["membership_unverified", f"{MEMBERSHIP_FLAG}unconfirmed"]
            return AssessedOrgResult(**{**result, "membership": "unconfirmed",
                                        "membership_evidence": None, "flags": flags})
        return _record_membership(result, flags, "closed", quote, source)
    if not subtype.startswith(MEMBER_GOVERNED_CATEGORY + "_"):
        return AssessedOrgResult(**{**result, "membership": None, "membership_evidence": None,
                                    "flags": flags})
    source = None
    if state != "unconfirmed":
        source = _membership_source(quote, owned)
        if not source:
            logger.info("Membership %r for %s not shown on its own pages; unconfirmed",
                        state, result.get("canonical_name"))
            flags.append("membership_unverified")
            state, quote = "unconfirmed", ""
    result = _record_membership(result, flags, state, quote, source)
    if state == "closed":
        result = _demote_org_to_excluded_no(
            result, "governance_gate: directors are the only members (closed membership)")
    elif state != "open" and result.get("sse_rating") == "strong_yes":
        # Member governance is part of what makes a non-profit a strong case:
        # without its own word that members vote, it is a weak yes.
        result = AssessedOrgResult(**{**result, "sse_rating": "weak_yes",
                                      "flags": [*(result.get("flags") or []), RATING_CAPPED_FLAG]})
    return result


def _record_membership(result: AssessedOrgResult, flags: list, state: str,
                       quote: str, source: str | None) -> AssessedOrgResult:
    """Set the membership flags, and its evidence when the quote was found."""
    flags = [*flags, f"{MEMBERSHIP_FLAG}{state}"]
    updates: dict = {"membership": state, "membership_evidence": quote or None}
    if source:
        flags.append(f"membership_source={source}")
        updates["evidence"] = {**(result.get("evidence") or {}),
                               "membership": {"state": state, "quote": quote, "source_url": source}}
    return AssessedOrgResult(**{**result, **updates, "flags": flags})


def keep_stored_membership(result: AssessedOrgResult, org: dict) -> AssessedOrgResult:
    """A run that read none of the org's own pages keeps its verified membership.

    Like a verified description (see OWN_PAGES_UNREAD), membership found on the
    org's pages earlier is not overruled by a run that could not read them:
    its flags and quote are restored, and a verified closed membership keeps
    the org excluded.
    """
    flags = list(result.get("flags") or [])
    details = org.get("sse_details") if isinstance(org.get("sse_details"), dict) else {}
    stored_flags = [f for f in details.get("flags") or [] if isinstance(f, str)]
    record = details.get("membership") if isinstance(details.get("membership"), dict) else {}
    source = next((f.split("=", 1)[1] for f in stored_flags if f.startswith("membership_source=")), None)
    state = next((f.split("=", 1)[1] for f in stored_flags if f.startswith(MEMBERSHIP_FLAG)), None)
    if (OWN_PAGES_UNREAD not in flags or not source or state not in ("open", "closed")
            or any(isinstance(f, str) and f.startswith("membership_source=") for f in flags)):
        return result
    flags = [f for f in flags if not (isinstance(f, str) and f.startswith(
        (MEMBERSHIP_FLAG, "membership_source=", "membership_unverified")))]
    result = _record_membership(result, flags, state, str(record.get("quote") or ""), source)
    if state == "closed":
        result = _demote_org_to_excluded_no(
            result, "governance_gate: directors are the only members (closed membership)")
    elif RATING_CAPPED_FLAG in (result.get("flags") or []):
        # Its members were shown to vote before: the cap this run applied goes.
        result = AssessedOrgResult(**{**result, "sse_rating": "strong_yes", "flags": [
            f for f in result.get("flags") or [] if f != RATING_CAPPED_FLAG]})
    return result


def _prefetched_owned(prefetched: str, website: str | None) -> list[tuple[str, str]]:
    """The org's own pages in prefetched text.

    Plain page text is its website. Text in search-result form ("title | url"
    blocks) may mix in other sites, so only the org's own blocks count.
    """
    headers = re.findall(r"(?m)^([^\n]*) \| (https?://\S+)[ \t]*$", prefetched)
    if not headers:
        return [(website or "", prefetched)]
    return org_owned_text(prefetched, [{"title": t, "url": u} for t, u in headers], website)


# A few generic words ("Members", "Board of Directors") are on almost every
# non-profit site; membership evidence must be a real statement.
_MIN_MEMBERSHIP_EVIDENCE_WORDS = 5


def _membership_source(quote: str, owned: list[tuple[str, str]]) -> str | None:
    """URL of the org's own page that has *quote* word for word, if long enough."""
    if len(quote.split()) < _MIN_MEMBERSHIP_EVIDENCE_WORDS:
        return None
    return next((u for u, page in owned if _in_read_text(quote, page)), None)


# Flag prefix → result key prefix, for the two texts kept in the org's own words.
_OWN_WORDS_FIELDS = (("description", "description"), ("mission", "mission_statement"))


def use_published_other_language(
    result: AssessedOrgResult,
    owned: list[tuple[str, str]],
    *,
    fetch_direct=None,
    complete=None,
) -> AssessedOrgResult:
    """Replace a translated description or mission with the employer's own.

    When only one language was found in the organization's own words, the
    other is a translation (``<field>_translated=<lang>``). If the page the
    found text is on links to its other-language version, the passage there
    replaces the translation, flagged ``<field>_source_<lang>=<url>``.
    """
    from utils.org_values import find_other_language_text

    flags = list(result.get("flags") or [])
    updates: dict = {}
    for field, key in _OWN_WORDS_FIELDS:
        translated = next((f for f in flags if isinstance(f, str) and f.startswith(f"{field}_translated=")), None)
        lang = translated.split("=", 1)[1] if translated else None
        if lang not in ("en", "fr"):
            continue
        src = "fr" if lang == "en" else "en"
        text = result.get(f"{key}_{src}")
        if not isinstance(text, str) or not text.strip():
            continue
        url = next((f.split("=", 1)[1] for f in flags
                    if isinstance(f, str) and f.startswith(f"{field}_source=") and "://" in f), None)
        url = url or next((u for u, page in owned if u and _in_read_text(text, page)), None)
        if not url:
            continue
        found = find_other_language_text(result.get("canonical_name") or "", text, url, lang,
                                         fetch_direct=fetch_direct, complete=complete)
        if not found or len(found[0]) > dict(_LENGTH_LIMITED_FIELDS)[f"{key}_{lang}"]:
            # Too long to keep whole: cutting it would no longer be its own
            # words, so the flagged translation stays.
            continue
        updates[f"{key}_{lang}"] = found[0]
        flags = [f for f in flags if f != translated] + [f"{field}_source_{lang}={found[1]}"]
    if not updates:
        return result
    return AssessedOrgResult(**{**result, **updates, "flags": flags})


_LOCALE_FIELD_PAIRS = (
    ("description_en", "description_fr"),
    ("mission_statement_en", "mission_statement_fr"),
    ("sse_reasoning_en", "sse_reasoning_fr"),
)


def _translate_text(text: str, target_lang: str) -> str | None:
    provider = get_sse_provider()
    if not provider:
        logger.error("No LLM provider available for translation")
        return None

    try:
        lang_name = "English" if target_lang == "en" else "French"
        prompt = f"Translate the following text into {lang_name}. Output ONLY the translated text, nothing else.\n\n{text}"
        response = provider.complete(prompt, json_mode=False)
        return response.strip()
    except Exception as e:
        logger.error("Failed to translate text to %s: %s", target_lang, e)
        return None


def _enforce_locale_correctness(result: AssessedOrgResult) -> AssessedOrgResult:
    """Ensure _en fields contain English and _fr fields contain French.

    The LLM sometimes returns French text in both the _en and _fr slots (or
    vice-versa).  This guard uses lightweight marker-based detection to:
    1. Swap if the locales are simply reversed.
    2. Move the wrong-locale copy to the correct field and translate the text for the missing field.
    """
    updates: dict = {}

    for en_key, fr_key in _LOCALE_FIELD_PAIRS:
        en_val = result.get(en_key)
        fr_val = result.get(fr_key)
        if not en_val and not fr_val:
            continue

        # Only attempt detection on sufficiently long strings (20+ chars)
        en_lang = _detect_text_language(en_val).language if en_val and len(en_val) >= 20 else None
        fr_lang = _detect_text_language(fr_val).language if fr_val and len(fr_val) >= 20 else None

        # Case 1: straight swap — _en holds French, _fr holds English
        if en_lang == "fr" and fr_lang == "en":
            updates[en_key] = fr_val
            updates[fr_key] = en_val
            logger.info(
                "Swapped locales for %s/%s (were reversed) on %s",
                en_key, fr_key, result.get("canonical_name"),
            )
            continue

        # Case 2: _en is French but _fr is also French (or missing) — move _en → _fr, translate _en
        if en_lang == "fr" and fr_lang != "en":
            if not fr_val:
                updates[fr_key] = en_val
            translated = _translate_text(en_val, "en")
            if translated:
                updates[en_key] = translated
            else:
                logger.warning(
                    "Translation to 'en' failed for %s/%s on %s; keeping original value",
                    en_key, fr_key, result.get("canonical_name"),
                )
            logger.info(
                "Moved %s→%s (was French) and translated to English on %s",
                en_key, fr_key, result.get("canonical_name"),
            )
            continue

        # Case 3: _fr is English but _en is also English (or missing) — move _fr → _en, translate _fr
        if fr_lang == "en" and en_lang != "fr":
            if not en_val:
                updates[en_key] = fr_val
            translated = _translate_text(fr_val, "fr")
            if translated:
                updates[fr_key] = translated
            else:
                logger.warning(
                    "Translation to 'fr' failed for %s/%s on %s; keeping original value",
                    fr_key, en_key, result.get("canonical_name"),
                )
            logger.info(
                "Moved %s→%s (was English) and translated to French on %s",
                fr_key, en_key, result.get("canonical_name"),
            )
            continue

    if updates:
        return AssessedOrgResult(**{**result, **updates})
    return result


def _apply_website_known_guard(
    result: AssessedOrgResult,
    known_website: str | None,
) -> AssessedOrgResult:
    """Allow website updates when discovered via grounding.

    Previously, this function always preferred known_website to prevent LLMs from
    inventing URLs. However, now that we use Tavily grounding and location validation,
    discovered websites are trustworthy and should replace potentially incorrect known URLs.

    The function now:
    1. Uses discovered website if found (from Tavily grounding)
    2. Falls back to known website only if no discovered website found
    3. Flags mismatches for auditing purposes
    """
    known = known_website.strip() if known_website else None

    discovered = result.get("website")
    discovered_clean = discovered.strip() if discovered else None

    if not discovered_clean:
        # No discovered website - fall back to known
        if flags := result.get("flags"):
            if not any("website" in str(f).lower() for f in flags):
                flags_list = list(flags)
                flags_list.append("website_not_found")
                result = AssessedOrgResult(**{**result, "flags": flags_list})
        return result if not known else AssessedOrgResult(**{**result, "website": known})

    # Discovered website exists - use it (trust Tavily + location validation)
    if known:
        discovered_domain = extract_domain(discovered_clean) or ""
        known_domain = extract_domain(known) or ""
        if discovered_domain and known_domain and discovered_domain != known_domain:
            # Flag that we're updating the website
            flags = list(result.get("flags") or [])
            flags.append(f"website_updated: {known_domain} -> {discovered_domain}")
            result = AssessedOrgResult(**{**result, "flags": flags})

    # Use discovered website
    return result


def _apply_org_sse_governance_guard(result: AssessedOrgResult) -> AssessedOrgResult:
    """Force 'no' when the model says Yes but governance is EXCLUDED_NON_SSE."""
    if result["sse_rating"] == "no":
        return result
    if result.get("governance_subtype") != EXCLUDED_SUBTYPE:
        return result

    flags = list(result.get("flags") or [])
    flags.append(
        "governance_gate: EXCLUDED_NON_SSE cannot be SSE yes"
    )
    return AssessedOrgResult(
        **{
            **result,
            "sse_rating": "no",
            "flags": flags,
        }
    )


# Corporate legal suffixes that often mark private companies; many Canadian
# charities also use Inc., so demotion also requires missing charity registration
# evidence (see _apply_private_company_sse_guard).
_CORP_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:inc\.?|incorporated|ltd\.?|limited|llc|corp\.?|corporation|s\.?a\.?|"
    r"gmbh|plc)\b",
    re.IGNORECASE,
)

# Explicit private / commercial ownership signals in model text.
# Shareholders: positive ownership only — do not match "without shareholders".
# "for-profit" must not match inside "not-for-profit" / "not for profit".
# Evidence text is normalized first (hyphen variants → "-", whitespace runs →
# one space) — see _org_assessment_evidence_blob.
_PRIVATE_COMPANY_EVIDENCE_RE = re.compile(
    r"(?<!not[- ])for[- ]profits?|private(?:ly)?[- ]owned|private company|private business|"
    r"founder[- ]owned|owner[- ]operated|"
    r"(?:with|has|have)\s+(?:private\s+)?shareholders?|shareholder[- ]owned|"
    r"commercial (?:music|arts|education|school|program|enterprise)|"
    r"fee[- ]based (?:private|commercial)|tuition[- ]based|"
    r"privately (?:operated|run|owned)|conventional (?:for[- ]profit|private)",
    re.IGNORECASE,
)

# Charity / nonprofit registration — strongest keep signal for the
# private-company gate (CRA / letters patent / etc.).
_CHARITY_REGISTRATION_EVIDENCE_RE = re.compile(
    r"registered charity|charitable (?:status|registration|number|organization)|"
    r"charity (?:number|registration|status)|CRA\b|canada revenue|"
    r"501\s*\(\s*c\s*\)|non[- ]distribution|without share capital|"
    r"letters patent|incorporated as a (?:non[- ]?profit|charity)|"
    r"nonprofit corporation|not[- ]for[- ]profit corporation|"
    r"cooperative(?:s)? (?:registration|incorporation)|credit union",
    re.IGNORECASE,
)

# Strong soft nonprofit / public-benefit cues — keep Inc./Ltd. suffix-only
# Yes without demanding CRA boilerplate. Bare "nonprofit"/"charity"/
# "mission-driven"/bare "directors" are NOT enough (models invent those).
# Applied only after private/commercial demotion has already been checked.
_SOFT_NONPROFIT_EVIDENCE_RE = re.compile(
    r"public[- ]benefit|community (?:benefit|mission|service)|"
    r"volunteer board|without (?:private )?shareholders?|"
    r"volunteer[- ](?:run|led|based|driven|center|centre|organization)|"
    r"(?:staffed|composed|operated)\s+(?:by|mainly by|primarily by)\s+volunteers?|"
    r"non[- ]?profit(?:able)?(?:\s+organization)?|"
    r"not[- ]for[- ]profit(?:able)?(?:\s+organization)?|"
    r"charitable\s+(?:mission|purpose|aims?)|"
    r"community[- ]based\s+(?:organization|service)|social\s+(?:mission|purpose)|"
    r"serves?\s+the\s+(?:community|public)|community\s+solidarity",
    re.IGNORECASE,
)


# Soft hyphen, Unicode hyphens/dashes, minus sign, small/full-width hyphen-minus.
_HYPHEN_VARIANTS_RE = re.compile("[\u00ad\u2010-\u2015\u2212\ufe63\uff0d]")


def _org_assessment_evidence_blob(result: AssessedOrgResult) -> str:
    """Model explanation text, normalized so phrase regexes see one spelling."""
    parts = [
        result.get("sse_reasoning_en") or "",
        result.get("sse_reasoning_fr") or "",
        " ".join(str(x) for x in (result.get("flags") or [])),
        # A label that denies something ("Registered charity: not found") is
        # not evidence for it.
        " ".join(str(x) for x in (result.get("must_haves_met") or []) if not _says_not_met(str(x))),
        " ".join(str(x) for x in (result.get("nice_to_haves_met") or []) if not _says_not_met(str(x))),
    ]
    blob = _HYPHEN_VARIANTS_RE.sub("-", " ".join(parts))
    return re.sub(r"\s+", " ", blob)


def _demote_org_to_excluded_no(
    result: AssessedOrgResult,
    flag: str,
) -> AssessedOrgResult:
    flags = list(result.get("flags") or [])
    flags.append(flag)
    # Subtype changed → drop model confidence/reasoning that described the
    # previous classification (see _result_to_db_fields gate comparison).
    subtype_changed = result.get("governance_subtype") != EXCLUDED_SUBTYPE
    return AssessedOrgResult(
        **{
            **result,
            "sse_rating": "no",
            "governance_subtype": EXCLUDED_SUBTYPE,
            "governance_category": EXCLUDED_CATEGORY,
            "governance_confidence": (
                None if subtype_changed else result.get("governance_confidence")
            ),
            "governance_reasoning": (
                None if subtype_changed else result.get("governance_reasoning")
            ),
            "flags": flags,
        }
    )


def _apply_private_company_sse_guard(
    result: AssessedOrgResult,
    raw_name: str,
) -> AssessedOrgResult:
    """Demote Yes when evidence is private/commercial without charity signals.

    Catches models that invent GOV_4 / weak_yes for commercial Inc./Ltd.
    businesses (e.g. fee-based private music/education schools).

    Order: registration keep → private/commercial demotion → strong soft
    keep for suffix-only cases → corp-suffix demotion. Soft cues must not
    override explicit private/commercial ownership language. Bare
    nonprofit/charity fluff is not enough to keep an Inc. Yes. Coops,
    mutuals, and democratic unions with corp suffixes are kept.
    """
    if result["sse_rating"] not in ("strong_yes", "weak_yes"):
        return result

    name = (raw_name or result.get("canonical_name") or "").strip()
    blob = _org_assessment_evidence_blob(result)
    subtype = result.get("governance_subtype")

    # Strongest keep: CRA / letters patent / charity registration.
    if _CHARITY_REGISTRATION_EVIDENCE_RE.search(blob):
        return result

    # Private/commercial ownership wins over soft mission/board language.
    if _PRIVATE_COMPANY_EVIDENCE_RE.search(blob):
        return _demote_org_to_excluded_no(
            result,
            "private_company_gate: private/for-profit evidence without "
            "charity/nonprofit registration → EXCLUDED_NON_SSE, rating=no",
        )

    # Strong soft cues (volunteer board, public-benefit, without shareholders,
    # community benefit/mission/service) keep real Inc. charities without CRA.
    if _SOFT_NONPROFIT_EVIDENCE_RE.search(blob):
        return result

    # Inc./Ltd./Corp. without coop/mutual/union governance and without
    # registration or strong soft evidence — treat as conventional private.
    coop_or_mutual_or_union = (
        isinstance(subtype, str)
        and (
            subtype.startswith("GOV_1_")
            or subtype.startswith("GOV_2_")
            or subtype == "GOV_5_3_DEMOCRATIC_UNION"
        )
    )
    if _CORP_LEGAL_SUFFIX_RE.search(name) and not coop_or_mutual_or_union:
        return _demote_org_to_excluded_no(
            result,
            "private_company_gate: corporate legal suffix (Inc./Ltd./Corp.) "
            "without charity/nonprofit registration or strong nonprofit "
            "evidence → EXCLUDED_NON_SSE, rating=no",
        )

    return result


# Community arts names wrongly typed as government from a place-name alone.
_COMMUNITY_ARTS_NAME_RE = re.compile(
    r"\b(?:orchestra|philharmonic|symphony|choir|chorale|"
    r"community (?:theatre|theater|band|chorus)|"
    r"wind (?:orchestra|ensemble|band))\b",
    re.IGNORECASE,
)
_EXPLICIT_GOVERNMENT_EVIDENCE_RE = re.compile(
    r"municipal (?:department|agency|government|employer|parks)|"
    r"city (?:department|agency)|town (?:council|department)|"
    r"public[- ]sector|crown corp|"
    r"statutory|created by (?:statute|legislation|government)|"
    r"appointed by (?:a )?(?:minister|council|cabinet|public authority)|"
    r"school board|public hospital authority|hospital authority|"
    r"government (?:agency|department|body)|"
    r"provincial (?:agency|ministry)|federal (?:agency|department)",
    re.IGNORECASE,
)
# Overturn EXCLUDED-as-government only when the explanation shows the place name
# was the *basis* for that label. Merely mentioning a place name — or rejecting
# it as evidence ("the city name is geographic branding") — does not match.
_PLACE_NAME_BASIS_RE = re.compile(
    r"\b(?<!not )(?:because|since|given|due to|based (?:solely |only )?on|inferred from)\s+"
    r"(?:of\s+)?(?:the\s+|its\s+)?(?:city|town|municipal|municipality|place|region)"
    r"[- ]?(?:name|in (?:the|its) name)\b|"
    r"\b(?<!not )(?:classified|labell?ed|typed|treated|categori[sz]ed) as (?:a |an )?"
    r"(?:public|government|municipal)\b[^.;]{0,40}?\b(?:from|by|after|per)\s+"
    r"(?:the\s+|its\s+)?(?:city|town|municipal|municipality|place|region)[- ]?name\b|"
    r"\b(?:city|town|municipal|municipality|place|region)[- ]?name\s+"
    r"(?:suggests|indicates|implies|shows|means|signals|makes it|points to)\s+"
    r"(?:(?:that\s+)?it\s+is\s+)?(?:a\s+|an\s+)?"
    r"(?:public|government|municipal)\b|"
    r"\b(?<!not )(?<!n't )(?:assumed|presumed|inferred) to be (?:a |an )?"
    r"(?:public|government|municipal)\b",
    re.IGNORECASE,
)
# The employer itself operates a public hospital: stays government even if the
# explanation also blames a place name. A hospital as venue, partner, or funder
# ("concerts at the public hospital", "OHIP funding") does not match.
_PUBLIC_HOSPITAL_OPERATOR_RE = re.compile(
    r"\b(?:it|this|the (?:organization|organisation|employer|entity|org))\s+"
    r"(?:is|operates|runs|manages)\s+(?:a |the )?(?:public )?hospital\b|"
    r"\b(?:is|as) (?:a |the )?(?:public )?hospital (?:operator|authority)\b|"
    r"\bministry[- ]run hospitals?\b",
    re.IGNORECASE,
)
# All three org must-haves (lowercased) — required before restoring Yes after a
# false place-name government exclusion. Purpose alone is not enough.
_ORG_MUST_HAVES_FOR_YES = frozenset(
    {
        "clear purpose beyond profit",
        "impact described intentionally",
        "organization's work contributes to social/community/environmental good",
    }
)


def _apply_community_arts_place_name_guard(
    result: AssessedOrgResult,
    raw_name: str,
) -> AssessedOrgResult:
    """Correct false EXCLUDED/government from city-in-name for community arts.

    Place names in orchestra/choir/theatre titles are geographic branding, not
    municipal employment. When the explanation shows the place name was the
    basis for exclusion, clear the false EXCLUDED subtype (leave unset — do not
    invent GOV_4_1_MEMBER_NPO without membership-control evidence). Restore a
    Yes floor only when every org must-have is met (place-name was the sole
    automatic No). An employer that operates a public hospital stays excluded/no.
    """
    if result.get("governance_subtype") not in (EXCLUDED_SUBTYPE, None):
        return result

    name = (raw_name or result.get("canonical_name") or "").strip()
    if not _COMMUNITY_ARTS_NAME_RE.search(name):
        return result

    blob = _org_assessment_evidence_blob(result)
    if _PUBLIC_HOSPITAL_OPERATOR_RE.search(blob):
        return result
    if _EXPLICIT_GOVERNMENT_EVIDENCE_RE.search(blob):
        return result
    if not _PLACE_NAME_BASIS_RE.search(blob):
        return result

    flags = list(result.get("flags") or [])
    flags.append(
        "place_name_guard: community arts org — city/place in name is not "
        "municipal/government evidence; cleared false EXCLUDED subtype"
    )
    must_haves = {
        _allowed_criterion_key(str(m), _ORG_MUST_HAVES_FOR_YES)
        for m in (result.get("must_haves_met") or [])
    }
    new_rating = result.get("sse_rating") or "no"
    if new_rating == "no" and _ORG_MUST_HAVES_FOR_YES.issubset(must_haves):
        new_rating = "weak_yes"
        flags.append(
            "place_name_guard: restored weak_yes for community arts org after "
            "false government exclusion (all org must-haves met)"
        )
    sector = result.get("sector_id")
    if sector in (
        None,
        "community-development-philanthropy-volunteering",
        "community-civic-infrastructure",
        "other-nec",
    ):
        sector = "arts-culture-media"

    previous_subtype = result.get("governance_subtype")
    # Leave subtype unset: GOV_4_1_MEMBER_NPO requires voting-member evidence
    # the place-name correction alone does not establish.
    return AssessedOrgResult(
        **{
            **result,
            "governance_subtype": None,
            "governance_category": None,
            "governance_confidence": (
                None if previous_subtype is not None else result.get("governance_confidence")
            ),
            "governance_reasoning": (
                None if previous_subtype is not None else result.get("governance_reasoning")
            ),
            "sse_rating": new_rating,
            "sector_id": sector,
            "flags": flags,
        }
    )


_LENGTH_LIMITED_FIELDS: tuple[tuple[str, int], ...] = (
    ("description_en", _ORG_DESCRIPTION_MAX_CHARS),
    ("description_fr", _ORG_DESCRIPTION_MAX_CHARS),
    ("mission_statement_en", _ORG_MISSION_MAX_CHARS),
    ("mission_statement_fr", _ORG_MISSION_MAX_CHARS),
    ("sse_reasoning_en", _SSE_REASONING_MAX_CHARS),
    ("sse_reasoning_fr", _SSE_REASONING_MAX_CHARS),
)


def _fields_over_limit(result: AssessedOrgResult) -> dict[str, tuple[str, int]]:
    """Return {field: (text, max_chars)} for length-limited fields that overshoot."""
    over: dict[str, tuple[str, int]] = {}
    for field, max_chars in _LENGTH_LIMITED_FIELDS:
        value = result.get(field)
        if isinstance(value, str) and len(value) > max_chars:
            over[field] = (value, max_chars)
    return over


def _smart_truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    # find the last sentence boundary
    last_period = max(truncated.rfind('. '), truncated.rfind('! '), truncated.rfind('? '))
    if last_period > 0:
        return truncated[:last_period + 1]
    # fallback to last space
    last_space = truncated.rfind(' ')
    if last_space > 0:
        return truncated[:last_space] + '...'
    return truncated[:max_chars - 3] + '...'


def _parse_text_field(data: dict, key: str) -> str | None:
    val = data.get(key)
    if val:
        text = str(val).strip()
        return text or None
    return None


def _parse_website(raw: Any) -> str | None:
    """Keep http(s) employer-owned sites; allow social/marketplace as fallback.

    Previously rejected all shared domains (Facebook, LinkedIn, etc). Now allows
    them as valid web presences when they're the best available option, since
    many small organizations only have social media or marketplace pages.

    However, we still reject:
    - Link aggregators (Linktree, bit.ly)
    - Job boards and ATS platforms
    - Malformed URLs
    """
    if not raw:
        return None
    url = str(raw).strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url

    try:
        parsed = urlparse(url)
    except Exception:
        return None

    if parsed.scheme not in ("http", "https"):
        return None

    # Validate hostname exists and is not empty
    hostname = parsed.hostname
    if not hostname or not hostname.strip():
        return None

    # Basic hostname validation - must contain at least one dot and alphanumeric chars
    if "." not in hostname or not re.search(r"[a-z0-9]", hostname.lower()):
        return None

    # Reject link aggregators - these are NEVER valid org identities
    link_aggregators = {
        "linktr.ee",
        "bit.ly",
        "tinyurl.com",
        "t.co",
        "ow.ly",
        "buff.ly",
    }

    hostname_lower = hostname.lower().strip(".")
    if hostname_lower in link_aggregators:
        return None
    if any(hostname_lower.endswith("." + host) for host in link_aggregators):
        return None

    # Reject job boards and ATS platforms entirely - these are NOT valid org identifiers
    # Even with paths, these are job listing URLs, not organization websites
    # Only exception: Social media company pages (facebook.com/company, linkedin.com/company)
    # and ATS platforms with org-specific SUBDOMAINS (e.g., boards.greenhouse.io)
    # which are handled via the shared domain logic in extract_org_identity
    job_boards = {
        "indeed.com",
        "glassdoor.com",
        "charityvillage.com",
    }

    # Reject if it's a direct job board domain (with or without path)
    if hostname_lower in job_boards:
        return None
    if any(hostname_lower.endswith("." + host) for host in job_boards):
        # Allow ATS subdomains like boards.greenhouse.io, careers.greenhouse.io
        # These have org-specific paths and are tracked in shared domains
        # But reject direct subdomains of job boards (e.g., ca.indeed.com/jobs)
        return None

    return url


def _ensure_str_list(raw: Any) -> list[str]:
    return [str(item) for item in (raw if isinstance(raw, list) else [])]


def _clamp_confidence(raw: Any) -> float:
    if raw is None:
        return 0.5
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return 0.5


def _parse_localized_text(data: dict, key_en: str, key_fr: str, legacy_key: str) -> tuple[str | None, str | None]:
    """Prefer explicit *_en/*_fr; fall back to legacy monolingual key as English."""
    en = _parse_text_field(data, key_en)
    fr = _parse_text_field(data, key_fr)
    if en is None and fr is None:
        en = _parse_text_field(data, legacy_key)
    return en, fr


def _sanitize_llm_json(text: str) -> str:
    """Repair common LLM-produced JSON defects before json.loads.

    Known failure modes from Gemini/Groq when asked for JSON alongside markdown/grounding:

    1. **Backticks inside double-quoted strings (Pattern A)** — the model wraps any
       "code-like" token (URLs, slugs, IDs) in `` `inline code` `` backticks, then wraps
       the *whole thing* again in double quotes.  Example::

           "website": "`https://renewsafety.com`"

       This actually parses as valid JSON but leaves literal `` ` `` characters inside the
       value, which later break URL/domain checks.  We remove the wrapping backticks.

    2. **Bare backtick-delimited strings (Pattern B)** — the model occasionally drops the
       outer double quotes entirely and uses markdown backticks as a JSON string delimiter,
       which is *not* valid JSON.  Example::

           "website": `https://dhilmar.com`,
           "description_en": `Mining company "operating" the Éléonore mine`,

       This is the usual cause of ``Expecting value`` / ``Expecting property name`` errors
       at the property *after* a backtick-string, because the parser sees the closing
       backtick, doesn't recognize it as ending a string, and therefore misaligns every
       subsequent token.

    We apply Pattern A first (harmless, always safe), then Pattern B conservatively
    (only at `: ` value boundaries, where a JSON string value is expected).  If a
    best-effort parse still fails, we fall back to character-level backtick → quote
    substitution for the small class of responses where the model truly went
    backtick-happy everywhere.
    """
    if not text:
        return text

    # --- Pattern A: strip wrapping backticks inside a double-quoted string value. ---
    # Match "`thing`" where thing contains no quotes/newlines (avoids accidentally
    # matching nested content).  URLs, slugs, and short identifiers all fit this.
    text = re.sub(
        r'"`([^"`\n\r]+)`"',
        r'"\1"',
        text,
    )

    # --- Pattern B: replace bare backtick-delimited values that stand in for a JSON ---
    # string after a key.  Match: `: ` + optional whitespace + `` `content` ``
    # + (comma | closing brace/bracket | end-of-line/whitespace).
    #
    # Inside the backtick payload we allow any character EXCEPT an unescaped backtick,
    # and we collapse it into a double-quoted string while escaping any stray double
    # quotes already in the payload (Pattern B often contains unescaped quotes — e.g.
    # a sentence with the word "operating" inside backticks).
    def _rewrite_backtick_value(match: re.Match[str]) -> str:
        prefix = match.group(1)          # e.g. ':  '
        payload = match.group(2)         # content inside ``...``
        # Escape any double quotes or backslashes the payload already contained
        # (the model would have needed to escape them inside a real JSON string).
        escaped = payload.replace("\\", "\\\\").replace('"', '\\"')
        return f'{prefix}"{escaped}"'

    text = re.sub(
        r'(:\s*)`([^`]*)`',
        _rewrite_backtick_value,
        text,
    )

    return text


def _parse_response(response_text: str, raw_name: str) -> AssessedOrgResult | None:
    text = BaseGroundedClassifier._extract_json_block(response_text)

    data = None
    first_error: json.JSONDecodeError | None = None
    for attempt, candidate in enumerate((
        _sanitize_llm_json(text),
        text,
    )):
        try:
            data = json.loads(candidate)
            if attempt > 0:
                logger.info(
                    "OrganizationAssessor: _sanitize_llm_json salvaged parse for %r (attempt %s)",
                    raw_name, attempt + 1,
                )
            break
        except json.JSONDecodeError as exc:
            if first_error is None:
                first_error = exc
            # Last-ditch: wholesale backtick → double-quote swap only on retry 2.
            # Can technically produce an invalid parse if backticks appear inside prose,
            # but this catches the remaining tail of "all string delimiters are backticks"
            # responses and at this point json.loads is already failing anyway.
            if attempt == 1:
                try:
                    data = json.loads(candidate.replace("`", '"'))
                    logger.info(
                        "OrganizationAssessor: last-resort backtick→quote salvage succeeded for %r",
                        raw_name,
                    )
                    break
                except json.JSONDecodeError:
                    pass

    if data is None:
        logger.warning(
            "OrganizationAssessor: failed to parse JSON for %r: %s — response: %r",
            raw_name, first_error, response_text[:200],
        )
        return None

    if not isinstance(data, dict):
        logger.warning(
            "OrganizationAssessor: expected dict, got %s for %r",
            type(data).__name__, raw_name,
        )
        return None

    canonical_name = data.get("canonical_name")
    if not isinstance(canonical_name, str) or not canonical_name.strip():
        logger.warning(
            "OrganizationAssessor: empty canonical_name for %r",
            raw_name,
        )
        return None

    # Slug the cleaned name that is stored. If cleaning strips the whole
    # value, keep the previous nonempty-name fallback for both fields.
    stored_name = clean_organization_display_name(canonical_name) or canonical_name.strip()

    slug = _parse_text_field(data, "slug") or ""
    if not slug:
        slug = generate_slug(stored_name)
        logger.warning(
            "OrganizationAssessor: LLM returned no slug for canonical_name=%r raw_name=%r — generated slug=%r",
            stored_name, raw_name, slug,
        )

    description_en, description_fr = _parse_localized_text(
        data, "description_en", "description_fr", "description"
    )
    mission_en, mission_fr = _parse_localized_text(
        data, "mission_statement_en", "mission_statement_fr", "mission_statement"
    )
    reasoning_en, reasoning_fr = _parse_localized_text(
        data, "sse_reasoning_en", "sse_reasoning_fr", "sse_reasoning"
    )

    # Log what website the LLM returned (debug level to avoid routinely logging potentially sensitive fields)
    llm_website = data.get("website")
    logger.debug(f"LLM returned website field: {llm_website!r} for org {canonical_name}")

    result = AssessedOrgResult(
        canonical_name=stored_name,
        slug=slug,
        website=_parse_website(llm_website),
        description_en=description_en,
        description_fr=description_fr,
        mission_statement_en=mission_en,
        mission_statement_fr=mission_fr,
        sector_id=sector_id_from_model_answer(data.get("sector_id")),
        values_raw=None,
        values=[],
        values_source_url=None,
        sse_rating=_validate_sse_rating(data.get("sse_rating")),
        sse_confidence=_clamp_confidence(data.get("sse_confidence")),
        sse_reasoning_en=reasoning_en,
        sse_reasoning_fr=reasoning_fr,
        # Unknown labels are dropped only after the guards below: a label like
        # "Registered charity" is still evidence for them.
        must_haves_met=_strip_job_leaked_criterion_labels(
            _ensure_str_list(data.get("must_haves_met"))
        ),
        nice_to_haves_met=_strip_job_leaked_criterion_labels(
            _ensure_str_list(data.get("nice_to_haves_met"))
        ),
        flags=_ensure_str_list(data.get("flags")),
        public_language=_validate_public_language(data.get("public_language")),
        geographic_scope=_validate_geographic_scope(data.get("geographic_scope")),
        headquarters_municipality=_parse_text_field(data, "headquarters_municipality"),
        headquarters_province=_validate_province_code(_parse_text_field(data, "headquarters_province")),
        governance_subtype=normalize_subtype(data.get("governance_subtype_code")),
        governance_category=normalize_category(data.get("governance_category_id")),
        governance_confidence=_clamp_confidence(data.get("governance_confidence")),
        governance_reasoning=_parse_text_field(data, "governance_reasoning"),
        operational_tags=normalize_operational_tags(data.get("operational_tags")),
        membership=_parse_membership(data.get("membership")),
        membership_evidence=_parse_text_field(data, "membership_evidence"),
    )
    gated = _apply_org_sse_governance_guard(
        _enforce_provenance_nulls(
            _ensure_content_provenance_flags(result)
        )
    )
    # Place-name remaps government→nonprofit (+ Yes floor) before the private-
    # company gate so arts-derived Yes still faces Inc./commercial demotion.
    gated = _apply_community_arts_place_name_guard(gated, raw_name)
    gated = _apply_private_company_sse_guard(gated, raw_name)
    if gated is None:
        return None
    must, must_doubted = _keep_allowed_criterion_labels(
        gated.get("must_haves_met") or [], _ORG_MUST_HAVE_LABELS
    )
    nice, nice_doubted = _keep_allowed_criterion_labels(
        gated.get("nice_to_haves_met") or [], _ORG_NICE_TO_HAVE_LABELS
    )
    flags = list(gated.get("flags") or [])
    flags += list(dict.fromkeys(
        f"{CRITERION_TO_CONFIRM_FLAG}{' '.join(label.split())}" for label in must_doubted + nice_doubted
    ))
    return {**gated, "must_haves_met": must, "nice_to_haves_met": nice, "flags": flags}


def _append_language_provenance_flags(
    row: dict,
    *,
    language: str | None,
    via: str,
    reasons: tuple[str, ...] = (),
) -> None:
    """Record how organizations.language was chosen on sse_details.flags."""
    details = row.get("sse_details")
    if not isinstance(details, dict):
        details = {}
        row["sse_details"] = details
    else:
        # Copy so we don't mutate a shared prior dict in place.
        details = dict(details)
        row["sse_details"] = details

    flags = [
        f for f in (details.get("flags") or [])
        if isinstance(f, str) and not f.startswith("language")
    ]
    if language:
        flags.append(f"language:{language} via={via}")
    else:
        flags.append(f"language:unset via={via}")
    for reason in reasons[:6]:
        label = str(reason).strip()
        if not label:
            continue
        flag = f"language_reason:{label}"
        if flag not in flags:
            flags.append(flag)
    details["flags"] = flags


def _append_website_identity_flags(
    row: dict,
    website: str | None,
    identity: str | None,
) -> None:
    """Record website identity provenance on sse_details.flags.

    Tracks the type of website (employer_owned, marketplace, social_media, etc.)
    and the platform for shared hosting sites to enable filtering and review.
    """
    from utils.organization_cache import classify_identity_type, extract_platform

    details = row.get("sse_details")
    if not isinstance(details, dict):
        details = {}
        row["sse_details"] = details
    else:
        # Copy so we don't mutate a shared prior dict in place
        details = dict(details)
        row["sse_details"] = details

    # Remove existing website via/platform flags (preserve other website_* flags)
    flags = [
        f for f in (details.get("flags") or [])
        if isinstance(f, str)
        and not f.startswith("website via=")
        and not f.startswith("website_platform:")
    ]

    if not website:
        details["flags"] = flags
        return

    # Determine identity type
    identity_type = classify_identity_type(identity)

    # Add new website flags
    flags.append(f"website via={identity_type}")

    # Add platform detail for non-employer domains
    if identity_type not in {"employer_owned", "unknown", "invalid"}:
        platform = extract_platform(identity)
        if platform and platform != "unknown":
            flags.append(f"website_platform:{platform}")

    details["flags"] = flags


def _attach_org_language(
    row: dict,
    llm_public_language: str | None = None,
    force_lang: bool = False,
    fetch_web: bool = False,
) -> dict:
    """Set organizations.language from name/website signals, else public_language.

    Does not overwrite an already-populated language value unless *force_lang*
    is True. Objective signals (website metadata + name LLM) win;
    ``llm_public_language`` is a soft, research-derived model judgment used
    only as a tiebreaker when those are silent.

    Website fetching is off by default (insert/reassess stay offline); pass
    ``fetch_web=True`` from throttled backfills that intentionally probe sites.

    Always records provenance on ``sse_details.flags`` (``language:… via=…``
    and optional ``language_reason:…``), including when language is kept.
    """
    existing = row.get("language")
    if existing and not force_lang:
        _append_language_provenance_flags(
            row,
            language=str(existing),
            via="kept",
        )
        return row

    classification = classify_org_language(
        name=row.get("name"),
        website=row.get("website"),
        fetch_web=fetch_web,
    )
    lang = classification.language

    # An English name is a weak signal: English is a lingua franca in Canada, and
    # many French/bilingual orgs carry an English or language-neutral legal name.
    # A research-grounded public_language of fr/bilingual overrides a name-only
    # English guess. French/bilingual names and confirmed website evidence stay
    # authoritative.
    name_only_english = classification.source == "llm_name" and lang == "en"
    if llm_public_language in VALID_ORG_LANGUAGES and (
        lang is None or (name_only_english and llm_public_language != "en")
    ):
        row["language"] = llm_public_language
        _append_language_provenance_flags(
            row,
            language=llm_public_language,
            via="public_language",
            reasons=classification.reasons,
        )
        return row

    if lang:
        row["language"] = lang
        _append_language_provenance_flags(
            row,
            language=lang,
            via=classification.source,
            reasons=classification.reasons,
        )
        return row

    _append_language_provenance_flags(
        row,
        language=None,
        via=classification.source or "unknown",
        reasons=classification.reasons or ("insufficient_signal",),
    )
    return row


def _result_to_db_fields(result: AssessedOrgResult) -> dict:
    description_en = result["description_en"]
    description_fr = result["description_fr"]
    mission_en = result["mission_statement_en"]
    mission_fr = result["mission_statement_fr"]
    reasoning_en = result["sse_reasoning_en"]
    reasoning_fr = result["sse_reasoning_fr"]
    website = result.get("website")
    is_sse = result["sse_rating"] in ("strong_yes", "weak_yes")
    # Reconcile the model's governance pick against the SSE gate so the two can
    # never disagree: EXCLUDED_NON_SSE <=> is_sse false; an SSE verdict keeps a
    # valid SSE subtype (category derived) or stays null for re-assessment.
    governance_subtype, governance_category = resolve_governance(
        result.get("governance_subtype"),
        result.get("governance_category"),
        is_sse=is_sse,
    )
    # Confidence/reasoning describe the model's *original* subtype. If the gate
    # changed or dropped it, that metadata no longer matches the stored
    # classification (e.g. a worker-coop rationale next to EXCLUDED_NON_SSE), so
    # drop it rather than mislabel the resolved subtype.
    if governance_subtype == result.get("governance_subtype"):
        governance_confidence = result.get("governance_confidence")
        governance_reasoning = result.get("governance_reasoning")
    else:
        governance_confidence = None
        governance_reasoning = None
    fields = {
        "description_en": description_en,
        "description_fr": description_fr,
        # Prefer English, else French, for search/compat readers.
        "description": description_en or description_fr,
        "mission_statement_en": mission_en,
        "mission_statement_fr": mission_fr,
        "mission_statement": mission_en or mission_fr,
        "governance_subtype": governance_subtype,
        "governance_category": governance_category,
        "governance_confidence": governance_confidence,
        "governance_reasoning": governance_reasoning,
        "operational_tags": result.get("operational_tags") or [],
        "sector_id": result["sector_id"],
        "sse_rating": result["sse_rating"],
        "is_sse": is_sse,
        "sse_details": {
            "confidence": result["sse_confidence"],
            "reasoning": reasoning_en or reasoning_fr,
            "reasoning_en": reasoning_en,
            "reasoning_fr": reasoning_fr,
            "must_haves_met": result["must_haves_met"],
            "nice_to_haves_met": result["nice_to_haves_met"],
            "flags": result["flags"],
            "classified_at": datetime.now(timezone.utc).isoformat(),
            "governance_taxonomy": GOVERNANCE_TAXONOMY_VERSION,
            "reviewed": False,
            # The org's own words behind membership=open|closed (state, quote,
            # source_url); kept with the row, not only in the search text.
            "membership": (result.get("evidence") or {}).get("membership"),
            # The employer's own term for its values list when it used a
            # synonym ("what we stand for"); None when headed "Values".
            "values_described_as": ((result.get("evidence") or {}).get("values") or {}).get("described_as"),
        },
    }
    public_language = result.get("public_language")
    if public_language in VALID_ORG_LANGUAGES:
        fields["language"] = public_language
    # Persist employer-owned sites from assessor (+ known-website guard). Omitting
    # this field made re-assess / parity harnesses report website=None even when
    # Known website and Tavily evidence were available.
    if website and evidence_domain(website):
        fields["website"] = website
    # Published values (utils.org_values). None = the values step did not run or
    # failed: leave the stored check alone so a later run retries it.
    if result.get("values_raw") is not None:
        raw = list(result["values_raw"])
        fields["values_raw"] = raw
        fields["values_source_url"] = result.get("values_source_url")
        # Legacy text column: readable copy of the published list.
        fields["values"] = "; ".join(raw) if raw else None
        # Knowdell labels derived from that list; written with it or not at all.
        labels = result.get("values") or []
        fields["values_list"] = labels
        fields["values_rated"] = [{"value": v, "rank": i + 1} for i, v in enumerate(labels)] if labels else None
    return fields


_BILINGUAL_TEXT_KEYS = (
    "description_en",
    "description_fr",
    "mission_statement_en",
    "mission_statement_fr",
)


def _omit_null_locale_fields_from_update(updates: dict) -> dict:
    """Drop null bilingual columns so reassess does not wipe existing locale text."""
    out = {
        key: value
        for key, value in updates.items()
        if not (key in _BILINGUAL_TEXT_KEYS and value is None)
    }
    # Legacy search columns: only rewrite when at least one locale is present.
    if "description_en" in out or "description_fr" in out:
        legacy = out.get("description_en") or out.get("description_fr")
        if legacy:
            out["description"] = legacy
        else:
            out.pop("description", None)
    else:
        out.pop("description", None)

    if "mission_statement_en" in out or "mission_statement_fr" in out:
        legacy = out.get("mission_statement_en") or out.get("mission_statement_fr")
        if legacy:
            out["mission_statement"] = legacy
        else:
            out.pop("mission_statement", None)
    else:
        out.pop("mission_statement", None)
    return out


def _merge_sse_details_preserving_reasoning(
    updates: dict,
    previous_details: Any,
) -> dict:
    """Keep prior reasoning_* when the new assessor result left a locale blank."""
    details = updates.get("sse_details")
    if not isinstance(details, dict):
        return updates
    prev = previous_details if isinstance(previous_details, dict) else {}
    merged = dict(details)
    for key in ("reasoning_en", "reasoning_fr", "reasoning"):
        new_val = merged.get(key)
        old_val = prev.get(key)
        if (not isinstance(new_val, str) or not new_val.strip()) and isinstance(old_val, str) and old_val.strip():
            merged[key] = old_val
    merged["reasoning"] = (
        (merged.get("reasoning_en") if isinstance(merged.get("reasoning_en"), str) else None)
        or (merged.get("reasoning_fr") if isinstance(merged.get("reasoning_fr"), str) else None)
        or (merged.get("reasoning") if isinstance(merged.get("reasoning"), str) else None)
    )
    return {**updates, "sse_details": merged}


_ASSESSOR_SYSTEM = (
    "You are an expert at identifying organizations, finding their "
    "official employer-owned website, and "
    "evaluating Solidarity Economy alignment of the ORGANIZATION "
    "(not job-posting completeness). "
    "The organization name, Known website, and SOURCE DESCRIPTION define the target entity. "
    "Do NOT replace the target organization with a different entity from search (e.g., matching a "
    "doctors' union when the target is a women's enterprise CED). "
    "Interpretive fields (is_sse, sector, language, governance_subtype_code, mission, "
    "website) "
    "must come from official-website / supporting web research of the actual target entity. "
    "SOURCE DESCRIPTION is an identity hint only: description_* is copied word for word "
    "from the organization's own pages, never from SOURCE DESCRIPTION. "
    "Org must_haves_met / nice_to_haves_met use only organization SSE criteria — "
    "never Transparent compensation, Clear job expectations, or other job-ad must-haves."
)

# Job-level must-have phrases that must never appear on org assessments.
_JOB_LEAKED_CRITERION_RE = re.compile(
    r"transparent\s+compensation|clear\s+job\s+expectations|"
    r"salary\s+disclosure|job\s+expectation|compensation\s+or\s+role\s+type|"
    r"unpaid\s+trial|volunteer\s+opportunity\s+disclosed",
    re.IGNORECASE,
)


def _strip_job_leaked_criterion_labels(labels: list[str]) -> list[str]:
    """Drop job-posting must-haves that models sometimes copy onto org assessments."""
    kept: list[str] = []
    for label in labels:
        if _JOB_LEAKED_CRITERION_RE.search(label):
            logger.info(
                "OrganizationAssessor: stripping job-leaked criterion label %r",
                label,
            )
            continue
        kept.append(label)
    return kept


# The organization criteria the prompt allows (ORG_EVALUATION_CRITERIA in
# utils/sse_prompts.py and _ORG_CRITERION_LABEL_RULES above), written the way
# _criterion_label_key turns a label into a comparable form. The short names
# used in _ORG_CRITERION_LABEL_RULES are listed too, since the model sees both.
_ORG_MUST_HAVE_LABELS = _ORG_MUST_HAVES_FOR_YES
_ORG_NICE_TO_HAVE_LABELS = frozenset(
    {
        "solidarity-driven culture",
        "solidarity culture",
        "participatory governance",
        "explicit sse governance model",
        "explicit sse governance model in public materials",
        "sse governance model",
        "investment in people",
        "mission reinvestment",
    }
)


def _criterion_label_key(label: str) -> str:
    """A label in lower case, without a leading number or an explanation.

    "4. Solidarity-driven culture - cooperation, mutual support" and
    "Solidarity-driven culture (cooperation)" both become
    "solidarity-driven culture".
    """
    key = label.strip().lower().replace("\u2019", "'").replace("organisation", "organization")
    key = re.sub(r"^\d+\s*[.)]\s*", "", key)  # leading "4." or "4)"
    # Cut an explanation after a colon, a long dash, " - " or "(". A plain
    # hyphen without spaces stays, so "solidarity-driven" is kept whole.
    key = re.split(r"\s*[:\u2013\u2014]\s*|\s+-\s+|\s*\(", key, maxsplit=1)[0]
    return " ".join(key.split()).rstrip(" .;,")


_NONPROFIT_WORDS = re.compile(r"\b(?:not[- ]for[- ]profit|non[- ]?profit|non[- ]governmental)\b")
# "no" before a Canadian charity number (9 digits then "RR" and 4 digits) is
# "number": "Registered charity: no. 123456789 RR0001". Nothing else is
# excused: a plain 9-digit business number isn't charity status, and "no 2023
# report", "no 20000 members" or "no. 5" still deny. A doubtful label goes to
# review rather than counting as met.
_NEGATION = r"(?:no(?!\.?\s*#?\s*\d{9}\s*rr\s*\d{4}\b)|not|none|lacks?|lacking|without|absent|missing|unclear|unknown|unproven|\w+n['\u2019]t)"
_NOT_MET = re.compile(rf"\b{_NEGATION}\b|\bnon-|\bun(?:clear|stated|known|proven|documented|confirmed|verified)")
# Any doubt in a label's explanation means the label isn't counted as met:
# a kept denial can lift a rating. The exceptions are met wordings the prompt
# itself uses: "not CSR/greenwashing", "not just marketing", "not private
# shareholders", "not as an afterthought", "without shareholders",
# "non-hierarchical". A contrast stops at "but", "and", "or", a comma or a
# semicolon, so "not just marketing but no outcome evidence" is still doubt.
_CONTRAST = re.compile(
    r"(?:\bnot\s+(?:just|only|merely|simply|(?:as\s+)?an?\s+afterthought|as\s+afterthought|csr"
    r"|greenwashing|marketing|(?:private\s+)?shareholders|investors?|investor-owned"
    r"|(?:primarily\s+)?profit[- ](?:driven|motivated|maximi[sz]ing))\b"
    r"|\bwithout\s+(?:private\s+)?(?:shareholders?|owners?|investors?)\b"
    r"|\bnon[- ](?:hierarchical|distribution|distributing))"
    r"(?:(?!\s(?:but|and|or|yet)\b)[^,;.])*"
)
_DOUBT = re.compile(
    rf"\b{_NEGATION}\b|\bnon-|\bun(?:clear|stated|known|proven|documented|confirmed|verified)\b"
    r"|\b(?:cannot|unable|nothing|absence|lack|insufficient|n/a|na)\b"
)


def _label_parts(label: str) -> tuple[str, str]:
    """(criterion words, explanation) of a label, lower-cased."""
    text = _NONPROFIT_WORDS.sub(" ", label.strip().lower().replace("\u2019", "'"))
    text = re.sub(r"^\d+\s*[.)]\s*", "", text)
    parts = re.split(r"\s*[:,\u2013\u2014]\s*|\s+-\s+|\s*\(", text, maxsplit=1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def _explanation_doubts(label: str) -> bool:
    """Whether a label's explanation has a doubt word outside the prompt's own contrasts."""
    explanation = _CONTRAST.sub(" ", _label_parts(label)[1])
    return bool(_DOUBT.search(explanation) or _UNSURE_WORDS.search(explanation))


def _says_not_met(label: str) -> bool:
    """Whether a label doubts or denies its criterion.

    "Unclear purpose beyond profit", "Participatory governance: not evident" and
    "…: unclear whether members vote" all do; "Impact described intentionally -
    not CSR/greenwashing" doesn't. A met label whose explanation happens to use
    such a word ("supports families of missing children") counts as doubting
    too: it isn't counted, and goes to review (see CRITERION_TO_CONFIRM_FLAG)
    so a person decides, because a kept denial could lift a rating.
    """
    criterion = _label_parts(label)[0]
    return bool(_NOT_MET.search(criterion) or _UNSURE_WORDS.search(criterion)) or _explanation_doubts(label)


def _allowed_criterion_key(label: str, allowed: frozenset[str]) -> str | None:
    """The allowed criterion a label names, or None.

    An exact match wins. A shortened or lengthened wording also counts when one
    contains the other ("Purpose beyond profit" names "clear purpose beyond
    profit"), as long as the shorter one is more than a word or two.
    """
    # "No participatory governance found", "Unclear purpose beyond profit" or
    # "Participatory governance: not evident" say the criterion is not met.
    if _says_not_met(label):
        return None
    return _named_criterion_key(label, allowed)


def _named_criterion_key(label: str, allowed: frozenset[str]) -> str | None:
    """The allowed criterion a label's words name, whatever its explanation says."""
    key = _criterion_label_key(label)
    if key in allowed:
        return key
    # The third must-have is long; a shortened form of it usually drops its start
    # ("Social good" is short, so this comes before the length check).
    if "social/community/environmental good" in key or "social good" in key:
        key = "organization's work contributes to social/community/environmental good"
        return key if key in allowed else None
    if len(key) < 12:
        return None
    matches = [a for a in allowed if key in a or (len(a) >= 12 and a in key)]
    # Several matches are short and long names of the same criterion
    # ("sse governance model" inside "explicit sse governance model"): take the longest.
    return max(matches, key=len) if matches else None


# "Unclear", "unknown"… doubt a criterion; "no", "not", "lacks"… deny it.
_UNSURE_WORDS = re.compile(
    r"\b(?:unclear|unknown|unproven|unstated|undocumented|unconfirmed|unverified"
    r"|uncertain|uncertaint(?:y|ies)|unsure|doubts?|doubtful|dubious|questionable|unverifiable"
    r"|unsubstantiated|nobody)\b"
    # "Cannot assess …", "Unable to find …": any verb after these is doubt.
    r"|\b(?:cannot|can't|could\s+not|couldn't|unable\s+to|failed\s+to)\s+\w+\b"
    r"|\b(?:insufficient|absence|n/a)\b"
)


def _only_doubted(label: str) -> bool:
    """Whether a label doubts its criterion without denying it outright.

    "Participatory governance: not evident" (doubt in the explanation) and
    "Unclear purpose beyond profit" both do; "No participatory governance" denies it.
    """
    criterion, explanation = _label_parts(label)
    if not (_NOT_MET.search(criterion) or _UNSURE_WORDS.search(criterion)):
        return _explanation_doubts(label)
    # "Unclear, no participatory governance" still denies it.
    unsure_only = not _NOT_MET.search(_UNSURE_WORDS.sub(" ", criterion))
    explanation = _CONTRAST.sub(" ", _UNSURE_WORDS.sub(" ", explanation))
    return unsure_only and not _NOT_MET.search(explanation)


# A label that names one of the criteria but doubts it
# ("Social good: supports families of missing children", "Participatory
# governance: not evident") isn't counted as met. It is recorded as
# "criterion_to_confirm=<label>" in the flags, and scripts/criterion_label_review.py
# lists those for a person to decide.
CRITERION_TO_CONFIRM_FLAG = "criterion_to_confirm="


def _doubted_criterion_key(label: str, allowed: frozenset[str]) -> str | None:
    """The allowed criterion a doubtful label names.

    "Unconfirmed purpose beyond profit" names its criterion without the doubt word.
    """
    text = label.lower().replace("\u2019", "'")
    return _named_criterion_key(re.sub(r"\s+", " ", _UNSURE_WORDS.sub(" ", text)).strip(), allowed)


# How each criterion is written when a person confirms it (short forms map to
# the full name).
_CRITERION_NAMES = {
    "clear purpose beyond profit": "Clear purpose beyond profit",
    "impact described intentionally": "Impact described intentionally",
    "organization's work contributes to social/community/environmental good":
        "Organization's work contributes to social/community/environmental good",
    "solidarity-driven culture": "Solidarity-driven culture",
    "solidarity culture": "Solidarity-driven culture",
    "participatory governance": "Participatory governance",
    "explicit sse governance model": "Explicit SSE governance model in public materials",
    "explicit sse governance model in public materials": "Explicit SSE governance model in public materials",
    "sse governance model": "Explicit SSE governance model in public materials",
    "investment in people": "Investment in people",
    "mission reinvestment": "Mission reinvestment",
}


def confirmed_criterion(label: str) -> tuple[str, str] | None:
    """("must_haves_met" or "nice_to_haves_met", the criterion's name) for a label
    a person confirmed as met, e.g. ("must_haves_met", "Clear purpose beyond profit")."""
    for field, allowed in (("must_haves_met", _ORG_MUST_HAVE_LABELS), ("nice_to_haves_met", _ORG_NICE_TO_HAVE_LABELS)):
        key = _doubted_criterion_key(label, allowed)
        if key:
            return field, _CRITERION_NAMES.get(key, key[0].upper() + key[1:])
    return None


def lists_criterion(labels: list[str], name: str) -> bool:
    """Whether a met-criteria list already names the same criterion as *name*."""
    allowed = _ORG_MUST_HAVE_LABELS | _ORG_NICE_TO_HAVE_LABELS
    target = _CRITERION_NAMES.get(_allowed_criterion_key(name, allowed) or "", name)
    # An older doubtful entry ("Unverified participatory governance") doesn't count.
    return any(
        not _only_doubted(str(m))
        and _CRITERION_NAMES.get(_allowed_criterion_key(str(m), allowed) or "", None) == target
        for m in labels
    )


def has_all_must_haves(labels: list[str]) -> bool:
    """Whether a must-haves list meets all three org must-haves."""
    met = {_allowed_criterion_key(str(m), _ORG_MUST_HAVES_FOR_YES) for m in labels}
    return _ORG_MUST_HAVES_FOR_YES.issubset(met)


def _keep_allowed_criterion_labels(
    labels: list[str], allowed: frozenset[str]
) -> tuple[list[str], list[str]]:
    """(kept, to confirm): labels that name an allowed criterion, ignoring case.

    The model sometimes invents its own criteria; those are dropped so the
    lists only ever hold the organization criteria the site uses. A label that
    names a criterion but whose explanation doubts it goes to "to confirm"
    instead of being dropped silently.
    """
    kept: list[str] = []
    to_confirm: list[str] = []
    for label in labels:
        if _allowed_criterion_key(label, allowed):
            kept.append(label)
        elif _only_doubted(label) and _doubted_criterion_key(label, allowed):
            logger.info("OrganizationAssessor: criterion label to confirm %r", label)
            to_confirm.append(label)
        else:
            logger.warning("OrganizationAssessor: dropping unknown criterion label %r", label)
    return kept, to_confirm


class OrganizationAssessor(BaseGroundedClassifier):
    """Single grounded LLM call: identifies org, maps values, produces SSE rating."""

    def __init__(self) -> None:
        self.provider = get_sse_provider()
        if not self.provider:
            raise SSEClassificationError(
                "SSE provider not available for OrganizationAssessor. "
                "Check API keys (GEMINI_API_KEY, GROQ_API_KEY, TAVILY_API_KEY)."
            )

    def assess(
        self,
        raw_name: str,
        municipality: str | None = None,
        province: str | None = None,
        job_title: str = "",
        description: str = "",
        known_website: str | None = None,
        *,
        existing_description: str | None = None,
        listing_notes: str | None = None,
        web_evidence: str | None = None,
    ) -> AssessedOrgResult | None:
        """Assess an organization, returning None when the attempt did not succeed.

        Use :meth:`assess_with_outcome` when the caller needs to know *why* an
        attempt failed (catch-up records that as a skip reason).
        """
        return self.assess_with_outcome(
            raw_name,
            municipality,
            province,
            job_title,
            description,
            known_website,
            existing_description=existing_description,
            listing_notes=listing_notes,
            web_evidence=web_evidence,
        ).result

    def assess_with_outcome(
        self,
        raw_name: str,
        municipality: str | None = None,
        province: str | None = None,
        job_title: str = "",
        description: str = "",
        known_website: str | None = None,
        *,
        existing_description: str | None = None,
        listing_notes: str | None = None,
        web_evidence: str | None = None,
    ) -> AssessmentOutcome:
        # Early rejection: private residences are not organizations
        import unicodedata
        if raw_name:
            nfd = unicodedata.normalize('NFD', raw_name.lower())
            norm_name = ''.join(c for c in nfd if not unicodedata.combining(c))
            if "private residence" in norm_name or "residence privee" in norm_name:
                logger.warning(
                    "OrganizationAssessor: rejecting 'private residence' - not an organization. Name: %r",
                    raw_name
                )
                return AssessmentOutcome(None, SKIP_REASON_PRIVATE_RESIDENCE)

        notes = listing_notes if listing_notes is not None else description
        # SOURCE DESCRIPTION = stored org/job about-text for description_* only.
        # Listing notes (legacy `description` arg) are identity hints — not SOURCE DESCRIPTION.
        source = existing_description if existing_description is not None else ""
        prompt = _build_assessment_prompt(
            raw_name,
            municipality,
            province,
            job_title,
            description=description,
            known_website=known_website,
            existing_description=source,
            listing_notes=notes,
        )
        prefetched = (web_evidence or "").strip()
        if prefetched:
            from llm.tavily_grounding import inject_grounding_evidence

            prompt = inject_grounding_evidence(prompt, prefetched)

        search_query = _build_search_query(
            raw_name,
            municipality,
            province,
            known_website=known_website,
            context_hint=source or notes,
        )
        prefer_hosts = None
        if known_website and evidence_domain(known_website):
            host = extract_domain(known_website)
            if host:
                prefer_hosts = [host]
        from llm.tavily_grounding import entity_require_terms

        require_terms = entity_require_terms(raw_name) or None
        # Prefetched website scrape replaces Tavily. SOURCE DESCRIPTION does NOT
        # suppress research — interpretive fields need web evidence; description_*
        # fill-from-search is gated in the prompt only.
        use_grounding = not prefetched
        evidence_sink: list[dict] = []
        try:
            response_text = self._call_provider_with_retry(
                provider=self.provider,
                prompt=prompt,
                system=_ASSESSOR_SYSTEM,
                task="sse",
                search_query=search_query if use_grounding else None,
                retries=1,
                prefer_hosts=prefer_hosts if use_grounding else None,
                require_terms=require_terms if use_grounding else None,
                use_grounding=use_grounding,
                evidence_sink=evidence_sink if use_grounding else None,
            )
        except (SSEClassificationError, LLMProviderError) as exc:
            logger.warning(
                "OrganizationAssessor LLM call failed for %r: %s",
                raw_name, exc,
            )
            return AssessmentOutcome(None, SKIP_REASON_LLM_ERROR)

        # Grounding sometimes silently fails, returning HTTP 200 with empty text.
        # Retry once without grounding as a fallback.
        if not response_text.strip():
            logger.warning(
                "OrganizationAssessor: empty response for %r — retrying without grounding",
                raw_name,
            )
            evidence_sink.clear()  # the answer used comes from a call with no search
            try:
                response_text = self._call_provider_with_retry(
                    provider=self.provider,
                    prompt=prompt,
                    system=_ASSESSOR_SYSTEM,
                    task="sse",
                    search_query=None,
                    retries=1,
                    use_grounding=False,
                )
            except (SSEClassificationError, LLMProviderError) as exc:
                logger.warning(
                    "OrganizationAssessor LLM retry (no grounding) failed for %r: %s",
                    raw_name, exc,
                )
                return AssessmentOutcome(None, SKIP_REASON_LLM_ERROR)

            if not response_text.strip():
                logger.warning(
                    "OrganizationAssessor: still empty response for %r after no-grounding retry",
                    raw_name,
                )
                return AssessmentOutcome(None, SKIP_REASON_EMPTY_RESPONSE)

        result = _parse_response(response_text, raw_name)
        if result is None:
            return AssessmentOutcome(None, SKIP_REASON_PARSE_FAILED)

        result = _enforce_locale_correctness(result)

        # Location validation: when we used grounding, validate that the discovered content
        # matches the expected location and name (regardless of whether we have a known_website)
        # Accept non-official sites as long as both name AND location match together
        if use_grounding:
            discovered_website = result.get("website")
            if discovered_website and evidence_domain(discovered_website):
                # --- Heuristic: skip location validation when the INPUT location is clearly garbage. ---
                # Examples:
                #   (municipality="NT", province="NT")     → mun is a prov code, parse failure
                #   (municipality="QC", province="QC")     → same
                #   (municipality=None, province=None)     → no info
                # Otherwise we build impossible-to-satisfy requirements (e.g. 2 terms
                # that can't both match) and incorrectly reject valid assessments.
                _valid_prov_codes = frozenset({
                    "AB","BC","MB","NB","NL","NS","NU","NT","ON","PE","QC","SK","YT",
                    "ME","NY","MI","WA","MN","ND","MT","VT","NH",
                })
                mun_s = (municipality or "").strip()
                prov_s = (province or "").strip()
                def _looks_like_prov_code(s: str) -> bool:
                    return len(s) <= 3 and s.upper() in _valid_prov_codes
                input_loc_is_useless = (
                    (not mun_s and not prov_s)
                    or (mun_s and _looks_like_prov_code(mun_s))
                    or (prov_s and mun_s.upper() == prov_s.upper() and _looks_like_prov_code(prov_s))
                )
                if not input_loc_is_useless:
                    # Build location terms to check (all lowercased and deduped so that
                    # e.g. "qc" and "QC" do not double-count as 2 distinct terms — since
                    # searchable_content is always lowercased, the uppercase variant
                    # could never match and inflated required_matches artificially.)
                    location_terms_set: set[str] = set()
                    if municipality:
                        for t in municipality.split():
                            tl = t.lower()
                            if len(tl) > 2:
                                location_terms_set.add(tl)
                    municipality_terms = {nfkd_to_ascii(t) for t in location_terms_set}
                    parent_city_terms = _parent_city_terms(municipality)
                    if province:
                        location_terms_set.add(province.lower())
                        # Full province/territory names in EN+FR (all 13 provinces + territories)
                        province_map = {
                            "ON": ["ontario"],
                            "QC": ["quebec", "québec"],
                            "BC": ["british columbia", "colombie britannique", "colombie-britannique"],
                            "AB": ["alberta"],
                            "MB": ["manitoba"],
                            "NB": ["new brunswick", "nouveau brunswick"],
                            "NL": ["newfoundland and labrador", "newfoundland", "terre-neuve", "terre-neuve-et-labrador"],
                            "NS": ["nova scotia", "nouvelle-ecosse", "nouvelle-écosse"],
                            "NU": ["nunavut"],
                            "NT": ["northwest territories", "territoires du nord-ouest"],
                            "PE": ["prince edward island", "ile-du-prince-edouard", "île-du-prince-édouard"],
                            "SK": ["saskatchewan"],
                            "YT": ["yukon"],
                            "ME": ["maine"],
                            "NY": ["new york"],
                            "MI": ["michigan"],
                            "WA": ["washington"],
                            "MN": ["minnesota"],
                            "ND": ["north dakota"],
                            "MT": ["montana"],
                            "VT": ["vermont"],
                            "NH": ["new hampshire"],
                        }
                        if province.upper() in province_map:
                            for full_name in province_map[province.upper()]:
                                for word in full_name.split():
                                    wl = word.lower()
                                    if len(wl) > 2:
                                        location_terms_set.add(wl)
                    # Accent-folded on both sides so "montreal"/"levis" match "Montréal"/"Lévis".
                    location_terms = list({nfkd_to_ascii(t) for t in location_terms_set})

                    # If we have location info, validate it appears in the response
                    # UNLESS the organization has national/provincial/international scope
                    # We need at least 2 location term matches to avoid false positives from incidental mentions
                    if location_terms:
                        # Include:
                        #   * raw LLM response blob + description/mission/values (original fields)
                        #   * LLM's explicit structured HQ fields (headquarters_municipality / _province)
                        #   * discovered website URL and domain (e.g. montreal.ca → "montreal" matches)
                        #   * HQ-province normalised as a 2-letter code too
                        llm_hq_prov_code = _validate_province_code(result.get("headquarters_province"))
                        _extra_hq_parts: list[str] = []
                        if llm_hq_prov_code:
                            _extra_hq_parts.append(llm_hq_prov_code.lower())
                        website_str = (discovered_website or "")
                        domain_str = extract_domain(website_str) or ""
                        searchable_content = nfkd_to_ascii(" ".join([
                            (response_text or "").lower(),
                            (result.get("description_en") or "").lower(),
                            (result.get("description_fr") or "").lower(),
                            (result.get("mission_statement_en") or "").lower(),
                            (result.get("mission_statement_fr") or "").lower(),
                            str(result.get("values", []) or "").lower(),
                            str(result.get("values_raw", []) or "").lower(),
                            (result.get("headquarters_municipality") or "").lower(),
                            (result.get("headquarters_province") or "").lower(),
                            " ".join(p.lower() for p in _extra_hq_parts),
                            website_str.lower(),
                            domain_str.lower(),
                        ]))

                        structured_prov = (result.get("headquarters_province") or "").lower()
                        structured_prov_code = (llm_hq_prov_code or "").lower()

                        # Count how many DISTINCT location terms match (set to avoid
                        # double-counting same term that appears in multiple fields)
                        matches_set: set[str] = set()
                        for term in location_terms:
                            if len(term) <= 2:
                                if term == structured_prov or term == structured_prov_code:
                                    matches_set.add(term)
                            else:
                                if term in searchable_content:
                                    matches_set.add(term)
                        # A borough's parent city stands in for the municipality, so
                        # it never raises the number of matches required.
                        if not (matches_set & municipality_terms):
                            matches_set.update(p for p in parent_city_terms if p in searchable_content)
                        matches = list(matches_set)

                        # Check if location appears in the organization name itself
                        raw_name_lower = raw_name.lower()
                        folded_name = nfkd_to_ascii(raw_name_lower)
                        location_in_name = any(
                            term in folded_name
                            for term in (*location_terms, *parent_city_terms)
                            if len(term) > 2
                        )

                        # Also check if org name contains district/neighborhood indicators
                        # (often means local to that city, so a single prov match suffices)
                        #
                        # Heuristic rules for "looks district-like":
                        #   1. French/English direction or cardinal term (nord/sud/east/west etc.)
                        #   2. Saint-/Ste- prefix (common for boroughs like St-Léonard, Ste-Foy)
                        #   3. Well-known Montréal/Toronto/Québec borough names
                        #   4. Any standalone hyphenated pair that looks like a
                        #      direction+name (covers many new boroughs without manual listing)
                        has_district_name = bool(DISTRICT_INDICATORS_PATTERN.search(raw_name_lower))
                        # Additional catch-all: name contains a hyphenated cardinal
                        # direction followed by a word that looks like a neighbourhood
                        # e.g. "Centre-Nord de Montréal", "Saint-Saveur"
                        if not has_district_name:
                            _hyphen_parts = [
                                p for p in re.split(r"\s+", raw_name_lower) if "-" in p
                            ]
                            for part in _hyphen_parts:
                                left, _, right = part.partition("-")
                                left, right = left.strip(), right.strip()
                                if (
                                    len(left) >= 3
                                    and len(right) >= 3
                                    and (
                                        left in {"centre","nord","sud","est","ouest",
                                                 "saint","ste","st","north","south",
                                                 "east","west","old","new","ville",
                                                 "mont","fort"}
                                        or right in {"nord","sud","est","ouest",
                                                     "north","south","east","west"}
                                    )
                                ):
                                    has_district_name = True
                                    break

                        # Check geographic scope - relax location matching for broader scope organizations
                        scope = (result.get("geographic_scope") or "").lower()
                        is_broad_scope = scope in ("national", "provincial", "international")

                        # Require at least 2 distinct location term matches (or all terms if less than 2)
                        # UNLESS:
                        # - the organization has national/provincial/international scope, OR
                        # - the location appears in the organization name itself (reduces need for repetition), OR
                        # - the org name suggests a district/neighborhood (e.g., "Centre-Nord" for Montreal)
                        required_matches = min(2, len(location_terms))

                        # If location is in name, has district indicator, accept with just 1 match
                        if (location_in_name or has_district_name) and len(matches) >= 1:
                            location_found = True
                        else:
                            location_found = len(matches) >= required_matches

                        if not location_found and not is_broad_scope:
                            # Location mismatch - reject this result
                            logger.warning(
                                "OrganizationAssessor: location mismatch for %r - expected %s but found only %d/%d location terms: %s. Skipping.",
                                raw_name,
                                f"{municipality}, {province}" if municipality and province else municipality or province,
                                len(matches),
                                len(location_terms),
                                matches,
                            )
                            return AssessmentOutcome(None, SKIP_REASON_LOCATION_MISMATCH)
                        elif not location_found and is_broad_scope:
                            # Accept broader-scope organizations even without local location match
                            logger.info(
                                "OrganizationAssessor: accepting %r despite location mismatch - geographic_scope=%s indicates broader reach",
                                raw_name, scope,
                            )
                        elif (location_in_name or has_district_name) and len(matches) >= 1:
                            # Accepted with reduced requirement because location is in name or has district indicator
                            logger.debug(
                                "OrganizationAssessor: accepting %r with %d/%d location matches - location in org name or district indicator reduces validation requirement",
                                raw_name, len(matches), len(location_terms),
                            )

                # Also validate name appears in domain (but be forgiving about exact match)
                # Skip this check if we have a known_website (trust the known website)
                # OR if there's no location data (can't cross-validate name+location)
                if not known_website and (municipality or province):
                    discovered_domain = extract_domain(discovered_website) or ""
                    domain_lower = discovered_domain.lower().replace("-", "").replace(".", "").replace("_", "")

                    # Normalize Unicode characters for comparison (accents, etc.)
                    import unicodedata
                    def normalize_text(text):
                        """Remove accents and normalize Unicode characters."""
                        # Decompose characters (é -> e + accent)
                        nfd = unicodedata.normalize('NFD', spell_out_letters(text))
                        # Filter out combining characters (accents)
                        return ''.join(c for c in nfd if not unicodedata.combining(c))

                    raw_name_normalized = normalize_text(raw_name.lower())
                    domain_normalized = normalize_text(domain_lower)

                    # Extract significant name parts (skip common words like "the", "and", etc.)
                    # Include common French articles and prepositions
                    skip_words = {
                        "the", "and", "or", "of", "for", "inc", "ltd", "corp", "company", "family", "companies",
                        "de", "la", "le", "les", "des", "du", "aux", "un", "une", "et", "d",  # French
                    }
                    # Extract significant name parts from both raw_name AND researched canonical_name
                    canonical_name = result.get("canonical_name") or ""
                    names_to_check = [raw_name] if raw_name else []
                    if canonical_name and canonical_name.lower() != (raw_name or "").lower():
                        names_to_check.append(canonical_name)

                    # Split on spaces and remove all punctuation except apostrophes (handle those separately)
                    import string
                    name_parts = []
                    for name_str in names_to_check:
                        if not name_str:
                            continue
                        for p in name_str.lower().split():
                            # Remove all punctuation except apostrophes
                            cleaned = p.translate(str.maketrans('', '', string.punctuation.replace("'", "").replace("\u2019", "")))
                            # Now handle apostrophes
                            cleaned = normalize_text(cleaned.replace("'", "").replace("\u2019", "").replace("-", ""))
                            if len(cleaned) > 1 and cleaned.lower() not in skip_words and cleaned not in name_parts:
                                name_parts.append(cleaned)

                    acronym_match = re.search(r'\(([A-Z]{2,})\)', raw_name or "")
                    org_acronym = acronym_match.group(1).lower() if acronym_match else None

                    # Also check for ALL-CAPS words in the name (likely acronyms like "MSRK", "IBM", etc.)
                    all_caps_words = re.findall(r'\b[A-Z]{2,}\b', raw_name or "")
                    all_caps_acronyms = [word.lower() for word in all_caps_words] if all_caps_words else []

                    # Check if at least one significant name part appears in domain
                    # OR if domain contains initials/acronym of the organization name
                    name_match = False
                    if name_parts:
                        # Check first 1-3 significant words from org name (partial match on longer words OK)
                        for part in name_parts[:3]:
                            part_clean = part.replace("'", "").replace("\u2019", "")
                            # Accept if part is in domain, OR if domain contains first 3+ chars of longer word
                            # Also handle numbers (like "7" in "batiment7")
                            if part_clean in domain_normalized or (len(part_clean) >= 6 and part_clean[:4] in domain_normalized):
                                name_match = True
                                logger.debug(
                                    "OrganizationAssessor: accepting %r - domain %s contains word '%s'",
                                    raw_name, discovered_domain, part_clean
                                )
                                break

                        # Also check if domain contains a concatenation of multiple words from name
                        # This catches "lalternativesantementale" from "L'Alternative... santé mentale"
                        if not name_match and len(name_parts) >= 2:
                            # Try pairs and triples of consecutive words
                            for i in range(len(name_parts)):
                                for j in range(i+2, min(i+4, len(name_parts)+1)):
                                    concat = ''.join(name_parts[i:j])
                                    if len(concat) >= 8 and concat in domain_normalized:
                                        name_match = True
                                        logger.debug(
                                            "OrganizationAssessor: accepting %r - domain %s contains concatenated words '%s'",
                                            raw_name, discovered_domain, concat
                                        )
                                        break
                                if name_match:
                                    break

                        # Also check with hyphens preserved (for domains like "lalternative-cdj")
                        # Get the original domain with hyphens but lowercase
                        if not name_match:
                            domain_with_hyphens = discovered_domain.lower().replace(".", "").replace("_", "")
                            for part in name_parts[:5]:  # Check more parts
                                part_clean = part.replace("'", "").replace("\u2019", "")
                                if len(part_clean) >= 4 and part_clean in domain_with_hyphens:
                                    name_match = True
                                    logger.debug(
                                        "OrganizationAssessor: accepting %r - domain %s (with hyphens) contains word '%s'",
                                        raw_name, discovered_domain, part_clean
                                    )
                                    break

                        # If no word match, check if domain contains stated acronym OR all-caps words
                        if not name_match and (org_acronym or all_caps_acronyms):
                            # Check parenthesized acronym
                            if org_acronym and org_acronym in domain_normalized:
                                name_match = True
                                logger.debug(
                                    "OrganizationAssessor: accepting %r - domain %s contains acronym '%s'",
                                    raw_name, discovered_domain, org_acronym
                                )
                            # Check ALL-CAPS words (like "MSRK", "IBM")
                            if not name_match:
                                for caps_word in all_caps_acronyms:
                                    if caps_word in domain_normalized:
                                        name_match = True
                                        logger.debug(
                                            "OrganizationAssessor: accepting %r - domain %s contains all-caps acronym '%s'",
                                            raw_name, discovered_domain, caps_word
                                        )
                                        break

                        # If no word match, check if domain contains initials from ALL significant words
                        if not name_match and len(name_parts) >= 2:
                            # Build initials from first letter of each significant word
                            initials = ''.join(p[0] for p in name_parts[:5])  # Up to 5 words
                            if len(initials) >= 2 and initials in domain_normalized:
                                name_match = True
                                logger.debug(
                                    "OrganizationAssessor: accepting %r - domain %s contains initials '%s'",
                                    raw_name, discovered_domain, initials
                                )
                            # Also check if first 2-3 initials appear at START of domain (common for abbreviated domains)
                            elif len(initials) >= 2:
                                for length in [3, 2]:  # Try 3 letters first, then 2
                                    if len(initials) >= length and domain_normalized.startswith(initials[:length]):
                                        name_match = True
                                        logger.debug(
                                            "OrganizationAssessor: accepting %r - domain %s starts with initials '%s'",
                                            raw_name, discovered_domain, initials[:length]
                                        )
                                        break

                        # If still no match, try first word of each "phrase" separated by special chars
                        # This catches cases like "Carrefour d'aide" -> "CCR" (Carrefour Centre something)
                        if not name_match:
                            # Get all words from original name, including those with apostrophes/dashes
                            all_words = re.findall(r'\b[A-Za-zÀ-ÿ]+\b', raw_name)  # Include accented characters
                            # Normalize and filter out skip words but include ALL remaining words for initials
                            significant_words = [
                                normalize_text(w) for w in all_words
                                if normalize_text(w.lower()) not in skip_words and len(w) > 1
                            ]
                            if len(significant_words) >= 2:
                                # Try various initial combinations
                                full_initials = ''.join(w[0].lower() for w in significant_words[:6])
                                # Check if ANY substring of 3+ initials appears in domain
                                for i in range(len(full_initials) - 2):
                                    substring = full_initials[i:i+3]
                                    if substring in domain_normalized:
                                        name_match = True
                                        logger.debug(
                                            "OrganizationAssessor: accepting %r - domain %s contains initial sequence '%s'",
                                            raw_name, discovered_domain, substring
                                        )
                                        break

                                # Also check if first 2-3 letters START the domain
                                if not name_match and len(full_initials) >= 2:
                                    for length in [3, 2]:
                                        if len(full_initials) >= length and domain_normalized.startswith(full_initials[:length]):
                                            name_match = True
                                            logger.debug(
                                                "OrganizationAssessor: accepting %r - domain %s starts with initial sequence '%s'",
                                                raw_name, discovered_domain, full_initials[:length]
                                            )
                                            break

                                # For French orgs, also try with first letter of EACH word (including d', l', etc.)
                                # Split on apostrophes and spaces to get ALL tokens
                                if not name_match:
                                    all_tokens = re.split(r"[\s']+", raw_name_normalized)
                                    token_initials = ''.join(t[0] for t in all_tokens if len(t) > 0)[:6]
                                    if len(token_initials) >= 3:
                                        # Check if first 3 token initials START the domain
                                        if domain_normalized.startswith(token_initials[:3]):
                                            name_match = True
                                            logger.debug(
                                                "OrganizationAssessor: accepting %r - domain %s starts with token initials '%s'",
                                                raw_name, discovered_domain, token_initials[:3]
                                            )
                                        # Or if they appear anywhere in domain
                                        elif token_initials[:3] in domain_normalized:
                                            name_match = True
                                            logger.debug(
                                                "OrganizationAssessor: accepting %r - domain %s contains token initials '%s'",
                                                raw_name, discovered_domain, token_initials[:3]
                                            )
                    else:
                        # No significant name parts to check - accept it
                        name_match = True

                    if not name_match:
                        # Domain didn't match — check the full URL path/slug
                        # This catches directory/platform URLs like:
                        #   yellowpages.ca/.../Polyanthus-Landscaping
                        #   macommunaute.ca/.../maison-des-jeunes-pointe-saint-charles
                        #   about.me/engagingminds
                        from urllib.parse import urlparse
                        url_path = urlparse(discovered_website).path.lower()
                        url_path_normalized = normalize_text(
                            url_path.replace("-", "").replace("_", "").replace("/", " ")
                        )
                        for part in name_parts[:5]:
                            part_clean = part.replace("'", "").replace("\u2019", "")
                            if len(part_clean) >= 4 and part_clean in url_path_normalized:
                                name_match = True
                                logger.info(
                                    "OrganizationAssessor: accepting %r - URL path of %s contains word '%s'",
                                    raw_name, discovered_website, part_clean,
                                )
                                break

                    if not name_match:
                        # Name doesn't match domain or URL path — check if location at least matches
                        # If location matches, we can still accept it (non-official site is OK)
                        valid_loc_terms = [t for t in (location_terms or []) if len(t) > 2]
                        if valid_loc_terms and any(term in discovered_domain.lower() for term in valid_loc_terms):
                            logger.info(
                                "OrganizationAssessor: accepting %r despite name mismatch - location found in domain %s",
                                raw_name, discovered_domain,
                            )
                        else:
                            reason = "name and location mismatch" if location_terms else "name mismatch"
                            logger.warning(
                                "OrganizationAssessor: %s for %r - domain %s doesn't match. Clearing website.",
                                reason, raw_name, discovered_domain,
                            )
                            result = AssessedOrgResult(**{**result, "website": None})
                            flags = list(result.get("flags") or [])
                            flags.append(f"website cleared: domain {discovered_domain} did not match org name")
                            result = AssessedOrgResult(**{**result, "flags": flags})

        result = _apply_website_known_guard(result, known_website)

        # Add model used to flags for auditing
        if hasattr(self.provider, 'current_model'):
            model_used = self.provider.current_model
            if model_used and model_used != "none":
                flags = list(result.get("flags") or [])
                flags.append(f"model:{model_used}")
                result = AssessedOrgResult(**{**result, "flags": flags})

        result = self._attach_published_values(
            result,
            raw_name,
            known_website,
            prefetched_evidence=prefetched,
        )

        search = evidence_sink[-1] if evidence_sink else {}
        # The answering backend's real model id (e.g. Ollama's LOCAL_LLM_MODEL),
        # not the fallback chain's label; the label only if there was no search.
        model = search.get("model") or getattr(self.provider, "current_model", None)
        result = AssessedOrgResult(**{**result, "evidence": {
            **(result.get("evidence") or {}),
            "model": model if isinstance(model, str) and model != "none" else None,
            "backend": search.get("backend"),
            "prompt_truncated": search.get("prompt_truncated"),
            "search_query": search.get("query"),
            "search_text": search.get("text"),
            "sources": search.get("sources") or [],
        }})
        # What the model read: the search text, or the prefetched website text.
        # Not policy, careers or legal pages: a sentence there is not its mission.
        result = verify_mission(result, mission_evidence(search.get("text") or "", search.get("sources") or [])
                                if search.get("text") else prefetched)
        # Description: the organization's own words only. Prefetched text is
        # its website; the values step's page text is from its own pages too.
        website = result.get("website") or known_website
        owned = org_owned_text(search.get("text") or "", search.get("sources") or [], website)
        if prefetched:
            owned += _prefetched_owned(prefetched, website)
        values_step = (result.get("evidence") or {}).get("values") or {}
        if values_step.get("page_excerpt"):
            owned.append((values_step.get("source_url") or website or "", str(values_step["page_excerpt"])))
        result = verify_description(result, owned)
        if not owned:
            # Nothing of its own was read: an earlier verified text stays.
            result = AssessedOrgResult(**{**result, "flags": [*(result.get("flags") or []), OWN_PAGES_UNREAD]})
        result = use_own_initials(result, owned, raw_name)
        # Member governance only on the organization's own word (Quebec test).
        result = verify_membership(result, owned)
        # A translation only when the employer publishes no version of its own.
        result = use_published_other_language(result, owned)
        return AssessmentOutcome(self._ensure_length_limits(result, raw_name), None)

    def _attach_published_values(
        self,
        result: AssessedOrgResult,
        raw_name: str,
        known_website: str | None,
        *,
        prefetched_evidence: str = "",
    ) -> AssessedOrgResult:
        """Fill values_raw / values from the org's own published values section.

        Separate from the main prompt: a small model copies items from
        employer-owned page text and code keeps only verbatim matches.
        Failures leave values_raw None (unchecked) so a later run retries.
        """
        from utils.org_values import employer_hosts, evidence_pages

        # The website the assessment settled on (it falls back to known_website
        # itself); a known_website it replaced as wrong must not supply values.
        websites = [w for w in (result.get("website") or known_website,) if w and evidence_domain(w)]
        pages = None
        if prefetched_evidence and websites:
            # Reuse only snippets whose own URL is on the settled website; with
            # none, the extractor searches that website itself.
            pages = evidence_pages(prefetched_evidence, employer_hosts(*websites)) or None
        extraction = self._values_extractor(raw_name, *websites, pages=pages)
        return apply_values_extraction(result, extraction)

    @staticmethod
    def _values_extractor(name, *websites, pages=None):
        from utils.org_values import extract_published_values

        return extract_published_values(name, *websites, pages=pages)

    def _ensure_length_limits(
        self,
        result: AssessedOrgResult,
        raw_name: str,
    ) -> AssessedOrgResult:
        """Truncate any over-limit fields to avoid breaking DB bounds."""
        oversize = _fields_over_limit(result)
        if not oversize:
            return result

        logger.info(
            "OrganizationAssessor: truncating over-limit fields for %r: %s",
            raw_name,
            {field: f"{len(text)} > {max_chars}" for field, (text, max_chars) in oversize.items()},
        )

        updates: dict[str, Any] = {}
        flags = list(result.get("flags") or [])
        for field, (original, max_chars) in oversize.items():
            updates[field] = _smart_truncate(original, max_chars)
            flags.append(f"length_limit: truncated {field}")

        return AssessedOrgResult(**{**result, **updates, "flags": flags})

    def assess_and_build_row(
        self,
        raw_name: str,
        municipality: str | None = None,
        province: str | None = None,
        job_title: str = "",
        description: str = "",
        canonical_loc: str = "",
        known_website: str | None = None,
        fetch_web: bool = False,
    ) -> dict | None:
        """Assess the org and return a row dict ready for DB insert.

        Returns None if the LLM call fails (caller should use minimal fallback).
        """
        result = self.assess(
            raw_name,
            municipality,
            province,
            job_title,
            description="",
            known_website=known_website,
            listing_notes=description,
            existing_description="",
        )
        if result is None:
            return None

        loc_str = canonical_loc or None
        llm_mun = result.get("headquarters_municipality")
        llm_prov = result.get("headquarters_province")

        if llm_mun:
            # A municipality-level HQ is the only case where we replace the
            # canonical location: province-only LLM output is too coarse (often
            # just "ON"/"QC") and would clobber an existing city-level loc.
            hq_loc = ", ".join(part for part in (llm_mun, llm_prov) if part)
            loc_str = hq_loc or loc_str
            geo_data = parse_address_with_geocodio(hq_loc)

            # Use the cleaned up municipality/province from geocodio if available, else raw LLM
            municipality = geo_data.get("municipality") or llm_mun
            province = geo_data.get("province") or llm_prov
            # Keep province canonical: apply name→code cleanup if missing a code
            province = _validate_province_code(province) or province
            if is_province_like_municipality(municipality):
                municipality = None
        else:
            # Province-only or no-HQ path: keep the job's canonical location
            # string and geocode that for lat/lng. When only llm_prov exists we
            # still use it to sanitize the final province field via the
            # validator, but we don't rewrite loc_str or geocode just a prov.
            geo_data = parse_address_with_geocodio(loc_str)
            municipality = geo_data.get("municipality") or municipality
            province = geo_data.get("province") or (llm_prov or province)
            province = _validate_province_code(province) or province
            if is_province_like_municipality(municipality):
                municipality = None

        # Build the row with all fields
        row = {
            "name": result["canonical_name"],
            "slug": result["slug"],
            "location": loc_str,
            "website": result["website"],
            "municipality": municipality,
            "province": province,
            "lat": geo_data.get("lat"),
            "lng": geo_data.get("lng"),
            "geocode_accuracy_type": geo_data.get("geocode_accuracy_type"),
            **_result_to_db_fields(result),
        }

        # Add website identity provenance flags if website exists
        website = result.get("website")
        if website:
            from utils.organization_cache import extract_org_identity

            identity = extract_org_identity(website)
            # Only add flags if identity was successfully extracted
            if identity:
                _append_website_identity_flags(row, website, identity)

        row = _attach_org_language(
            row,
            result.get("public_language"),
            fetch_web=fetch_web,
        )
        # Not a column: the resolver pops it and saves it once the row exists.
        row["_evidence"] = result.get("evidence")
        return row

    def assess_and_build_update(
        self,
        org: dict,
        force_lang: bool = False,
        fetch_web: bool = False,
    ) -> dict | None:
        """Re-assess an existing org and return an update dict.

        Includes website when the assessor returns an employer-owned host.
        Passes the org's current website (if evidence-grade) into search/prompt.
        """
        return self.assess_for_update(org, force_lang=force_lang, fetch_web=fetch_web)[0]

    def assess_for_update(
        self,
        org: dict,
        force_lang: bool = False,
        fetch_web: bool = False,
    ) -> tuple[dict | None, dict | None]:
        """assess_and_build_update, plus what the model read (the assessment's
        evidence), for save_assessment_evidence after the update is written."""
        name = org.get("name")
        if not name:
            logger.warning(
                "assess_and_build_update: org_id=%s has no name, skipping", org.get("id"),
            )
            return None, None
        known_website = org.get("website")
        existing = (
            org.get("description_en")
            or org.get("description_fr")
            or org.get("description")
            or ""
        )
        # Stored description is SOURCE DESCRIPTION for description_* only (prompt-gated).
        # It does not disable Tavily; interpretive fields still use web research.
        result = self.assess(
            raw_name=name,
            municipality=org.get("municipality"),
            province=org.get("province"),
            job_title="",
            description="",
            known_website=known_website,
            existing_description=existing,
            listing_notes="",
        )
        if result is None:
            return None, None
        result = keep_stored_membership(result, org)
        name = name_with_found_initials(name, result)

        updates = _result_to_db_fields(result)
        updates = _omit_null_locale_fields_from_update(updates)
        # A mission the check rejected, or none found at all, is cleared, not
        # kept from the old row: a stored one may be an earlier model's
        # invention. (A missing translation, by contrast, keeps the stored one.)
        flags = result.get("flags") or []
        no_mission = not (result.get("mission_statement_en") or result.get("mission_statement_fr"))
        mission_rejected = "mission_unverified" in flags or (no_mission and "mission via=absent" in flags)
        # Likewise a description that is not the organization's own words is
        # cleared, so an earlier model-written one does not stay.
        description_rejected = "description via=absent" in (result.get("flags") or [])
        # ...unless this run read none of the org's own pages and the stored
        # text was verified on them before: no evidence is not counter-evidence.
        # Kept per language: a verified French is not lost because the English
        # beside it was never verified, nor does it vouch for that English.
        rejected = {"mission": mission_rejected, "description": description_rejected}
        unread = {field: OWN_PAGES_UNREAD in flags or (field == "description" and DESCRIPTION_PAGES_UNREAD in flags)
                  for field in rejected}
        kept = {field: langs for field, gone in rejected.items()
                if gone and unread[field] and (langs := _stored_verified(org, field))}
        columns = {"mission": "mission_statement", "description": "description"}
        for field, gone in rejected.items():
            if not gone:
                continue
            col, langs = columns[field], kept.get(field, set())
            for lang in ("en", "fr"):
                if lang in langs:
                    updates.pop(f"{col}_{lang}", None)
                else:
                    updates[f"{col}_{lang}"] = None
            legacy = next((org.get(f"{col}_{lang}") for lang in ("en", "fr") if lang in langs), None)
            if legacy and legacy == org.get(col):
                updates.pop(col, None)
            else:
                updates[col] = legacy
        mission_rejected = mission_rejected and "mission" not in kept
        description_rejected = description_rejected and "description" not in kept
        updates = _merge_sse_details_preserving_reasoning(updates, org.get("sse_details"))
        if kept and isinstance(updates.get("sse_details"), dict):
            updates["sse_details"] = _restore_stored_text_flags(updates["sse_details"], org, kept)
        website = result.get("website")
        # Accept ANY website returned by LLM (location validation already done)
        if website:
            from utils.organization_cache import extract_org_identity

            # Extract identity for uniqueness matching and flag tracking
            identity = extract_org_identity(website)

            # Only add flags if identity was successfully extracted
            if identity:
                _append_website_identity_flags(updates, website, identity)

            updates["website"] = website
        return _attach_org_language(
            {
                "name": name,
                "language": org.get("language"),
                **updates,
                "description": (
                    None if description_rejected
                    else updates.get("description") or org.get("description")
                ),
                "mission_statement": (
                    None if mission_rejected
                    else updates.get("mission_statement") or org.get("mission_statement")
                ),
                "website": updates.get("website") or org.get("website"),
            },
            result.get("public_language"),
            force_lang=force_lang,
            fetch_web=fetch_web,
        ), result.get("evidence")
