# Taxonomy decisions

Decisions about how employers are classified that keep coming up, with the
reasons, so they aren't reopened without new evidence. Newest first.

## No "board-governed non-profit" governance type (2026-12-14)

**Decision.** We do not add a governance type for non-profits run by a board
that chooses its own members ("board-governed" or "self-perpetuating"). Such a
non-profit is not a social economy governance form in this taxonomy.

**Why.** Our governance document
([Canadian_SSE_CED_Governance_Taxonomy_Unified-v5.docx](Canadian_SSE_CED_Governance_Taxonomy_Unified-v5.docx))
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
