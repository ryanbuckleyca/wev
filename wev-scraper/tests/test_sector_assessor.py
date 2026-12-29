"""Reading the model's sector answers, and the source-category lines in its prompt.
The model is never called: a fake provider returns a fixed answer."""

import json
from unittest.mock import MagicMock, patch

from utils.sector_prompts import _source_category_prompt_lines


def _assessor(answer: str):
    from utils.sector_assessor import SectorBatchAssessor

    provider = MagicMock()
    provider.complete.return_value = answer
    with patch("utils.sector_assessor.get_provider", return_value=provider):
        return SectorBatchAssessor()


def test_an_org_id_too_big_for_a_number_is_skipped():
    answer = '{"results": [{"org_id": 1e999, "sector_id": "arts-culture-media"},' \
             ' {"org_id": 2, "sector_id": "arts-culture-media"}]}'
    got = _assessor(answer).assess_batch([{"id": 2, "name": "Org"}])
    assert got == {2: "arts-culture-media"}


def test_a_retired_split_sector_is_no_answer():
    # The organization stays with no sector, so the backfill picks it up again.
    answer = json.dumps({"results": [
        {"org_id": 1, "sector_id": "community-civic-infrastructure"},
        {"org_id": 2, "sector_id": "arts-culture-information"},
    ]})
    got = _assessor(answer).assess_batch([{"id": 1}, {"id": 2}])
    assert got == {1: None, 2: "arts-culture-media"}


def test_only_sure_sector_matches_are_a_preference():
    lines = _source_category_prompt_lines({"source_categories": {
        "raw": ["Agriculture", "Youth", "Odd label"],
        "resolved_sector_ids": ["agriculture-food-systems"],
        "facet_ids": ["facet-population-cause"],
        "unresolved_terms": ["Odd label"],
    }})
    assert lines == [
        "Source category preference (verified): agriculture-food-systems",
        "Source category context (not a sector): facet-population-cause",
        "Source category context (unresolved): Odd label",
    ]


def test_a_plain_label_does_not_hide_a_sure_match_further_down():
    lines = _source_category_prompt_lines({
        "source_category": "Farming",
        "extra": {"source_categories": {
            "raw": ["Farming"],
            "resolved_sector_ids": ["agriculture-food-systems"],
            "unresolved_terms": [],
        }},
    })
    assert lines == ["Source category preference (verified): agriculture-food-systems"]


def test_a_plain_label_alone_is_background():
    assert _source_category_prompt_lines({"source_category": "Farming"}) == [
        "Source category context: Farming"
    ]


def test_an_ambiguous_plain_label_stays_as_background():
    # The shape build_source_categories_payload writes for an ambiguous label.
    payload = {
        "raw": ["Health", "Odd label"],
        "resolved_sector_ids": [],
        "facet_ids": [],
        "ambiguous_terms": [{"term": "Health", "sector_ids": ["a", "b"], "facet_ids": []}],
        "unresolved_terms": ["Odd label"],
    }
    lines = _source_category_prompt_lines(
        {"source_category": "Health", "extra": {"source_categories": payload}}
    )
    assert lines == ["Source category context (unresolved): Odd label, Health"]
