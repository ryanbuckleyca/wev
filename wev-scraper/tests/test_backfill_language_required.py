"""The language-only backfill: which words reach the model, and reading its answer."""

import scripts.backfill_language_required as backfill


def test_a_posting_that_names_no_language_sends_nothing():
    assert backfill.language_lines("Coordonner les bénévoles.\nGérer le budget.") == ""


def test_short_lines_are_kept_whole():
    text = "Gérer le budget.\nMaîtrise du français; anglais, un atout.\nAutres tâches."
    assert backfill.language_lines(text) == "Maîtrise du français; anglais, un atout."


def test_a_long_run_together_posting_keeps_the_words_around_each_language():
    filler = "Gérer des dossiers variés avec rigueur et autonomie. " * 20
    text = filler + "Excellente maîtrise du français écrit. " + filler
    lines = backfill.language_lines(text)
    assert "Excellente maîtrise du français écrit." in lines
    assert len(lines) <= 2 * backfill.WINDOW + len("français")
    assert lines in text  # still the posting's own words, so quotes can be checked


def test_answers_are_read_by_index_even_inside_code_fences():
    reply = '```json\n[{"index": 0, "language_required": [{"language": "fr"}]}, {"index": "x"}]\n```'
    assert backfill.parse_answer(reply) == {0: [{"language": "fr"}]}
    assert backfill.parse_answer("not json") == {}


def test_screening_and_consignes_are_not_languages():
    assert backfill.language_lines("Police screening required.\nSuivre les consignes.") == ""


def test_a_requirement_is_kept_even_after_many_passing_mentions():
    mention = "Our English classes and French workshops welcome newcomers. " * 30
    text = mention + "Bilingual in both official languages, preferred. " + mention
    assert "Bilingual in both official languages, preferred" in backfill.language_lines(text)


def test_every_language_the_checker_knows_is_noticed():
    assert backfill.language_lines("Chinese required.") == "Chinese required."
    assert backfill.language_lines("Maîtrise du vietnamien, un atout.") != ""


def test_every_language_name_the_checker_maps_is_noticed_by_the_backfill():
    from utils.posting_language import _LANGUAGE_NAMES

    generic = {"other", "another language", "multiple"}  # only meaningful with a language word
    for name in _LANGUAGE_NAMES:
        if name in generic or len(name) <= 3:  # bare codes (fra, eng, asl) are not posting words
            continue
        assert backfill.language_lines(f"{name.capitalize()} requis."), name
    assert backfill.language_lines("Español requerido.") == "Español requerido."
