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


def test_the_default_prompt_asks_for_a_quote_per_skill_and_leaves_credentials_out(monkeypatch):
    monkeypatch.delenv("SKILLS_RAW_PROMPT_VARIANT", raising=False)
    rules = get_skills_raw_extraction_rules()
    assert '"quote"' in rules and "ONE LABEL PER SKILL NAMED" in rules
    assert "'staff coaching', 'staff mentoring', 'staff training'" in rules
    assert "go in qualifications as kind 'credential'" in rules
    assert "préparation des aliments" in rules
    # Languages are not skills: they go in language_required.
    assert "they go in language_required" in rules
    system = get_unified_system_prompt()
    assert '"credential"' in system and "first aid certificate" in system


def test_the_parser_keeps_label_and_quote_and_reads_old_plain_labels():
    from llm.unified_provider import UnifiedJobProcessor

    parse = UnifiedJobProcessor._parse_unified_response
    answer = (
        '[{"index": 0, "language": "en", "skills_raw": [{"label": "grant writing", "quote": "write grants"}, '
        '{"label": " ", "quote": "x"}]}, {"index": 1, "language": "en", "skills_raw": ["Excel"]}]'
    )
    results = parse(None, answer, 2)["results"]
    assert results[0]["skills_raw"] == [{"label": "grant writing", "quote": "write grants"}]
    assert results[1]["skills_raw"] == [{"label": "Excel", "quote": None}]
