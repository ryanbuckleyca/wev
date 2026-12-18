"""check_employers: where each text came from, and rebuilt review files."""

from scripts.check_employers import _org_file, _provenance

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


def _rec(**texts):
    return {"id": 1, "name": "X inc.", "date": "2026-12-16", "human": {"is_sse": "ok"},
            "answer": {**_answer(**texts), "name": "X"}, "stored": _answer(text_flags=[])}


def test_a_rebuilt_file_keeps_verdicts_on_unchanged_answers_and_the_notes(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.check_employers.ORG_DIR", tmp_path)
    prev = _rec(description_fr="Ancien texte.")
    _org_file(prev, {})
    assert (tmp_path / "1-todo_1.md").exists()  # a new file starts as 1-todo_
    path = tmp_path / "3-done_1.md"  # as checks/tools/status.py renames it once reviewed
    (tmp_path / "1-todo_1.md").rename(path)
    old = (path.read_text().replace("- ?: social economy", "- ok: social economy")
           .replace("- ?: description (fr)", "- wrong: description (fr)").replace("reviewed: no", "reviewed: yes")
           + "\n## Notes\n\n- my note\n")
    path.write_text(old)

    _org_file(_rec(), {}, prev)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["3-done_1.md"]  # rebuilt in place
    text = path.read_text()
    assert "- ok: social economy (unchanged)" in text
    assert "- ?: description (fr)" in text  # the answer changed
    assert "### description (fr)  ≠" in text
    assert "reviewed: no" in text
    assert "- my note" in text
    assert "back to ?: description (fr)." in text
    assert "_found on https://x.ca/a-propos_" in text
    assert "(you marked it `ok`)" in text


def test_the_name_shows_what_the_model_would_call_it():
    from scripts.check_employers import _org_text, _summary

    text = _org_text(_rec(), {}, None)
    assert "### name\n\n- new answer: X\n- stored now: X inc." in text
    assert "| X inc. | X |" in _summary([_rec()])


def test_the_proposed_name_is_captured_from_the_assessment(monkeypatch):
    import scripts.check_employers as ce
    import utils.organization_assessment as oa

    monkeypatch.setattr(oa, "keep_stored_membership", lambda result, org: result)
    ce._capture_names()

    class Assessor:
        provider = type("P", (), {"current_model": "flash"})()

        def assess_and_build_update(self, org):
            oa.keep_stored_membership({"canonical_name": "Foo"}, org)
            return {"is_sse": True}

    answer, error = ce._assess(Assessor(), {"name": "Foo Inc."})
    assert error == "" and answer["name"] == "Foo" and answer["model"] == "flash"


def test_a_correction_stops_before_the_source_line():
    from scripts.check_employers import _corrections

    old = ("### mission (en)\n\nnew answer:\n\n> old\n\nshould be: Right.\n\n"
           "_found on https://x.ca_\n\nstored now:\n\n> s\n")
    assert _corrections(old) == {"### mission (en)": ["should be: Right."]}


def test_a_rebuild_keeps_your_should_be_corrections_in_their_sections():
    from scripts.check_employers import _corrections, _with_corrections

    old = ("### SSE rating\n\n- flash: strong_yes\n- should be weak_yes, membership unconfirmed\n\n"
           "### description (en)\n\nflash:\n> x\n> should be: \"Line one.\nLine two.\" (source: https://x.ca)\n\n"
           "### language\n\n- flash: en\n")
    new = "### SSE rating\n\n- flash: weak_yes\n\n### description (en)\n\nflash:\n> y\n\n### language\n\n- flash: en\n"
    got = _with_corrections(new, _corrections(old))
    assert "- flash: weak_yes\n\n- should be weak_yes, membership unconfirmed\n\n### description (en)" in got
    assert '> should be: "Line one.\nLine two." (source: https://x.ca)\n\n### language' in got
    assert got.count("should be") == 2


def test_a_mission_from_a_mandate_says_so():
    from scripts.check_employers import _provenance

    answer = {"mission_statement_en": "To monitor birds.",
              "text_flags": ["mission via=extracted", "mission_source=https://x.ca/about", "mission_from=mandate"]}
    assert _provenance("mission_statement_en", answer) == "found on https://x.ca/about (its mandate: no mission published)"


def test_a_synonym_is_shown_as_the_employer_wrote_it():
    from scripts.check_employers import _described, _provenance

    assert _described("values_raw", {"values_raw": "Respect", "values_described_as": "what we stand for"}) == \
        ' (described as "what we stand for")'
    assert _described("values_raw", {"values_raw": "Respect", "values_described_as": None}) == ""
    answer = {"mission_statement_en": "x", "text_flags": ["mission_source=https://x.ca", "mission_described_as=north star"]}
    assert _provenance("mission_statement_en", answer) == 'found on https://x.ca (described as "north star")'



def test_without_its_heading_a_mission_shows_the_employers_term():
    from scripts.check_employers import _provenance

    answer = {"mission_statement_fr": "x", "text_flags": ["mission_source=https://x.ca", "mission_described_as=raison d’être"]}
    assert _provenance("mission_statement_fr", answer) == 'found on https://x.ca (described as "raison d’être")'


def test_a_correction_survives_when_the_answer_changes():
    from scripts.check_employers import _corrections, _with_corrections

    old = "### SSE rating  ≠\n\n- new answer: strong_yes\n- stored now: weak_yes\n- should be weak_yes\n"
    new = "### SSE rating\n\n- new answer: weak_yes\n- stored now: weak_yes\n"
    assert "- should be weak_yes" in _with_corrections(new, _corrections(old))


def test_a_correction_under_one_answer_stops_at_the_next_answer():
    from scripts.check_employers import _corrections

    old = ("### description (en)\n\nnew answer:\n\n> old answer\n\n> should be: Right text.\n\n"
           "stored now:\n\n> old stored\n")
    assert _corrections(old) == {"### description (en)": ["> should be: Right text."]}


def test_named_employers_resume_with_again_and_are_forced_without():
    from scripts.check_employers import _named_to_check

    done = {10, 36}
    assert _named_to_check([10, 36, 423], done, "2026-12-16") == [423]
    assert _named_to_check([10, 36, 423], done, None) == [10, 36, 423]


def test_scores_read_prefixed_employer_files(tmp_path, monkeypatch):
    from scripts.check_employers import _read_verdicts
    monkeypatch.setattr("scripts.check_employers.ORG_DIR", tmp_path)
    import review_files

    review_files.write_block(tmp_path / "3-done_1.md", "check", "# X\n\nid: 1\nreviewed: yes\n\n## Your verdicts\n\n- ok: sector\n")
    review_files.write_block(tmp_path / "1-todo_2.md", "check", "# Y\n\nid: 2\nreviewed: no\n")
    review_files.write_block(tmp_path / "3-done_3.md", "membership", "# Z\n\nid: 3\nreviewed: yes\n")  # not this check
    verdicts = _read_verdicts()
    assert list(verdicts) == [1] and "ok" in verdicts[1].values()
