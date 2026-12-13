"""The parked-organization review says what happened to each choice, right away."""

from unittest.mock import patch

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
                    # UniFirst's status check, then Artelia before and after.
                    reload=[UNIFIRST, ARTELIA, {**COMPLETE, "id": 2, "name": "Artelia"}])

    assert lines[0].startswith("Could not finish UniFirst Canada")
    assert "It stays listed." in lines[0]
    assert lines[1].startswith("Filled in Artelia.")


def test_a_failed_place_correction_says_whether_it_is_still_listed():
    with (
        patch.object(cu, "_correct_parked_place", side_effect=RuntimeError("no provider")),
        patch.object(cu, "_listing_status",
                     return_value="It goes back to the normal assessment queue."),
    ):
        lines = _review([{**UNIFIRST, "_corrected_place": ("Montreal", "QC")}],
                        ["correct"], reload=[])

    assert lines[0] == ("Could not finish UniFirst Canada (no provider). "
                        "It goes back to the normal assessment queue. The review goes on.")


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

    # get_supabase_settings() raises when no credentials are set (e.g. in CI);
    # patch.dict also undoes the production env the import loads.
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
