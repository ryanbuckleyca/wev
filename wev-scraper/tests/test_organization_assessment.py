"""Tests for organization assessment response parsing."""

import json
from unittest.mock import MagicMock, patch

import pytest

import utils.organization_assessment as oa
from utils.organization_assessment import (
    _attach_org_language,
    _build_assessment_prompt,
    _build_search_query,
    _parse_response,
    _parse_website,
    _result_to_db_fields,
)
from utils.organization_language import LanguageClassification
from utils.slug import generate_slug


@patch("utils.organization_assessment.classify_org_language")
def test_english_name_yields_to_research_public_language(mock_classify):
    mock_classify.return_value = LanguageClassification("en", 0.7, "llm_name", ("name_llm=en",))
    row = _attach_org_language(
        {"name": "Acme Foundation", "website": None, "sse_details": {"flags": []}},
        "fr",
    )
    assert row["language"] == "fr"
    flags = row["sse_details"]["flags"]
    assert "language:fr via=public_language" in flags
    assert "language_reason:name_llm=en" in flags


@patch("utils.organization_assessment.classify_org_language")
def test_french_name_beats_english_public_language(mock_classify):
    mock_classify.return_value = LanguageClassification("fr", 0.7, "llm_name", ("name_llm=fr",))
    row = _attach_org_language({"name": "Fondation Acme", "website": None}, "en")
    assert row["language"] == "fr"
    assert "language:fr via=llm_name" in row["sse_details"]["flags"]


@patch("utils.organization_assessment.classify_org_language")
def test_confirmed_english_website_not_overridden_by_public_language(mock_classify):
    mock_classify.return_value = LanguageClassification(
        "en", 0.85, "web_text", ("web_signal=en",)
    )
    row = _attach_org_language({"name": "Acme", "website": "https://x.org"}, "fr")
    assert row["language"] == "en"
    assert "language:en via=web_text" in row["sse_details"]["flags"]


@patch("utils.organization_assessment.classify_org_language")
def test_public_language_used_when_no_name_or_web_signal(mock_classify):
    mock_classify.return_value = LanguageClassification(None, 0.0, "unknown", ())
    row = _attach_org_language({"name": "Neutral Co", "website": None}, "bilingual")
    assert row["language"] == "bilingual"
    assert "language:bilingual via=public_language" in row["sse_details"]["flags"]


@patch("utils.organization_assessment.classify_org_language")
def test_existing_language_never_overwritten_by_attach(mock_classify):
    row = _attach_org_language(
        {"name": "X", "website": None, "language": "fr", "sse_details": {"flags": ["values via=inferred"]}},
        "en",
    )
    assert row["language"] == "fr"
    mock_classify.assert_not_called()
    assert "language:fr via=kept" in row["sse_details"]["flags"]
    assert "values via=inferred" in row["sse_details"]["flags"]


def _assessment_json(**overrides) -> str:
    payload = {
        "canonical_name": "Nature Visuals",
        "slug": "nature-visuals",
        "website": "https://example.org",
        "description_en": "A short description.",
        "description_fr": "Une courte description.",
        "mission_statement_en": "Promote conservation through storytelling.",
        "mission_statement_fr": "Promouvoir la conservation par le récit.",
        "governance_subtype_code": "GOV_4_1_MEMBER_NPO", "governance_category_id": "GOV_4",
        "values_raw": None,
        "values": ["Help Society"],
        "sse_rating": "strong_yes",
        "sse_confidence": 0.9,
        "sse_reasoning_en": "Aligned with SSE.",
        "sse_reasoning_fr": "Aligné avec l'ESS.",
        "must_haves_met": ["Clear purpose beyond profit"],
        "nice_to_haves_met": [],
        "flags": [
            "description via=extracted",
            "mission via=extracted",
            "values via=extracted",
        ],
        "public_language": None,
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_parse_response_keeps_over_limit_text_until_truncate():
    """Parse does not truncate; oversize detection is for _smart_truncate."""
    from utils.organization_assessment import (
        _ORG_DESCRIPTION_MAX_CHARS,
        _SSE_REASONING_MAX_CHARS,
        _fields_over_limit,
    )

    reasoning = ("word " * 200).strip()
    description = "y" * 1200
    assert len(reasoning) > _SSE_REASONING_MAX_CHARS
    assert len(description) > _ORG_DESCRIPTION_MAX_CHARS

    result = _parse_response(
        _assessment_json(sse_reasoning_en=reasoning, description_en=description),
        "Nature Visuals",
    )

    assert result is not None
    assert result["sse_reasoning_en"] == reasoning
    assert result["description_en"] == description
    over = _fields_over_limit(result)
    assert "sse_reasoning_en" in over
    assert "description_en" in over


@patch('utils.organization_assessment.get_sse_provider')
def test_ensure_length_limits_truncates_oversize_fields(mock_get_sse_provider):
    from utils.organization_assessment import (
        _ORG_DESCRIPTION_MAX_CHARS,
        AssessedOrgResult,
        OrganizationAssessor,
        _fields_over_limit,
    )

    mock_get_sse_provider.return_value = MagicMock() # Mock the provider

    assessor = OrganizationAssessor()

    long_desc = "y" * 1200
    result = AssessedOrgResult(
        canonical_name="Nature Visuals",
        slug="nature-visuals",
        website="https://example.org",
        description_en=long_desc,
        description_fr=None,
        mission_statement_en=None,
        mission_statement_fr=None,
        governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
        sector_id=None,
        values_raw=None,
        values=[],
        sse_rating="no",
        sse_confidence=0.5,
        sse_reasoning_en=None,
        sse_reasoning_fr=None,
        must_haves_met=[],
        nice_to_haves_met=[],
        flags=[],
        public_language=None,
        geographic_scope=None,
        headquarters_municipality=None,
        headquarters_province=None,
    )

    fixed = assessor._ensure_length_limits(result, "Nature Visuals")

    assert fixed is not None
    assert len(fixed["description_en"]) <= _ORG_DESCRIPTION_MAX_CHARS
    assert "length_limit: truncated description_en" in fixed["flags"]
    assert not _fields_over_limit(fixed)


def test_omit_null_locale_fields_keeps_existing_fr_on_reassess():
    from utils.organization_assessment import (
        _omit_null_locale_fields_from_update,
        _result_to_db_fields,
    )

    result = _parse_response(
        _assessment_json(
            description_en="English only this pass.",
            description_fr=None,
            mission_statement_en="English mission.",
            mission_statement_fr=None,
            sse_reasoning_en="English reasoning.",
            sse_reasoning_fr=None,
        ),
        "Nature Visuals",
    )
    assert result is not None
    assert result["description_fr"] is None
    assert result["sse_reasoning_fr"] is None

    updates = _omit_null_locale_fields_from_update(_result_to_db_fields(result))
    assert updates["description_en"] == "English only this pass."
    assert "description_fr" not in updates
    assert "mission_statement_fr" not in updates
    assert updates["description"] == "English only this pass."


def test_merge_sse_details_preserves_prior_fr_reasoning():
    from utils.organization_assessment import (
        _merge_sse_details_preserving_reasoning,
        _result_to_db_fields,
    )

    result = _parse_response(
        _assessment_json(
            sse_reasoning_en="New English reasoning.",
            sse_reasoning_fr=None,
        ),
        "Nature Visuals",
    )
    assert result is not None
    updates = _merge_sse_details_preserving_reasoning(
        _result_to_db_fields(result),
        {
            "reasoning_en": "Old English",
            "reasoning_fr": "Ancien raisonnement français.",
            "reasoning": "Old English",
        },
    )
    details = updates["sse_details"]
    assert details["reasoning_en"] == "New English reasoning."
    assert details["reasoning_fr"] == "Ancien raisonnement français."
    assert details["reasoning"] == "New English reasoning."


def test_parse_response_does_not_invent_missing_reasoning_locale():
    result = _parse_response(
        _assessment_json(sse_reasoning_en="Only English.", sse_reasoning_fr=None),
        "Nature Visuals",
    )
    assert result is not None
    assert result["sse_reasoning_en"] == "Only English."
    assert result["sse_reasoning_fr"] is None


def test_org_assessment_prompt_requires_evidence_not_type_label_alone():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Acme Inc.",
        "Montreal",
        "QC",
        job_title="Cook",
        description="listing notes",
    )
    assert "evidence over labels" in prompt
    assert "subtype alone is\nnever sufficient" in prompt or "subtype alone is never sufficient" in prompt
    assert "Base the rating on mission/governance evidence" in prompt


def test_org_assessment_prompt_asks_to_paraphrase_within_limits():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Hamilton Bike Share Inc.",
        "Hamilton",
        "ON",
        job_title="Coordinator",
        description="listing notes",
    )
    assert "paraphrase to fit completely" in prompt
    assert "Never cut off mid-word or mid-sentence" in prompt
    assert "paraphrase and condense" in prompt
    assert "Do NOT restate must_haves_met" in prompt
    assert "Reasoning must be brief (2–4 sentences)" in prompt
    assert "MUST fit within" in prompt
    assert "description_en" in prompt and "description_fr" in prompt
    assert "BILINGUAL PUBLIC COPY" in prompt


def test_org_assessment_prompt_prioritizes_name_then_bilingual_website_evidence():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Aliments Prémont Inc.",
        "Sainte-Angèle-de-Prémont",
        "QC",
        job_title="Coordinator",
        description="listing notes",
    )
    assert "Priority for public_language" in prompt
    assert "Organization name only as weak evidence" in prompt
    assert "substantial English AND French" in prompt


def test_parse_website_keeps_employer_owned_host():
    assert _parse_website("https://www.mindrift.ai/about") == "https://www.mindrift.ai/about"
    assert _parse_website("mindrift.ai") == "https://mindrift.ai"


def test_parse_website_accepts_shared_hosts_for_org_identity():
    """Shared platform URLs are now accepted for org identity tracking."""
    assert _parse_website("https://boards.greenhouse.io/acme") == "https://boards.greenhouse.io/acme"
    assert _parse_website("https://facebook.com/acme-org") == "https://facebook.com/acme-org"
    assert _parse_website("https://www.linkedin.com/company/acme") == "https://www.linkedin.com/company/acme"


def test_parse_response_defaults_missing_content_provenance_to_inferred():
    """Model omitted provenance flags — description defaults to inferred.

    Mission and values are never inferred. A values list with no provenance
    is dropped.
    """
    result = _parse_response(
        _assessment_json(flags=[]),
        "Nature Visuals",
    )
    assert result is not None
    assert "description via=inferred" in result["flags"]
    assert "mission via=absent" in result["flags"]
    assert "values via=absent" in result["flags"]
    assert result["values"] == []


def test_parse_response_keeps_explicit_extracted_provenance():
    result = _parse_response(
        _assessment_json(
            flags=[
                "description via=extracted",
                "mission via=extracted",
                "values via=extracted",
            ],
        ),
        "Nature Visuals",
    )
    assert result is not None
    assert "description via=extracted" in result["flags"]
    assert "description via=inferred" not in result["flags"]
    assert "mission via=inferred" not in result["flags"]
    assert "values via=inferred" not in result["flags"]


def test_parse_response_normalizes_legacy_inferred_flags():
    result = _parse_response(
        _assessment_json(
            flags=["description_inferred", "mission_extracted", "values_inferred"],
        ),
        "Nature Visuals",
    )
    assert result is not None
    assert "description via=inferred" in result["flags"]
    assert "mission via=extracted" in result["flags"]
    assert "values via=absent" in result["flags"]
    assert "values_inferred_downgraded_to_absent" in result["flags"]
    assert result["values"] == []
    assert "description_inferred" not in result["flags"]


def test_parse_response_accepts_shared_website_for_identity():
    """Shared platform URLs are now accepted for org identity tracking."""
    result = _parse_response(
        _assessment_json(website="https://boards.greenhouse.io/nature-visuals"),
        "Nature Visuals",
    )
    assert result is not None
    assert result["website"] == "https://boards.greenhouse.io/nature-visuals"


def test_apply_website_known_guard_trusts_discovered_url():
    """With Tavily grounding, discovered URLs are now trusted over known URLs."""
    from utils.organization_assessment import _apply_website_known_guard

    result = _parse_response(
        _assessment_json(website="https://discovered-example.org"),
        "Nature Visuals",
    )
    assert result is not None
    guarded = _apply_website_known_guard(result, "https://old-known.org")
    # Now trusts the discovered URL from Tavily
    assert guarded["website"] == "https://discovered-example.org"
    # Flags the update for auditing
    assert any("website_updated" in str(f) for f in (guarded.get("flags") or []))


def test_build_search_query_does_not_mention_official_website():
    """Search query no longer includes 'official website' to avoid biasing toward generic content."""
    assert _build_search_query("Mindrift", "Toronto", "ON") == (
        '"Mindrift" Toronto, ON, Canada'
    )


def test_build_search_query_includes_known_website():
    """Known website still included in search query but without 'official website' phrase."""
    assert _build_search_query(
        "Gates Foundation",
        known_website="https://www.gatesfoundation.org/",
    ) == (
        '"Gates Foundation" Canada https://www.gatesfoundation.org/'
    )


def test_org_assessment_prompt_uses_org_not_job_sse_criteria():
    from utils.organization_assessment import _build_assessment_prompt
    from utils.sse_prompts import ORG_EVALUATION_CRITERIA

    prompt = _build_assessment_prompt(
        "Hamilton Bike Share Inc.",
        "Hamilton",
        "ON",
        job_title="Coordinator",
        description="truncated job posting...",
    )
    assert "ORGANIZATION (employer)" in prompt
    # Job must-haves 4–5 must not appear as numbered org criteria.
    assert "4. Transparent compensation" not in prompt
    assert "5. Clear job expectations" not in prompt
    assert "Do NOT flag missing job salary" in prompt
    assert 'Do NOT put "Transparent compensation"' in prompt
    assert "ORG MUST-HAVES / NICE-TO-HAVES LABELS" in prompt
    assert "GOVERNANCE GATE" in prompt
    assert ORG_EVALUATION_CRITERIA in prompt


def test_org_parse_strips_job_leaked_must_haves():
    result = _parse_response(
        _assessment_json(
            canonical_name="Community Hub",
            slug="community-hub",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="strong_yes",
            must_haves_met=[
                "Clear purpose beyond profit",
                "Transparent compensation",
                "Clear job expectations",
            ],
            nice_to_haves_met=["Participatory governance", "salary disclosure"],
        ),
        "Community Hub",
    )
    assert result is not None
    assert result["must_haves_met"] == ["Clear purpose beyond profit"]
    assert result["nice_to_haves_met"] == ["Participatory governance"]


def test_org_parse_keeps_only_known_criterion_labels():
    """Labels the model makes up are dropped; known ones are kept in any case."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Community Hub",
            slug="community-hub",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="strong_yes",
            must_haves_met=[
                "CLEAR PURPOSE BEYOND PROFIT",
                "2. Impact described intentionally - annual impact report",
                "Organisation\u2019s work contributes to social/community/environmental good",
                "Strong brand",
                "Mission reinvestment",  # a nice-to-have, not a must-have
            ],
            nice_to_haves_met=[
                "Solidarity-driven culture (cooperation, mutual support)",
                "investment in people",
                "Great office",
            ],
        ),
        "Community Hub",
    )
    assert result is not None
    assert result["must_haves_met"] == [
        "CLEAR PURPOSE BEYOND PROFIT",
        "2. Impact described intentionally - annual impact report",
        "Organisation\u2019s work contributes to social/community/environmental good",
    ]
    assert result["nice_to_haves_met"] == [
        "Solidarity-driven culture (cooperation, mutual support)",
        "investment in people",
    ]


def test_governance_gate_forces_for_profit_weak_yes_to_no():
    result = _parse_response(
        _assessment_json(
            canonical_name="Aliments Prémont Inc.",
            slug="aliments-premont-inc",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "Mission mentions respect for individuals and the environment."
            ),
        ),
        "Aliments Prémont Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("governance_gate" in f for f in result["flags"])


def test_governance_gate_keeps_nonprofit_yes():
    result = _parse_response(
        _assessment_json(governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4", sse_rating="strong_yes"),
        "Nature Visuals",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"


def test_org_assessment_prompt_excludes_government_from_sse():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt("City of Ottawa", "Ottawa", "ON", "", "")
    assert "Government" in prompt or "government" in prompt
    assert "Public service is not SSE" in prompt or "public-sector" in prompt.lower()


def test_org_assessment_prompt_rejects_mission_only_private_enterprise():
    """Mission-driven private schools must be excluded, not invented SE."""
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt("Toronto Nature School", "Toronto", "ON", "", "")
    assert "EXCLUDED_NON_SSE" in prompt or "excluded" in prompt.lower()
    assert "GOVERNANCE" in prompt or "governance" in prompt.lower()



def test_governance_gate_forces_government_yes_to_no():
    """Public-sector orgs are not SSE governance forms (intentional)."""
    result = _parse_response(
        _assessment_json(
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="strong_yes",
            sse_reasoning_en="Public agency serving community needs.",
        ),
        "City Parks Department",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("governance_gate" in f for f in result["flags"])


def test_governance_gate_keeps_yes_when_type_is_null():
    """Null type means unknown — do not demote a model Yes."""
    result = _parse_response(
        _assessment_json(
            governance_subtype_code=None, governance_category_id=None,
            sse_rating="strong_yes",
            sse_reasoning_en="Clear community ownership and mission.",
        ),
        "Mystery Mutual",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"
    assert not any("governance_gate" in f for f in result["flags"])


def test_governance_gate_forces_other_yes_to_no():
    result = _parse_response(
        _assessment_json(
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="weak_yes",
            sse_reasoning_en="Mentions environment in CSR copy.",
        ),
        "Acme Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("governance_gate" in f for f in result["flags"])


def test_governance_gate_keeps_member_npo_yes():
    """SSE governance subtypes keep a model Yes."""
    result = _parse_response(
        _assessment_json(
            governance_subtype_code="GOV_4_1_MEMBER_NPO",
            governance_category_id="GOV_4",
            sse_rating="strong_yes",
            sse_reasoning_en="Member-owned mutual support structure.",
        ),
        "Grassroots Org",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"
    assert not any("governance_gate" in f for f in result["flags"])



def test_org_assessment_prompt_charity_community_nonprofit_floor():
    """Charities/community env nonprofits → GOV_4 + ≥weak_yes, not EXCLUDED/no."""
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Community Ecology Centre",
        "Norval",
        "ON",
        job_title="",
        description="",
    )
    assert "charities are never EXCLUDED for lacking cooperative governance" in prompt
    assert 'AT LEAST "weak_yes"' in prompt
    assert "board + executive director is still a GOV_4 subtype" in prompt
    assert "NEVER rate a registered charity" in prompt


def test_org_assessment_prompt_mutual_aid_strong_yes_calibration():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Service d'entraide communautaire",
        "Montreal",
        "QC",
        "",
        "",
    )
    assert "mutual-aid, collective care, or solidarity" in prompt
    assert "flat or non-hierarchical structure" in prompt
    assert "Explicit cooperative labels are NOT required for strong_yes" in prompt


def test_org_assessment_prompt_political_parties_are_other_not_government():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Provincial Political Party",
        "Toronto",
        "ON",
        "",
        "",
    )
    assert "Political parties and electoral organizations" in prompt
    assert "EXCLUDED_NON_SSE" in prompt
    assert "rating \"no\"" in prompt
    assert "parties are NOT 'government'" in prompt or "NOT political parties" in prompt
    # Must not instruct mapping parties to government
    assert "NOT political parties — parties are also EXCLUDED_NON_SSE" in prompt


def test_org_assessment_prompt_excludes_fossil_fuel_work_under_any_ownership():
    from utils.governance_taxonomy import format_governance_taxonomy_prompt
    from utils.organization_assessment import _build_assessment_prompt
    from utils.sse_prompts import ORG_TYPE_RULES_RECAP

    gov = format_governance_taxonomy_prompt()
    assert "FOSSIL FUELS (applies to every ownership form" in gov
    # A benefits agreement or work against fossil fuels is not fossil-fuel work.
    assert "signed a benefits agreement" in gov
    assert "opposing or studying fossil fuels" in gov
    assert "oil/gas pipeline/well/plant services" in " ".join(ORG_TYPE_RULES_RECAP.split())
    assert "water pipes" in ORG_TYPE_RULES_RECAP
    prompt = _build_assessment_prompt("Nation Resources LLP", "Barriere", "BC", "", "")
    assert "oil and gas pipelines, wells or processing" in prompt
    # Renewable gas and water pipelines are not caught by the automatic no.
    assert "renewable gas" in prompt
    assert "water or other non-fossil pipelines" in prompt
    # The local model keeps only the prompt's ends; the recap's exceptions must
    # survive that cut along with the exclusion itself.
    from llm.tavily_grounding import truncate_keep_ends

    for limit in (8000, 10000):
        cut = " ".join(truncate_keep_ends(prompt, limit).split())
        assert "oil/gas pipeline/well/plant services" in cut
        assert "(not water pipes, cleanup, monitoring, training, renewable gas)" in cut


def test_org_assessment_prompt_excludes_indigenous_governments_not_independent_groups():
    from utils.governance_taxonomy import format_governance_taxonomy_prompt
    from utils.organization_assessment import _build_assessment_prompt
    from utils.sse_prompts import ORG_TYPE_RULES_RECAP

    gov = format_governance_taxonomy_prompt()
    assert "governments are EXCLUDED_NON_SSE" in gov
    assert "so are businesses they own" in gov
    assert "are NOT excluded for being governments" not in gov
    # Independent Indigenous-led organizations stay eligible.
    assert "NOT excluded: independent Indigenous-led non-profits" in gov
    assert "independent Indigenous-led groups stay eligible" in ORG_TYPE_RULES_RECAP
    assert "societies with member-elected boards (GOV_4_1_MEMBER_NPO), unless their" in gov
    assert "British Columbia is EXCLUDED_NON_SSE" in gov
    # The dictionary entry agrees with the rule.
    assert "Not Indigenous governments or the businesses they own" in gov
    prompt = _build_assessment_prompt("Stewardship Society", "Terrace", "BC", "", "")
    assert "Indigenous governments and the" in prompt


def test_org_assessment_prompt_keeps_citizens_advocacy_nonprofits():
    from utils.governance_taxonomy import format_governance_taxonomy_prompt
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt("Leadnow", "Vancouver", "BC", "", "")
    assert "citizens' advocacy / campaign nonprofits are NOT political parties" in prompt
    assert "Leadnow-style" in prompt
    assert "trading social enterprise" in prompt
    gov = format_governance_taxonomy_prompt()
    assert "Do NOT exclude citizens' advocacy" in gov
    assert "never EXCLUDED_NON_SSE for 'not an enterprise'" in gov


def test_org_assessment_prompt_keeps_publicly_funded_charity_hospitals():
    from utils.governance_taxonomy import format_governance_taxonomy_prompt
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Holland Bloorview Kids Rehabilitation Hospital", "Toronto", "ON", "", ""
    )
    assert "public funding is NOT government" in prompt
    assert "Holland Bloorview-style" in prompt
    assert "OHIP/Medicare" in prompt
    assert "non-profit teaching / rehabilitation" in prompt
    gov = format_governance_taxonomy_prompt()
    assert "independent registered-charity / non-profit hospitals" in gov
    assert "hospital authorities and ministry-run" in gov


def test_governance_gate_keeps_charity_nonprofit_weak_yes():
    """Simulates corrected charity assessment: nonprofit + weak_yes survives gate."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Community Ecology Centre",
            slug="community-ecology-centre",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "Registered community environmental charity with clear public-benefit mission."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
        ),
        "Community Ecology Centre",
    )
    assert result is not None
    assert result["sse_rating"] == "weak_yes"
    assert not any("governance_gate" in f for f in result["flags"])


def test_result_to_db_fields_includes_evidence_website():
    from utils.organization_assessment import _result_to_db_fields

    result = _parse_response(
        _assessment_json(website="https://greencommunitiescanada.org"),
        "Green Communities Canada",
    )
    assert result is not None
    updates = _result_to_db_fields(result)
    assert updates.get("website") == "https://greencommunitiescanada.org"


def test_result_to_db_fields_omits_shared_host_website():
    """_result_to_db_fields still uses evidence_domain filter (historical behavior).

    Full website acceptance with flags happens in assess_and_build_update().
    """
    from utils.organization_assessment import _result_to_db_fields

    result = _parse_response(
        _assessment_json(website="https://linkedin.com/company/acme"),
        "Acme",
    )
    assert result is not None
    # After parsing, website is accepted
    assert result["website"] == "https://linkedin.com/company/acme"
    # But _result_to_db_fields still filters it (legacy behavior)
    updates = _result_to_db_fields(result)
    assert "website" not in updates


def test_assess_and_build_row_uses_hq_location_when_geocoding_hq():
    from utils.organization_assessment import OrganizationAssessor

    result = _parse_response(
        _assessment_json(
            headquarters_municipality="Ottawa",
            headquarters_province="ON",
        ),
        "Nature Visuals",
    )
    assert result is not None

    assessor = object.__new__(OrganizationAssessor)
    assessor.assess = MagicMock(return_value=result)

    with patch(
        "utils.organization_assessment.parse_address_with_geocodio",
        return_value={
            "municipality": "Ottawa",
            "province": "ON",
            "lat": 45.4215,
            "lng": -75.6972,
            "geocode_accuracy_type": "city",
        },
    ) as mock_geocode, patch(
        "utils.organization_assessment.classify_org_language",
        return_value=LanguageClassification(None, 0.0, "unknown", ()),
    ):
        row = assessor.assess_and_build_row(
            raw_name="Nature Visuals",
            municipality="Toronto",
            province="ON",
            canonical_loc="Toronto, ON",
        )

    mock_geocode.assert_called_once_with("Ottawa, ON")
    assert row is not None
    assert row["location"] == "Ottawa, ON"
    assert row["municipality"] == "Ottawa"
    assert row["province"] == "ON"
    assert row["lat"] == 45.4215
    assert row["lng"] == -75.6972


def test_assess_and_build_row_preserves_canonical_loc_when_only_province_hq():
    """Province-only LLM output must not clobber city-level canonical location.

    When headquarters_municipality is absent but headquarters_province is set,
    the assessor must keep the original canonical_loc for the `location`
    string, must NOT geocode the bare province string, and must preserve the
    municipality from the canonical fallback geocode while still applying
    the province validator to the final province value.
    """
    from utils.organization_assessment import OrganizationAssessor

    result = _parse_response(
        _assessment_json(
            headquarters_municipality=None,
            headquarters_province="ON",
        ),
        "Nature Visuals",
    )
    assert result is not None

    assessor = object.__new__(OrganizationAssessor)
    assessor.assess = MagicMock(return_value=result)

    with patch(
        "utils.organization_assessment.parse_address_with_geocodio",
        return_value={
            "municipality": "Toronto",
            "province": "ON",
            "lat": 43.6532,
            "lng": -79.3832,
            "geocode_accuracy_type": "city",
        },
    ) as mock_geocode, patch(
        "utils.organization_assessment.classify_org_language",
        return_value=LanguageClassification(None, 0.0, "unknown", ()),
    ):
        row = assessor.assess_and_build_row(
            raw_name="Nature Visuals",
            municipality="Toronto",
            province="ON",
            canonical_loc="Toronto, ON",
        )

    # Must not be called with bare province "ON"
    mock_geocode.assert_called_once_with("Toronto, ON")
    assert row is not None
    assert row["location"] == "Toronto, ON"
    assert row["municipality"] == "Toronto"
    assert row["province"] == "ON"
    assert row["lat"] == 43.6532
    assert row["lng"] == -79.3832


def test_private_company_gate_keeps_inc_charity_with_mission_no_cra():
    """Inc. + clear nonprofit mission (no CRA phrase) must stay Yes/nonprofit."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Community Care Inc.",
            slug="community-care-inc",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="strong_yes",
            sse_reasoning_en=(
                "A mission-driven nonprofit with a clear public-benefit mandate "
                "serving vulnerable families; volunteer board oversees programs."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
            flags=[],
        ),
        "Community Care Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"
    assert not any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_keeps_inc_without_shareholders_soft_path():
    """'without shareholders' must not demote via bare shareholder match."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Community Arts Collective Inc.",
            slug="community-arts-collective-inc",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="strong_yes",
            sse_reasoning_en=(
                "A mission-driven community arts group without shareholders; "
                "programs are overseen by a volunteer board."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
            flags=[],
        ),
        "Community Arts Collective Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"
    assert not any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_demotes_inc_with_commercial_ownership():
    """Inc. + private/commercial ownership language without charity → other/no."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Family Music Programs Inc.",
            slug="family-music-programs-inc",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            governance_confidence=0.88,
            governance_reasoning="Member NPO with a board.",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "A privately owned commercial music school offering fee-based "
                "private lessons; founder-owned studio with shareholders."
            ),
            must_haves_met=["Clear purpose beyond profit"],
            flags=[],
        ),
        "Family Music Programs Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert result["governance_subtype"] == "EXCLUDED_NON_SSE"
    assert result["governance_confidence"] is None
    assert result["governance_reasoning"] is None
    assert any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_demotes_inc_commercial_despite_soft_mission_cues():
    """Private/commercial evidence must beat soft mission/board keep language."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Harmony Music Academy Inc.",
            slug="harmony-music-academy-inc",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "A privately owned commercial for-profit music school with a "
                "mission-driven ethos and a board of directors overseeing programs."
            ),
            must_haves_met=["Clear purpose beyond profit"],
            flags=[],
        ),
        "Harmony Music Academy Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_keeps_community_service_language():
    """'Community recitals' matches soft nonprofit pattern and keeps the org."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Melody Music School Inc.",
            slug="melody-music-school-inc",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "A nonprofit music school offering lessons and community "
                "recitals with a mission-driven approach."
            ),
            must_haves_met=["Clear purpose beyond profit"],
            flags=[],
        ),
        "Melody Music School Inc.",
    )
    assert result is not None
    # "community recitals" matches SOFT_NONPROFIT_EVIDENCE_RE pattern
    assert result["sse_rating"] == "weak_yes"
    assert not any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_demotes_consulting_inc_without_strong_soft():
    """Consulting Inc. Yes with no private keywords and no strong soft → demote."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Northwind Consulting Inc.",
            slug="northwind-consulting-inc",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "An environmental consulting firm helping clients meet "
                "regulatory requirements; board of directors sets strategy."
            ),
            must_haves_met=["Clear purpose beyond profit"],
            flags=[],
        ),
        "Northwind Consulting Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("private_company_gate" in f for f in result["flags"])


@pytest.mark.parametrize("org_type", ["cooperative", "union"])
def test_private_company_gate_skips_coop_union_with_corp_suffix(org_type):
    """Corp suffix alone must not demote cooperative/union without registration."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Workers Collective Inc.",
            slug="workers-collective-inc",
            governance_subtype_code=("GOV_1_1_WORKER_COOP" if org_type == "cooperative" else "GOV_5_3_DEMOCRATIC_UNION"), governance_category_id=("GOV_1" if org_type == "cooperative" else "GOV_5"),
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "A member-run organization providing mutual support; "
                "no charity registration cited."
            ),
            must_haves_met=["Clear purpose beyond profit"],
            flags=[],
        ),
        "Workers Collective Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "weak_yes"
    assert not any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_demotes_explicit_for_profit_evidence():
    result = _parse_response(
        _assessment_json(
            canonical_name="Green Consult Co",
            slug="green-consult-co",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "A privately owned environmental consultancy with CSR language."
            ),
        ),
        "Green Consult Co",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("private_company_gate" in f for f in result["flags"])


@pytest.mark.parametrize(
    "nonprofit_phrase",
    ("not-for-profit", "not for profit"),
)
def test_private_company_gate_keeps_not_for_profit_wording(nonprofit_phrase):
    """Hyphenated / spaced 'not for profit' must not trip for-profit demotion.

    Uses an Inc. canonical name and no other keep cues so only the lookbehind
    protects the rating. Regression: Arc Poetry Society was flipped
    strong_yes → no because ``for[- ]profits?`` matched inside
    ``not-for-profit``.
    """
    result = _parse_response(
        _assessment_json(
            canonical_name="Arc Poetry Society Inc.",
            slug="arc-poetry-society",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="strong_yes",
            sse_reasoning_en=(
                f"As a {nonprofit_phrase} cultural society publishing "
                "contemporary poetry and supporting the arts, it serves a "
                "clear public benefit."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
        ),
        "Arc Poetry Society Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"
    assert not any("private_company_gate" in f for f in result["flags"])


@pytest.mark.parametrize(
    "nonprofit_phrase",
    (
        "not  for profit",
        "not for  profit",
        "not\u2011for\u2011profit",
        "not\u2013for\u2013profit",
        "not\u00adfor\u00adprofit",
    ),
)
def test_private_company_gate_keeps_irregular_not_for_profit_whitespace(nonprofit_phrase):
    """Extra spaces between not/for/profit still count as not-for-profit wording.

    No other keep cue is present, and the name has an Inc. suffix, so only the
    collapsed not-for-profit phrase can preserve the Yes.
    """
    result = _parse_response(
        _assessment_json(
            canonical_name="Arc Poetry Society Inc.",
            slug="arc-poetry-society",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="strong_yes",
            sse_reasoning_en=(
                f"As a {nonprofit_phrase} cultural society publishing contemporary poetry."
            ),
            must_haves_met=["Clear purpose beyond profit"],
            flags=[],
        ),
        "Arc Poetry Society Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"
    assert not any("private_company_gate" in f for f in result["flags"])


@pytest.mark.parametrize(
    "for_profit_phrase",
    ("for  profit", "for\u2011profit", "for\u2014profit"),
)
def test_private_company_gate_demotes_for_profit_spelling_variants(for_profit_phrase):
    result = _parse_response(
        _assessment_json(
            canonical_name="Acme Services",
            slug="acme-services",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="weak_yes",
            sse_reasoning_en=f"A {for_profit_phrase} consultancy with CSR language.",
        ),
        "Acme Services",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_still_demotes_bare_for_profit():
    result = _parse_response(
        _assessment_json(
            canonical_name="Acme Services",
            slug="acme-services",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="weak_yes",
            sse_reasoning_en=(
                "A for-profit consultancy with CSR language."
            ),
        ),
        "Acme Services",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert any("private_company_gate" in f for f in result["flags"])


def test_private_company_gate_keeps_inc_with_charity_registration_evidence():
    result = _parse_response(
        _assessment_json(
            canonical_name="Community Care Inc.",
            slug="community-care-inc",
            governance_subtype_code="GOV_4_1_MEMBER_NPO", governance_category_id="GOV_4",
            sse_rating="strong_yes",
            sse_reasoning_en=(
                "Registered charity with a clear public-benefit mission and "
                "non-distribution constraints."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
        ),
        "Community Care Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "strong_yes"
    assert not any("private_company_gate" in f for f in result["flags"])


def test_org_assessment_prompt_rejects_commercial_inc_music_schools():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Family Music Programs Inc.",
        "Toronto",
        "ON",
        "",
        "",
    )
    assert "commercial Inc./Ltd. businesses are not nonprofits" in prompt
    # Check for website rules about accepting URLs
    assert "ACCEPT any URL that identifies this specific organization" in prompt
    assert "Social media and marketplace pages are LEGITIMATE web presences" in prompt


def test_org_assessment_prompt_place_name_not_government():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Riverside Wind Orchestra",
        "Riverside",
        "ON",
        "",
        "",
    )
    assert "geographic branding only" in prompt
    assert "Community orchestras" in prompt
    assert "arts marketing, audience development" in prompt.lower()


def test_place_name_guard_remaps_community_orchestra_from_government():
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            governance_confidence=0.7,
            governance_reasoning="Assumed municipal from the place name.",
            sector_id="community-development-philanthropy-volunteering",
            sse_rating="no",
            sse_reasoning_en=(
                "Named after the town of Riverside; assumed to be a public body "
                "from the place name alone."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "weak_yes"
    assert result["sector_id"] == "arts-culture-media"
    # Cleared false EXCLUDED; do not invent GOV_4_1 without membership evidence.
    assert result["governance_subtype"] is None
    assert result["governance_confidence"] is None
    assert result["governance_reasoning"] is None
    assert any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_remaps_other_nec_community_orchestra():
    """Place-name-only exclusion with residual other-nec still remaps to arts."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            governance_confidence=0.7,
            governance_reasoning="Assumed municipal from the place name.",
            sector_id="other-nec",
            sse_rating="no",
            sse_reasoning_en=(
                "Named after the town of Riverside; assumed to be a public body "
                "from the place name alone."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "weak_yes"
    assert result["sector_id"] == "arts-culture-media"
    assert result["governance_subtype"] is None
    assert any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_keeps_no_when_only_purpose_must_have_met():
    """Purpose alone is not enough to restore Yes after a place-name false No."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "Classified as government because of the town name; thin mission "
                "evidence beyond a purpose statement."
            ),
            must_haves_met=["Clear purpose beyond profit"],
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert result["governance_subtype"] is None
    assert any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_keeps_true_municipal_agency():
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Community Orchestra",
            slug="riverside-community-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "A municipal department of the City of Riverside Parks Division "
                "with a governing body appointed by council."
            ),
        ),
        "Riverside Community Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert not any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_keeps_public_hospital_operator():
    """Place-name wording does not overturn a public hospital operator."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "Named after the town of Riverside, but it is the public hospital "
                "operator for the region."
            ),
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert not any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_ignores_hospital_funding_alone():
    """Hospital funding or governance is not a place-name mistake."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Community Orchestra",
            slug="riverside-community-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "Hospital governance and OHIP funding cover the program."
            ),
        ),
        "Riverside Community Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert not any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_ignores_explanation_rejecting_place_name():
    """Mentioning (and dismissing) the place name is not a place-name basis."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "Riverside in the name is geographic branding only; rated no "
                "not because of the town name but because no public materials "
                "describe a mission."
            ),
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert not any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_remaps_when_place_name_suggests_government():
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en="The town name suggests a municipal program.",
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert any("place_name_guard" in f for f in result["flags"])


@pytest.mark.parametrize(
    "reasoning, matches",
    [
        ("Classified as government from the town name.", True),
        ("Labelled as a municipal body by the city name alone.", True),
        ("The town name means it is a municipal agency.", True),
        ("Not classified as government from the town name; it is a charity.", False),
        ("The town name means a regional audience, not public ownership.", False),
        ("Classified as government because council appoints the board.", False),
    ],
)
def test_place_name_basis_affirmative_wording(reasoning, matches):
    from utils.organization_assessment import _PLACE_NAME_BASIS_RE

    assert bool(_PLACE_NAME_BASIS_RE.search(reasoning)) is matches


def test_place_name_guard_ignores_place_name_suggesting_only_geography():
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "The town name suggests a geographic link, not public ownership."
            ),
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "no"
    assert not any("place_name_guard" in f for f in result["flags"])


def test_place_name_guard_keeps_no_when_purpose_must_have_unmet():
    """Remap the subtype, but an independent eligibility failure keeps No."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "Classified as government because of the town name; no evidence "
                "of a purpose beyond profit."
            ),
            must_haves_met=[],
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "no"


def test_place_name_guard_hospital_as_venue_is_not_operator():
    result = _parse_response(
        _assessment_json(
            canonical_name="Riverside Wind Orchestra",
            slug="riverside-wind-orchestra",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            sse_rating="no",
            sse_reasoning_en=(
                "Assumed to be a public body from the town name; it performs "
                "concerts at the public hospital."
            ),
            must_haves_met=[
                "Clear purpose beyond profit",
                "Impact described intentionally",
                "Organization's work contributes to social/community/environmental good",
            ],
        ),
        "Riverside Wind Orchestra",
    )
    assert result is not None
    assert result["sse_rating"] == "weak_yes"


def test_parse_response_missing_slug_uses_cleaned_canonical_name():

    result = _parse_response(
        _assessment_json(
            canonical_name="Clean Energy Canada | Apply",
            slug="",
        ),
        "Clean Energy Canada | Apply",
    )
    assert result is not None
    assert result["canonical_name"] == "Clean Energy Canada"
    assert result["slug"] == "clean-energy-canada"
    assert result["slug"] == generate_slug(result["canonical_name"])


def test_parse_response_missing_slug_keeps_name_when_cleaning_is_empty():

    result = _parse_response(
        _assessment_json(canonical_name="| Apply", slug=""),
        "| Apply",
    )
    assert result is not None
    assert result["canonical_name"] == "| Apply"
    assert result["slug"] == generate_slug("| Apply")


def test_assess_handles_null_geographic_scope():
    """Assessor should handle None/null geographic_scope without raising AttributeError."""
    from unittest.mock import MagicMock, patch

    from utils.organization_assessment import OrganizationAssessor

    mock_provider = MagicMock()
    mock_provider.complete.return_value = json.dumps({
        "canonical_name": "Net Zero Atlantic",
        "slug": "net-zero-atlantic",
        "governance_subtype_code": "GOV_4_1_MEMBER_NPO", "governance_category_id": "GOV_4",
        "sector_id": "energy-utilities",
        "values": ["sustainability"],
        "values_raw": "Sustainability",
        "sse_rating": "weak_yes",
        "sse_confidence": 0.8,
        "sse_reasoning_en": "Environmental nonprofit working on net-zero transition.",
        "sse_reasoning_fr": None,
        "must_haves_met": ["Explicit primary social, environmental, or community purpose"],
        "nice_to_haves_met": [],
        "flags": [
            "description via=extracted",
            "mission via=extracted",
            "values via=extracted",
        ],
        "public_language": "en",
        "geographic_scope": None,
        "headquarters_municipality": "Halifax",
        "headquarters_province": "NS",
        "website": "https://netzeroatlantic.ca",
        "description_en": "Net Zero Atlantic is a research association in Halifax, NS.",
        "description_fr": None,
        "mission_statement_en": "Advancing transition to net zero.",
        "mission_statement_fr": None,
        "values_en": ["sustainability"],
        "values_fr": [],
    })

    with patch("utils.organization_assessment.get_sse_provider", return_value=mock_provider):
        assessor = OrganizationAssessor()
        result = assessor.assess(
            raw_name="Net Zero Atlantic",
            municipality="Halifax",
            province="NS",
        )
    assert result is not None
    assert result["canonical_name"] == "Net Zero Atlantic"
    assert result["geographic_scope"] is None


def test_build_search_query_with_known_website_and_acronym():
    from utils.organization_assessment import _build_search_query

    # With known website: includes website
    q1 = _build_search_query("PARO", "Toronto", "ON", known_website="https://paro.ca")
    assert '"PARO"' in q1
    assert "Toronto, ON, Canada" in q1
    assert "https://paro.ca" in q1

    # Short acronym without known website: extracts distinctive keywords from context
    q2 = _build_search_query(
        "PARO",
        "Toronto",
        "ON",
        known_website=None,
        context_hint="PARO is a women's enterprise and community economic development organization.",
    )
    assert '"PARO"' in q2
    assert "Toronto, ON, Canada" in q2
    assert "women" in q2 or "enterprise" in q2 or "development" in q2


def test_assess_passes_prefer_hosts_for_known_website():
    from unittest.mock import MagicMock, patch

    from utils.organization_assessment import OrganizationAssessor

    mock_provider = MagicMock()
    mock_provider.complete.return_value = json.dumps({
        "canonical_name": "PARO Centre for Women's Enterprise",
        "slug": "paro-centre-for-womens-enterprise",
        "governance_subtype_code": "GOV_4_1_MEMBER_NPO", "governance_category_id": "GOV_4",
        "sector_id": "community-development-philanthropy-volunteering",
        "values": ["Community"],
        "values_raw": "Community",
        "sse_rating": "strong_yes",
        "sse_confidence": 0.95,
        "sse_reasoning_en": "Non-profit women's enterprise CED.",
        "sse_reasoning_fr": None,
        "must_haves_met": ["Explicit primary social, environmental, or community purpose"],
        "nice_to_haves_met": [],
        "flags": [
            "description via=extracted",
            "mission via=extracted",
            "values via=extracted",
        ],
        "public_language": "en",
        "geographic_scope": "provincial",
        "website": "https://paro.ca",
        "description_en": "PARO is a specialized women's enterprise...",
        "description_fr": None,
        "mission_statement_en": "Empower women entrepreneurs.",
        "mission_statement_fr": None,
        "values_en": ["Community"],
        "values_fr": [],
    })

    with patch("utils.organization_assessment.get_sse_provider", return_value=mock_provider):
        assessor = OrganizationAssessor()
        assessor.assess(
            raw_name="PARO",
            municipality="Toronto",
            province="ON",
            known_website="https://paro.ca",
            existing_description="PARO is a women's enterprise organization in Ontario.",
        )

    call_kwargs = mock_provider.complete.call_args.kwargs
    assert call_kwargs.get("prefer_hosts") == ["paro.ca"]
    assert "https://paro.ca" in call_kwargs.get("search_query", "")


# ---------------------------------------------------------------------------
# assess_with_outcome: skip reasons drive the admin review queue
# ---------------------------------------------------------------------------


def _valid_assessment_payload(**overrides):
    payload = {
        "canonical_name": "Riverside Housing Co-op",
        "slug": "riverside-housing-co-op",
        "governance_subtype_code": "GOV_1_1_WORKER_COOP", "governance_category_id": "GOV_1",
        "sector_id": "housing",
        "values": ["Community"],
        "values_raw": "Community",
        "sse_rating": "strong_yes",
        "sse_confidence": 0.9,
        "sse_reasoning_en": "Member-owned housing cooperative.",
        "sse_reasoning_fr": None,
        "must_haves_met": ["Explicit primary social, environmental, or community purpose"],
        "nice_to_haves_met": [],
        "flags": [
            "description via=extracted",
            "mission via=extracted",
            "values via=extracted",
        ],
        "public_language": "en",
        "geographic_scope": "local",
        "website": None,
        "description_en": "Riverside Housing Co-op provides member-owned housing.",
        "description_fr": None,
        "mission_statement_en": "Affordable member-owned housing.",
        "mission_statement_fr": None,
        "values_en": ["Community"],
        "values_fr": [],
    }
    payload.update(overrides)
    return payload


def _assessor_with_provider(mock_provider):
    from unittest.mock import patch

    from utils.organization_assessment import OrganizationAssessor

    with patch("utils.organization_assessment.get_sse_provider", return_value=mock_provider):
        return OrganizationAssessor()


def test_assess_with_outcome_flags_private_residence_without_calling_llm():
    from unittest.mock import MagicMock

    from utils.organization_assessment import SKIP_REASON_PRIVATE_RESIDENCE

    mock_provider = MagicMock()
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(raw_name="Private Residence")

    assert outcome.result is None
    assert outcome.skip_reason == SKIP_REASON_PRIVATE_RESIDENCE
    mock_provider.complete.assert_not_called()


def test_assess_with_outcome_maps_provider_503_to_llm_error():
    from unittest.mock import MagicMock

    from llm.base import LLMProviderError
    from utils.organization_assessment import SKIP_REASON_LLM_ERROR

    mock_provider = MagicMock()
    mock_provider.complete.side_effect = LLMProviderError(
        "Gemini completion error: 503 UNAVAILABLE."
    )
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(raw_name="Riverside Housing Co-op")

    assert outcome.result is None
    assert outcome.skip_reason == SKIP_REASON_LLM_ERROR


def test_assess_with_outcome_reports_empty_response_after_retry():
    from unittest.mock import MagicMock

    from utils.organization_assessment import SKIP_REASON_EMPTY_RESPONSE

    mock_provider = MagicMock()
    mock_provider.complete.return_value = "   "
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(raw_name="Riverside Housing Co-op")

    assert outcome.result is None
    assert outcome.skip_reason == SKIP_REASON_EMPTY_RESPONSE


def test_assess_with_outcome_reports_parse_failed_on_garbage_json():
    from unittest.mock import MagicMock

    from utils.organization_assessment import SKIP_REASON_PARSE_FAILED

    mock_provider = MagicMock()
    mock_provider.complete.return_value = "not json at all"
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(raw_name="Riverside Housing Co-op")

    assert outcome.result is None
    assert outcome.skip_reason == SKIP_REASON_PARSE_FAILED


def test_assess_with_outcome_reports_location_mismatch():
    """The St. Catharines case: LLM answered, but for the wrong municipality."""
    from unittest.mock import MagicMock

    from utils.organization_assessment import SKIP_REASON_LOCATION_MISMATCH

    mock_provider = MagicMock()
    mock_provider.complete.return_value = json.dumps(
        _valid_assessment_payload(
            canonical_name="City of St. Catharines",
            slug="city-of-st-catharines",
            governance_subtype_code="EXCLUDED_NON_SSE", governance_category_id="EXCLUDED",
            website="https://stcatharines.ca",
            description_en="The municipal government of St. Catharines, Ontario.",
            mission_statement_en="Serving St. Catharines residents.",
            geographic_scope="local",
        )
    )
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(
        raw_name="City of St. Catharines",
        municipality="Sainte-Catherine",
        province="QC",
    )

    assert outcome.result is None
    assert outcome.skip_reason == SKIP_REASON_LOCATION_MISMATCH


@pytest.mark.parametrize(
    "municipality, province, description",
    [
        ("North York", "ON", "A community health centre serving Toronto, Ontario."),
        ("Saint-Léonard", "QC", "Un organisme communautaire de Montréal, Québec."),
        ("Esquimalt", "BC", "A food hub serving Victoria, British Columbia."),
        ("Esquimalt", None, "A food hub serving Victoria."),
        ("Esquimalt", None, "A food hub based in Esquimalt."),
    ],
)
def test_assess_accepts_borough_when_results_name_parent_city(municipality, province, description):
    from unittest.mock import MagicMock

    mock_provider = MagicMock()
    mock_provider.complete.return_value = json.dumps(
        _valid_assessment_payload(
            canonical_name="Neighbourhood Services",
            slug="neighbourhood-services",
            website="https://neighbourhoodservices.org",
            description_en=description,
            geographic_scope="local",
        )
    )
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(
        raw_name="Neighbourhood Services",
        municipality=municipality,
        province=province,
    )

    assert outcome.result is not None


@pytest.mark.parametrize(
    "municipality, province, description",
    [
        ("Levis", "QC", "A community thrift shop located in Lévis."),
        ("Montreal", "QC", "A volunteer centre based in Montréal."),
        ("Lemoyne", "QC", "A community development corporation for the Longueuil area."),
    ],
)
def test_assess_location_check_ignores_accents(municipality, province, description):
    from unittest.mock import MagicMock

    mock_provider = MagicMock()
    mock_provider.complete.return_value = json.dumps(
        _valid_assessment_payload(
            canonical_name="Services Communautaires",
            slug="services-communautaires",
            website="https://servicescommunautaires.org",
            description_en=description,
            mission_statement_en="Supporting local residents.",
            headquarters_province=province,
            geographic_scope="local",
        ),
        ensure_ascii=False,
    )
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(
        raw_name="Services Communautaires",
        municipality=municipality,
        province=province,
    )

    assert outcome.result is not None


def test_assess_with_outcome_returns_no_reason_on_success():
    from unittest.mock import MagicMock

    mock_provider = MagicMock()
    mock_provider.complete.return_value = json.dumps(_valid_assessment_payload())
    assessor = _assessor_with_provider(mock_provider)

    outcome = assessor.assess_with_outcome(
        raw_name="Riverside Housing Co-op",
        municipality="Halifax",
        province="NS",
    )

    assert outcome.skip_reason is None
    assert outcome.result is not None
    assert outcome.result["canonical_name"] == "Riverside Housing Co-op"


def test_assess_wrapper_preserves_result_or_none_contract():
    """Existing callers keep getting a result or None, never an outcome object."""
    from unittest.mock import MagicMock

    from llm.base import LLMProviderError

    ok_provider = MagicMock()
    ok_provider.complete.return_value = json.dumps(_valid_assessment_payload())
    assert _assessor_with_provider(ok_provider).assess(
        raw_name="Riverside Housing Co-op"
    )["canonical_name"] == "Riverside Housing Co-op"

    failing_provider = MagicMock()
    failing_provider.complete.side_effect = LLMProviderError("503 UNAVAILABLE")
    assert _assessor_with_provider(failing_provider).assess(
        raw_name="Riverside Housing Co-op"
    ) is None


def test_main_prompt_no_longer_asks_for_values():
    """Published values come from utils.org_values, not the assessment prompt."""
    prompt = _build_assessment_prompt(
        raw_name="AECOM",
        municipality="Toronto",
        province="ON",
        job_title="Engineer",
    )
    assert "ALLOWED VALUES" not in prompt
    assert '"values_raw"' not in prompt
    assert "values via=" not in prompt
    assert "Knowdell" not in prompt


def test_main_prompt_keeps_mission_explicit_only():
    prompt = _build_assessment_prompt(
        raw_name="AECOM", municipality="Toronto", province="ON", job_title="Engineer",
    )
    assert "ONLY extract if the organization explicitly states their mission" in prompt
    assert "Do NOT infer or compose a mission statement" in prompt


def test_parse_response_ignores_model_values():
    """Values the main model emits (inferred or not) are never kept."""
    result = _parse_response(
        _assessment_json(values=["Help Society"], values_raw="Integrity; Care"),
        "Nature Visuals",
    )
    assert result is not None
    assert result["values"] == []
    assert result["values_raw"] is None
    assert result["values_source_url"] is None


def _extraction(status, items=(), url=None, reason=""):
    from utils.org_values import ValuesExtraction

    return ValuesExtraction(status, items=list(items), source_url=url, reason=reason)


def test_assess_makes_one_llm_call_and_attaches_extracted_values():
    """No empty-values retry; the values step fills values_raw from the page."""
    from unittest.mock import MagicMock, patch

    payload = json.dumps(_valid_assessment_payload(flags=["description via=inferred", "mission via=absent"]))
    mock_provider = MagicMock()
    mock_provider.complete.return_value = payload
    assessor = _assessor_with_provider(mock_provider)
    extraction = _extraction(
        "extracted", ["Integrity", "Respect"], url="https://riverside.coop/about",
    )
    with patch.object(type(assessor), "_values_extractor", staticmethod(lambda *a, **k: extraction)), \
            patch("utils.org_values_knowdell.knowdell_labels", return_value=["Community", "Not A Label"]):
        outcome = assessor.assess_with_outcome(
            raw_name="Riverside Housing Co-op", municipality="Halifax", province="NS",
        )

    assert mock_provider.complete.call_count == 1
    result = outcome.result
    assert result is not None
    assert result["values_raw"] == ["Integrity", "Respect"]
    assert result["values_source_url"] == "https://riverside.coop/about"
    assert result["values"] == ["Community"]  # unknown labels dropped
    assert "values via=extracted" in result["flags"]
    assert "values via=absent" not in result["flags"]
    fields = _result_to_db_fields(result)
    assert fields["values_raw"] == ["Integrity", "Respect"]
    assert fields["values_list"] == ["Community"]
    assert fields["values"] == "Integrity; Respect"


def test_absent_values_store_empty_list_and_clear_knowdell():
    from utils.organization_assessment import apply_values_extraction

    base = _parse_response(_assessment_json(), "Nature Visuals")
    result = apply_values_extraction(base, _extraction("absent", reason="no_values_heading_in_pages"))
    assert result["values_raw"] == []
    assert result["values"] == []
    assert "values via=absent" in result["flags"]
    fields = _result_to_db_fields(result)
    assert fields["values_raw"] == []
    assert fields["values_list"] == []
    assert fields["values_rated"] is None
    assert fields["values"] is None


def test_values_step_error_leaves_values_unchecked():
    """An LLM/search failure must not mark the org as 'checked, none published'."""
    from utils.organization_assessment import apply_values_extraction

    base = _parse_response(_assessment_json(), "Nature Visuals")
    result = apply_values_extraction(base, _extraction("error", reason="llm_error"))
    assert result["values_raw"] is None
    fields = _result_to_db_fields(result)
    assert "values_raw" not in fields
    assert "values" not in fields


def test_values_step_uses_prefetched_site_text():
    from unittest.mock import MagicMock, patch

    payload = json.dumps(_valid_assessment_payload())
    mock_provider = MagicMock()
    mock_provider.complete.return_value = payload
    assessor = _assessor_with_provider(mock_provider)
    seen = {}

    def fake(name, *websites, pages=None):
        seen["websites"] = websites
        seen["pages"] = pages
        return _extraction("absent")

    with patch.object(type(assessor), "_values_extractor", staticmethod(fake)):
        assessor.assess_with_outcome(
            raw_name="Riverside Housing Co-op",
            known_website="https://riverside.coop",
            web_evidence=("About | https://riverside.coop/about\nOur Values\nIntegrity\nRespect\n\n"
                          "Other co-op | https://elsewhere.example/values\nOur Values\nProfit"),
        )
    # Each snippet keeps its own URL; snippets from other sites are dropped.
    assert [p.url for p in seen["pages"]] == ["https://riverside.coop/about"]
    assert "Integrity" in seen["pages"][0].text


def test_values_step_ignores_prefetched_text_without_a_source_url():
    from unittest.mock import MagicMock, patch

    mock_provider = MagicMock()
    mock_provider.complete.return_value = json.dumps(_valid_assessment_payload())
    assessor = _assessor_with_provider(mock_provider)
    seen = {}

    def fake(name, *websites, pages=None):
        seen["pages"] = pages
        return _extraction("absent")

    with patch.object(type(assessor), "_values_extractor", staticmethod(fake)):
        assessor.assess_with_outcome(raw_name="Riverside Housing Co-op", known_website="https://riverside.coop",
                                     web_evidence="Our Values | Integrity | Respect")
    assert seen["pages"] is None  # the extractor searches the settled website itself


def test_parse_response_reads_governance_fields():
    result = _parse_response(
        _assessment_json(
            governance_subtype_code="gov_1_1_worker_coop",  # casing tolerated
            governance_category_id="GOV_9_BOGUS",  # invalid → dropped
            governance_confidence=0.82,
            governance_reasoning="Worker-owned; labor controls the board.",
            operational_tags=["Platform Co-op!", "b2b_procurement"],
        ),
        "Nature Visuals",
    )
    assert result["governance_subtype"] == "GOV_1_1_WORKER_COOP"
    assert result["governance_category"] is None  # bogus category rejected at parse
    assert result["governance_confidence"] == 0.82
    assert result["operational_tags"] == ["platform_co_op", "b2b_procurement"]


def test_result_to_db_fields_persists_governance():
    from utils.governance_taxonomy import GOVERNANCE_TAXONOMY_VERSION
    from utils.organization_assessment import _result_to_db_fields

    result = _parse_response(
        _assessment_json(
            sse_rating="strong_yes",
            governance_subtype_code="GOV_1_1_WORKER_COOP",
            governance_category_id="GOV_2",  # wrong; derived from subtype instead
            governance_confidence=0.9,
            operational_tags=["platform_coop"],
        ),
        "Nature Visuals",
    )
    fields = _result_to_db_fields(result)

    assert "type" not in fields
    assert fields["governance_subtype"] == "GOV_1_1_WORKER_COOP"
    assert fields["governance_category"] == "GOV_1"  # derived from subtype
    assert fields["is_sse"] is True
    assert fields["operational_tags"] == ["platform_coop"]
    assert fields["sse_details"]["governance_taxonomy"] == GOVERNANCE_TAXONOMY_VERSION


def test_result_to_db_fields_forces_excluded_when_not_sse():
    from utils.organization_assessment import _result_to_db_fields

    result = _parse_response(
        _assessment_json(
            sse_rating="no",
            governance_subtype_code="GOV_1_1_WORKER_COOP",  # model said co-op…
            governance_category_id="GOV_1",
            governance_confidence=0.9,
            governance_reasoning="Worker-owned; labor controls the board.",
        ),
        "Nature Visuals",
    )
    fields = _result_to_db_fields(result)

    # …but the SSE gate wins: non-SSE is always EXCLUDED.
    assert fields["is_sse"] is False
    assert fields["governance_subtype"] == "EXCLUDED_NON_SSE"
    assert fields["governance_category"] == "EXCLUDED"
    # The co-op confidence/reasoning described the discarded subtype — dropped so
    # EXCLUDED_NON_SSE is never stored with a worker-coop rationale.
    assert fields["governance_confidence"] is None
    assert fields["governance_reasoning"] is None


def test_result_to_db_fields_leaves_subtype_null_when_sse_but_unclassified():
    from utils.organization_assessment import _result_to_db_fields

    result = _parse_response(
        _assessment_json(
            sse_rating="weak_yes",
            governance_subtype_code=None,
            governance_category_id=None,
        ),
        "Nature Visuals",
    )
    fields = _result_to_db_fields(result)

    # SSE yes but no usable subtype → null so catch-up re-assesses (never invented).
    assert fields["is_sse"] is True
    assert fields["governance_subtype"] is None
    assert fields["governance_category"] is None


def test_failed_values_step_writes_no_values_fields():
    from utils.organization_assessment import apply_values_extraction

    base = _parse_response(_assessment_json(), "Nature Visuals")
    result = apply_values_extraction(base, _extraction("error", reason="llm_error"))
    fields = _result_to_db_fields(result)
    for key in ("values_raw", "values_source_url", "values", "values_list", "values_rated"):
        assert key not in fields


# ---------------------------------------------------------------------------
# Evidence: what the model read is kept with the result
# ---------------------------------------------------------------------------


def _provider_with_search(payload: dict, sources: list[dict]):
    """A provider whose grounded call reports the search evidence it used."""
    provider = MagicMock()
    provider.current_model = "gemini-test"

    def complete(prompt, **kwargs):
        sink = kwargs.get("evidence_sink")
        if sink is not None:
            sink.append({"query": kwargs.get("search_query"), "text": "snippet text",
                         "sources": sources})
        return json.dumps(payload)

    provider.complete.side_effect = complete
    return provider


def test_assess_keeps_the_search_evidence_the_model_read():
    sources = [{"url": "https://riverside.coop/about", "title": "About", "preferred": False}]
    assessor = _assessor_with_provider(
        _provider_with_search(_valid_assessment_payload(), sources))

    with patch.object(type(assessor), "_attach_published_values",
                      lambda self, result, *a, **k: result):
        outcome = assessor.assess_with_outcome(raw_name="Riverside Housing Co-op")

    evidence = outcome.result["evidence"]
    assert evidence["search_text"] == "snippet text"
    assert evidence["sources"] == sources
    assert evidence["model"] == "gemini-test"
    assert "Riverside Housing Co-op" in evidence["search_query"]
    # Evidence is not an organizations column.
    assert "evidence" not in _result_to_db_fields(outcome.result)


def test_assess_drops_search_evidence_when_the_answer_came_from_a_plain_retry():
    provider = MagicMock()
    provider.current_model = "gemini-test"
    calls = []

    def complete(prompt, **kwargs):
        calls.append(kwargs)
        sink = kwargs.get("evidence_sink")
        if sink is not None:
            sink.append({"query": "q", "text": "snippets", "sources": []})
            return ""  # grounded call comes back empty
        return json.dumps(_valid_assessment_payload())

    provider.complete.side_effect = complete
    assessor = _assessor_with_provider(provider)
    with patch.object(type(assessor), "_attach_published_values",
                      lambda self, result, *a, **k: result):
        outcome = assessor.assess_with_outcome(raw_name="Riverside Housing Co-op")

    assert len(calls) == 2
    assert outcome.result["evidence"]["search_text"] is None
    assert outcome.result["evidence"]["sources"] == []


def test_apply_values_extraction_keeps_the_values_evidence():
    from utils.org_values import ValuesExtraction
    from utils.organization_assessment import apply_values_extraction

    base = _parse_response(_assessment_json(), "Nature Visuals")
    extraction = ValuesExtraction(
        status="absent", reason="items_not_verbatim", dropped=["Integrity"],
        statements=[{"kind": "mission", "heading": "Our mission", "text": "Protect parks."}],
        evidence="Our values ...",
    )
    result = apply_values_extraction(base, extraction)

    values = result["evidence"]["values"]
    assert values["status"] == "absent"
    assert values["reason"] == "items_not_verbatim"
    assert values["dropped"] == ["Integrity"]
    assert values["statements"][0]["text"] == "Protect parks."
    assert values["page_excerpt"] == "Our values ..."
    json.dumps(values)  # stored as jsonb


def test_assessed_org_result_evidence_key_is_optional_on_python_310():
    """The scraper supports Python 3.10, which has no typing.NotRequired."""
    import utils.organization_assessment as oa
    from utils.organization_assessment import AssessedOrgResult

    assert "evidence" in AssessedOrgResult.__optional_keys__
    assert "canonical_name" in AssessedOrgResult.__required_keys__
    assert "NotRequired" not in vars(oa)


# ---------------------------------------------------------------------------
# Mission: kept only when the organization's own words back it
# ---------------------------------------------------------------------------


def _with_mission(en=None, fr=None, statements=(), flags=("mission via=extracted",), page_lang=None):
    return {
        "canonical_name": "IDS",
        "mission_statement_en": en,
        "mission_statement_fr": fr,
        "flags": list(flags),
        "evidence": {"values": {"statements": list(statements), "language": page_lang}},
    }


def _mission_flags(result):
    return [f for f in result["flags"] if f.startswith(("mission via=", "mission_"))]


def test_mission_found_word_for_word_in_what_the_model_read_is_kept():
    from utils.organization_assessment import verify_mission

    result = verify_mission(
        _with_mission(en="To ensure people can live with dignity."),
        "IDS | https://facebook.com/ids\nOur mission remains the same: to ensure people "
        "can live with dignity and independence.",
    )
    assert result["mission_statement_en"] == "To ensure people can live with dignity."
    assert _mission_flags(result) == ["mission via=extracted", "mission_source=search"]


def test_mission_in_either_language_may_be_the_one_found():
    from utils.organization_assessment import verify_mission

    result = verify_mission(
        _with_mission(en="To support families.", fr="Soutenir les familles du quartier."),
        "Notre mission : soutenir les familles du quartier.",
    )
    assert result["mission_statement_fr"] == "Soutenir les familles du quartier."
    assert result["mission_statement_en"] == "To support families."


def test_mission_not_in_what_the_model_read_is_dropped():
    from utils.organization_assessment import verify_mission

    result = verify_mission(
        _with_mission(en="Offering a welcoming space for youth development.",
                      fr="Offrir un milieu de vie aux jeunes."),
        "The Maison de jeunes runs after-school activities for teens.",
    )
    assert result["mission_statement_en"] is None
    assert result["mission_statement_fr"] is None
    assert _mission_flags(result) == ["mission via=absent", "mission_unverified"]


def test_mission_with_nothing_read_is_dropped():
    from utils.organization_assessment import verify_mission

    result = verify_mission(_with_mission(en="To empower organizations."), "")
    assert result["mission_statement_en"] is None
    assert "mission_unverified" in result["flags"]


def test_a_vision_is_not_kept_as_the_mission():
    from utils.organization_assessment import verify_mission

    text = "Our Vision is to build a community where every person feels safe."
    result = verify_mission(_with_mission(en=text), f"About us. {text}")
    assert result["mission_statement_en"] is None
    assert "mission_unverified" in result["flags"]


def test_the_mission_found_on_the_employer_site_replaces_the_models():
    from utils.organization_assessment import verify_mission

    official = {"kind": "mission", "heading": "Our Mission", "url": "https://idsbc.org/about",
                "text": "We help individuals with intellectual disabilities develop the skills "
                        "necessary for independence."}
    vision = {"kind": "vision", "heading": "Our Vision", "url": "https://idsbc.org/about",
              "text": "We envision a community where all people have equal opportunities."}
    with patch("utils.organization_assessment._translate_text",
               return_value="Nous aidons les personnes…") as translate:
        result = verify_mission(
            _with_mission(en="Advocating for a full range of services.",
                          fr="Défendre une gamme de services.",
                          statements=[vision, official]),
            "Advocating for a full range of services.",
        )
    assert result["mission_statement_en"] == official["text"]
    assert result["mission_statement_fr"] == "Nous aidons les personnes…"
    translate.assert_called_once_with(official["text"], "fr")
    assert _mission_flags(result) == [
        "mission via=extracted", "mission_source=https://idsbc.org/about", "mission_translated=fr"]


def test_the_site_mission_keeps_the_models_translation_when_it_already_matches():
    from utils.organization_assessment import verify_mission

    official = {"kind": "mission", "heading": "Mission", "url": "https://parenfants.org",
                "text": "Notre mission vise à faciliter le mieux-être des familles."}
    with patch("utils.organization_assessment._translate_text") as translate:
        result = verify_mission(
            _with_mission(en="Our mission aims to facilitate family well-being.",
                          fr="Notre mission vise à faciliter le mieux-être des familles.",
                          statements=[official]),
            "",
        )
    translate.assert_not_called()
    assert result["mission_statement_fr"] == official["text"]
    assert result["mission_statement_en"] == "Our mission aims to facilitate family well-being."
    # The model's English copy was not found on the site: it is a translation.
    assert "mission_translated=en" in result["flags"]


def test_a_site_purpose_counts_when_there_is_no_mission_heading():
    from utils.organization_assessment import verify_mission

    purpose = {"kind": "purpose", "heading": "Why we exist", "url": "https://x.org/about",
               "text": "To make sure every child in the region has a safe place to play."}
    with patch("utils.organization_assessment._translate_text", return_value=None):
        result = verify_mission(_with_mission(statements=[purpose]), "")
    assert result["mission_statement_en"] == purpose["text"]
    assert result["mission_statement_fr"] is None  # translation failed: left empty


def test_no_mission_and_no_site_statement_changes_nothing():
    from utils.organization_assessment import verify_mission

    base = _with_mission(flags=("mission via=absent",))
    assert verify_mission(base, "anything") == base


def test_assess_drops_a_mission_the_search_does_not_contain():
    payload = _valid_assessment_payload()  # mission "Affordable member-owned housing."
    assessor = _assessor_with_provider(_provider_with_search(payload, []))

    with patch.object(type(assessor), "_attach_published_values",
                      lambda self, result, *a, **k: result):
        outcome = assessor.assess_with_outcome(raw_name="Riverside Housing Co-op")

    assert outcome.result["mission_statement_en"] is None
    assert "mission_unverified" in outcome.result["flags"]
    fields = _result_to_db_fields(outcome.result)
    assert fields["mission_statement"] is None
    assert fields["mission_statement_en"] is None


def test_a_short_site_mission_takes_the_language_of_its_page():
    from utils.organization_assessment import verify_mission

    official = {"kind": "mission", "heading": "Mission", "url": "https://mdj.org",
                "text": "Offrir un milieu de vie aux jeunes."}  # too short to detect
    with patch("utils.organization_assessment._translate_text",
               return_value="To offer young people a place to belong.") as translate:
        result = verify_mission(_with_mission(statements=[official], page_lang="fr"), "")
    assert result["mission_statement_fr"] == official["text"]
    assert result["mission_statement_en"] == "To offer young people a place to belong."
    translate.assert_called_once_with(official["text"], "en")


def test_a_mission_published_in_both_languages_keeps_both_with_no_translation():
    from utils.organization_assessment import verify_mission

    en = {"kind": "mission", "heading": "Our Mission", "url": "https://x.org/about", "lang": "en",
          "text": "To plant trees in every neighbourhood of the city."}
    fr = {"kind": "mission", "heading": "Notre mission", "url": "https://x.org/fr/a-propos", "lang": "fr",
          "text": "Planter des arbres dans chaque quartier de la ville."}
    with patch("utils.organization_assessment._translate_text") as translate:
        result = verify_mission(
            _with_mission(en="Planting trees.", fr="Planter des arbres.", statements=[en, fr]), "")
    translate.assert_not_called()
    assert result["mission_statement_en"] == en["text"]
    assert result["mission_statement_fr"] == fr["text"]
    assert _mission_flags(result) == ["mission via=extracted", "mission_source=https://x.org/about"]


def test_a_mission_found_in_one_language_flags_the_others_as_translated():
    from utils.organization_assessment import verify_mission

    result = verify_mission(
        _with_mission(en="To support families.", fr="Soutenir les familles du quartier."),
        "Notre mission : soutenir les familles du quartier.",
    )
    assert _mission_flags(result) == [
        "mission via=extracted", "mission_source=search", "mission_translated=en"]


def test_a_mission_found_in_both_languages_is_not_flagged_translated():
    from utils.organization_assessment import verify_mission

    result = verify_mission(
        _with_mission(en="To support families.", fr="Soutenir les familles."),
        "Our mission: to support families. Notre mission : soutenir les familles.",
    )
    assert not any(f.startswith("mission_translated") for f in result["flags"])


def test_the_models_counterpart_is_not_kept_when_it_is_a_vision():
    from utils.organization_assessment import verify_mission

    official = {"kind": "mission", "heading": "Our Mission", "url": "https://x.org/about", "lang": "en",
                "text": "To support families in the neighbourhood."}
    with patch("utils.organization_assessment._translate_text",
               return_value="Soutenir les familles du quartier.") as translate:
        result = verify_mission(
            _with_mission(en="To support families in the neighbourhood.",
                          fr="Notre vision est un quartier solidaire.", statements=[official]), "")
    translate.assert_called_once_with(official["text"], "fr")
    assert result["mission_statement_fr"] == "Soutenir les familles du quartier."
    assert "mission_translated=fr" in result["flags"]


def test_the_models_counterpart_found_in_the_evidence_is_not_flagged_translated():
    from utils.organization_assessment import verify_mission

    official = {"kind": "mission", "heading": "Our Mission", "url": "https://x.org/about", "lang": "en",
                "text": "To support families in the neighbourhood."}
    with patch("utils.organization_assessment._translate_text") as translate:
        result = verify_mission(
            _with_mission(en="To support families in the neighbourhood.",
                          fr="Soutenir les familles du quartier.", statements=[official]),
            "Notre mission : soutenir les familles du quartier.")
    translate.assert_not_called()
    assert result["mission_statement_fr"] == "Soutenir les familles du quartier."
    assert not any(f.startswith("mission_translated") for f in result["flags"])


def test_a_vision_in_one_language_does_not_drop_a_verified_mission_in_the_other():
    from utils.organization_assessment import verify_mission

    with patch("utils.organization_assessment._translate_text",
               return_value="To support families in the neighbourhood.") as translate:
        result = verify_mission(
            _with_mission(en="Our Vision is a greener city.", fr="Soutenir les familles du quartier."),
            "Notre mission : soutenir les familles du quartier.")
    translate.assert_called_once_with("Soutenir les familles du quartier.", "en")
    assert result["mission_statement_fr"] == "Soutenir les familles du quartier."
    assert result["mission_statement_en"] == "To support families in the neighbourhood."
    assert _mission_flags(result) == [
        "mission via=extracted", "mission_source=search", "mission_translated=en"]


def test_reassessment_clears_a_rejected_mission_instead_of_keeping_the_old_one():
    assessor = _assessor_with_provider(MagicMock())
    rejected = _parse_response(_assessment_json(), "Riverside Housing Co-op")
    rejected = {**rejected, "mission_statement_en": None, "mission_statement_fr": None,
                "flags": [*rejected["flags"], "mission_unverified"]}
    org = {"id": 1, "name": "Riverside Housing Co-op", "mission_statement": "Old invented mission.",
           "mission_statement_en": "Old invented mission.", "mission_statement_fr": "Ancienne mission."}

    with patch.object(assessor, "assess", return_value=rejected), \
            patch("utils.organization_assessment._attach_org_language", side_effect=lambda u, *a, **k: u):
        update = assessor.assess_and_build_update(org)

    assert update["mission_statement"] is None
    assert update["mission_statement_en"] is None
    assert update["mission_statement_fr"] is None


def test_reassessment_keeps_the_stored_mission_when_only_a_translation_is_missing():
    assessor = _assessor_with_provider(MagicMock())
    kept = _parse_response(_assessment_json(), "Riverside Housing Co-op")
    kept = {**kept, "mission_statement_en": "Affordable member-owned housing.", "mission_statement_fr": None}
    org = {"id": 1, "name": "Riverside Housing Co-op", "mission_statement_fr": "Logement abordable."}

    with patch.object(assessor, "assess", return_value=kept), \
            patch("utils.organization_assessment._attach_org_language", side_effect=lambda u, *a, **k: u):
        update = assessor.assess_and_build_update(org)

    assert "mission_statement_fr" not in update  # the stored French stays
    assert update["mission_statement_en"] == "Affordable member-owned housing."


def test_text_the_site_has_under_a_vision_heading_is_not_kept_as_the_mission():
    from utils.organization_assessment import verify_mission

    vision = {"kind": "vision", "heading": "Our Vision", "url": "https://x.org/about",
              "text": "A city without hunger."}
    result = verify_mission(
        _with_mission(en="A city without hunger.", statements=[vision]),
        "About us\nOur Vision\nA city without hunger.",
    )
    assert result["mission_statement_en"] is None
    assert "mission_unverified" in result["flags"]


def test_a_site_vision_in_one_language_keeps_the_verified_mission_in_the_other():
    from utils.organization_assessment import verify_mission

    vision = {"kind": "vision", "heading": "Our Vision", "url": "https://x.org/about",
              "text": "A city without hunger."}
    with patch("utils.organization_assessment._translate_text",
               return_value="To feed every family in the city.") as translate:
        result = verify_mission(
            _with_mission(en="A city without hunger.", fr="Nourrir chaque famille de la ville.",
                          statements=[vision]),
            "Our Vision: A city without hunger. Notre mission : nourrir chaque famille de la ville.",
        )
    translate.assert_called_once_with("Nourrir chaque famille de la ville.", "en")
    assert result["mission_statement_fr"] == "Nourrir chaque famille de la ville."
    assert result["mission_statement_en"] == "To feed every family in the city."
    assert "mission_translated=en" in result["flags"]


# ---------------------------------------------------------------------------
# Description: only the organization's own words (a translation is flagged)
# ---------------------------------------------------------------------------

_CCIRA_ABOUT = (
    "The Central Coast Indigenous Resource Alliance (CCIRA) was born from this belief and a "
    "recognition that Central Coast First Nations can better realize our goal of sustainable "
    "environments, and healthy local economies and communities by working together."
)


def _with_description(en=None, fr=None):
    return {"canonical_name": "CCIRA", "description_en": en, "description_fr": fr,
            "flags": ["description via=extracted"]}


def _description_flags(result):
    return [f for f in result["flags"] if f.startswith(("description via=", "description_"))]


def test_description_copied_from_the_orgs_own_page_is_kept_and_its_translation_flagged():
    from utils.organization_assessment import verify_description

    owned = [("https://www.ccira.ca/about/", f"About | https://www.ccira.ca/about/\nWorking together. {_CCIRA_ABOUT}")]
    with patch("utils.organization_assessment._translate_text", return_value="La CCIRA est née…") as translate:
        result = verify_description(_with_description(en=_CCIRA_ABOUT), owned)
    assert result["description_en"] == _CCIRA_ABOUT
    assert result["description_fr"] == "La CCIRA est née…"
    translate.assert_called_once_with(_CCIRA_ABOUT, "fr")
    assert _description_flags(result) == [
        "description via=extracted", "description_source=https://www.ccira.ca/about/",
        "description_translated=fr"]


def test_description_published_in_both_languages_is_not_flagged_as_translated():
    from utils.organization_assessment import verify_description

    owned = [("https://org.ca/", "Nous soutenons les familles du quartier. We support families in the neighbourhood.")]
    result = verify_description(
        _with_description(en="We support families in the neighbourhood.",
                          fr="Nous soutenons les familles du quartier."), owned)
    assert "description_translated=en" not in result["flags"]
    assert "description_translated=fr" not in result["flags"]


def test_the_models_other_language_copy_is_kept_but_flagged_as_a_translation():
    from utils.organization_assessment import verify_description

    owned = [("https://org.ca/a-propos", "Qui sommes-nous? Nous soutenons les familles du quartier.")]
    result = verify_description(
        _with_description(en="We support neighbourhood families.",
                          fr="Nous soutenons les familles du quartier."), owned)
    assert result["description_en"] == "We support neighbourhood families."
    assert _description_flags(result) == [
        "description via=extracted", "description_source=https://org.ca/a-propos",
        "description_translated=en"]


def test_a_description_the_model_wrote_itself_is_dropped():
    from utils.organization_assessment import verify_description

    owned = [("https://www.ccira.ca/about/", _CCIRA_ABOUT)]
    result = verify_description(_with_description(
        en="The Central Coast Indigenous Resource Alliance (CCIRA) represents Coastal First Nations "
           "working collaboratively to steward, protect, and restore the lands and waters."), owned)
    assert result["description_en"] is None
    assert result["description_fr"] is None
    assert _description_flags(result) == ["description via=absent", "description_unverified"]


def test_org_owned_text_keeps_only_the_orgs_own_search_results():
    from utils.organization_assessment import org_owned_text

    text = ("CCIRA | https://www.ccira.ca/about/\nOur Nations have been working together.\n\n"
            "Directory | https://charitydata.ca/ccira\nCCIRA is a registered charity.")
    sources = [{"url": "https://www.ccira.ca/about/"}, {"url": "https://charitydata.ca/ccira"}]
    owned = org_owned_text(text, sources, "https://ccira.ca")
    assert [u for u, _ in owned] == ["https://www.ccira.ca/about/"]
    assert "registered charity" not in owned[0][1]


def test_a_directory_mentioning_the_orgs_url_is_not_its_own_page():
    from utils.organization_assessment import org_owned_text

    text = ("Dir | https://dir.com/x\nWebsite: https://org.ca/\nDir says: Org is the best charity ever.\n\n"
            "Org | https://org.ca/\nOrg is a co-op.")
    owned = org_owned_text(text, [{"url": "https://dir.com/x"}, {"url": "https://org.ca/"}], "https://org.ca")
    assert owned == [("https://org.ca/", "Org | https://org.ca/\nOrg is a co-op.")]


def test_an_orgs_own_profile_page_counts_when_its_website_is_that_profile():
    from utils.organization_assessment import org_owned_text

    text = ("IDS | https://www.facebook.com/ids.nwvan\nWe support people.\n\n"
            "Other | https://www.facebook.com/someone.else\nNot them.")
    sources = [{"url": "https://www.facebook.com/ids.nwvan"}, {"url": "https://www.facebook.com/someone.else"}]
    owned = org_owned_text(text, sources, "https://www.facebook.com/ids.nwvan")
    assert [u for u, _ in owned] == ["https://www.facebook.com/ids.nwvan"]


def test_a_translated_description_is_replaced_by_the_employers_own_version():
    from utils.organization_assessment import use_published_other_language

    result = {"canonical_name": "EFC", "description_en": "EFC catalyzes funders.",
              "description_fr": "EFC mobilise les bailleurs.",
              "flags": ["description via=extracted", "description_source=https://efc.ca/about/",
                        "description_translated=fr"]}
    with patch("utils.org_values.find_other_language_text",
               return_value=("EFC incite les bailleurs de fonds.", "https://efc.ca/fr/a-propos/")) as find:
        out = use_published_other_language(result, [])
    find.assert_called_once()
    assert find.call_args.args[1:4] == ("EFC catalyzes funders.", "https://efc.ca/about/", "fr")
    assert out["description_fr"] == "EFC incite les bailleurs de fonds."
    assert "description_translated=fr" not in out["flags"]
    assert "description_source_fr=https://efc.ca/fr/a-propos/" in out["flags"]


def test_a_translation_stays_flagged_when_the_site_has_no_version_of_its_own():
    from utils.organization_assessment import use_published_other_language

    result = {"canonical_name": "X", "mission_statement_en": "To help.", "mission_statement_fr": "Aider.",
              "flags": ["mission via=extracted", "mission_source=search", "mission_translated=fr"]}
    with patch("utils.org_values.find_other_language_text", return_value=None) as find:
        out = use_published_other_language(result, [("https://x.ca/about", "Our mission: To help.")])
    assert find.call_args.args[2] == "https://x.ca/about"
    assert out is result


def test_reassessment_clears_the_stored_mission_when_none_is_found():
    assessor = _assessor_with_provider(MagicMock())
    found_none = _parse_response(_assessment_json(), "Environment Funders Canada")
    found_none = {**found_none, "mission_statement_en": None, "mission_statement_fr": None,
                  "flags": [f for f in found_none["flags"] if not f.startswith("mission")] + ["mission via=absent"]}
    org = {"id": 448, "name": "Environment Funders Canada",
           "mission_statement": "Strengthening the impact of philanthropy.",
           "mission_statement_en": "Strengthening the impact of philanthropy."}

    with patch.object(assessor, "assess", return_value=found_none), \
            patch("utils.organization_assessment._attach_org_language", side_effect=lambda u, *a, **k: u):
        update = assessor.assess_and_build_update(org)

    assert update["mission_statement"] is None
    assert update["mission_statement_en"] is None
    assert update["mission_statement_fr"] is None


def test_the_prompt_says_which_sentences_make_the_description():
    from utils.organization_assessment import _ASSESSOR_SYSTEM, _build_assessment_prompt

    prompt = _build_assessment_prompt("PIBO", "Pelee Island", "ON", job_title="",
                                      existing_description="An old model-written blurb.")
    assert "WHICH SENTENCES, when the About page is long" in prompt
    assert "Stop before history, statistics and location detail" in prompt
    assert "identity hint only — may be wrong; never copy it into description_*" in prompt
    assert "SOURCE DESCRIPTION is for description_*" not in _ASSESSOR_SYSTEM


def _reassess_with_no_own_pages(stored_flags):
    assessor = _assessor_with_provider(MagicMock())
    result = _parse_response(_assessment_json(), "Shoresh")
    result = {**result, "description_en": None, "description_fr": None,
              "flags": [f for f in result["flags"] if not f.startswith("description")]
              + ["description via=absent", "own_pages_unread"]}
    org = {"id": 775, "name": "Shoresh", "description": "Shoresh is a grassroots Jewish environmental organization.",
           "description_en": "Shoresh is a grassroots Jewish environmental organization.",
           "sse_details": {"flags": stored_flags}}
    with patch.object(assessor, "assess", return_value=result), \
            patch("utils.organization_assessment._attach_org_language", side_effect=lambda u, *a, **k: u):
        return assessor.assess_and_build_update(org)


def test_a_run_that_read_none_of_the_orgs_pages_keeps_its_verified_description():
    update = _reassess_with_no_own_pages(
        ["description via=extracted", "description_source=https://shoresh.ca/about"])
    assert "description_en" not in update or update["description_en"] is not None
    assert update.get("description") == "Shoresh is a grassroots Jewish environmental organization."
    flags = update["sse_details"]["flags"]
    assert "description_source=https://shoresh.ca/about" in flags
    assert "description via=absent" not in flags


def test_a_run_that_read_none_of_the_orgs_pages_still_clears_an_unverified_description():
    update = _reassess_with_no_own_pages(["description via=extracted"])
    assert update["description_en"] is None
    assert update["description"] is None

# ── Membership: member governance only on the organization's own word ──────

_MEMBERS_PAGE = ("https://shoresh.ca/membership",
                 "Membership | https://shoresh.ca/membership\nBecome a member! Members vote at our "
                 "Annual General Meeting and elect the Board of Directors.")


def _npo(state, quote=None, subtype="GOV_4_1_MEMBER_NPO"):
    return {"canonical_name": "Shoresh", "governance_subtype": subtype, "governance_category": "GOV_4",
            "sse_rating": "strong_yes", "membership": state, "membership_evidence": quote,
            "flags": ["description via=extracted"]}


def _membership_flags(result):
    return [f for f in result["flags"] if f.startswith("membership")]


def test_open_membership_shown_on_the_orgs_own_page_is_confirmed():
    from utils.organization_assessment import verify_membership

    result = verify_membership(_npo("open", "Members vote at our Annual General Meeting"), [_MEMBERS_PAGE])
    assert _membership_flags(result) == ["membership=open", "membership_source=https://shoresh.ca/membership"]
    assert result["governance_subtype"] == "GOV_4_1_MEMBER_NPO"
    assert result["evidence"]["membership"]["source_url"] == "https://shoresh.ca/membership"


def test_a_membership_claim_not_on_the_orgs_pages_is_unconfirmed():
    from utils.organization_assessment import verify_membership

    result = verify_membership(_npo("open", "Anyone can join and vote"), [_MEMBERS_PAGE])
    assert _membership_flags(result) == ["membership_unverified", "membership=unconfirmed"]
    assert result["governance_subtype"] == "GOV_4_1_MEMBER_NPO"
    assert result["sse_rating"] == "weak_yes"  # capped: members not shown to vote
    assert "rating_capped: membership not confirmed open" in result["flags"]


def test_no_membership_evidence_keeps_the_subtype_but_marks_it_unconfirmed():
    from utils.organization_assessment import verify_membership

    result = verify_membership(_npo(None), [])
    assert _membership_flags(result) == ["membership=unconfirmed"]
    assert result["governance_subtype"] == "GOV_4_1_MEMBER_NPO"


def test_directors_as_the_only_members_fails_the_quebec_test():
    from utils.organization_assessment import verify_membership

    page = ("https://example.org/bylaws", "Bylaws | https://example.org/bylaws\n"
            "The members of the Corporation shall be the directors of the Corporation.")
    result = verify_membership(
        _npo("closed", "The members of the Corporation shall be the directors of the Corporation."), [page])
    assert "membership=closed" in result["flags"]
    assert result["governance_subtype"] == "EXCLUDED_NON_SSE"
    assert result["sse_rating"] == "no"


def test_membership_is_only_recorded_for_non_profits():
    from utils.organization_assessment import verify_membership

    result = verify_membership(_npo("open", "x", subtype="GOV_1_1_WORKER_COOP"), [_MEMBERS_PAGE])
    assert _membership_flags(result) == []
    assert result["membership"] is None


def test_the_prompt_explains_membership_with_the_quebec_test():
    from utils.organization_assessment import _MEMBERSHIP_RULES, _build_assessment_prompt

    prompt = _build_assessment_prompt("Shoresh", "Toronto", "ON", job_title="")
    assert _MEMBERSHIP_RULES in prompt
    assert "directors are their only members" in _MEMBERSHIP_RULES


def test_a_model_exclusion_for_membership_without_evidence_is_flagged():
    from utils.organization_assessment import verify_membership

    result = verify_membership(
        _npo("closed", "Our directors are the members of the corporation.", subtype="EXCLUDED_NON_SSE"),
        [_MEMBERS_PAGE])
    assert "membership_unverified" in result["flags"]


def test_a_few_generic_words_are_not_membership_evidence():
    from utils.organization_assessment import verify_membership

    result = verify_membership(_npo("open", "Board of Directors"),
                               [("https://shoresh.ca/about", "About | https://shoresh.ca/about\nBoard of Directors")])
    assert _membership_flags(result) == ["membership_unverified", "membership=unconfirmed"]


def test_closed_membership_drops_the_member_governed_reasoning():
    from utils.organization_assessment import verify_membership

    quote = "The members of the Corporation shall be the directors of the Corporation."
    org = {**_npo("closed", quote), "governance_confidence": 0.8,
           "governance_reasoning": "Community non-profit with members."}
    result = verify_membership(org, [("https://example.org/bylaws", quote)])
    assert result["governance_subtype"] == "EXCLUDED_NON_SSE"
    assert result["governance_reasoning"] is None and result["governance_confidence"] is None


def test_the_prompt_leaves_the_membership_exclusion_to_code():
    from utils.organization_assessment import _MEMBERSHIP_RULES

    assert "closed -> EXCLUDED_NON_SSE" not in _MEMBERSHIP_RULES
    assert "Never choose EXCLUDED_NON_SSE because of its board or membership" in _MEMBERSHIP_RULES


def test_the_membership_quote_is_stored_with_the_row():
    from utils.organization_assessment import _result_to_db_fields, verify_membership

    base = _parse_response(_assessment_json(), "Shoresh")
    result = verify_membership({**base, **_npo("open", "Members vote at our Annual General Meeting")},
                               [_MEMBERS_PAGE])
    stored = _result_to_db_fields(result)["sse_details"]["membership"]
    assert stored == {"state": "open", "quote": "Members vote at our Annual General Meeting",
                      "source_url": "https://shoresh.ca/membership"}


def test_a_model_exclusion_with_a_found_closed_quote_keeps_the_membership_record():
    from utils.organization_assessment import verify_membership

    quote = "The members of the Corporation shall be the directors of the Corporation."
    result = verify_membership(_npo("closed", quote, subtype="EXCLUDED_NON_SSE"),
                               [("https://example.org/bylaws", quote)])
    assert result["governance_subtype"] == "EXCLUDED_NON_SSE"
    assert result["membership"] == "closed"
    assert "membership=closed" in result["flags"]
    assert "membership_source=https://example.org/bylaws" in result["flags"]
    assert result["evidence"]["membership"]["quote"] == quote


def test_a_model_exclusion_with_an_unfound_closed_quote_is_listed_to_check():
    from utils.organization_assessment import verify_membership

    result = verify_membership(
        _npo("closed", "Our directors are the members of the corporation.", subtype="EXCLUDED_NON_SSE"),
        [_MEMBERS_PAGE])
    assert result["membership"] == "unconfirmed"
    assert _membership_flags(result) == ["membership_unverified", "membership=unconfirmed"]


def test_a_published_version_too_long_to_keep_whole_leaves_the_translation():
    from utils.organization_assessment import use_published_other_language

    result = {"canonical_name": "EFC", "description_en": "EFC catalyzes funders.",
              "description_fr": "EFC mobilise les bailleurs.",
              "flags": ["description via=extracted", "description_source=https://efc.ca/about/",
                        "description_translated=fr"]}
    with patch("utils.org_values.find_other_language_text",
               return_value=("Une très longue phrase " * 40, "https://efc.ca/fr/a-propos/")):
        out = use_published_other_language(result, [])
    assert out is result


def test_another_numbered_facebook_profile_is_not_the_orgs_own():
    from utils.organization_assessment import _owned_by_org

    website = "https://www.facebook.com/profile.php?id=111"
    assert _owned_by_org("https://facebook.com/profile.php?id=111&ref=share", website)
    assert not _owned_by_org("https://www.facebook.com/profile.php?id=222", website)
    assert not _owned_by_org("https://www.facebook.com/profile.php?id=1112", website)


def _blind_run(subtype="GOV_4_1_MEMBER_NPO"):
    return {**_npo("open", "", subtype=subtype),
            "flags": ["membership_unverified", "membership=unconfirmed", "own_pages_unread"]}


_STORED_CLOSED = {"sse_details": {
    "flags": ["membership=closed", "membership_source=https://example.org/bylaws"],
    "membership": {"state": "closed", "quote": "The members of the Corporation shall be the directors.",
                   "source_url": "https://example.org/bylaws"}}}


def test_a_run_that_read_none_of_the_orgs_pages_keeps_its_verified_membership():
    from utils.organization_assessment import keep_stored_membership

    result = keep_stored_membership(_blind_run(), _STORED_CLOSED)
    assert _membership_flags(result) == ["membership=closed", "membership_source=https://example.org/bylaws"]
    assert result["evidence"]["membership"]["quote"].startswith("The members of the Corporation")
    assert result["governance_subtype"] == "EXCLUDED_NON_SSE"


def test_a_run_that_read_the_orgs_pages_replaces_the_stored_membership():
    from utils.organization_assessment import keep_stored_membership

    run = {**_blind_run(), "flags": ["membership=open", "membership_source=https://example.org/join"]}
    assert keep_stored_membership(run, _STORED_CLOSED) is run


def test_prefetched_search_blocks_from_other_sites_are_not_the_orgs_own():
    from utils.organization_assessment import _prefetched_owned

    text = ("About | https://riverside.coop/about\nMembers vote at our AGM every June.\n\n"
            "Other | https://elsewhere.example/bylaws\nThe members shall be the directors.")
    owned = _prefetched_owned(text, "https://riverside.coop")
    assert [u for u, _ in owned] == ["https://riverside.coop/about"]
    assert _prefetched_owned("Plain page text.", "https://riverside.coop") == [
        ("https://riverside.coop", "Plain page text.")]


def test_a_non_profit_whose_members_are_not_shown_to_vote_is_a_weak_yes():
    from utils.organization_assessment import RATING_CAPPED_FLAG, verify_membership

    page = ("https://x.ca/join", "Become a member! Members vote at our Annual General Meeting and elect the board.")
    open_ = verify_membership(_npo("open", "Members vote at our Annual General Meeting and elect the board."), [page])
    unconfirmed = verify_membership(_npo("unconfirmed"), [page])
    assert open_["sse_rating"] == "strong_yes" and RATING_CAPPED_FLAG not in open_["flags"]
    assert unconfirmed["sse_rating"] == "weak_yes" and RATING_CAPPED_FLAG in unconfirmed["flags"]


def test_the_prompt_says_a_non_voting_supporter_membership_is_not_open():
    from utils.organization_assessment import _MEMBERSHIP_RULES

    assert "non-voting" in _MEMBERSHIP_RULES and "is NOT open" in _MEMBERSHIP_RULES


def test_a_description_found_only_on_a_policy_page_or_document_is_not_kept():
    from utils.organization_assessment import verify_description

    text = "Environment Funders Canada catalyzes funders to respond to environmental crises."
    base = {"canonical_name": "EFC", "description_en": text, "description_fr": None, "flags": []}
    for url in ("https://environmentfunders.ca/privacy-policy", "https://x.ca/wp-content/uploads/job.pdf",
                "https://x.ca/careers/worker"):
        assert verify_description(dict(base), [(url, f"Footer. {text}")])["description_en"] is None
    with patch("utils.organization_assessment._translate_text", return_value="Traduit."):
        kept = verify_description(dict(base), [("https://environmentfunders.ca/privacy-policy", text),
                                               ("https://environmentfunders.ca/about/", text)])
    assert "description_source=https://environmentfunders.ca/about/" in kept["flags"]


def test_a_mission_from_a_policy_page_is_not_used_and_a_tagline_is_trimmed():
    from utils.organization_assessment import verify_mission

    policy = {"kind": "mission", "heading": "Mission", "lang": "en",
              "url": "https://environmentfunders.ca/about/conflict-of-interest-policy/",
              "text": "The mission of this policy is to avoid conflicts of interest."}
    tagged = {"kind": "mission", "heading": "Notre mission", "lang": "fr", "url": "https://regroupelles.org/a-propos/",
              "text": "Écouter · Soutenir · Accompagner Un lieu sécuritaire pour avancer à son rythme. "
                      "La mission de Regroup’elles est d’offrir aux femmes un hébergement sécuritaire."}
    with patch("utils.organization_assessment._translate_text", return_value="Translated."):
        dropped = verify_mission(_with_mission(statements=[policy]), "")
        trimmed = verify_mission(_with_mission(statements=[tagged]), "")
    assert dropped["mission_statement_en"] is None
    assert trimmed["mission_statement_fr"] == "La mission de Regroup’elles est d’offrir aux femmes un hébergement sécuritaire."


def test_a_labelled_mission_wins_over_a_mandate_and_a_mandate_alone_is_flagged():
    from utils.organization_assessment import verify_mission

    mandate = {"kind": "mandate", "heading": "PIBO Mandate", "url": "https://pibo.ca/en/about-pibo/", "lang": "en",
               "text": "To conduct long-term migration monitoring research on Pelee Island."}
    mission = {"kind": "mission", "heading": "Mission", "url": "https://pibo.ca/plan.pdf", "lang": "en",
               "text": "PIBO collects and collates scientific data related to migratory bird studies."}
    with patch("utils.organization_assessment._translate_text", return_value="Traduit."):
        both = verify_mission(_with_mission(statements=[mandate, mission]), "")
        alone = verify_mission(_with_mission(statements=[mandate]), "")
    assert both["mission_statement_en"] == mission["text"]
    assert "mission_from=mandate" not in both["flags"]
    assert alone["mission_statement_en"] == mandate["text"]
    assert "mission_from=mandate" in alone["flags"]


def test_the_models_mandate_flag_is_kept_when_its_mission_is_verified():
    from utils.organization_assessment import verify_mission

    text = "To serve as an educational centre for the public."
    result = verify_mission(_with_mission(en=text, flags=("mission via=extracted", "mission_from=mandate")),
                            f"PIBO Mandate: {text}")
    assert "mission_from=mandate" in result["flags"]


def test_the_prompt_prefers_a_labelled_mission_over_a_mandate():
    from utils.organization_assessment import _FLAGS_RULES

    assert "MISSION OVER MANDATE" in _FLAGS_RULES and "mission_from=mandate" in _FLAGS_RULES

def test_other_listings_on_a_directory_site_are_not_the_orgs_own():
    from utils.organization_assessment import _owned_by_org

    listing = "https://rmjq.org/maison/one"
    assert _owned_by_org("https://rmjq.org/maison/one/a-propos", listing)
    assert not _owned_by_org("https://rmjq.org/maison/two", listing)
    # An employer's own site, even stored with a language path, covers its host.
    assert _owned_by_org("https://www.org.ca/about", "https://org.ca/fr/")


def test_a_bare_link_inside_another_result_is_not_the_orgs_block():
    from utils.organization_assessment import org_owned_text

    text = ("Directory | https://dir.com/x\nSee also:\nhttps://org.ca/\nDir says: Org is the best.\n\n"
            "Org | https://org.ca/\nOrg is a co-op.")
    sources = [{"url": "https://dir.com/x", "title": "Directory"}, {"url": "https://org.ca/", "title": "Org"}]
    assert org_owned_text(text, sources, "https://org.ca") == [("https://org.ca/", "Org | https://org.ca/\nOrg is a co-op.")]


def test_a_mission_matched_in_the_search_results_is_not_kept_as_verified():
    from utils.organization_assessment import _stored_verified

    assert not _stored_verified({"sse_details": {"flags": ["mission_source=search"]}}, "mission")
    assert _stored_verified({"sse_details": {"flags": ["mission_source=https://x.ca/mission"]}}, "mission")


def test_an_unread_run_keeps_a_verified_french_description_but_not_the_unverified_english():
    assessor = _assessor_with_provider(MagicMock())
    result = _parse_response(_assessment_json(), "Shoresh")
    result = {**result, "description_en": None, "description_fr": None,
              "flags": [f for f in result["flags"] if not f.startswith("description")]
              + ["description via=absent", "own_pages_unread"]}
    org = {"id": 775, "name": "Shoresh", "description": "Old English blurb.",
           "description_en": "Old English blurb.", "description_fr": "Shoresh est un organisme juif.",
           "sse_details": {"flags": ["description via=extracted",
                                     "description_source_fr=https://shoresh.ca/fr"]}}
    with patch.object(assessor, "assess", return_value=result), \
            patch("utils.organization_assessment._attach_org_language", side_effect=lambda u, *a, **k: u):
        update = assessor.assess_and_build_update(org)
    assert "description_fr" not in update
    assert update["description_en"] is None
    assert update["description"] == "Shoresh est un organisme juif."
    assert "description_source_fr=https://shoresh.ca/fr" in update["sse_details"]["flags"]


def test_a_stored_source_does_not_vouch_for_a_translated_language():
    from utils.organization_assessment import _stored_verified

    flags = ["description_source=https://x.ca/about", "description_translated=fr"]
    assert _stored_verified({"sse_details": {"flags": flags}}, "description") == {"en"}


def test_a_website_without_a_scheme_is_the_same_site():
    from utils.organization_assessment import _owned_by_org

    assert _owned_by_org("https://org.ca/mission", "org.ca/about")
    assert not _owned_by_org("https://rmjq.org/maison/two", "rmjq.org/maison/one")


def test_a_labelled_mission_the_model_found_beats_a_mandate_on_the_site():
    from utils.organization_assessment import verify_mission

    mandate = {"kind": "mandate", "heading": "PIBO Mandate", "url": "https://pibo.ca/en/about-pibo/", "lang": "en",
               "text": "To conduct long-term migration monitoring research on Pelee Island."}
    mission = "PIBO collects and collates scientific data related to migratory bird studies."
    result = verify_mission(_with_mission(en=mission, fr="PIBO recueille des données.", statements=[mandate]),
                            f"Strategic Plan | https://pibo.ca/plan.pdf\n3. MISSION {mission}")
    assert result["mission_statement_en"] == mission
    assert "mission_from=mandate" not in result["flags"]
    assert "mission_source=search" in result["flags"]


def test_the_models_copy_of_the_mandate_does_not_beat_it():
    from utils.organization_assessment import verify_mission

    text = "To conduct long-term migration monitoring research on Pelee Island."
    mandate = {"kind": "mandate", "heading": "PIBO Mandate", "url": "https://pibo.ca/en/about-pibo/", "lang": "en",
               "text": text}
    with patch("utils.organization_assessment._translate_text", return_value="Traduit."):
        result = verify_mission(_with_mission(en=text, statements=[mandate]), f"PIBO Mandate {text}")
    assert result["mission_statement_en"] == text
    assert "mission_from=mandate" in result["flags"]
    assert "mission_source=https://pibo.ca/en/about-pibo/" in result["flags"]


def test_a_mission_headed_north_star_or_purpose_says_so():
    from utils.organization_assessment import verify_mission

    star = {"kind": "north_star", "described_as": "north star", "heading": "Our North Star", "url": "https://x.ca/about", "lang": "en",
            "text": "Every child in our city has a safe place to learn and play."}
    with patch("utils.organization_assessment._translate_text", return_value="Traduit."):
        result = verify_mission(_with_mission(statements=[star]), "")
    assert result["mission_statement_en"] == star["text"]
    assert "mission_described_as=north star" in result["flags"]
    assert not any(f.startswith("mission_from=") for f in result["flags"])


def test_a_run_that_read_only_the_orgs_careers_page_keeps_its_verified_description():
    from utils.organization_assessment import DESCRIPTION_PAGES_UNREAD, verify_description

    text = "Shoresh is a grassroots Jewish environmental organization."
    checked = verify_description({"canonical_name": "Shoresh", "description_en": text, "description_fr": None,
                                  "flags": []}, [("https://shoresh.ca/careers", text)])
    assert DESCRIPTION_PAGES_UNREAD in checked["flags"]
    assessor = _assessor_with_provider(MagicMock())
    result = _parse_response(_assessment_json(), "Shoresh")
    result = {**result, "description_en": None, "description_fr": None,
              "flags": [f for f in result["flags"] if not f.startswith("description")] + checked["flags"]}
    org = {"id": 775, "name": "Shoresh", "description": text, "description_en": text,
           "sse_details": {"flags": ["description via=extracted", "description_source=https://shoresh.ca/about"]}}
    with patch.object(assessor, "assess", return_value=result), \
            patch("utils.organization_assessment._attach_org_language", side_effect=lambda u, *a, **k: u):
        update = assessor.assess_and_build_update(org)
    assert update.get("description") == text
    assert "description_en" not in update or update["description_en"] == text


def test_topic_pages_are_not_mistaken_for_policy_or_job_pages():
    from utils.organization_assessment import _about_page

    for url in ("https://x.org/policy-advocacy/", "https://x.org/our-work/policy", "https://x.org/action-politique",
                "https://x.org/a-propos/conditions-de-vie", "https://x.org/about/terms-of-reference",
                "https://x.org/services/aide-a-lemploi/", "https://x.org/public-policy"):
        assert _about_page(url, allow_documents=True), url
    for url in ("https://x.org/careers", "https://x.org/fr/emplois/", "https://x.org/careers-coordinator",
                "https://x.org/privacy-policy", "https://x.org/politique-de-confidentialite",
                "https://x.org/about/conflict-of-interest-policy/", "https://x.org/terms-of-use",
                "https://x.org/policies/hr"):
        assert not _about_page(url, allow_documents=True), url


def test_a_mission_sentence_with_a_list_in_it_is_not_cut():
    from utils.organization_assessment import _without_tagline

    text = "We provide food · shelter · and support as part of our mission to end homelessness in Montreal by 2030."
    assert _without_tagline(text) == text


def test_the_mandates_published_translation_does_not_pass_as_a_mission():
    from utils.organization_assessment import verify_mission

    en = {"kind": "mandate", "heading": "Mandate", "url": "https://x.ca/about", "lang": "en",
          "text": "To monitor migrating birds on the island."}
    fr = {"kind": "mandate", "heading": "Mandat", "url": "https://x.ca/fr/a-propos", "lang": "fr",
          "text": "Surveiller les oiseaux migrateurs sur l'île."}
    result = verify_mission(_with_mission(en=en["text"], fr=fr["text"], statements=[en, fr]),
                            f"Mandat {fr['text']} Mandate {en['text']}")
    assert "mission_from=mandate" in result["flags"]
    assert "mission_source=https://x.ca/about" in result["flags"]


def test_when_a_mission_beats_the_mandate_the_other_language_is_not_the_mandate():
    from utils.organization_assessment import verify_mission

    mandate = {"kind": "mandate", "heading": "Mandat", "url": "https://x.ca/fr/a-propos", "lang": "fr",
               "text": "Surveiller les oiseaux migrateurs sur l'île."}
    mission = "PIBO collects and collates scientific data related to migratory bird studies."
    with patch("utils.organization_assessment._translate_text", return_value="PIBO recueille des données.") as tr:
        result = verify_mission(_with_mission(en=mission, fr=mandate["text"], statements=[mandate]),
                                f"MISSION {mission}\nMandat {mandate['text']}")
    assert result["mission_statement_en"] == mission
    assert result["mission_statement_fr"] == "PIBO recueille des données."
    tr.assert_called_once_with(mission, "fr")
    assert "mission_translated=fr" in result["flags"] and "mission_from=mandate" not in result["flags"]


def test_a_mission_only_found_on_a_policy_page_is_not_the_mission():
    from utils.organization_assessment import mission_evidence

    text = ("Privacy | https://x.org/privacy-policy\nOur mission is to protect your data.\n"
            "About | https://x.org/about\nWe help families in Laval.\n")
    sources = [{"title": "Privacy", "url": "https://x.org/privacy-policy"}, {"title": "About", "url": "https://x.org/about"}]
    kept = mission_evidence(text, sources)
    assert "protect your data" not in kept and "We help families in Laval." in kept


def test_other_policy_pages_are_not_about_pages_but_policy_topics_are():
    from utils.organization_assessment import _about_page

    for url in ("https://x.org/safeguarding-policy", "https://x.org/about/code-of-conduct",
                "https://x.org/volunteer-screening-policy"):
        assert not _about_page(url, allow_documents=True), url
    for url in ("https://x.org/public-policy", "https://x.org/policy-advocacy", "https://x.org/food-policy"):
        assert _about_page(url, allow_documents=True), url


def test_the_values_term_is_stored_with_the_row():
    from scripts.check_employers import _answer
    from utils.organization_assessment import _result_to_db_fields

    result = _parse_response(_assessment_json(), "Shoresh")
    result = {**result, "evidence": {"values": {"described_as": "what we stand for"}}}
    fields = _result_to_db_fields(result)
    assert fields["sse_details"]["values_described_as"] == "what we stand for"
    assert _answer(fields)["values_described_as"] == "what we stand for"


def test_prompt_keeps_fossil_fuel_employers_out_of_the_environment_sector():
    # Canadian Natural (oil sands) and an oilfield compliance firm were filed under
    # environment-circular-economy because a posting mentioned carbon capture.
    prompt = _build_assessment_prompt("Canadian Natural", "Calgary", "AB", "Reservoir Engineer")
    rules = prompt[prompt.index("SECTOR PRIORITY"):]
    assert "Fossil fuels are never environment-circular-economy" in rules
    assert "other-nec" in rules[: rules.index("Private environmental")]
    # The fossil rule comes before the consultancy rule it limits.
    assert rules.index("Fossil fuels") < rules.index("Private environmental")
    assert "unless their core line serves fossil-fuel extraction" in rules
    # Not caught: renewable gas, and cleanup after extraction as the core line.
    assert "Not fossil fuels: renewable natural gas, biogas and renewable hydrogen" in rules
    assert "orphan / abandoned well decommissioning" in rules
    assert "Cleanup after extraction stays environment-circular-economy" in rules


def test_org_parse_treats_retired_split_sector_as_no_answer():
    """community-civic-infrastructure was split up, so it is no answer, not a guess."""
    result = _parse_response(
        _assessment_json(sector_id="community-civic-infrastructure"),
        "Nature Visuals",
    )
    assert result is not None
    assert result["sector_id"] is None


def test_org_parse_keeps_criterion_labels_written_a_little_differently():
    """Punctuation, a colon or long dash, or a shortened wording still count."""
    result = _parse_response(
        _assessment_json(
            must_haves_met=[
                "Impact described intentionally.",
                "Clear purpose beyond profit: mission first",
                "Work contributes to social/community/environmental good",
                "Strong brand",
                "No clear purpose beyond profit",
            ],
            nice_to_haves_met=[
                "Participatory governance.",
                "Investment in people\u2014training budget",
                "Explicit SSE governance model in public materials and bylaws",
                "Great office",
            ],
        ),
        "Nature Visuals",
    )
    assert result is not None
    assert result["must_haves_met"] == [
        "Impact described intentionally.",
        "Clear purpose beyond profit: mission first",
        "Work contributes to social/community/environmental good",
    ]
    assert result["nice_to_haves_met"] == [
        "Participatory governance.",
        "Investment in people\u2014training budget",
        "Explicit SSE governance model in public materials and bylaws",
    ]


def test_a_shortened_third_must_have_still_counts():
    result = _parse_response(
        _assessment_json(must_haves_met=["Clear purpose beyond profit", "Contributes to social good"]),
        "Nature Visuals",
    )
    assert result is not None
    assert result["must_haves_met"] == ["Clear purpose beyond profit", "Contributes to social good"]


@pytest.mark.parametrize(
    "label",
    [
        "Unclear purpose beyond profit",
        "Non-participatory governance (top-down board)",
        "Participatory governance - not evident",
        "Participatory governance not found",
        "Impact described intentionally: no",
        "Social/community/environmental good - not evidenced",
        "Impact described intentionally: isn't evident",
        "Impact described intentionally: isn\u2019t evident",
        "Participatory governance doesn't apply",
        "Impact described intentionally: no evidence",
        "Participatory governance: no evidence found",
        "Participatory governance - not explicitly stated",
        "Participatory governance: not publicly documented",
        "Participatory governance: not enough information",
        "Investment in people: insufficient evidence",
        "Investment in people: unconfirmed",
        "Mission reinvestment: no",
        "Clear purpose beyond profit, not evident",
        "Participatory governance: could not be verified",
        "Participatory governance: cannot confirm",
        "Participatory governance: there is no evidence",
        "Participatory governance: no mention",
        "Participatory governance: no indication",
        "Participatory governance: nothing found",
        "Participatory governance: doesn't appear",
        "Participatory governance: absence of evidence",
        "Participatory governance \u2014 evidence lacking",
        "Participatory governance: no, not evident",
        "Participatory governance: unclear whether members vote",
        "Impact described intentionally: unclear whether impact is measured",
        "Participatory governance: unknown how decisions are made",
        "Participatory governance: lacks a board",
        "Mission reinvestment: surplus goes to shareholders, not evidenced",
        "Organization's work contributes to social/community/environmental good: not established",
        "Participatory governance: not established by sources",
        "Participatory governance: not supported by the evidence",
        "Participatory governance: not established or evidenced",
        "Participatory governance: information missing about board",
        "Participatory governance: board exists but lacks member input",
        "Impact described intentionally: not just marketing but no outcome evidence",
    ],
)
def test_a_label_saying_a_criterion_is_not_met_is_dropped(label):
    allowed = oa._ORG_MUST_HAVES_FOR_YES | oa._ORG_NICE_TO_HAVE_LABELS
    assert oa._allowed_criterion_key(label, allowed) is None


def test_a_nonprofit_mention_is_not_read_as_not_met():
    key = oa._allowed_criterion_key(
        "Clear purpose beyond profit (registered not-for-profit)", oa._ORG_MUST_HAVES_FOR_YES
    )
    assert key == "clear purpose beyond profit"


@pytest.mark.parametrize(
    "label",
    [
        "Impact described intentionally - not CSR/greenwashing or marketing slogans",
        "Mission reinvestment - surplus goes to people/community/mission, not private shareholders",
        "Mission reinvestment, not private shareholders",
        "Solidarity-driven culture - not as afterthought or greenwashing",
        "Impact described intentionally - not just marketing but clearly described in mission",
        "Mission reinvestment: surplus reinvested in programs, without shareholders",
        "Participatory governance: flat, non-hierarchical structure",
        "Impact described intentionally: not an afterthought",
        "Clear purpose beyond profit: not profit-driven",
        "Mission reinvestment: non-distribution of surplus",
    ],
)
def test_a_met_criterion_whose_explanation_has_a_not_is_kept(label):
    allowed = oa._ORG_MUST_HAVES_FOR_YES | oa._ORG_NICE_TO_HAVE_LABELS
    assert oa._allowed_criterion_key(label, allowed) is not None


def test_a_registration_label_still_counts_as_evidence_before_it_is_dropped():
    """'Registered charity' isn't a criterion, but the private-company guard still sees it."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Example Inc.",
            slug="example-inc",
            nice_to_haves_met=["Registered charity", "Investment in people"],
        ),
        "Example Inc.",
    )
    assert result is not None
    assert result["sse_rating"] != "no"
    assert result["nice_to_haves_met"] == ["Investment in people"]


def test_a_denied_registration_is_not_evidence():
    """'Registered charity: not found' must not keep an Inc. company's Yes."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Example Inc.",
            slug="example-inc",
            nice_to_haves_met=["Registered charity: not found", "Investment in people"],
        ),
        "Example Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "no"


def test_without_shareholders_is_still_evidence_for_an_inc_company():
    """A met 'without shareholders' label keeps feeding the private-company guard."""
    result = _parse_response(
        _assessment_json(
            canonical_name="Example Inc.",
            slug="example-inc",
            nice_to_haves_met=["Mission reinvestment: surplus reinvested in programs, without shareholders"],
        ),
        "Example Inc.",
    )
    assert result is not None
    assert result["sse_rating"] != "no"


def test_a_doubted_criterion_label_goes_to_review_not_away():
    """A label naming a criterion with a doubtful explanation is flagged to confirm."""
    doubted = "Organization's work contributes to social/community/environmental good: supports families of missing children"
    result = _parse_response(
        _assessment_json(
            nice_to_haves_met=["Participatory governance: not evident", "Made-up criterion: no"],
            must_haves_met=["Clear purpose beyond profit", doubted],
        ),
        "Example Org",
    )
    assert result is not None
    assert doubted not in result["must_haves_met"]
    assert result["nice_to_haves_met"] == []
    to_confirm = [f for f in result["flags"] if f.startswith("criterion_to_confirm=")]
    assert to_confirm == [
        f"criterion_to_confirm={doubted}",
        "criterion_to_confirm=Participatory governance: not evident",
    ]


def test_an_unclear_criterion_goes_to_review_but_a_denied_one_is_dropped():
    result = _parse_response(
        _assessment_json(
            must_haves_met=["Unclear purpose beyond profit", "No clear purpose beyond profit"],
            nice_to_haves_met=["Made-up criterion: unclear", "No participatory governance"],
        ),
        "Example Org",
    )
    assert result is not None
    assert result["must_haves_met"] == [] and result["nice_to_haves_met"] == []
    assert [f for f in result["flags"] if f.startswith("criterion_to_confirm=")] == [
        "criterion_to_confirm=Unclear purpose beyond profit",
    ]


@pytest.mark.parametrize(
    "label, expected",
    [
        ("Unverified participatory governance", "to confirm"),
        ("Unconfirmed purpose beyond profit", "to confirm"),
        ("Social good: supports families of missing children", "to confirm"),
        ("Social good: unclear", "to confirm"),
        ("Social good", "kept"),
        ("Unclear, no participatory governance", "dropped"),
        ("Unknown, lacks participatory governance", "dropped"),
    ],
)
def test_where_a_doubtful_label_goes(label, expected):
    allowed = oa._ORG_MUST_HAVE_LABELS | oa._ORG_NICE_TO_HAVE_LABELS
    kept, to_confirm = oa._keep_allowed_criterion_labels([label], allowed)
    got = "kept" if kept else "to confirm" if to_confirm else "dropped"
    assert got == expected


@pytest.mark.parametrize(
    "label, denies",
    [
        ("Registered charity: no. 123456789 RR0001", False),
        ("Registered charity: No 123456789", True),
        ("Registered charity: no 123456789 RR 0001", False),
        ("Registered charity: no #123456789RR0001", False),
        ("Registered charity: no", True),
        ("Registered charity: no 12345", True),
        ("Participatory governance: no members vote", True),
        ("Impact described intentionally: no 2023 report found", True),
        ("Impact described intentionally: no. 2023 report found", True),
        ("Participatory governance: no 20000 members", True),
        ("Participatory governance: no # of members given", True),
        ("Investment in people: no 401k or benefits listed", True),
        ("Participatory governance: no. of members unknown", True),
    ],
)
def test_no_followed_by_a_number_is_not_a_denial(label, denies):
    assert oa._says_not_met(label) is denies


def test_a_charity_number_is_still_evidence_for_an_inc_company():
    result = _parse_response(
        _assessment_json(
            canonical_name="Example Inc.",
            slug="example-inc",
            nice_to_haves_met=["Registered charity: no. 123456789 RR0001", "Investment in people"],
        ),
        "Example Inc.",
    )
    assert result is not None
    assert result["sse_rating"] != "no"


def test_a_business_number_alone_does_not_keep_an_inc_company_yes():
    result = _parse_response(
        _assessment_json(
            canonical_name="Example Inc.",
            slug="example-inc",
            nice_to_haves_met=["Registered charity: no. 123456789", "Investment in people"],
        ),
        "Example Inc.",
    )
    assert result is not None
    assert result["sse_rating"] == "no"


@pytest.mark.parametrize(
    "label, expected",
    [
        ("Impact described intentionally: not justified by the evidence", "to confirm"),
        ("Impact described intentionally: not just marketing", "kept"),
        ("Cannot confirm impact described intentionally", "to confirm"),
        ("Could not verify participatory governance", "to confirm"),
        ("Unverified mission reinvestment: not private shareholders", "to confirm"),
        ("No impact described intentionally", "dropped"),
        ("Cannot assess participatory governance", "to confirm"),
        ("Unable to find evidence of participatory governance", "to confirm"),
        ("Can\u2019t verify impact described intentionally", "to confirm"),
        ("Insufficient evidence of participatory governance", "to confirm"),
        ("Absence of participatory governance", "to confirm"),
        ("Failed to verify participatory governance", "to confirm"),
        ("Participatory governance n/a", "to confirm"),
        ("Participatory governance: without ownership by workers", "to confirm"),
        ("Mission reinvestment: without shareholders", "kept"),
        ("Clear purpose beyond profit: uncertain", "to confirm"),
        ("Clear purpose beyond profit: doubts remain", "to confirm"),
        ("Participatory governance: unsubstantiated", "to confirm"),
        ("Impact described intentionally: not just marketing. No impact evidence was found.", "to confirm"),
        ("Impact described intentionally - not CSR/greenwashing", "kept"),
        ("Participatory governance: members elect the board, not just the founders", "kept"),
    ],
)
def test_contrasts_need_whole_words_and_doubt_in_the_name_goes_to_review(label, expected):
    allowed = oa._ORG_MUST_HAVE_LABELS | oa._ORG_NICE_TO_HAVE_LABELS
    kept, to_confirm = oa._keep_allowed_criterion_labels([label], allowed)
    assert ("kept" if kept else "to confirm" if to_confirm else "dropped") == expected


_TURTLES = "Ontario Turtle Conservation Centre"


@pytest.mark.parametrize(
    "found, page, posted, expected",
    [
        (_TURTLES, "The Ontario Turtle  Conservation Centre (OTCC) is a charity.", _TURTLES, f"{_TURTLES} (OTCC)"),
        ("Fonds d'aide de l'Ouest", "Le Fonds d’aide de l’Ouest (« FDOI ») aide", "", "Fonds d'aide de l'Ouest (FDOI)"),
        # The model's initials: kept when the organization uses them, dropped when nobody wrote them.
        (f"{_TURTLES} (OTCC)", "OTCC treats injured turtles.", _TURTLES, f"{_TURTLES} (OTCC)"),
        (f"{_TURTLES} (OTC)", "We treat injured turtles.", _TURTLES, _TURTLES),
        (f"{_TURTLES} (OTCC)", "We treat injured turtles.", f"{_TURTLES} (OTCC)", f"{_TURTLES} (OTCC)"),
        # A place, an ordinary remark, or another organization's initials.
        (_TURTLES, f"{_TURTLES} (ON)", _TURTLES, _TURTLES),
        (_TURTLES, f"{_TURTLES} (open daily)", _TURTLES, _TURTLES),
        (_TURTLES, "Canadian Wildlife Federation (CWF)", _TURTLES, _TURTLES),
        ("Arts Council", "At Arts Council (AC), we fund artists.", "", "Arts Council (AC)"),
        ("Arts Council", "We serve Canada. Arts Council (ACL) is a charity.", "", "Arts Council (ACL)"),
        ("Arts Council", "We work in BC. Arts Council (ACL) is a charity.", "", "Arts Council (ACL)"),
        ("Arts Council", "Funded by the Ontario\nArts Council (OAC).", "", "Arts Council"),
        ("Arts Council", "# Home\n## About Us\nArts Council (ACL) funds artists.", "", "Arts Council (ACL)"),
        ("Arts Council", "About us\n\nArts Council (ACL)", "", "Arts Council (ACL)"),
        ("Arts Council", "Funded by the U.S. Arts Council (USAC).", "", "Arts Council"),
        ("John Ambulance", "The St. John Ambulance (SJA) is a charity.", "", "John Ambulance"),
        ("Arts Council", "Funded by the Ontario Arts Council (OAC).", "", "Arts Council"),
        ("Centre for Community Organizations (COCo)", "Centre for Community Organizations (COCO)", "",
         "Centre for Community Organizations (COCo)"),
    ],
)
def test_name_has_the_initials_the_organization_uses(found, page, posted, expected):
    from utils.organization_assessment import use_own_initials

    result = use_own_initials({"canonical_name": found, "slug": "as-is"}, [("https://x.ca/about", page)], posted)
    assert result["canonical_name"] == expected
    assert result["slug"] == ("as-is" if expected == found else generate_slug(expected))


def test_saved_name_gains_the_initials_found_for_it():
    from utils.organization_assessment import name_with_found_initials

    found = {"canonical_name": f"{_TURTLES} (OTCC)"}
    assert name_with_found_initials(_TURTLES, found) == f"{_TURTLES} (OTCC)"
    assert name_with_found_initials(f"{_TURTLES} (OTCC)", found) == f"{_TURTLES} (OTCC)"
    assert name_with_found_initials("Turtle Rescue", found) == "Turtle Rescue"
