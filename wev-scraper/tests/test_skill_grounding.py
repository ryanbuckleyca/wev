"""Quote-checked skill extraction (utils/skill_grounding.py).

The examples come from postings in the skill-accuracy check
(wev-data/skill_check), where the model invented skills.
"""

from llm.prompts import get_skills_raw_extraction_rules, get_skills_raw_prompt_variant
from scripts.unified_post_processor import _build_update_data
from utils.skill_grounding import grounded_skills, quote_in_posting, skill_matches_quote

# A real posting with no duties or requirements: every skill the model
# returned for it was guessed from the job title.
THIN = (
    "Domaine: Santé et services sociaux 35h semaine heures / semaine Jour, Temps plein"
)

COOK = (
    "• Établir les menus reflétant une saine alimentation; "
    "• Entreposer correctement les aliments aux températures appropriées; "
    "• Attestation hygiène et salubrité alimentaire; • Esprit d’équipe"
)


def test_skills_without_a_quote_in_the_posting_are_dropped():
    raw = [
        {"skill": "intervention psychosociale", "quote": "intervention psychosociale"},
        {"skill": "écoute active", "quote": "écoute active auprès des jeunes"},
    ]
    assert grounded_skills(raw, THIN) == []


def test_a_real_quote_cannot_justify_an_unrelated_skill():
    raw = [{"skill": "écoute active", "quote": "Santé et services sociaux"}]
    assert grounded_skills(raw, THIN) == []


def test_quoted_skills_are_kept():
    raw = [
        {
            "skill": "élaboration de menus",
            "quote": "Établir les menus reflétant une saine alimentation",
        },
        {
            "skill": "attestation hygiène et salubrité",
            "quote": "Attestation hygiène et salubrité alimentaire",
        },
    ]
    assert grounded_skills(raw, COOK) == [
        "élaboration de menus",
        "attestation hygiène et salubrité",
    ]


def test_quote_matching_ignores_case_accents_spacing_and_html():
    description = (
        "<li>Lead,&nbsp;coach and <b>support</b> a multidisciplinary team</li>"
    )
    assert quote_in_posting(
        "lead, coach and support a  multidisciplinary team", description
    )
    assert quote_in_posting("Etablir les menus", COOK)
    assert quote_in_posting("esprit d'équipe", COOK)  # curly vs straight apostrophe


def test_quote_must_be_whole_words():
    assert not quote_in_posting("men", COOK)  # inside "menus"


def test_short_labels_must_appear_whole_in_the_quote():
    assert skill_matches_quote("CPR", "Valid CPR and first aid certificate")
    assert not skill_matches_quote("CPR", "Valid first aid certificate")


def test_light_normalization_still_matches():
    assert skill_matches_quote("Salesforce", "Experience with Salesforce")
    assert skill_matches_quote("donation sorting", "Sort donations as they arrive")


def test_plain_skills_with_no_word_in_the_posting_are_dropped():
    # What the model returned for the near-empty posting, and for a short one.
    assert (
        grounded_skills(["intervention psychosociale", "relation d'aide"], THIN) == []
    )
    posting = "expérience en intervention sociale; intérêt pour l'approche féministe"
    raw = [
        "intervention sociale",
        "approche féministe",
        "crisis management",
        "active listening",
    ]
    assert grounded_skills(raw, posting) == [
        "intervention sociale",
        "approche féministe",
    ]


def test_plain_skills_may_reword_the_posting():
    # Nouns from verbs and plurals still match on their first four letters.
    assert grounded_skills(
        ["élaboration de menus", "entreposage des aliments"], COOK
    ) == [
        "élaboration de menus",
        "entreposage des aliments",
    ]


def test_plain_skills_without_a_posting_are_kept():
    assert grounded_skills(["  CRM ", "", "grant writing", "crm"], "") == [
        "CRM",
        "grant writing",
    ]


def test_unusable_output_returns_none():
    assert grounded_skills("CRM, grant writing", COOK) is None


def test_build_update_data_checks_quotes_against_the_posting():
    result = {
        "skills_raw": [
            {"skill": "élaboration de menus", "quote": "Établir les menus"},
            {"skill": "catering", "quote": "service de traiteur"},
        ]
    }
    data = _build_update_data("all", result, job={"description": COOK})
    assert data["skills_raw"] == ["élaboration de menus"]


def test_build_update_data_drops_plain_skills_not_in_the_posting():
    result = {"skills_raw": ["élaboration de menus", "catering"]}
    data = _build_update_data("all", result, job={"description": COOK})
    assert data["skills_raw"] == ["élaboration de menus"]


def test_v12_variant_is_selectable(monkeypatch):
    monkeypatch.setenv("SKILLS_RAW_PROMPT_VARIANT", "v12")
    assert get_skills_raw_prompt_variant() == "v12"
    assert '"quote"' in get_skills_raw_extraction_rules()


def test_parser_keeps_quoted_skills_for_the_later_check():
    import json

    from llm.unified_provider import UnifiedJobProcessor

    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)  # no providers needed
    response = json.dumps(
        [
            {
                "index": 1,
                "skills_raw": [{"skill": "CRM", "quote": "CRM"}, " grant writing ", ""],
            }
        ]
    )
    parsed = processor._parse_unified_response(response, 1)
    assert parsed["results"][0]["skills_raw"] == [
        {"skill": "CRM", "quote": "CRM"},
        "grant writing",
    ]


def test_translation_keeps_a_skill_written_in_the_other_language():
    posting = (
        "Le cuisinier assure l'entreposage des aliments et la propreté de la cuisine."
    )
    translations = {"food storage": ["entreposage des aliments"]}
    assert grounded_skills(["food storage"], posting) == []
    assert grounded_skills(
        ["food storage"], posting, alternatives=lambda s: translations.get(s, [])
    ) == ["food storage"]


def test_translation_does_not_rescue_a_skill_whose_translation_is_absent():
    posting = "Le cuisinier prépare les repas du midi."
    translations = {"crisis management": ["gestion de crise"]}
    assert (
        grounded_skills(
            ["crisis management"],
            posting,
            alternatives=lambda s: translations.get(s, []),
        )
        == []
    )


def test_translation_must_be_in_the_text_in_full():
    posting = "Services sociaux, 35 heures par semaine."
    translations = {"psychosocial intervention": ["psycho-social support"]}
    assert (
        grounded_skills(
            ["psychosocial intervention"],
            posting,
            alternatives=lambda s: translations.get(s, []),
        )
        == []
    )
