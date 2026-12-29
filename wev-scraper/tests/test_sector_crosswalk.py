"""Sector taxonomy crosswalk v2.5: MASTER sheet import + reverse lookup."""

from __future__ import annotations

from utils.sector_crosswalk import (
    build_source_categories_payload,
    merge_source_categories_into_extra,
    normalize_crosswalk_term,
    resolve_crosswalk_matches,
    resolve_sector_from_crosswalk,
)
from utils.sector_prompts import (
    canonicalize_sector_id,
    get_formatted_sector_taxonomy,
    get_sector_facets,
    get_sector_ids_set,
    get_sector_taxonomy,
    get_sector_taxonomy_document,
)


def test_taxonomy_has_seventeen_sectors_and_three_facets():
    doc = get_sector_taxonomy_document()
    assert doc["version"] == "2.5"
    assert len(doc["sectors"]) == 17
    assert len(doc["facets"]) == 3
    assert len(get_sector_taxonomy()) == 17
    assert len(get_sector_facets()) == 3
    assert len(get_sector_ids_set()) == 17


def test_master_category_ids_and_definitions_present():
    sectors = get_sector_taxonomy()
    assert [s.category_id for s in sectors] == [f"SSE_SEC_{i:02d}" for i in range(1, 18)]
    for sector in sectors:
        assert sector.label_en
        assert sector.label_fr
        assert sector.definition_en
        assert sector.scope_note_en
        assert sector.aliases


def test_facets_are_not_valid_sector_ids():
    for facet in get_sector_facets():
        assert facet.id not in get_sector_ids_set()
        assert facet.kind == "facet"


def test_legacy_ids_canonicalize():
    assert canonicalize_sector_id("care-health-social-services") == (
        "social-health-care-services"
    )
    assert canonicalize_sector_id("arts-culture-information") == "arts-culture-media"
    assert canonicalize_sector_id("community-civic-infrastructure") == (
        "community-development-philanthropy-volunteering"
    )
    assert canonicalize_sector_id("not-a-real-sector") is None


def test_master_category_ids_canonicalize():
    assert canonicalize_sector_id("SSE_SEC_01") == "social-health-care-services"
    assert canonicalize_sector_id("SSE_SEC_04") == "housing-collective-real-estate"
    assert canonicalize_sector_id("SSE_SEC_14") == "advocacy-rights-representation"
    assert canonicalize_sector_id("SSE_FAC_18") is None
    assert canonicalize_sector_id("housing-collective-real-estate") == (
        "housing-collective-real-estate"
    )


def test_resolve_unified_labels_en_and_fr():
    assert (
        resolve_sector_from_crosswalk("Agriculture & Food Systems")
        == "agriculture-food-systems"
    )
    assert (
        resolve_sector_from_crosswalk("Agriculture durable et systèmes alimentaires")
        == "agriculture-food-systems"
    )
    assert (
        resolve_sector_from_crosswalk("Employment & Workforce Integration")
        == "employment-workforce-integration"
    )


def test_resolve_scraped_board_style_alias():
    assert (
        resolve_sector_from_crosswalk(
            "CharityVillage: Housing & Collective Real Estate jobs"
        )
        == "housing-collective-real-estate"
    )
    assert (
        resolve_sector_from_crosswalk(
            "Housing & Collective Real Estate", source="charityvillage"
        )
        == "housing-collective-real-estate"
    )


def test_cmc_source_terms_do_not_match_goodwork_lookups():
    assert (
        resolve_sector_from_crosswalk(
            "CMC Housing & Collective Real Estate", source="cmc"
        )
        == "housing-collective-real-estate"
    )
    assert (
        resolve_sector_from_crosswalk(
            "CMC Housing & Collective Real Estate", source="goodwork"
        )
        is None
    )
    assert (
        resolve_sector_from_crosswalk(
            "Housing & Collective Real Estate", source="goodwork"
        )
        == "housing-collective-real-estate"
    )


def test_normalize_is_accent_insensitive():
    assert normalize_crosswalk_term("Éducation, petite enfance et savoirs") == (
        normalize_crosswalk_term("Education, petite enfance et savoirs")
    )


def test_normalize_treats_underscores_like_hyphens_for_non_profit():
    assert normalize_crosswalk_term("Non_Profit") == normalize_crosswalk_term("Non-Profit")
    assert normalize_crosswalk_term("Non Profit") == normalize_crosswalk_term("Non-Profit")
    assert any(
        m.entry_id == "facet-employer-type"
        for m in resolve_crosswalk_matches("Non_Profit")
    )


def test_cqcm_facet_cell_does_not_match_cmc_lookup():
    matches = resolve_crosswalk_matches(
        "CQCM Not a sector: role / function", source="cmc"
    )
    assert matches == []
    bare = resolve_crosswalk_matches("Not a sector: role / function")
    assert any(m.entry_id == "facet-role-function" for m in bare)


def test_a_match_names_the_source_asked_for():
    # "Arts, culture and media" is both a general alias and the EU gateway's own
    # label for the same sector: asked for that source, the match names it.
    matches = resolve_crosswalk_matches(
        "Arts, culture and media", source="eu_social_economy_gateway"
    )
    assert [(m.entry_id, m.source) for m in matches] == [
        ("arts-culture-media", "eu_social_economy_gateway")
    ]
    # Without a source, the general alias is reported.
    assert [m.source for m in resolve_crosswalk_matches("Arts, culture and media")] == [None]


def test_a_source_name_with_a_slash_is_recognized_in_full():
    from utils.sector_crosswalk import _split_source_wrapper

    assert _split_source_wrapper("UN ICNPO / ICNP-TSO: Health") == ("icnpo", "Health")
    assert _split_source_wrapper("UN ICNPO: Health") == ("icnpo", "Health")


def test_retired_split_sector_from_the_model_is_no_answer():
    # community-civic-infrastructure was split between several new sectors;
    # a model naming it has not made a real choice.
    from utils.sector_prompts import sector_id_from_model_answer

    assert sector_id_from_model_answer("community-civic-infrastructure") is None
    assert sector_id_from_model_answer(" community-civic-infrastructure ") is None
    assert sector_id_from_model_answer("arts-culture-information") == "arts-culture-media"
    assert sector_id_from_model_answer("SSE_SEC_04") == "housing-collective-real-estate"
    assert sector_id_from_model_answer(None) is None


def test_build_source_categories_payload_partitions():
    payload = build_source_categories_payload(
        [
            "Agriculture & Food Systems",
            "Not a sector: role / function",
            "Totally Fake Category",
        ]
    )
    assert payload["resolved_sector_ids"] == ["agriculture-food-systems"]
    assert payload["facet_ids"] == ["facet-role-function"]
    assert payload["unresolved_terms"] == ["Totally Fake Category"]


def test_merge_source_categories_into_extra_preserves_source_dump():
    extra = merge_source_categories_into_extra(
        {"source_dump": {"id": 1}},
        "Environment & Circular Economy",
        vocab="goodwork",
    )
    assert extra["source_dump"] == {"id": 1}
    assert extra["source_categories"]["resolved_sector_ids"] == [
        "environment-circular-economy"
    ]


def test_formatted_taxonomy_includes_definitions_rules_and_facets():
    text = get_formatted_sector_taxonomy()
    assert (
        "ID `agriculture-food-systems` — Agriculture & Food Systems (MASTER SSE_SEC_07)"
        in text
    )
    assert "Definition:" in text
    assert "DECISION RULES" in text
    assert "RULE_02" in text
    assert "NON-SECTOR FACETS" in text
    assert "facet-role-function" in text


def test_joined_crosswalk_cell_labels_match_one_by_one():
    # "Community & Social Services + Healthcare": two CharityVillage labels
    # mapped to one sector (workbook RULE_01); each matches on its own.
    from utils.sector_crosswalk import split_crosswalk_cell

    assert split_crosswalk_cell("Community & Social Services + Healthcare") == [
        "Community & Social Services",
        "Healthcare",
    ]
    assert (
        resolve_sector_from_crosswalk("Healthcare", source="charityvillage")
        == "social-health-care-services"
    )
    assert (
        resolve_sector_from_crosswalk(
            "Community & Social Services", source="charityvillage"
        )
        == "social-health-care-services"
    )


def test_housing_boundary_note_keeps_the_workbook_wording():
    # RULE_07: shelters go to Social, Health & Care; the note must not read
    # as if housing excluded "emergency" or "homeless" in general.
    from utils.sector_prompts import get_sector_taxonomy_document

    housing = next(s for s in get_sector_taxonomy_document()["sectors"]
                   if s["category_id"] == "SSE_SEC_04")
    assert "emergency, homeless, women's and youth shelters" in housing["boundary_note_en"]
