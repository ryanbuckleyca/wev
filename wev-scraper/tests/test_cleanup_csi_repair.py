from scripts.cleanup_csi_repair import (
    NOTE_KEY,
    employer_note,
    merge_plan,
    unlisted_jobs,
    with_note,
)

REPORT = """# CSI employers

## To re-link (the card names a different employer)

- Executive Assistant (020b85e7-08c5-48a2-bcf3-132488ca7c0c)
  - stored: Evergreen (#71)

## Not on the board any more (check by hand)

"named" says whether the stored employer appears anywhere in the posting text.

- Officer, Stewardship & Donor Engagement (0bf8388b-f5ae-4939-97fd-508a7f9f73a7): Neighbours Allied (NABORS) (#133), NOT named
  - https://socialinnovation.org/job_auto/officer-stewardship-donor-engagement
- Lead, Marketing (128fe18d-feb6-4bcc-8d59-517c93865aa7): Venture for Canada (#528), named
  - https://socialinnovation.org/job_auto/lead-marketing
- Advisor (12dfc064-1b1d-4c44-9a4f-37ef2a1e5773): Employer (#42), card has no employer
"""


def test_only_the_jobs_no_longer_on_the_board_are_read():
    assert unlisted_jobs(REPORT) == [
        {
            "id": "0bf8388b-f5ae-4939-97fd-508a7f9f73a7",
            "organization_id": 133,
            "named": False,
            "card_has_no_employer": False,
        },
        {
            "id": "128fe18d-feb6-4bcc-8d59-517c93865aa7",
            "organization_id": 528,
            "named": True,
            "card_has_no_employer": False,
        },
        {
            "id": "12dfc064-1b1d-4c44-9a4f-37ef2a1e5773",
            "organization_id": 42,
            "named": False,
            "card_has_no_employer": True,
        },
    ]
    assert unlisted_jobs("# CSI employers\n") == []


def test_the_note_is_added_and_nothing_else_in_extra_is_lost():
    note = employer_note(False, "2026-12-16")
    assert note["status"] == "unconfirmed" and note["checked"] == "2026-12-16"
    assert employer_note(True, "2026-12-16")["status"] == "likely"
    no_employer_note = employer_note(False, "2026-12-16", card_has_no_employer=True)
    assert no_employer_note["source"] == "csi card has no employer"
    assert "card is on the board but has no employer" in no_employer_note["reason"]
    extra = {"source_dump": {"a": 1}, "attachments": ["x.pdf"]}
    assert with_note(extra, note) == {**extra, NOTE_KEY: note}
    assert extra == {"source_dump": {"a": 1}, "attachments": ["x.pdf"]}  # not changed in place
    assert with_note(None, note) == {NOTE_KEY: note}


def test_merges_skip_rows_already_gone():
    orgs = {
        133: {"id": 133, "name": "NABORS", "website": "nabors.ca"},
        3449: {"id": 3449, "name": "NABORS (supports)", "website": None},
        739: {"id": 739, "name": "Tapestry", "website": None},
    }
    # 1939 is gone, so NABORS merges 3449 only; Tapestry's duplicate is gone, so no merge.
    assert merge_plan(orgs) == [(133, [3449])]
