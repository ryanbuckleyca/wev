"""SSE Classification prompt templates for Gemini."""

from utils.governance_taxonomy import EXCLUDED_SUBTYPE, GOVERNANCE_SUBTYPES

# Keywords added to organization searches to find mission/values/governance info
# Focused on "information containers" that describe structure (bylaws, reports, etc.)
SSE_SEARCH_KEYWORDS = '(governance OR bylaws OR "articles of incorporation" OR "annual report" OR "impact report" OR "board of directors")'

SSE_JSON_FIELDS = """  "rating": "strong_yes",
  "confidence": 0.85,
  "reasoning": "2–4 concise sentences citing key evidence for the rating (max 400 characters — paraphrase to fit completely; do not truncate). Do NOT restate must_haves_met or nice_to_haves_met — those belong only in their arrays. Volunteer/internship positions are acceptable if mission is clear and disclosed upfront and volunteering or internship role is clearly stated.",
  "must_haves_met": ["short labels of must-have criteria met — not prose paragraphs"],
  "nice_to_haves_met": ["short labels of nice-to-have criteria met — not prose paragraphs"],
  "flags": ["any concerns", "ambiguities", "missing info"]"""

# Hard limits for the LLM: compose complete text that fits. If the model
# overshoots, OrganizationAssessor truncates with _smart_truncate.
LENGTH_LIMITED_FIELD_RULES = """LENGTH LIMITS FOR TEXT FIELDS (description_en, description_fr, mission_statement_en, mission_statement_fr, reasoning / sse_reasoning_en / sse_reasoning_fr, values_raw):
- Each field lists a maximum character count — the returned string MUST fit within it.
- Never cut off mid-word or mid-sentence in your own writing.
- If source material is longer, paraphrase and condense: keep vital facts, do not invent details, and do not drop essential meaning.
- Prefer shorter complete sentences over anything that would exceed the limit.
- End every string on a complete sentence with proper punctuation.
- Reasoning must be brief (2–4 sentences). Put criterion checklists only in must_haves_met / nice_to_haves_met — never expand those lists into reasoning prose."""

JSON_INSTRUCTIONS = """IMPORTANT:
- Return ONLY the JSON output, no commentary.
- Escape any double quotes inside string values (use \" or replace with single quotes).
- Do not include trailing commas or extra text outside the JSON.
"""

SSE_JSON_OBJECT_SPEC = f"""OUTPUT FORMAT (valid JSON only):
{{
{SSE_JSON_FIELDS}
}}

{LENGTH_LIMITED_FIELD_RULES}

{JSON_INSTRUCTIONS}"""

def _indent_fields(fields: str, spaces: int = 4) -> str:
    prefix = " " * spaces
    return "\n".join(prefix + line if line else prefix for line in fields.splitlines())


SSE_JSON_ARRAY_SPEC = f"""OUTPUT FORMAT (valid JSON array only - one object per job, in the same order as provided):
[
  {{
    "index": 1,
{_indent_fields(SSE_JSON_FIELDS, spaces=4)}
  }},
  ...
]

{LENGTH_LIMITED_FIELD_RULES}

{JSON_INSTRUCTIONS}"""


def _escape_braces(text: str) -> str:
    return text.replace("{", "{{").replace("}", "}}")


ESCAPED_SSE_JSON_OBJECT_SPEC = _escape_braces(SSE_JSON_OBJECT_SPEC)
ESCAPED_SSE_JSON_ARRAY_SPEC = _escape_braces(SSE_JSON_ARRAY_SPEC)


# Shared constants for SSE evaluation. 
# Source: https://solidarityeconomyprinciples.org/wp-content/uploads/2023/02/SE-Principles-2-pager-handout.pdf
SSE_PRINCIPLES = """The Solidarity Economy (SSE) prioritizes people and planet over profit. You must evaluate the organization against the following 24 principles:

COLLECTIVE CARE, RELATIONSHIPS, & ACCOUNTABILITY:
1. Relationships over transactions and single outcomes.
2. Collective accountability to values. 
3. Respect for traditions, ancestors, and legacies of social movements.
4. Embracing conflict as generative and clarifying.

SHARED RESOURCES & SHARED VISION:
5. Cooperation to access resources at all levels (local to international).
6. Financial and data transparency as a democratic essential.
7. Direct investment in Solidarity Economy and cooperative entities.

LIBERATION CULTURE:
8. Building movements and social transformation, not just projects.
9. Relationships based on solidarity and cooperation, not competition.
10. Shifting culture through language, practices, and pedagogy.
11. Respect for nature and all living beings.
12. Robust commitment to racial justice and shifting power.
13. Addressing legacies of patriarchy and misogyny.
14. Support for worker's rights and the liberation of poor/working people.
15. Incorporation of disability justice principles.
16. Reverence for life, making room for joy and connection.

DEMOCRACY & PROCESS:
17. Democracy in all aspects: the whole body deciding how power is shared.
18. Localized decision-making by those directly impacted.
19. Enterprises are autonomous, sovereign, and democratically controlled by members.
20. Consideration of impact on community, future generations, and the earth.

EDUCATION & LEADERSHIP DEVELOPMENT:
21. Ongoing education for members.
22. Collective learning to examine, adapt, and improve.
23. Democratized educational practices (everyone is a learner and teacher).
24. Continual building of new leadership within organizations."""

EVALUATION_CRITERIA = """EVALUATION CRITERIA:

MUST-HAVES (required for any Yes):
1. Clear purpose beyond profit - mission prioritizes people/community/planet
2. Impact described intentionally - not as afterthought or greenwashing
3. Role contributes to social/community/environmental good
4. Transparent compensation or role type - salary/pay clearly stated OR volunteer opportunity disclosed upfront (including "Volunteer" as salary) OR internship role clearly specified
5. Clear job expectations - hours, contract type, no unpaid trials (volunteer work explicitly disclosed upfront is acceptable)

NICE-TO-HAVES (strengthen Yes rating):
6. Solidarity-driven culture - cooperation, mutual support, "we"/"collective"/"community" language
7. Participatory governance - workers/members have voice in decisions
8. Governance model stated - nonprofit, cooperative, mutual, union
9. Investment in workers/volunteers - training, mentorship, learning opportunities, professional dev
10. Mission reinvestment - surplus goes to people/community/mission, not shareholders

AUTOMATIC NO FLAGS (triggers 'no' rating):
- Government / public-sector employer or role (municipality, federal/provincial agency,
  crown corp, school board, public hospital authority, etc.) — never SSE
- Conventional for-profit employer (private consultancy, engineering firm, shipping
  line / commercial carrier, trading company, public company, founder-owned business,
  corporate CSR / ESG / "social impact" / "stewardship" team) — even when the role
  itself is environmental, community, commercial-sustainability, or mission-flavored.
  Mission-driven work inside a traditional corporation is NOT Solidarity Economy.
  Commercial / sales / BD titles at for-profit employers are always "no".
- No social/environmental/community mission (pure profit-focused)
- Profit-maximization focused with no visible social good
- No reference to cooperation beyond internal team collaboration
- Mission-neutral language with generic CSR
- Vague or missing compensation AND no volunteer/internship disclosure (if salary is "Volunteer" or role is internship, treat as disclosed)
  — EXCEPTION: when the employer is a clear nonprofit / charity / community
  social-services agency and the role advances that mission, thin or missing
  wage disclosure alone is NOT an automatic No (prefer weak_yes; still note
  opaque pay in flags). Automatic No for pay still applies to hidden unpaid
  trials and to governance-ineligible employers (for-profit / government).
- Hidden unpaid work (e.g., "unpaid trial" rather than transparent volunteer role)"""

RATING_GUIDELINES = """Be strict:
- GOVERNANCE GATE for any Yes (strong_yes or weak_yes): the employer must be a
  nonprofit / cooperative / union / community association — NOT a conventional
  for-profit, consultancy, engineering firm, shipping/trading company, or public
  company. Environmental scientist / technician / engineer / project-manager roles
  at private environmental consultancies (and mechanical / industrial engineering
  firms), and "social impact" or CSR roles at tech/corporate employers, are "no"
  even when the work is mission-flavored.
  Do NOT use weak_yes for "mission-driven roles in traditional corporations."
- EMPLOYER IDENTITY: trust the full employer name in the posting (and researched
  legal/common name). Do not swap a nonprofit for a similarly abbreviated for-profit
  (or vice versa) from an acronym alone. Score governance from that identified entity.
- COMMERCIAL TITLES: "Commercial Manager", sales, BD, fundraising, or partnerships
  titles do not change the governance gate — at a clear nonprofit/charity they may
  still be Yes when mission-aligned; at a for-profit commercial employer they are "no".
- "strong_yes" requires SSE-eligible employer governance PLUS clear mission and
  values (registered charity / coop / community org with substantive public mission).
  Prefer strong_yes over weak_yes when the employer is a clear nonprofit/charity and
  the role clearly advances that mission (including wildlife rehab, food security,
  community programs, fellowships, parks/wilderness conservation, environmental
  justice advocacy, ocean/sustainable-resource stewardship charities, popular education,
  democratic / associative-life training, and community organizing education).
  Volunteer/internship roles can be strong_yes when mission + organization alignment
  are clear.
- "weak_yes" ONLY for SSE-eligible employers (nonprofit/coop/union/community) that
  meet must-haves but show thinner participatory governance or thinner mission
  evidence — never for conventional for-profits with green/social marketing.
  Also use weak_yes (not no) when a clear nonprofit/charity/community social-services
  employer has a mission-aligned role but compensation is thin or missing — do not
  false-no charities solely for opaque wage disclosure.
- "no" for: government/public-sector; conventional for-profit / private consultancy /
  engineering firm / shipping or trading company / corporate CSR; profit-focused
  roles; hidden unpaid trials / undisclosed volunteer work; pure market-rate tech
  jobs. Do NOT use "no" solely because a nonprofit/charity job ad omits salary when
  other must-haves and governance are met."""

# Organization-level SSE criteria (NOT job-post criteria).
# Used by OrganizationAssessor — never rate an org on job compensation/hours.
ORG_EVALUATION_CRITERIA = """EVALUATION CRITERIA (organization-level — NOT the job posting):

Rate the ORGANIZATION itself from research (official website, mission, governance,
public materials). Job title/description below are ONLY optional hints to identify
the employer — they must NOT raise or lower the SSE rating.

GOVERNANCE GATE (required for any Yes — strong_yes or weak_yes):
The organization must be a Solidarity Economy form, not a conventional for-profit
and not a government / public-sector body.
IMPORTANT — evidence over labels: score sse_rating from researched mission,
governance, ownership, and public materials. An eligible GOV_* subtype without
mission/governance evidence is not enough for Yes. Conversely, do not invent Yes
from CSR slogans when structure is a conventional for-profit.
Set governance_subtype_code to ONE code from the GOVERNANCE TAXONOMY (GOV_* or
EXCLUDED_NON_SSE). Never invent labels. Classify by ownership/voting control —
not sector or platform. Governance is a filter, not a Yes by itself.
SSE-eligible subtypes (may be Yes when evidence supports it — subtype alone is
never sufficient): any GOV_1..GOV_5 subtype.
Never-SSE: EXCLUDED_NON_SSE (always rating "no").
GOVERNANCE MAPPING (pick the closest GOV_* subtype; use EXCLUDED_NON_SSE only
when research shows a non-SSE form):
- GOV_4 (member / community NPO / charity / association / OBNL / mutual-aid /
  regional community or economic development corporations with autonomous boards,
  such as CDECs or regional hubs, even when receiving municipal or provincial
  funding / mandates) — prefer when public materials show nonprofit/charity
  registration, an independent board serving a non-proprietary mission, or clear
  non-distribution constraints — not merely a mission-driven private business.
  A conventional board + executive director is still a GOV_4 subtype when
  charity/nonprofit evidence is present — do NOT require cooperative labels.
- GOV_1 (worker / consumer / producer / multi-stakeholder coop, credit union, or
  worker-owned business / practice / collective — democratic worker ownership is
  cooperative governance; worker-owned design / planning / consulting practices
  are cooperatives, not conventional for-profits).
- GOV_2 / GOV_3 / GOV_5 — use the taxonomy definitions (mutuals, unions, etc.).
- EXCLUDED_NON_SSE — government / public agency / municipality / crown corp /
  school board / public hospital authority (ministry-/council-appointed) /
  direct statutory department → rating "no"
  (NOT political parties — parties are also EXCLUDED_NON_SSE; see below)
  (NOT autonomous non-profit corporations or regional development hubs funded by
  municipal/provincial grants — those are GOV_4)
  (NOT registered-charity / independent-board hospitals that receive OHIP/Medicare /
  provincial health funding — public funding ≠ government; see CRITICAL below)
- EXCLUDED_NON_SSE also covers conventional for-profit / private company /
  privately owned school or program / political party or electoral organization /
  residual → rating "no" (even if the mission mentions environment, community,
  children, nature, or "respect for people"; even if founded by an educator with
  a clear social purpose).
CRITICAL — place-name / city-in-name is NOT government (municipal funding is NOT government):
- A city, town, or region name in the organization name (or municipality field) is
  geographic branding only — NOT evidence of a municipal or public-sector employer.
- Community orchestras, choirs, bands, theatres, and similar arts / cultural
  associations are typically a GOV_4 subtype (often sector arts-culture-media),
  never EXCLUDED_NON_SSE as government, unless research shows a city department,
  municipal agency, or other statutory public body.
- Autonomous non-profit corporations (OBNLs), regional economic development hubs,
  and community development corporations that receive municipal or provincial
  funding/mandates but operate under an independent non-profit board of directors
  are a GOV_4 subtype (often sector community-development-philanthropy-volunteering), NOT government.
- Use EXCLUDED_NON_SSE for government only with explicit public-sector evidence
  (created by statute, governing body appointed by a minister / council / public
  authority, crown corp, school board, public hospital authority, municipal
  department, etc.).
CRITICAL — public funding is NOT government (charity / teaching hospitals):
- OHIP, Medicare, Ontario Health / provincial health-system funding, research grants,
  or "publicly funded" language alone does NOT make an employer EXCLUDED_NON_SSE
  as government.
- Independent registered-charity or non-profit teaching / rehabilitation / children's
  hospitals with their own board (Holland Bloorview-style) → a GOV_4 subtype,
  SSE-eligible Yes when must-haves hold — even when most revenue is public health funding.
- Exclude as government only hospital *authorities* / ministry-run facilities /
  boards appointed by a minister or public authority — not every hospital that takes
  public money.
CRITICAL — worker-owned enterprises are cooperatives, not conventional consultancies:
- Worker-owned businesses, worker-owned consultancies/practices/studios, and worker
  collectives are a GOV_1 subtype (SSE-eligible), NOT EXCLUDED_NON_SSE. Do NOT
  disqualify a worker-owned practice as a conventional for-profit consultancy merely
  because it offers consulting, engineering, planning, ecological design, or
  technical services.
- NOTE: Conventional commercial corporations with equity-based employee stock ownership
  plans (ESOPs / partner shares) remain EXCLUDED_NON_SSE and rating "no". Only
  democratic worker cooperatives and worker collectives qualify as GOV_1.
CRITICAL — commercial Inc./Ltd. businesses are not nonprofits:
- Legal suffixes like Inc., Ltd., Corp., LLC often mark private companies.
  Fee-based / commercial music schools, private arts or early-childhood education
  programs, and similar founder-owned businesses → EXCLUDED_NON_SSE, rating "no"
  unless research shows charity / nonprofit / cooperative / union registration
  (or equivalent non-distribution / public-benefit incorporation).
- Do NOT invent a GOV_4 subtype or Yes from warm mission language alone when the
  entity is a private company selling classes/programs without charity evidence.
CRITICAL — charities are never EXCLUDED for lacking cooperative governance:
- Registered charities and community environmental / social nonprofits with a clear
  public-benefit mission → a GOV_4 subtype (never EXCLUDED_NON_SSE merely because
  they lack cooperative, mutualist, or SSE-branded governance language).
- EXCLUDED_NON_SSE means for-profit / private ownership / political party /
  government / residual — NOT "standard nonprofit" or "board+ED charity".
There is no "social enterprise" subtype. Mission-driven private businesses are
EXCLUDED_NON_SSE. Political parties and electoral organizations → EXCLUDED_NON_SSE,
rating "no" (never SSE; never government; do not store as a GOV_4 Yes even if
incorporated as a society).
CRITICAL — citizens' advocacy / campaign nonprofits are NOT political parties:
- Independent non-profit citizens' advocacy, civic campaign, and public-interest
  movement organizations (e.g. Leadnow-style democracy / climate / justice campaigns)
  → a GOV_4 subtype, SSE-eligible Yes when must-haves hold.
- Do NOT rate "no" or EXCLUDED_NON_SSE merely because the org does advocacy,
  lobbying, civic campaigns, or "political" issue work, or because it is "not a
  cooperative, mutual, or trading social enterprise." Advocacy OBNLs / charities
  with a clear people/community/planet mission are SSE — they are not excluded for
  lacking an enterprise / coop business model.
- Only registered parties, riding associations, and electoral campaign organizations
  that exist to elect candidates → EXCLUDED_NON_SSE, rating "no".
Public service is not SSE. CSR/greenwashing in a for-profit is not SSE.
Mission-driven private enterprise is not SSE.

MUST-HAVES (required for any Yes, in addition to the governance gate):
1. Clear purpose beyond profit - mission prioritizes people/community/planet
2. Impact described intentionally - not CSR/greenwashing or marketing slogans
3. Organization's work contributes to social/community/environmental good
(Only these three. Do NOT copy job must-haves 4–5 such as "Transparent compensation"
or "Clear job expectations" into must_haves_met — those are job-posting criteria only.)

NICE-TO-HAVES (strengthen Yes rating):
4. Solidarity-driven culture - cooperation, mutual support, collective/community language
5. Participatory governance - workers/members have voice in decisions
   (Many nonprofits use a conventional board + director hierarchy; that alone does
   NOT disqualify them and does NOT force EXCLUDED_NON_SSE or rating "no".)
6. Explicit SSE governance model in public materials
7. Investment in people - training, mentorship, education, leadership development
8. Mission reinvestment - surplus goes to people/community/mission, not private shareholders

AUTOMATIC NO FLAGS (triggers 'no' rating):
- governance_subtype_code is EXCLUDED_NON_SSE (never SSE)
- Government / public-sector employer (any level, Indigenous governments and the
  businesses they own included) — never SSE
  (Do NOT trigger from a city/town name in the org title alone — see place-name rule)
- Political party / electoral organization — never SSE (EXCLUDED_NON_SSE, not
  government)
- Fossil-fuel production (oil, natural gas, bitumen or coal), or construction,
  operation or maintenance of oil and gas pipelines, wells or processing sold as
  a regular line of business, under any ownership (co-op, nonprofit or
  Nation-owned) → EXCLUDED_NON_SSE, rating "no". NOT this flag: renewable gas
  (biogas, RNG), water or other non-fossil pipelines, cleanup after extraction,
  environmental or safety monitoring, training, groups that oppose or study
  fossil fuels, or a Nation with a benefits agreement or project on its land
- Do NOT automatic-no citizens' advocacy / civic campaign nonprofits (they are
  GOV_4 Yes when must-haves hold — only parties/electoral orgs are out)
- Conventional for-profit with only CSR / ESG / "we respect the environment" language
- Privately owned / founder-owned business or private school/program with a social
  or environmental mission but no nonprofit, cooperative, or union governance
  evidence → EXCLUDED_NON_SSE, rating "no"
- Commercial music / arts / education businesses (including Inc./Ltd. fee-based
  class providers) without charity or nonprofit registration → EXCLUDED_NON_SSE,
  rating "no" — warm "community" / early-childhood mission language is not SSE
- No social/environmental/community mission (pure profit-focused)
- Profit-maximization / competitiveness-first with social language as marketing
- Mission-neutral language with only generic CSR
- Do NOT flag missing job salary, hours, contract type, or truncated job text —
  those are job-posting concerns, not organization identity
- Do NOT put "Transparent compensation" or "Clear job expectations" in
  must_haves_met / nice_to_haves_met / flags — org rubric has no compensation criteria
- NEVER score is_sse / sector / language / governance_subtype_code from SOURCE
  DESCRIPTION or listing notes — those fields require official-website / supporting
  web research (or null)
- Identity Anchor: SOURCE DESCRIPTION and Known website identify WHICH organization is being evaluated.
  NEVER swap the entity for an unrelated organization that happens to share the same acronym or name in search results
- NEVER rate a registered charity / community nonprofit "no" or EXCLUDED_NON_SSE
  solely because governance is board+ED or lacks cooperative labels"""

ORG_RATING_GUIDELINES = """Be strict about the ORGANIZATION (ignore job-post completeness):
- Base the rating on mission/governance evidence from research, not the subtype
  label alone
- Subtype is necessary but not sufficient: a GOV_* subtype still needs must-haves
- Decide governance_subtype_code BEFORE rating. If governance evidence only shows
  a private/founder-owned business (including private schools and mission-driven
  education programs), subtype MUST be EXCLUDED_NON_SSE and rating MUST be "no"
- Never EXCLUDED_NON_SSE-as-government from a municipal place-name in the org
  title alone. Community orchestras / community arts associations with accessible
  music, culture, or arts-education public benefit → a GOV_4 subtype (prefer
  strong_yes when mission evidence is clear) — not government/no.
- Never EXCLUDED_NON_SSE / "no" solely because a registered-charity hospital or
  health nonprofit is "publicly funded" (OHIP/Medicare/provincial health funding).
  Independent-board charity hospitals → GOV_4 Yes; only hospital authorities /
  minister-appointed public bodies are government.
- Inc./Ltd./Corp. commercial music, arts, or education providers without charity
  or nonprofit registration evidence → EXCLUDED_NON_SSE, rating "no" (never invent
  GOV_4 + weak_yes from mission warmth alone)
- Registered charity / community environmental or social nonprofit with a clear
  public-benefit mission → a GOV_4 subtype and AT LEAST "weak_yes" (usually
  "strong_yes" when mission evidence is clear). Never EXCLUDED_NON_SSE/"no" merely
  for lacking cooperative or SSE-labeled governance; board+ED is SSE-eligible.
- "strong_yes" = GOV_* subtype with clear people/community/planet mission. Prefer
  strong_yes (do not default to weak_yes) when ANY of these hold:
  • registered charity / clear non-distribution / public-benefit constraints
  • mutual-aid, collective care, or solidarity / "entraide" language in public materials
  • flat or non-hierarchical structure, or meaningful participatory governance
  • established community / social-economy org or grantmaking foundation with a
    clear public-benefit mission — including conventional board + ED
  • civil-rights / anti-racism / ethnocultural community leagues and similar
    advocacy nonprofits with a clear people/community mission
  • community arts / orchestra / choir / cultural associations with a clear
    public-benefit or accessible arts-education mission
  Explicit cooperative labels are NOT required for strong_yes.
- "weak_yes" = eligible GOV_* subtype that meets must-haves but has thin/partial
  mission evidence OR ambiguous whether the entity is truly nonprofit vs private —
  NOT merely because a clear nonprofit uses board/ED structure, and NOT merely
  because it is a nonprofit without coop labels. Nonprofit or foundation status
  alone is never automatic Yes — still apply must-haves and automatic-no flags.
  NEVER EXCLUDED_NON_SSE.
- "no" = EXCLUDED_NON_SSE (government, conventional for-profit / privately owned
  mission business / political party) or no substantive social/environmental mission
- Never "no" solely because a clear nonprofit does advocacy / civic campaigns /
  democracy or justice organizing rather than operating a coop or trading enterprise
- Greenwashing test: environmental, nature, outdoor-education, wellness, or
  "community" mission without nonprofit/coop/union governance → "no"
  (EXCLUDED_NON_SSE) — but a registered charity or clear community nonprofit with
  that mission is GOV_4 Yes, not this greenwashing case
- Never rate "no" because a job description is truncated or lacks compensation details"""

# Short restatement of governance/exclusion rules next to the JSON schema so
# head+tail truncation (local Ollama) keeps them with governance_subtype_code.
# Leaf codes are listed so controlled values survive when the mid-prompt taxonomy
# is truncated away.
_GOVERNANCE_SUBTYPE_CODES_RECAP = ", ".join(
    list(GOVERNANCE_SUBTYPES.keys()) + [EXCLUDED_SUBTYPE]
)

ORG_TYPE_RULES_RECAP = f"""GOVERNANCE RULES RECAP (full GOVERNANCE TAXONOMY above takes precedence):
- Pick one governance_subtype_code from this controlled set only (never invent):
  {_GOVERNANCE_SUBTYPE_CODES_RECAP}.
- Government / public agency / municipality / crown corp / school board /
  ministry-run hospital / Indigenous government, or a business one owns →
  EXCLUDED_NON_SSE, "no". A place or Nation name alone is not enough;
  independent Indigenous-led groups stay eligible.
- For-profit, private firm, party; fossil producers and oil/gas
  pipeline/well/plant services (not water pipes, cleanup, monitoring,
  training, renewable gas), any ownership → EXCLUDED_NON_SSE, "no".
- Charity hospitals with their own board → GOV_4, even if publicly funded.
- SSE Yes needs a real SSE governance subtype; governance alone is not Yes."""

BATCH_RATING_GUIDELINES = """Be strict with ratings. Return JSON array ONLY, no preamble.
- GOVERNANCE GATE: Yes only when the employer is nonprofit / coop / union / community —
  never conventional for-profit, consultancy, engineering firm, shipping/trading
  company, or corporate CSR / "social impact" teams.
- EMPLOYER IDENTITY: trust the full employer name; do not swap entities from acronyms.
- Prefer strong_yes (not weak_yes) when a clear nonprofit/charity employer has a
  mission-aligned role — including popular education, democratic / associative-life
  training, community organizing education, and environmental stewardship charities.
- "strong_yes" = SSE-eligible employer with clear SSE values OR volunteer/internship role
  with strong mission and clear organizational alignment at an SSE-eligible employer
- "weak_yes" = SSE-eligible employer that meets must-haves but has weaker participatory
  governance / thinner mission evidence (nonprofit legal form alone is not automatic Yes).
  Do NOT use weak_yes for mission-driven roles inside traditional corporations.
  Prefer weak_yes (not no) for clear nonprofit/charity employers when the only gap is
  thin/missing wage disclosure.
- "no" = government/public-sector, conventional for-profit / CSR roles, profit-focused,
  no mission, or unpaid work without clear volunteer/internship disclosure.
  Do not false-no charities solely for opaque compensation."""

# Single job classification (for real-time during scraping)
SSE_CLASSIFICATION_PROMPT = f"""You are evaluating whether a job posting aligns with Solidarity Economy (SSE) principles.

{SSE_PRINCIPLES}

{EVALUATION_CRITERIA}

ANALYZE THIS JOB:

Organization (scrape metadata — may be stale): {{org_name}}
Role: {{job_title}}
Location: {{location}}
Salary: {{salary}}
Posted: {{posted_date}}

Description:
{{job_description}}

EMPLOYER IDENTITY (mandatory):
- The hiring employer is whoever the posting itself describes (e.g. an "About …"
  section, application/host org, or explicit employer name in the body).
- The Organization metadata field above is only a scrape hint — it can be wrong,
  outdated, or a related brand. If it conflicts with a clear employer in the
  description, trust the description and use that name in reasoning.
- Supporting web evidence must not introduce a third unrelated organization.

{RATING_GUIDELINES}

{ESCAPED_SSE_JSON_OBJECT_SPEC}
"""


def get_sse_classification_prompt(
    org_name: str,
    job_title: str,
    location: str,
    salary: str,
    job_description: str,
    posted_date: str,
) -> str:
    """Format the SSE classification prompt with job details.

    Args:
        org_name: Organization name
        job_title: Job title
        location: Job location
        salary: Salary or compensation info (or "Not specified")
        job_description: Full job description text
        posted_date: Date job was posted (ISO format preferred)

    Returns:
        Formatted prompt string ready for Gemini API
    """
    return SSE_CLASSIFICATION_PROMPT.format(
        org_name=org_name,
        job_title=job_title,
        location=location,
        salary=salary,
        posted_date=posted_date,
        job_description=job_description[:10000],
    )


# Batch classification (process multiple jobs in single API call to minimize quota usage)
SSE_BATCH_CLASSIFICATION_PROMPT = f"""You are evaluating whether job postings align with Solidarity Economy (SSE) principles.

{SSE_PRINCIPLES}

{EVALUATION_CRITERIA}

ANALYZE THESE JOBS (1-indexed):

{{job_list}}

{ESCAPED_SSE_JSON_ARRAY_SPEC}

{BATCH_RATING_GUIDELINES}
"""


def get_sse_batch_classification_prompt(jobs: list[dict]) -> str:
    """Format the batch SSE classification prompt with multiple job details.
    
    Args:
        jobs: List of job dicts with keys: org_name, title (or job_title), location,
             salary, description, posted_date
    
    Returns:
        Formatted prompt string ready for Gemini API
    """
    job_list_text = []
    for i, job in enumerate(jobs, 1):
        org_name = job.get("org_name") or job.get("organization", "Unknown")
        job_title = job.get("title") or job.get("job_title", "Unknown")
        location = job.get("location", "Unknown")
        salary = job.get("salary") or "Not specified"
        description = job.get("description", "")[:3000]  # Truncate for batch
        posted_date = job.get("posted_date", "")
        job_text = f"""
JOB {i}:
Organization: {org_name}
Role: {job_title}
Location: {location}
Salary: {salary}
Posted: {posted_date}
Description:
{description}
"""
        job_list_text.append(job_text)
    
    return SSE_BATCH_CLASSIFICATION_PROMPT.format(
        job_list="\n".join(job_list_text)
    )
