from scripts.membership_review import build_review, membership_state, read_verdicts


def test_membership_state_reads_the_stored_flags():
    details = {"flags": ["description via=extracted", "membership=open",
                         "membership_source=https://example.org/join"]}
    assert membership_state(details) == ("open", "https://example.org/join")
    assert membership_state({"flags": []}) == ("not checked", None)
    assert membership_state(None) == ("not checked", None)


def _row(i, state, name="Shoresh"):
    return {"id": i, "name": name, "website": "https://shoresh.ca", "governance_subtype": "GOV_4_1_MEMBER_NPO",
            "is_sse": True, "state": state, "source": None}


def test_review_lists_closed_and_unconfirmed_and_keeps_verdicts(tmp_path):
    rows = [_row(775, "unconfirmed"), _row(9, "closed", "Board Club"), _row(1, "not checked", "Later Org")]
    first = build_review(rows, {})
    assert "### Shoresh (id 775)" in first and "### Board Club (id 9)" in first
    assert "Later Org" not in first  # not checked: in all.csv only
    assert first.index("Board Club") < first.index("Shoresh")  # contradictions first

    path = tmp_path / "review.md"
    path.write_text(first.replace("- ?: membership", "- unsure: membership: no AGM notice found", 1)
                    .replace("- ?: membership", "- open: membership: https://shoresh.ca/join", 1))
    verdicts = read_verdicts(path)
    assert verdicts == {9: ("unsure", "no AGM notice found"), 775: ("open", "https://shoresh.ca/join")}
    assert "- open: membership: https://shoresh.ca/join" in build_review(rows, verdicts)


def test_verdicts_survive_when_an_employer_leaves_the_list(tmp_path):
    from scripts.membership_review import load_verdicts, save_verdicts

    review, archive = tmp_path / "review.md", tmp_path / "verdicts.json"
    review.write_text(build_review([_row(775, "unconfirmed")], {})
                      .replace("- ?: membership", "- unsure: membership: no AGM notice"))
    save_verdicts(archive, load_verdicts(review, archive))
    # 775 is confirmed open and drops off the list; its verdict stays archived.
    review.write_text(build_review([_row(9, "unconfirmed", "Other")], load_verdicts(review, archive)))
    assert load_verdicts(review, archive)[775] == ("unsure", "no AGM notice")


def test_setting_a_verdict_back_to_unset_clears_it(tmp_path):
    from scripts.membership_review import load_verdicts, save_verdicts

    review, archive = tmp_path / "review.md", tmp_path / "verdicts.json"
    review.write_text(build_review([_row(775, "unconfirmed")], {}).replace("- ?: membership", "- open: membership"))
    save_verdicts(archive, load_verdicts(review, archive))
    review.write_text(build_review([_row(775, "unconfirmed")], {}))  # set back to "?" by hand
    assert 775 not in load_verdicts(review, archive)
