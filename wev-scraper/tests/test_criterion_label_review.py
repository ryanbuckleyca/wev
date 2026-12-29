"""criterion_label_review: listing labels to confirm and keeping verdicts."""

from scripts import criterion_label_review as review


def _row(org_id, labels, name="Example Org"):
    return {
        "id": org_id,
        "name": name,
        "website": "https://example.org",
        "sse_rating": "weak_yes",
        "sse_details": {"flags": ["other", *(f"criterion_to_confirm={label}" for label in labels)]},
    }


def test_labels_to_confirm_reads_only_its_flags():
    details = {"flags": ["criterion_to_confirm=Participatory governance: not evident", "membership=open",
                         "criterion_to_confirm=", 3]}
    assert review.labels_to_confirm(details) == ["Participatory governance: not evident"]
    assert review.labels_to_confirm(None) == []


def test_verdicts_written_in_the_list_are_kept_on_rebuild(tmp_path):
    rows = [_row(7, ["Participatory governance: not evident", "Social good: supports families of missing children"])]
    listing, archive = tmp_path / "list.md", tmp_path / "verdicts.json"
    text = review.build_review(rows, {})
    assert text.count("- ?: ") == 2
    listing.write_text(
        text.replace("- ?: Social good", "- met: Social good").replace("- ?: Participatory", "- not met: Participatory"),
        encoding="utf-8",
    )
    verdicts = review.load_verdicts(listing, archive)
    assert verdicts == {
        "7|Social good: supports families of missing children": "met",
        "7|Participatory governance: not evident": "not met",
    }
    rebuilt = review.build_review(rows, verdicts)
    assert "- met: Social good: supports families of missing children" in rebuilt
    assert "- not met: Participatory governance: not evident" in rebuilt


def test_a_question_mark_clears_a_saved_verdict(tmp_path):
    listing, archive = tmp_path / "list.md", tmp_path / "verdicts.json"
    archive.write_text('{"7|Participatory governance: not evident": "met", "9|Other: x": "met"}', encoding="utf-8")
    listing.write_text(review.build_review([_row(7, ["Participatory governance: not evident"])], {}), encoding="utf-8")
    assert review.load_verdicts(listing, archive) == {"9|Other: x": "met"}


def test_a_repeated_or_untidy_label_keeps_its_verdict(tmp_path):
    rows = [_row(7, ["Participatory governance: not evident", "Participatory governance:  not evident ",
                     "Mission reinvestment:\nnot shown"])]
    assert review.labels_to_confirm(rows[0]["sse_details"]) == [
        "Participatory governance: not evident", "Mission reinvestment: not shown"]
    listing, archive = tmp_path / "list.md", tmp_path / "verdicts.json"
    listing.write_text(review.build_review(rows, {}).replace("- ?: Mission", "- met: Mission"), encoding="utf-8")
    verdicts = review.load_verdicts(listing, archive)
    assert "- met: Mission reinvestment: not shown" in review.build_review(rows, verdicts)


def test_a_met_verdict_adds_the_criterion_and_records_the_decision():
    details = {
        "must_haves_met": ["Clear purpose beyond profit"],
        "nice_to_haves_met": [],
        "flags": ["model:x", "criterion_to_confirm=Social good: supports families of missing children",
                  "criterion_to_confirm=Participatory governance: not evident",
                  "criterion_to_confirm=Mission reinvestment: unclear"],
    }
    verdicts = {
        "7|Social good: supports families of missing children": "met",
        "7|Participatory governance: not evident": "not met",
    }
    updated, changes = review.apply_verdicts(7, details, verdicts)
    assert updated["must_haves_met"] == [
        "Clear purpose beyond profit",
        "Organization's work contributes to social/community/environmental good",
    ]
    assert updated["nice_to_haves_met"] == []
    assert updated["flags"] == [
        "model:x",
        "criterion_to_confirm=Mission reinvestment: unclear",
        "criterion_confirmed=Social good: supports families of missing children",
        "criterion_not_met=Participatory governance: not evident",
    ]
    assert len(changes) == 2
    assert details["flags"][1].startswith("criterion_to_confirm=Social")  # input left alone


def test_a_nice_to_have_goes_to_its_own_list_once():
    details = {"nice_to_haves_met": ["participatory governance"],
               "flags": ["criterion_to_confirm=Unverified participatory governance"]}
    updated, _ = review.apply_verdicts(3, details, {"3|Unverified participatory governance": "met"})
    assert updated["nice_to_haves_met"] == ["participatory governance"]
    assert updated["flags"] == ["criterion_confirmed=Unverified participatory governance"]


def test_undecided_labels_change_nothing():
    details = {"flags": ["criterion_to_confirm=Participatory governance: not evident"]}
    assert review.apply_verdicts(3, details, {}) == (None, [])


def test_has_all_must_haves_after_a_confirmation():
    from utils.organization_assessment import has_all_must_haves

    assert has_all_must_haves([
        "Clear purpose beyond profit", "Impact described intentionally",
        "Organization's work contributes to social/community/environmental good",
    ])
    assert not has_all_must_haves(["Clear purpose beyond profit"])


def test_a_criterion_already_listed_in_other_words_is_not_added_again():
    details = {"nice_to_haves_met": ["Participatory governance - members vote"],
               "flags": ["criterion_to_confirm=Participatory governance: unclear"]}
    updated, _ = review.apply_verdicts(3, details, {"3|Participatory governance: unclear": "met"})
    assert updated["nice_to_haves_met"] == ["Participatory governance - members vote"]


def test_confirmed_names_are_written_properly():
    from utils.organization_assessment import confirmed_criterion

    assert confirmed_criterion("SSE governance model: not evident") == (
        "nice_to_haves_met", "Explicit SSE governance model in public materials")
    assert confirmed_criterion("Solidarity culture: unclear") == ("nice_to_haves_met", "Solidarity-driven culture")


def test_apply_all_rereads_writes_and_flags_a_rating_to_check(monkeypatch, capsys):
    from unittest.mock import MagicMock

    stale = {"must_haves_met": [], "flags": []}
    fresh = {
        "must_haves_met": ["Clear purpose beyond profit", "Impact described intentionally"],
        "flags": ["criterion_to_confirm=Social good: unclear", "membership=open"],
    }
    db = MagicMock()
    table = db.table.return_value
    table.select.return_value.eq.return_value.execute.return_value.data = [
        {"sse_details": fresh, "sse_rating": "no"}]
    monkeypatch.setattr("utils.db.get_supabase_client", lambda: db)
    rows = [{"id": 5, "name": "Example Org", "sse_rating": "weak_yes", "sse_details": stale}]
    review.apply_all(rows, {"5|Social good: unclear": "met"}, dry_run=False)
    written = table.update.call_args.args[0]["sse_details"]
    assert "membership=open" in written["flags"]  # the fresh row, not the stale one
    assert len(written["must_haves_met"]) == 3
    out = capsys.readouterr().out
    assert "rating to check" in out and "rated no" in out


def test_an_older_doubtful_entry_does_not_count_as_listed():
    details = {"nice_to_haves_met": ["Unverified participatory governance"],
               "flags": ["criterion_to_confirm=Participatory governance: unclear"]}
    updated, _ = review.apply_verdicts(3, details, {"3|Participatory governance: unclear": "met"})
    assert updated["nice_to_haves_met"][-1] == "Participatory governance"


def test_a_not_met_verdict_shows_a_clash_with_a_plain_met_entry():
    details = {"must_haves_met": ["Clear purpose beyond profit"],
               "flags": ["criterion_to_confirm=Clear purpose beyond profit: unclear"]}
    updated, changes = review.apply_verdicts(3, details, {"3|Clear purpose beyond profit: unclear": "not met"})
    assert updated["must_haves_met"] == ["Clear purpose beyond profit"]
    assert any("still listed as met" in c for c in changes)


def test_oddly_stored_lists_are_skipped_not_rewritten():
    details = {"must_haves_met": "Clear purpose beyond profit",
               "flags": ["criterion_to_confirm=Social good: unclear"]}
    updated, changes = review.apply_verdicts(3, details, {"3|Social good: unclear": "met"})
    assert updated is None and changes[0].startswith("skipped")


def test_a_dry_run_writes_nothing(monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    db = MagicMock()
    monkeypatch.setattr("utils.db.get_supabase_client", lambda: db)
    monkeypatch.setattr(review, "OUT", tmp_path / "out")
    monkeypatch.setattr(review, "ARCHIVE", tmp_path / "out" / "verdicts.json")
    monkeypatch.setattr(review, "REVIEW", tmp_path / "list.md")
    monkeypatch.setattr(review, "load_employers", lambda: [_row(7, ["Social good: unclear"])])
    monkeypatch.setattr("sys.argv", ["criterion_label_review", "--apply", "--dry-run"])
    assert review.main() == 0
    assert list(tmp_path.iterdir()) == []
    db.table.assert_not_called()
