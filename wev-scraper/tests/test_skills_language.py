"""French postings get French skill labels; required licences and languages are kept."""

from llm.prompts import get_skills_raw_extraction_rules, get_unified_system_prompt
from llm.unified_provider import skills_in_english


def test_the_prompt_asks_for_french_skills_on_a_french_posting(monkeypatch):
    monkeypatch.setenv("SKILLS_RAW_PROMPT_VARIANT", "v5")
    system = get_unified_system_prompt()
    assert "French skills_raw" in system and "Never translate" in system
    assert "préparation des aliments" in get_skills_raw_extraction_rules()


def test_the_prompt_keeps_licences_and_required_languages(monkeypatch):
    monkeypatch.setenv("SKILLS_RAW_PROMPT_VARIANT", "v5")
    rules = get_skills_raw_extraction_rules()
    assert "permis de conduire" in rules and "hygiène et salubrité" in rules
    assert "not as the activity" in rules
    assert "français oral et écrit" in rules


def test_english_skills_on_a_french_posting_are_noticed():
    assert skills_in_english("fr", ["food preparation", "menu planning", "inventory management"])
    assert not skills_in_english("fr", ["préparation des aliments", "planification des menus", "Excel"])
    assert not skills_in_english("en", ["food preparation", "menu planning"])
    assert not skills_in_english("fr", ["Excel"])
    # French labels without accents or articles, and tool names, are not English.
    assert not skills_in_english("fr", ["animation", "facturation", "intervention", "Excel"])
    assert skills_in_english("fr", ["social intervention", "feminist approach", "psychosocial support",
                                    "crisis management", "active listening"])
