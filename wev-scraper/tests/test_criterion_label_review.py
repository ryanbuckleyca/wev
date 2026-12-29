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
