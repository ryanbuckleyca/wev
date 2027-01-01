"""The parked-organization review says what happened to each choice, right away."""

from unittest.mock import MagicMock, patch

import pytest

import utils.catch_up as cu
from utils.catch_up import OrgPassResult

UNIFIRST = {"id": 1, "name": "UniFirst Canada", "assessment_skip_reason": "exception",
            "sector_id": None, "governance_subtype": "EXCLUDED_NON_SSE",
            "description_en": "x", "description_fr": "x", "language": "en"}
ARTELIA = {**UNIFIRST, "id": 2, "name": "Artelia"}
COMPLETE = {**UNIFIRST, "sector_id": "business-professional-services",
            "assessment_skip_reason": None}


def _review(rows, actions, *, reload, assess=None, set_reason=None):
    with (
        patch.object(cu, "_load_parked_org_rows", return_value=rows),
        patch.object(cu, "_prompt_parked_org", side_effect=actions),
        patch.object(cu, "_set_parked_reason", side_effect=set_reason or (lambda *_a: True)),
        patch.object(cu, "_reload_org", side_effect=reload),
        patch.object(cu, "process_unprocessed_organizations",
                     side_effect=assess or (lambda *_a, **_k: OrgPassResult(1, 0, 0))),
    ):
        return cu.review_parked_organizations(interactive=True)


def test_retry_result_is_printed_with_what_was_added(capsys):
    lines = _review([UNIFIRST], ["retry"], reload=[UNIFIRST, COMPLETE])

    out = capsys.readouterr().out
    assert "→ Filled in UniFirst Canada. Added:" in out
    assert "sector → business-professional-services" in out
    assert lines[0].endswith("It is off the list.")


def test_added_values_show_each_new_value_shortened():
    row = {**COMPLETE, "description_en": "word " * 40}
    text = cu._added_values(["sector", "English description"], row)

    assert "sector → business-professional-services" in text
    line = next(x for x in text.splitlines() if "English description" in x)
    assert line.strip().endswith("…") and len(line.strip()) < 120


def test_a_name_ending_in_a_period_is_not_doubled():
    named = {**UNIFIRST, "name": "Net2Source Inc."}
    lines = _review([named], ["retry"], reload=[named, {**COMPLETE, "name": "Net2Source Inc."}])

    assert lines[0].startswith("Filled in Net2Source Inc. Added:")


def test_retry_that_falls_short_says_what_is_still_missing(capsys):
    _review([UNIFIRST], ["retry"], reload=[UNIFIRST, UNIFIRST],
            assess=lambda *_a, **_k: OrgPassResult(0, 0, 1, ("llm_error",)))

    out = capsys.readouterr().out
    assert "Still missing: sector." in out
    assert "It stays listed." in out


def test_an_error_on_one_org_does_not_end_the_review(capsys):
    # The production failure: the write that clears the flag lost its connection.
    def set_reason(row, _reason):
        if row["id"] == UNIFIRST["id"]:
            raise OSError("[SSL: UNEXPECTED_EOF_WHILE_READING]")
        return True

    lines = _review([UNIFIRST, ARTELIA], ["retry", "retry"], set_reason=set_reason,
                    reload=[ARTELIA, {**COMPLETE, "id": 2, "name": "Artelia"}])

    assert lines[0].startswith("Could not finish UniFirst Canada")
    assert lines[1].startswith("Filled in Artelia.")


def test_a_retry_that_raises_puts_the_org_back_on_the_list():
    parked = []
    with patch.object(cu, "_park_org", side_effect=lambda org, reason: parked.append(reason)):
        lines = _review([UNIFIRST], ["retry"],
                        reload=[UNIFIRST, UNIFIRST],
                        assess=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("no provider")))

    assert parked == ["exception"]
    assert lines[0] == "Tried UniFirst Canada again, but it failed (no provider). It stays listed."


def test_a_failed_retry_that_was_not_parked_again_says_so():
    lines = _review([UNIFIRST], ["retry"],
                    reload=[UNIFIRST, {**UNIFIRST, "assessment_skip_reason": None}],
                    assess=lambda *_a, **_k: OrgPassResult(0, 0, 1, ("llm_error",)))

    assert lines[0].endswith("It goes back to the normal assessment queue.")


def test_summary_listing_keeps_the_checklist_to_its_old_reasons():
    with (
        patch.object(cu, "_load_parked_org_rows", return_value=[UNIFIRST]),
        patch.object(cu, "source_jobs_for_org", return_value=[]),
    ):
        text = "\n".join(cu.review_parked_organizations(interactive=False))

    assert "UniFirst Canada" in text
    assert "Missing for a complete profile" not in text


def test_crashed_orgs_show_what_is_missing(capsys):
    with patch.object(cu, "_print_parked_postings"), patch("builtins.input", return_value=""):
        cu._prompt_parked_org(UNIFIRST)

    out = capsys.readouterr().out
    assert "Missing for a complete profile:" in out
    assert "- sector" in out


def test_review_only_does_not_claim_nothing_is_waiting_after_an_error():
    import os

    # The script targets production when imported; keep that out of later tests.
    with patch.dict(os.environ, {"SUPABASE_URL": "https://db.test.invalid",
                                 "SUPABASE_SECRET_KEY": "test"}):
        from scripts import process_unprocessed as pu

    logged = []
    with (
        patch.object(pu, "maintain_organization_duplicates", return_value=[]),
        patch.object(pu, "review_parked_organizations", side_effect=OSError("EOF")),
        patch.object(pu, "_log", side_effect=logged.append),
    ):
        pu._run_manual_review()

    assert not any("nothing waiting" in line for line in logged)
    assert any("run the review again" in line for line in logged)


def test_non_sse_and_ignored_organizations_are_not_listed():
    sse_parked = {**UNIFIRST, "id": 3, "name": "Co-op", "governance_subtype": "GOV_4"}
    unassessed = {**UNIFIRST, "id": 4, "name": "New employer", "governance_subtype": None}
    rows = [
        UNIFIRST,  # assessed as not social economy: catch-up spends no assessments on it
        {**sse_parked, "id": 5, "assessment_skip_reason": "ignored"},
        sse_parked,
        unassessed,
    ]
    assert [r["id"] for r in cu._listed_parked_rows(rows)] == [3, 4]


BUSY = {**UNIFIRST, "id": 3, "name": "Canadian Natural", "assessment_skip_reason": "llm_error"}


def test_service_failures_are_retried_without_asking(capsys):
    # Parked because the AI service failed: assessed again by itself, and once
    # filled it is off the list, so nobody is asked about it.
    with (
        patch.object(cu, "_load_parked_org_rows", side_effect=[[BUSY], []]),
        patch.object(cu, "_prompt_parked_org") as prompt,
        patch.object(cu, "_set_parked_reason", return_value=True),
        patch.object(cu, "_reload_org", side_effect=[BUSY, {**COMPLETE, "name": "Canadian Natural"}]),
        patch.object(cu, "process_unprocessed_organizations",
                     return_value=OrgPassResult(1, 0, 0)),
    ):
        lines = cu.review_parked_organizations(interactive=True)

    prompt.assert_not_called()
    assert lines == [lines[0]] and lines[0].startswith("Filled in Canadian Natural.")
    assert "again by themselves" in capsys.readouterr().out


def test_a_service_failure_that_fails_again_is_asked_about_once():
    # One try per run: still parked afterwards, it is listed for a person
    # (with what is missing) and not retried again by itself.
    with (
        patch.object(cu, "_load_parked_org_rows", side_effect=[[BUSY, ARTELIA], [BUSY, ARTELIA]]),
        patch.object(cu, "_prompt_parked_org", side_effect=["later", "later"]) as prompt,
        patch.object(cu, "_set_parked_reason", return_value=True),
        patch.object(cu, "_reload_org", side_effect=[BUSY, BUSY]),
        patch.object(cu, "process_unprocessed_organizations",
                     return_value=OrgPassResult(0, 0, 1, ("llm_error",))) as assess,
    ):
        lines = cu.review_parked_organizations(interactive=True)

    assert assess.call_count == 1  # Artelia ("exception") is not retried by itself
    assert prompt.call_count == 2
    assert lines[0].startswith("Tried Canadian Natural again.")
    assert "Left Artelia for the next scrape." in lines


def test_service_failures_are_retried_when_no_terminal_is_attached_too():
    with (
        patch.object(cu, "_load_parked_org_rows", side_effect=[[BUSY], []]),
        patch.object(cu, "_set_parked_reason", return_value=True),
        patch.object(cu, "_reload_org", side_effect=[BUSY, {**COMPLETE, "name": "Canadian Natural"}]),
        patch.object(cu, "process_unprocessed_organizations",
                     return_value=OrgPassResult(1, 0, 0)),
    ):
        lines = cu.review_parked_organizations(interactive=False)

    assert len(lines) == 1 and lines[0].startswith("Filled in Canadian Natural.")



def test_retrying_stops_while_the_service_is_still_down():
    # The first retry fails the same way: the second is not tried, and both
    # are left for the person.
    busy2 = {**BUSY, "id": 4, "name": "Blue Chip MRC"}
    with (
        patch.object(cu, "_load_parked_org_rows", side_effect=[[BUSY, busy2], [BUSY, busy2]]),
        patch.object(cu, "_prompt_parked_org", side_effect=["later", "later"]) as prompt,
        patch.object(cu, "_set_parked_reason", return_value=True),
        # Enough reads for both retries, so only the stop can keep it to one.
        patch.object(cu, "_reload_org", side_effect=lambda oid: {**BUSY, "id": oid}),
        patch.object(cu, "process_unprocessed_organizations",
                     return_value=OrgPassResult(0, 0, 1, ("llm_error",))) as assess,
    ):
        lines = cu.review_parked_organizations(interactive=True)

    assert assess.call_count == 1
    assert not any(line.startswith("Could not retry") for line in lines)
    assert prompt.call_count == 2


def test_retrying_by_itself_is_capped_at_one_batch(monkeypatch):
    monkeypatch.setenv("CATCH_UP_ORG_LIMIT", "1")
    busy2 = {**BUSY, "id": 4, "name": "Blue Chip MRC"}
    with (
        patch.object(cu, "_load_parked_org_rows", side_effect=[[BUSY, busy2], [busy2]]),
        patch.object(cu, "_prompt_parked_org", side_effect=["later"]),
        patch.object(cu, "_set_parked_reason", return_value=True),
        patch.object(cu, "_reload_org", side_effect=[BUSY, {**COMPLETE, "name": "Canadian Natural"}]),
        patch.object(cu, "process_unprocessed_organizations",
                     return_value=OrgPassResult(1, 0, 0)) as assess,
    ):
        lines = cu.review_parked_organizations(interactive=True)

    assert assess.call_count == 1
    assert lines[0].startswith("Filled in Canadian Natural.")
    assert "Left Blue Chip MRC for the next scrape." in lines


def test_service_failures_are_not_retried_when_told_to_leave_orgs_alone():
    with (
        patch.object(cu, "_load_parked_org_rows", return_value=[BUSY]),
        patch.object(cu, "source_jobs_for_org", return_value=[]),
        patch.object(cu, "process_unprocessed_organizations") as assess,
    ):
        lines = cu.review_parked_organizations(interactive=False, retry_failures=False)

    assess.assert_not_called()
    assert any("Canadian Natural" in line for line in lines)


@pytest.mark.parametrize("skip_orgs, retried", [(True, False), (False, True)])
def test_catch_up_with_skip_orgs_does_not_retry_parked_orgs(monkeypatch, skip_orgs, retried):
    monkeypatch.delenv("SCRAPER_SHOULD_CATCH_UP", raising=False)
    with (
        patch.object(cu, "find_unprocessed_organizations", return_value=[]),
        patch.object(cu, "maintain_organization_duplicates", return_value=[]),
        patch.object(cu, "review_parked_organizations", return_value=[]) as review,
        patch.object(cu, "restore_gated_jobs", return_value=0),
        patch.object(cu, "find_unprocessed_jobs", return_value=[]),
    ):
        cu.catch_up_unprocessed(skip_orgs=skip_orgs)

    assert review.call_args.kwargs["retry_failures"] is retried


def test_parked_rows_include_the_assessment_details():
    """sse_details says when an org was checked and publishes no description."""
    db = MagicMock()
    query = db.table.return_value.select.return_value
    query.not_.is_.return_value.order.return_value.execute.return_value = MagicMock(data=[])
    with patch.object(cu, "supabase", db):
        cu._load_parked_org_rows()

    assert "sse_details" in db.table.return_value.select.call_args.args[0]


def test_org_checked_without_a_description_is_not_listed_as_missing_one():
    checked = {**UNIFIRST, "description_en": None, "description_fr": None,
               "sse_details": {"flags": ["description via=absent"]}}
    assert "description_en" not in cu.find_missing_org_fields(checked)
