# Taxonomy decisions

Decisions about how employers are classified that keep coming up, with the
reasons, so they aren't reopened without new evidence. Newest first.

## Tim Hortons Foundation Camps is a weak yes: membership unknown (2026-12-27)

**Decision.** Keep it as SSE, rated `weak_yes`, until we see its bylaws.

**Why.** Most of its [board](https://timscamps.com/about-tims-camps/board-of-directors/)
are Tim Hortons restaurant owners or company executives, but directors are not
necessarily the members, so a board list does not settle it. Quebec's Social
Economy Act asks for
[democratic governance by the members](https://chantier.qc.ca/discover-social-economy/definition/?lang=en);
the part we read does not say who the members must be. If the restaurant owners
are members who elect the board democratically, it could pass. If the parent
company appoints the directors or holds a controlling vote, we expect it to
fail.

## Indigenous governments and the businesses they own are not SSE (2026-12-27)

**Decision.** First Nations and Band Councils, tribal councils, treaty and
land-claim governments and Métis governments are EXCLUDED_NON_SSE, like any
other government. So are businesses they own, as Crown corporations are.
Independent Indigenous-led non-profits, co-ops, land trusts and stewardship
societies with their own governing body stay eligible, including those founded
by several Nations. So do Métis organizations that represent their members as
registered non-profit societies with boards those members elect, unless their
own constitution establishes them as a government. This is about governance
form, not the worth of the work.

**Why.** Section 1.2 of the governance document
([Canadian_SSE_CED_Governance_Taxonomy_Unified-v6.docx](Canadian_SSE_CED_Governance_Taxonomy_Unified-v6.docx))
already excluded public Indigenous governments, because SSE must be "autonomous
from public-authority administration". The prompt and `governance.json` said the
opposite. Version 6 adds the businesses they own. The First Nations of Quebec
and Labrador Economic Development Commission also describes a social economy
enterprise as independent of the state and the band council
([portrait](https://cdepnql.org/wp-content/uploads/2019/09/portrait_economie_sociale_eng.pdf),
note 15).

**How the code applies it.** The INDIGENOUS GOVERNMENTS rule in
`utils/governance_taxonomy.py`, two lines in `utils/sse_prompts.py`, and the
GOV_3_2 scope note in `governance.json`. Eight organizations already marked SSE
were changed by hand to EXCLUDED_NON_SSE in the local database: Stz'uminus First
Nation, Tl'etinqox Government, Tŝilhqot'in National Government, Gwich'in Tribal
Council, Nupqu, Canada North Environmental Services, Chu Cho Environmental and
Métis Nation British Columbia, whose
[constitution](https://www.mnbc.ca/wp-content/uploads/2026/08/1.-Constitution-Sept-2025-AGM.pdf)
establishes a government.
No other organization assessed before this date was assessed again.

**Kept as SSE.** Historic Saugeen Métis, and the North Slave Métis Alliance: a
non-profit society since 1996 whose members
[elect its directors](https://www.nsma.net/post/nsma-election). The Alliance
moved from GOV_3_2 to GOV_4_1. It began self-government talks with Canada in
June 2026, so look again if an agreement is signed.

## Fossil-fuel and pipeline work is not SSE, whoever owns it (2026-12-27)

**Decision.** An organization that produces oil, natural gas, bitumen or coal,
or sells construction, operation or maintenance services for oil and gas
pipelines, wells or processing as a regular line of business, is
EXCLUDED_NON_SSE. This holds for co-ops, non-profits and businesses owned by an
Indigenous Nation, and when it also runs real environmental or community
programs. Not excluded: renewable gas; cleanup after extraction; environmental
or safety monitoring; training; groups that oppose or study fossil fuels; and a
Nation or community that signed a benefits agreement or has a project on its
land.

**Why.** Our governance document
([Canadian_SSE_CED_Governance_Taxonomy_Unified-v6.docx](Canadian_SSE_CED_Governance_Taxonomy_Unified-v6.docx))
already decides it. Section 1.3, "Ecological, Labor & Anti-Oppressive
Integrity": "entities engaged in environmental extraction, union suppression,
or systemic exploitation are excluded regardless of legal incorporation"
(citing Miller 2010 and RIPESS 2015). The prompt had narrowed that to
"extractive co-ops". Care for the environment is part of the main definitions: the ILO's
2022 resolution (para. 5) lists values "consistent with care for people and
planet", and the RIPESS Charter includes "protecting the environment and
biodiversity". RIPESS also calls to "aggressively phase out" fossil fuels
([2014 recommendations](https://www.ripess.org/wp-content/uploads/2017/07/SSE_recommendations_post2015_SDGs_EN_with_endorsements.pdf),
2.14). The climate evidence agrees: existing fossil fuel infrastructure alone,
without additional abatement, would exceed the remaining carbon budget for
1.5 °C ([IPCC 2023](https://www.ipcc.ch/report/ar6/syr/summary-for-policymakers/),
B.5), and nearly 60% of oil and gas and 90% of coal must stay in the ground for
an even chance of 1.5 °C
([Welsby et al. 2021](https://www.nature.com/articles/s41586-021-03821-8)). None
of these SSE sources names pipeline contractors: counting their work as
"environmental extraction" is our reading, now written into version 6 of the
document.

**What raised it.** Simpcw Resources Group, owned by Simpcw First Nation, was
rated a strong yes from its ecology page. It lists pipeline construction and
maintenance among its services and, with Ledcor, returned about 192 km of the
Trans Mountain pipeline to service.

**How the code applies it.** Prompt rules in `utils/governance_taxonomy.py` and
`utils/sse_prompts.py`. The model can still miss it, so a person correcting a
stray case is expected. Organizations assessed before this date were not
assessed again.

## Fossil-fuel employers are not "Environment & Circular Economy" (2026-12-18)

**Decision.** Fossil oil, natural gas, bitumen, synthetic crude and coal
producers, and firms whose core work serves their extraction, processing or
transport (oilfield field services, measurement and regulatory compliance for
producing oil and gas sites, pipelines), get `other-nec`, never
`environment-circular-economy`, even when a job posting or a side program
mentions carbon capture, emissions or environmental compliance. Two limits:
renewable natural gas, biogas and renewable hydrogen are not fossil fuels; and
cleanup after extraction (orphan well decommissioning, site reclamation,
contaminated-site remediation) stays Environment when it is the core work.

**Why.** The sector's own scope note excludes "fossil fuel extraction or
non-renewable utilities", and no other sector fits: Production, Construction &
Transportation also excludes non-democratic heavy industry. It is `other-nec`
rather than no sector because an empty sector is picked up again by
`scripts/backfill_org_sectors.py`, whose prompt could put it back in
Environment. `other-nec` only keeps the organization out of that backfill:
`scripts/resort_org_sectors.py --all` can still propose moving it. To protect
a placement a person made from re-sorts, list the organization in
`shared/taxonomy/sector_keep.json`. The assessor
had filed Canadian Natural, an oil sands producer, under Environment because of
a carbon-capture job title, and Blue Chip MRC and Field Services (compliance
work on oil and gas sites) because a priority rule sends environmental
consultancies there; the exclusion sat only in the sector list.

**How the code applies it.** A priority rule in the organization assessor's
prompt (`_SECTOR_PRIORITY_RULES`, `utils/organization_assessment.py`) states
it, ahead of the consultancy rule, which now defers to it. It is a prompt rule:
the model can still miss it, so a person correcting a stray case is expected.

## No "board-governed non-profit" governance type (2026-12-14)

**Decision.** We do not add a governance type for non-profits run by a board
that chooses its own members ("board-governed" or "self-perpetuating"). Such a
non-profit is not a social economy governance form in this taxonomy.

**Why.** Our governance document
([Canadian_SSE_CED_Governance_Taxonomy_Unified-v6.docx](Canadian_SSE_CED_Governance_Taxonomy_Unified-v6.docx))
already decides it. Under "Disqualification of Nominal or Top-Down Forms" it says
that top-down non-profits governed by self-perpetuating boards, without an
active voting membership or community accountability, fail the democratic
accountability principle (Chantier de l'économie sociale 2013; Lasby 2025).
Its accountability principle puts decision-making with those directly
affected, through one-member-one-vote assemblies and similar, rather than
self-perpetuating boards (RIPESS 2015; ILO 2022). Quebec's Loi sur l'économie
sociale (art. 3) requires democratic governance by members. The sources
support excluding these non-profits, not giving them a type of their own.

**Member-governed vs board-governed.** Both have a board. In a member-governed
non-profit, members wider than the board (residents, users, staff,
organizations) can join and vote at an annual general meeting, and they elect
the board, which answers to them. In a board-governed one, the directors are
the only members and choose their own successors, so the board answers only
to itself (and to regulators and funders). The difference is who chooses the
board.

**How the code applies it.** A non-profit stays in its GOV_4 subtype while its
membership is unknown:

- `membership=unconfirmed`: its rating is at most weak yes (flag
  `rating_capped: membership not confirmed open`), and it is on the membership
  review list.
- `membership=open` (its own pages show members vote): it can be a strong yes.
- `membership=closed` (its own pages say the directors are the only members):
  it is excluded (EXCLUDED_NON_SSE, rating no).

**What would reopen it.** The ILO 2022 resolution speaks of "democratic and/or
participatory governance". The document's own rule also allows "community
accountability", and European and OECD definitions include foundations, which
have no members. If we want to admit non-profits that answer to their
community without voting members (for example a board elected by
participants), that would be a change to the governance document first, then
to the code. Also worth checking: Lasby 2025 is a portrait of the non-profit
workforce and may not discuss governance, so Chantier 2013 is the stronger
citation for this rule.

## Words for values and mission (2026-12-14)

**Decision.** An organization's mission is the text it labels "Mission" or
"Mission statement". A "Purpose" / "Raison d'être" or "North Star" is
accepted as its mission, and flagged with which it was. A "Mandate" is used
only when no mission is published anywhere, and is flagged. A "Vision" is
never the mission. Lists headed "Principles" are kept with values but
recorded as principles. A heading that says what it is ("Our Values",
"Values we abide by", "Our Mission", "Our Vision") needs nothing more. When
the employer uses a synonym, its own term is recorded, never a label we made
up: "what we stand for", "ce qui nous guide", "guiding principles", "raison
d'être", "north star".

**Where.** [statement_terms.json](statement_terms.json) lists every heading we
accept, how our rules treat it (its kind) and whether it is accepted, a
fallback or not accepted. The scraper reads its heading patterns from that
file. When a new synonym turns up in a review, add it there, with an example
and the date.
