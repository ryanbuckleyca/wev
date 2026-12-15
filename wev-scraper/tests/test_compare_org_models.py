"""compare_org_models: where each text came from, and rebuilt review files."""

from scripts.compare_org_models import _org_file, _provenance

_FLAGS = ["description via=extracted", "description_source=https://x.ca/a-propos",
          "description_translated=en", "mission via=extracted", "mission_source=search"]


def _answer(**texts):
    base = {"is_sse": True, "sse_rating": "strong_yes", "governance_subtype": "GOV_4_1_MEMBER_NPO",
            "sector_id": "s", "language": "fr", "website": "https://x.ca", "values_raw": [], "values_list": [],
            "description_en": "X helps families.", "description_fr": "X aide les familles.",
            "mission_statement_en": None, "mission_statement_fr": "Aider les familles.", "text_flags": _FLAGS}
    return {**base, **texts}


def test_each_text_says_whether_it_was_found_or_translated():
    a = _answer()
    assert _provenance("description_fr", a) == "found on https://x.ca/a-propos"
    assert _provenance("description_en", a) == "translated by the model"
    assert _provenance("mission_statement_fr", a) == "found in the search results"
    assert _provenance("mission_statement_en", a) is None  # no text
    assert _provenance("description_fr", {"description_fr": "Old."}) is None  # not recorded then


def _rec(**flash_texts):
    return {"id": 1, "name": "X", "date": "2026-12-14", "human": {},
            "flash": _answer(**flash_texts), "lite": _answer(), "stored": _answer(text_flags=[])}


def test_a_rebuilt_file_keeps_verdicts_on_unchanged_answers_and_the_notes(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.compare_org_models.ORG_DIR", tmp_path)
    prev = _rec(description_fr="Ancien texte.")
    _org_file(prev, {})
    path = tmp_path / "1.md"
    old = (path.read_text().replace("- ?: social economy", "- both: social economy")
           .replace("- ?: description (fr)", "- neither: description (fr)").replace("reviewed: no", "reviewed: yes")
           + "\n## Notes\n\n- my note\n")
    path.write_text(old)

    _org_file(_rec(), {}, prev)
    text = path.read_text()
    assert "- both: social economy (same answer)" in text
    assert "- ?: description (fr)" in text  # flash's answer changed
    assert "reviewed: no" in text
    assert "- my note" in text
    assert "back to ?: description (fr)." in text
    assert "_found on https://x.ca/a-propos_" in text
    assert "### mission (fr)" in text


def test_a_rebuild_keeps_your_should_be_corrections_in_their_sections():
    from scripts.compare_org_models import _corrections, _with_corrections

    old = ("### SSE rating\n\n- flash: strong_yes\n- should be weak_yes, membership unconfirmed\n\n"
           "### description (en)\n\nflash:\n> x\n> should be: \"Line one.\nLine two.\" (source: https://x.ca)\n\n"
           "### language\n\n- flash: en\n")
    new = "### SSE rating\n\n- flash: weak_yes\n\n### description (en)\n\nflash:\n> y\n\n### language\n\n- flash: en\n"
    got = _with_corrections(new, _corrections(old))
    assert "- flash: weak_yes\n\n- should be weak_yes, membership unconfirmed\n\n### description (en)" in got
    assert '> should be: "Line one.\nLine two." (source: https://x.ca)\n\n### language' in got
    assert got.count("should be") == 2


def test_a_mission_from_a_mandate_says_so():
    from scripts.compare_org_models import _provenance

    answer = {"mission_statement_en": "To monitor birds.",
              "text_flags": ["mission via=extracted", "mission_source=https://x.ca/about", "mission_from=mandate"]}
    assert _provenance("mission_statement_en", answer) == "found on https://x.ca/about (its mandate: no mission published)"


def test_a_synonym_is_shown_as_the_employer_wrote_it():
    from scripts.compare_org_models import _described, _provenance

    assert _described("values_raw", {"values_raw": "Respect", "values_described_as": "what we stand for"}) == \
        ' (described as "what we stand for")'
    assert _described("values_raw", {"values_raw": "Respect", "values_described_as": None}) == ""
    answer = {"mission_statement_en": "x", "text_flags": ["mission_source=https://x.ca", "mission_described_as=north star"]}
    assert _provenance("mission_statement_en", answer) == 'found on https://x.ca (described as "north star")'



def test_without_its_heading_a_mission_shows_the_employers_term():
    from scripts.compare_org_models import _provenance

    answer = {"mission_statement_fr": "x", "text_flags": ["mission_source=https://x.ca", "mission_described_as=raison d’être"]}
    assert _provenance("mission_statement_fr", answer) == 'found on https://x.ca (described as "raison d’être")'


def test_a_correction_survives_when_the_models_start_or_stop_agreeing():
    from scripts.compare_org_models import _corrections, _with_corrections

    old = "### SSE rating  ≠\n\n- flash: strong_yes\n- flash-lite: weak_yes\n- should be weak_yes\n"
    new = "### SSE rating\n\n- flash: weak_yes\n- flash-lite: weak_yes\n"
    assert "- should be weak_yes" in _with_corrections(new, _corrections(old))
    back = _with_corrections(old.replace("- should be weak_yes\n", ""), _corrections(new + "- should be x\n"))
    assert "- should be x" in back


def test_a_correction_under_one_answer_stops_at_the_next_answer():
    from scripts.compare_org_models import _corrections

    old = ("### description (en)\n\nflash:\n\n> old flash\n\n> should be: Right text.\n\n"
           "flash-lite:\n\n> old lite\n\nstored now:\n\n> old stored\n")
    assert _corrections(old) == {"### description (en)": ["> should be: Right text."]}
