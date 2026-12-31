"""Tests for the organization catch-up parking behaviour.

The point of parking: before assessment_skip_reason existed, an attempt that
failed wrote nothing, so the same incomplete orgs were re-assessed on every
scrape and burned LLM credits forever.
"""

from unittest.mock import MagicMock, call, patch

import pytest

from utils.catch_up import (
    SKIP_REASON_EXCEPTION,
    SKIP_REASON_INCOMPLETE_BACKLOG,
    SKIP_REASON_NO_NEW_FIELDS,
    SKIP_REASON_PARTIAL_FILL,
    OrgPassResult,
    filter_assessment_update_fields,
    find_missing_org_fields,
    find_unprocessed_organizations,
    org_batch_limit,
    persist_org_assessment_outcome,
    process_unprocessed_organizations,
    resolve_org_skip_reason,
)
from utils.organization_assessment import (
    SKIP_REASON_LOCATION_MISMATCH,
    AssessmentOutcome,
)


def _complete_org(**overrides):
    org = {
        "id": 1,
        "name": "Riverside Housing Co-op",
        "sector_id": "housing",
        "governance_subtype": "GOV_1_2_CONSUMER_COOP",
        "description_en": "Member-owned housing.",
        "description_fr": "Logement détenu par les membres.",
        "language": "en",
        "values_list": ["Community"],
        "assessment_skip_reason": None,
    }
    org.update(overrides)
    return org


# ---------------------------------------------------------------------------
# Completeness predicate
# ---------------------------------------------------------------------------


def test_complete_org_has_no_missing_fields():
    assert find_missing_org_fields(_complete_org()) == []


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"sector_id": None}, "sector_id"),
        ({"governance_subtype": None}, "governance_subtype"),
        ({"description_en": None, "description": None}, "description_en"),
        ({"description_fr": "   "}, "description_fr"),
        ({"language": "es"}, "language"),
        ({"language": None}, "language"),
    ],
)
def test_missing_field_is_reported(overrides, expected):
    assert expected in find_missing_org_fields(_complete_org(**overrides))


def test_blank_description_en_falls_back_to_legacy_description():
    org = _complete_org(description_en="", description="Legacy blurb.")
    assert "description_en" not in find_missing_org_fields(org)


# ---------------------------------------------------------------------------
# Eligibility: parked orgs cost nothing
# ---------------------------------------------------------------------------


def _patch_rows(rows):
    return patch("utils.catch_up.fetch_all_rows", return_value=rows)


def test_parked_orgs_are_excluded_from_the_queue():
    rows = [
        _complete_org(id=1, sector_id=None, assessment_skip_reason=None),
        _complete_org(id=2, sector_id=None, assessment_skip_reason="location_mismatch"),
        _complete_org(id=3, sector_id=None, assessment_skip_reason="ignored"),
        _complete_org(id=4, sector_id=None, assessment_skip_reason="incomplete_backlog"),
    ]
    with _patch_rows(rows):
        eligible = find_unprocessed_organizations()

    assert [org["id"] for org, _ in eligible] == [1]


def test_include_parked_returns_every_incomplete_org():
    rows = [
        _complete_org(id=1, sector_id=None, assessment_skip_reason=None),
        _complete_org(id=2, sector_id=None, assessment_skip_reason="llm_error"),
    ]
    with _patch_rows(rows):
        eligible = find_unprocessed_organizations(include_parked=True)

    assert [org["id"] for org, _ in eligible] == [1, 2]


def test_non_sse_orgs_stay_out_of_the_queue():
    rows = [
        _complete_org(id=1, sector_id=None),
        _complete_org(id=2, sector_id=None, governance_subtype="EXCLUDED_NON_SSE"),
        _complete_org(id=3, sector_id=None, governance_subtype="EXCLUDED_NON_SSE",
                      assessment_skip_reason="llm_error"),
        _complete_org(id=4, sector_id=None, governance_subtype=None),
    ]
    with _patch_rows(rows):
        eligible = find_unprocessed_organizations(include_parked=True)

    # Unassessed orgs (no governance yet) are still queued: they may be SSE.
    assert [org["id"] for org, _ in eligible] == [1, 4]


def test_complete_orgs_are_never_queued_even_when_unparked():
    with _patch_rows([_complete_org(id=1, assessment_skip_reason=None)]):
        assert find_unprocessed_organizations() == []


# ---------------------------------------------------------------------------
# Batch cap
# ---------------------------------------------------------------------------


def test_org_batch_limit_defaults_to_20(monkeypatch):
    monkeypatch.delenv("CATCH_UP_ORG_LIMIT", raising=False)
    assert org_batch_limit() == 20


def test_org_batch_limit_reads_env(monkeypatch):
    monkeypatch.setenv("CATCH_UP_ORG_LIMIT", "5")
    assert org_batch_limit() == 5


def test_org_batch_limit_zero_means_unlimited(monkeypatch):
    monkeypatch.setenv("CATCH_UP_ORG_LIMIT", "0")
    assert org_batch_limit() == 0


def test_org_batch_limit_falls_back_on_garbage(monkeypatch):
    monkeypatch.setenv("CATCH_UP_ORG_LIMIT", "not-a-number")
    assert org_batch_limit() == 20


def test_catch_up_caps_the_batch(monkeypatch):
    monkeypatch.setenv("CATCH_UP_ORG_LIMIT", "2")
    rows = [_complete_org(id=i, sector_id=None) for i in range(1, 6)]

    with _patch_rows(rows), patch(
        "utils.catch_up.process_unprocessed_organizations", return_value=OrgPassResult(2, 0, 0)
    ) as mock_process:
        from utils.catch_up import catch_up_unprocessed

        report = catch_up_unprocessed(skip_jobs=True)

    processed_batch = mock_process.call_args.args[0]
    assert len(processed_batch) == 2
    assert [org["id"] for org, _ in processed_batch] == [1, 2]
    assert report["orgs_total"] == 2


# ---------------------------------------------------------------------------
# Skip-reason resolution
# ---------------------------------------------------------------------------


def test_failed_assessment_keeps_the_assessor_reason():
    outcome = AssessmentOutcome(None, SKIP_REASON_LOCATION_MISMATCH)
    org = _complete_org(sector_id=None)
    assert resolve_org_skip_reason(org, outcome, {}) == SKIP_REASON_LOCATION_MISMATCH


def test_missing_reason_on_failure_falls_back_to_exception():
    assert (
        resolve_org_skip_reason(_complete_org(), AssessmentOutcome(None, None), {})
        == SKIP_REASON_EXCEPTION
    )


def test_result_with_no_usable_fields_parks_as_no_new_fields():
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    org = _complete_org(sector_id=None)
    assert resolve_org_skip_reason(org, outcome, {}) == SKIP_REASON_NO_NEW_FIELDS


def test_partially_filled_org_parks_as_partial_fill():
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    org = _complete_org(sector_id=None, governance_subtype=None)
    assert resolve_org_skip_reason(
        org, outcome, {"governance_subtype": "GOV_4_1_MEMBER_NPO"}
    ) == SKIP_REASON_PARTIAL_FILL


def test_completed_org_clears_the_reason():
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    org = _complete_org(sector_id=None)
    assert resolve_org_skip_reason(org, outcome, {"sector_id": "housing"}) is None


def test_resolution_does_not_depend_on_caller_merging_first():
    """The helper merges filtered over org itself, so call order cannot skew it."""
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    org = _complete_org(sector_id=None)
    filtered = {"sector_id": "housing"}

    before = resolve_org_skip_reason(org, outcome, filtered)
    org.update(filtered)
    after = resolve_org_skip_reason(org, outcome, filtered)

    assert before is after is None


def test_filter_assessment_update_fields_uses_field_aware_missing_predicate():
    org = _complete_org(language=None, values_list=[])
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        "language": "en",
        "values_list": ["Community"],
        "description_en": "Already had one.",
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    # values_list is only written with a published-values check (values_raw).
    assert filtered == {"language": "en"}


def test_values_group_written_when_checked_and_row_unchecked():
    org = _complete_org(values_list=["Help Society"], values_raw=None)
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        "values_raw": ["Integrity", "Respect"],
        "values_source_url": "https://x.org/about",
        "values": "Integrity; Respect",
        "values_list": [],
        "values_rated": None,
    }
    with patch("utils.organization_assessment._result_to_db_fields", return_value=db_fields):
        filtered = filter_assessment_update_fields(org, outcome)
    assert filtered["values_raw"] == ["Integrity", "Respect"]
    assert filtered["values_list"] == []  # inferred label cleared
    assert filtered["values_rated"] is None


def test_values_group_not_rewritten_when_row_already_checked():
    org = _complete_org(values_list=["Community"], values_raw=["Community Building"])
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {"values_raw": [], "values_list": [], "values_rated": None, "values": None}
    with patch("utils.organization_assessment._result_to_db_fields", return_value=db_fields):
        filtered = filter_assessment_update_fields(org, outcome)
    assert not set(filtered) & {"values_raw", "values_list", "values_rated", "values"}


def test_empty_values_list_is_not_a_missing_field():
    assert "values_list" not in find_missing_org_fields(_complete_org(values_list=[]))


def test_filter_co_writes_is_sse_when_filling_sse_rating_despite_default_false():
    """DB default is_sse=false must not block writing true with a yes rating."""
    org = _complete_org(
        language=None,
        values_list=[],
        is_sse=False,
        sse_rating=None,
        sse_details=None,
    )
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        "language": "en",
        "values_list": ["Community"],
        "sse_rating": "strong_yes",
        "is_sse": True,
        "sse_details": {"confidence": 0.95, "reasoning": "Registered nonprofit."},
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    assert filtered["sse_rating"] == "strong_yes"
    assert filtered["is_sse"] is True
    assert filtered["sse_details"]["confidence"] == 0.95


def test_filter_details_only_preserves_existing_rating_for_is_sse():
    """Filling sse_details must not flip is_sse against a preserved rating."""
    org = _complete_org(
        language=None,
        is_sse=False,
        sse_rating="no",
        sse_details=None,
    )
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        "language": "en",
        "sse_rating": "strong_yes",
        "is_sse": True,
        "sse_details": {"confidence": 0.9, "reasoning": "Would say yes if rewritten."},
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    assert "sse_rating" not in filtered
    assert filtered["sse_details"]["confidence"] == 0.9
    assert filtered["is_sse"] is False


def test_filter_co_writes_is_sse_false_when_rating_is_no():
    org = _complete_org(language=None, is_sse=True, sse_rating=None, sse_details=None)
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        "language": "en",
        "sse_rating": "no",
        "is_sse": False,
        "sse_details": {"confidence": 0.9, "reasoning": "For-profit consultancy."},
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    assert filtered["sse_rating"] == "no"
    assert filtered["is_sse"] is False


def test_filter_drops_governance_that_contradicts_preserved_sse_gate():
    """A reviewed SSE-yes org must not receive an EXCLUDED governance subtype.

    Catch-up queues it because governance_subtype is null, but the preserved SSE
    decision (is_sse True) wins over the model's not-SSE verdict. Governance is
    re-resolved against that gate: EXCLUDED_NON_SSE is not a valid SSE subtype, so
    the keys drop and the row stays incomplete for a later (correct) pass.
    """
    org = _complete_org(
        governance_subtype=None,
        is_sse=True,
        sse_rating="strong_yes",
        sse_details={"reviewed": True},
    )
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        # Model disagreed and called it non-SSE, so _result_to_db_fields produced
        # the excluded governance pair.
        "governance_subtype": "EXCLUDED_NON_SSE",
        "governance_category": "EXCLUDED",
        "governance_confidence": 0.4,
        "governance_reasoning": "Model thought it was a private firm.",
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    assert "governance_subtype" not in filtered
    assert "governance_category" not in filtered
    assert "governance_confidence" not in filtered
    assert "governance_reasoning" not in filtered


def test_filter_forces_excluded_governance_for_preserved_non_sse_org():
    """A reviewed non-SSE org gets EXCLUDED governance even if the model guessed a coop."""
    org = _complete_org(
        governance_subtype=None,
        is_sse=False,
        sse_rating="no",
        sse_details={"reviewed": True},
    )
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        "governance_subtype": "GOV_1_1_WORKER_COOP",
        "governance_category": "GOV_1",
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    assert filtered["governance_subtype"] == "EXCLUDED_NON_SSE"
    assert filtered["governance_category"] == "EXCLUDED"


def test_filter_preserves_stored_subtype_when_only_confidence_missing():
    """A stored subtype is authoritative: a partial re-fill (e.g. missing sector)
    must not overwrite it or attach model metadata for a different subtype."""
    org = _complete_org(
        sector_id=None,  # the field that queues this org
        governance_subtype="GOV_1_1_WORKER_COOP",
        governance_category="GOV_1",
        governance_confidence=None,
        is_sse=True,
        sse_rating="strong_yes",
    )
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)
    db_fields = {
        "sector_id": "housing",
        # Model now disagrees and returns a different subtype + fresh metadata.
        "governance_subtype": "GOV_1_2_CONSUMER_COOP",
        "governance_category": "GOV_1",
        "governance_confidence": 0.77,
        "governance_reasoning": "Model reclassified as consumer co-op.",
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    # Only the genuinely-missing sector is written; the stored subtype and its
    # metadata are left untouched.
    assert filtered == {"sector_id": "housing"}


def test_filter_assessment_update_fields_attaches_language_from_name():
    org = _complete_org(language=None, values_list=["Community"])
    outcome = AssessmentOutcome(
        {"canonical_name": "Habitations Les Trinitaires", "public_language": None},
        None,
    )
    db_fields = {
        "values_list": ["Community"],
        "sse_details": {"flags": ["values via=inferred"]},
    }

    def _fake_attach(row, llm_public_language=None, force_lang=False, fetch_web=False):
        row["language"] = "fr"
        details = dict(row.get("sse_details") or {})
        flags = list(details.get("flags") or [])
        flags.append("language:fr via=llm_name")
        details["flags"] = flags
        row["sse_details"] = details
        return row

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment._attach_org_language",
        side_effect=_fake_attach,
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    assert filtered["language"] == "fr"
    assert "language:fr via=llm_name" in filtered["sse_details"]["flags"]


def test_filter_assessment_french_name_beats_english_public_language():
    """Catch-up must not seed language from public_language before classify runs."""
    from utils.organization_language import LanguageClassification

    org = _complete_org(name="Habitations Les Trinitaires", language=None, values_list=["Community"])
    outcome = AssessmentOutcome(
        {
            "canonical_name": "Habitations Les Trinitaires",
            "public_language": "en",
        },
        None,
    )
    db_fields = {
        "language": "en",
        "values_list": ["Community"],
        "sse_details": {"flags": ["values via=inferred"]},
    }

    with patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value=db_fields,
    ), patch(
        "utils.organization_assessment.classify_org_language",
        return_value=LanguageClassification("fr", 0.7, "llm_name", ("name_llm=fr",)),
    ):
        filtered = filter_assessment_update_fields(org, outcome)

    assert filtered["language"] == "fr"
    assert "language:fr via=llm_name" in filtered["sse_details"]["flags"]


def _update_table(*, data=None, payloads=None, error=None):
    """Mock of the supabase table builder used by the org write helpers."""
    table = MagicMock()
    if payloads is None:
        table.update.return_value = table
    else:
        table.update.side_effect = lambda payload: (payloads.append(payload), table)[1]
    table.eq.return_value = table
    table.is_.return_value = table
    if error is not None:
        table.execute.side_effect = error
    else:
        table.execute.return_value = MagicMock(data=data)
    return table


def test_persist_skips_when_another_writer_changed_the_reason():
    org = _complete_org(id=7, sector_id=None)
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)

    table = _update_table(data=[])  # update matched no row

    with patch("utils.catch_up.supabase") as mock_sb, patch(
        "utils.catch_up._reload_org", return_value=dict(org)
    ), patch(
        "utils.organization_assessment._result_to_db_fields",
        return_value={"sector_id": "housing"},
    ):
        mock_sb.table.return_value = table
        write = persist_org_assessment_outcome(org, outcome)

    assert write.applied is False
    # organizations has no updated_at, so the guard is the skip reason we re-read.
    table.is_.assert_called_once_with("assessment_skip_reason", "null")


def test_persist_reports_not_applied_when_the_row_is_gone():
    org = _complete_org(id=7, sector_id=None)
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)

    with patch("utils.catch_up.supabase"), patch(
        "utils.catch_up._reload_org", return_value=None
    ):
        write = persist_org_assessment_outcome(org, outcome)

    assert write.applied is False
    assert write.filtered == {}


def test_persist_resolves_against_the_freshly_read_row():
    """An admin completing the org mid-assessment must clear it, not park it.

    The assessment ran against a row missing sector_id and came back with nothing
    new. Resolving from that stale snapshot parks the org as no_new_fields, sending
    a row the admin just finished straight back into the review queue.
    """
    stale = _complete_org(id=8, sector_id=None)  # what we selected for assessment
    fresh = _complete_org(id=8)  # admin filled it in while we were assessing
    outcome = AssessmentOutcome({"canonical_name": "X"}, None)

    payloads: list[dict] = []
    table = _update_table(data=[{}], payloads=payloads)

    with patch("utils.catch_up.supabase") as mock_sb, patch(
        "utils.catch_up._reload_org", return_value=fresh
    ), patch("utils.organization_assessment._result_to_db_fields", return_value={}):
        mock_sb.table.return_value = table
        write = persist_org_assessment_outcome(stale, outcome)

    assert write.applied is True
    assert write.reason is None, "a row that is already complete must not be parked"
    assert payloads == [{"assessment_skip_reason": None}]


def test_reload_org_returns_none_when_the_read_fails():
    from utils.catch_up import _reload_org

    table = MagicMock()
    table.select.return_value = table
    table.eq.return_value = table
    table.limit.return_value = table
    table.execute.side_effect = Exception("timeout")

    with patch("utils.catch_up.supabase") as mock_sb:
        mock_sb.table.return_value = table
        assert _reload_org(1) is None


# ---------------------------------------------------------------------------
# Writes: every attempt records its outcome
# ---------------------------------------------------------------------------


def _run_processing(orgs, outcomes, db_fields=None):
    """Run the org loop against a mocked assessor and supabase.

    Returns (result_tuple, [update payloads in call order]).
    """
    payloads = []

    table = MagicMock()
    table.update.side_effect = lambda payload: (payloads.append(payload), table)[1]
    table.eq.return_value = table
    table.is_.return_value = table
    table.execute.return_value = MagicMock(data=[{}])

    assessor = MagicMock()
    assessor.assess_with_outcome.side_effect = outcomes

    unprocessed = [(org, find_missing_org_fields(org)) for org in orgs]

    # persist_org_assessment_outcome re-reads the row before writing; hand back the
    # same state so these cases stay focused on the write payloads.
    reload_rows = {o["id"]: dict(o) for o in orgs}

    with patch("utils.catch_up.supabase") as mock_sb, patch(
        "utils.catch_up._reload_org", side_effect=lambda oid: reload_rows.get(oid)
    ), patch(
        "utils.organization_assessment.OrganizationAssessor", return_value=assessor
    ), patch("llm.tavily_grounding.is_tavily_available", return_value=True), patch(
        "utils.organization_assessment._result_to_db_fields",
        side_effect=lambda result: db_fields if db_fields is not None else {},
    ), patch.dict(
        "os.environ", {"ORG_ASSESS_DELAY_SECONDS": "0"}
    ):
        mock_sb.table.return_value = table
        result = process_unprocessed_organizations(unprocessed)

    return result, payloads


def test_failed_assessment_writes_the_reason_and_no_fields():
    org = _complete_org(id=7, sector_id=None)
    (success, errors, parked, *_rest), payloads = _run_processing(
        [org], [AssessmentOutcome(None, SKIP_REASON_LOCATION_MISMATCH)]
    )

    assert payloads == [{"assessment_skip_reason": SKIP_REASON_LOCATION_MISMATCH}]
    assert (success, errors, parked) == (0, 1, 1)


def test_successful_completion_clears_the_reason_in_the_same_write():
    org = _complete_org(id=8, sector_id=None)
    (success, errors, parked, *_rest), payloads = _run_processing(
        [org],
        [AssessmentOutcome({"canonical_name": "X"}, None)],
        db_fields={"sector_id": "housing"},
    )

    assert payloads == [{"sector_id": "housing", "assessment_skip_reason": None}]
    assert (success, errors, parked) == (1, 0, 0)


def test_assessment_with_nothing_new_parks_as_no_new_fields():
    org = _complete_org(id=9, sector_id=None)
    (success, errors, parked, *_rest), payloads = _run_processing(
        [org], [AssessmentOutcome({"canonical_name": "X"}, None)], db_fields={}
    )

    assert payloads == [{"assessment_skip_reason": SKIP_REASON_NO_NEW_FIELDS}]
    # Assessment succeeded, so this is a park but not an error.
    assert (success, errors, parked) == (0, 0, 1)


def test_partial_fill_writes_fields_and_parks():
    org = _complete_org(id=10, sector_id=None, governance_subtype=None)
    (success, errors, parked, *_rest), payloads = _run_processing(
        [org],
        [AssessmentOutcome({"canonical_name": "X"}, None)],
        db_fields={"governance_subtype": "GOV_4_1_MEMBER_NPO"},
    )

    assert payloads == [
        {"governance_subtype": "GOV_4_1_MEMBER_NPO", "assessment_skip_reason": SKIP_REASON_PARTIAL_FILL}
    ]
    assert (success, errors, parked) == (0, 0, 1)


def test_unexpected_error_parks_and_keeps_going():
    orgs = [_complete_org(id=11, sector_id=None), _complete_org(id=12, sector_id=None)]
    outcomes = [RuntimeError("boom"), AssessmentOutcome(None, SKIP_REASON_LOCATION_MISMATCH)]

    (success, errors, parked, *_rest), payloads = _run_processing(orgs, outcomes)

    # First org parked via the exception path, second still processed.
    assert payloads == [
        {"assessment_skip_reason": SKIP_REASON_EXCEPTION},
        {"assessment_skip_reason": SKIP_REASON_LOCATION_MISMATCH},
    ]
    assert (success, errors, parked) == (0, 2, 2)


# ---------------------------------------------------------------------------
# Every backlog script must record its outcome
# ---------------------------------------------------------------------------

# Manually-run scripts that select incomplete orgs and fill assessed fields.
# Each must write assessment_skip_reason, or a success leaves a stale reason and
# the org is stranded in the admin review queue forever.
PERSIST_BACKLOG_SCRIPTS = [
    "backfill_orgs",
    "reprocess_incomplete_orgs",
    "retry_failed_orgs",
]
ALL_BACKLOG_SCRIPTS = [*PERSIST_BACKLOG_SCRIPTS, "reprocess_by_model"]


@pytest.mark.parametrize("module_name", PERSIST_BACKLOG_SCRIPTS)
def test_backlog_script_uses_the_shared_write_path(module_name):
    import importlib
    import inspect

    module = importlib.import_module(module_name)
    source = inspect.getsource(module)

    assert "persist_org_assessment_outcome" in source, (
        f"{module_name} must use persist_org_assessment_outcome so its write path "
        "matches catch_up"
    )
    assert "assess_with_outcome(" in source, (
        f"{module_name} must call assess_with_outcome() to learn why an "
        "assessment failed"
    )
    assert "assessor.assess(" not in source, (
        f"{module_name} still calls the bare assess() wrapper, which discards "
        "the skip reason"
    )


@pytest.mark.parametrize("module_name", ALL_BACKLOG_SCRIPTS)
def test_backlog_script_records_assessment_skip_reason(module_name):
    import importlib
    import inspect

    module = importlib.import_module(module_name)
    source = inspect.getsource(module)

    assert (
        "assessment_skip_reason" in source
        or "persist_org_assessment_outcome" in source
    ), (
        f"{module_name} must persist assessment_skip_reason via the shared "
        "write path"
    )
    assert "assess_with_outcome(" in source
    assert "assessor.assess(" not in source


def test_park_failure_does_not_abort_the_run():
    """A DB error while parking must not take down the remaining orgs."""
    from utils.catch_up import _park_org

    table = _update_table(error=Exception("connection reset"))

    with patch("utils.catch_up.supabase") as mock_sb:
        mock_sb.table.return_value = table
        # Must not raise.
        _park_org({"id": 1, "assessment_skip_reason": None}, SKIP_REASON_EXCEPTION)


# ---------------------------------------------------------------------------
# Parking must not overwrite an admin decision
# ---------------------------------------------------------------------------

# An admin can hit Retry (clearing the reason) or Ignore while an assessment is
# in flight. Parking the failure afterwards would silently undo that, so the
# write is conditioned on the reason we read.


def test_park_matches_an_unset_reason_with_is_null():
    from utils.catch_up import _park_org

    table = _update_table(data=[{}])

    with patch("utils.catch_up.supabase") as mock_sb:
        mock_sb.table.return_value = table
        _park_org({"id": 2, "assessment_skip_reason": None}, SKIP_REASON_EXCEPTION)

    # eq would never match a NULL in PostgREST.
    table.is_.assert_called_once_with("assessment_skip_reason", "null")


def test_park_matches_an_existing_reason_with_eq():
    from utils.catch_up import _park_org

    table = _update_table(data=[{}])

    with patch("utils.catch_up.supabase") as mock_sb:
        mock_sb.table.return_value = table
        _park_org(
            {"id": 3, "assessment_skip_reason": SKIP_REASON_INCOMPLETE_BACKLOG},
            SKIP_REASON_EXCEPTION,
        )

    table.is_.assert_not_called()
    assert (
        call("assessment_skip_reason", SKIP_REASON_INCOMPLETE_BACKLOG)
        in table.eq.call_args_list
    )


def test_park_logs_and_preserves_state_when_the_reason_changed():
    """No row matched, so an admin changed the reason while we were assessing."""
    from utils.catch_up import _park_org

    table = _update_table(data=[])
    logged: list[str] = []

    with patch("utils.catch_up.supabase") as mock_sb, patch(
        "utils.catch_up._log", side_effect=lambda m: logged.append(m)
    ):
        mock_sb.table.return_value = table
        _park_org({"id": 4, "assessment_skip_reason": None}, SKIP_REASON_EXCEPTION)

    assert any("changed since read" in m for m in logged), logged


# ---------------------------------------------------------------------------
# Job skills needs: durable zero-match vs never-tagged
# ---------------------------------------------------------------------------


def test_job_needs_skills_none_raw_needs_extract():
    from utils.catch_up import job_needs_skills

    assert job_needs_skills({"skills_raw": None, "skills": None, "description": "Full posting."}) is True
    assert job_needs_skills({"skills": None, "description": "Full posting."}) is True  # key missing


def test_job_needs_skills_no_description_is_done():
    from utils.catch_up import job_needs_skills

    # No description → nothing to extract regardless of skills_raw
    assert job_needs_skills({"skills_raw": None, "skills": None}) is False
    assert job_needs_skills({"skills_raw": None, "skills": None, "description": ""}) is False
    assert job_needs_skills({"skills_raw": None, "skills": None, "description": "   "}) is False


def test_job_needs_skills_empty_raw_is_done():
    from utils.catch_up import job_needs_skills

    assert job_needs_skills({"skills_raw": [], "skills": None, "description": "Full posting."}) is False
    assert job_needs_skills({"skills_raw": ["  ", ""], "skills": None, "description": "Full posting."}) is False


def test_job_needs_skills_phrases_pending_tag(monkeypatch):
    """Cover job needs skills phrases pending tag."""
    from utils.catch_up import job_needs_skills

    monkeypatch.setenv("SHOULD_TAG_SKILLS", "1")
    assert (
        job_needs_skills(
            {
                "skills_raw": ["CRM"],
                "skills": None,
                "is_sse": True,
                "description": "Full posting.",
            }
        )
        is True
    )


def test_job_needs_skills_phrases_wait_while_sse_unknown(monkeypatch):
    """Unset SSE defers ESCO (not runnable) until classify settles."""
    from utils.catch_up import job_needs_skills

    monkeypatch.setenv("SHOULD_TAG_SKILLS", "1")
    assert (
        job_needs_skills(
            {
                "skills_raw": ["CRM"],
                "skills": None,
                "is_sse": None,
                "description": "Full posting.",
            }
        )
        is False
    )


def test_job_needs_skills_phrases_done_for_non_sse(monkeypatch):
    """Cover job needs skills phrases done for non sse."""
    from utils.catch_up import job_needs_skills

    monkeypatch.setenv("SHOULD_TAG_SKILLS", "1")
    assert (
        job_needs_skills(
            {
                "skills_raw": ["CRM"],
                "skills": None,
                "is_sse": False,
                "description": "Full posting.",
            }
        )
        is False
    )


def test_job_needs_skills_phrases_done_when_esco_off(monkeypatch):
    """Cover job needs skills phrases done when esco off."""
    from utils.catch_up import job_needs_skills

    monkeypatch.setenv("SHOULD_TAG_SKILLS", "0")
    assert (
        job_needs_skills(
            {
                "skills_raw": ["CRM"],
                "skills": None,
                "is_sse": True,
                "description": "Full posting.",
            }
        )
        is False
    )


def test_job_needs_skills_phrases_done_when_tag_env_unset(monkeypatch):
    """Unset SHOULD_TAG_SKILLS must not depend on the process default."""
    from utils.catch_up import job_needs_skills

    monkeypatch.delenv("SHOULD_TAG_SKILLS", raising=False)
    assert (
        job_needs_skills(
            {
                "skills_raw": ["CRM"],
                "skills": None,
                "is_sse": True,
                "description": "Full posting.",
            }
        )
        is False
    )


def test_job_needs_skills_zero_match_array_is_durable():
    """skills=[] after a failed ESCO floor must not re-queue forever."""
    from utils.catch_up import job_needs_skills

    assert job_needs_skills({"skills_raw": ["obscure FR label"], "skills": [], "description": "Full posting."}) is False


def test_job_needs_skills_tagged_uris_are_done():
    from utils.catch_up import job_needs_skills

    assert (
        job_needs_skills(
            {"skills_raw": ["CRM"], "skills": ["http://data.europa.eu/esco/skill/x"], "description": "Full posting."}
        )
        is False
    )


def test_find_unprocessed_jobs_respects_skills_raw_contract(monkeypatch):
    """Cover find unprocessed jobs respects skills raw contract."""
    from utils.catch_up import find_unprocessed_jobs

    monkeypatch.setenv("SHOULD_TAG_SKILLS", "1")
    rows = [
        {
            "id": "a",
            "summary": "s",
            "values": ["V"],
            "is_sse": True,
            "language": "en",
            "organization_id": 1,
            "description": "Full posting with content.",
            "skills_raw": [],
            "skills": None,
            "scraped_at": "2026-01-01",
        },
        {
            "id": "b",
            "summary": "s",
            "values": ["V"],
            "is_sse": True,
            "language": "en",
            "organization_id": 1,
            "description": "Full posting with content.",
            "skills_raw": ["CRM"],
            "skills": [],
            "scraped_at": "2026-01-02",
        },
        {
            "id": "c",
            "summary": "s",
            "values": ["V"],
            "is_sse": True,
            "language": "en",
            "organization_id": 1,
            "description": "Full posting with content.",
            "skills_raw": ["CRM"],
            "skills": None,
            "scraped_at": "2026-01-03",
        },
        {
            "id": "d",
            "summary": "s",
            "values": ["V"],
            "is_sse": False,
            "language": "en",
            "organization_id": 1,
            "description": "Full posting with content.",
            "skills_raw": ["CRM"],
            "skills": None,
            "scraped_at": "2026-01-04",
        },
    ]
    fake_fetch, db = _stub_job_tables(rows)
    with patch("utils.catch_up.fetch_all_rows", side_effect=fake_fetch), \
            patch("utils.catch_up.supabase", db):
        unprocessed = find_unprocessed_jobs()

    assert [j["id"] for j, _ in unprocessed] == ["c"]
    assert unprocessed[0][1] == ["skills"]


# ---------------------------------------------------------------------------
# process_unprocessed_jobs routing: skills-only jobs must use task="skills"
# ---------------------------------------------------------------------------


def _import_process_unprocessed_jobs():
    """Import the script without keeping what it does to os.environ.

    The script targets production at import time (USE_PROD_DB=1 and the values
    in .env.production); kept, that would leak into every later test.
    """
    import os

    # It also reads the DB settings on import; a non-local placeholder keeps
    # the "production URL can't be local" check happy where no
    # .env.production exists (CI). Nothing here connects to it.
    with patch.dict(os.environ, {"SUPABASE_URL": "https://db.test.invalid",
                                 "SUPABASE_SECRET_KEY": "test"}):
        from scripts.process_unprocessed import process_unprocessed_jobs
    return process_unprocessed_jobs


def test_process_unprocessed_jobs_routes_skills_only_to_skills_task():
    """A job with skills_raw=None and all other fields done must be routed via
    task='skills', not task='all'. With task='all' and no force flag the skills
    gate is bypassed and the job loops forever in the catch-up queue."""
    process_unprocessed_jobs = _import_process_unprocessed_jobs()

    skills_only_job = {
        "id": "skills-only-1",
        "summary": "Done",
        "values": ["V1"],
        "is_sse": False,
        "language": "en",
        "organization_id": 1,
        "skills": None,
        "skills_raw": None,
        "description": "Full posting with skill content.",
        "job_title": "Coordinator",
        "organization": "Org",
        "scraped_at": "2026-01-01",
        "listing_url": "https://example.com/job",
    }
    unprocessed = [(skills_only_job, ["skills"])]

    calls_made = []

    def fake_process_jobs_unified(opts):
        calls_made.append(opts)
        return {"processed": 1, "errors": 0, "skipped": 0, "provider_used": "groq",
                "updated": {"summary": 0, "values": 0, "sse": 0, "language": 0, "skills_raw": 1}}

    with (
        patch("scripts.unified_post_processor.process_jobs_unified", side_effect=fake_process_jobs_unified),
    ):
        process_unprocessed_jobs(unprocessed, skip_esco=True)

    # Must have been called with task="skills", not task="all"
    assert len(calls_made) == 1
    assert calls_made[0].task == "skills", (
        f"Expected task='skills' but got task='{calls_made[0].task}'. "
        "Skills-only jobs routed through task='all' will be silently skipped."
    )
    assert calls_made[0].job_ids == ["skills-only-1"]


def test_process_unprocessed_jobs_runs_skills_when_sse_deferred_for_missing_org():
    """Unresolved SSE (no organization_id) must not block skills extraction."""
    process_unprocessed_jobs = _import_process_unprocessed_jobs()

    job = {
        "id": "skills-sse-1",
        "summary": "Done",
        "values": ["V1"],
        "is_sse": None,
        "language": "en",
        "organization_id": None,
        "skills": None,
        "skills_raw": None,
        "description": "Full posting with skill content.",
        "job_title": "Coordinator",
        "organization": "Org",
        "scraped_at": "2026-01-01",
        "listing_url": "https://example.com/job",
    }
    unprocessed = [(job, ["sse", "skills"])]
    calls_made = []

    def fake_process_jobs_unified(opts):
        calls_made.append(opts)
        return {
            "processed": 1,
            "errors": 0,
            "skipped": 0,
            "provider_used": "groq",
            "updated": {"summary": 0, "values": 0, "sse": 0, "language": 0, "skills_raw": 1},
        }

    with patch(
        "scripts.unified_post_processor.process_jobs_unified",
        side_effect=fake_process_jobs_unified,
    ):
        process_unprocessed_jobs(unprocessed, skip_esco=True)

    assert len(calls_made) == 1
    assert calls_made[0].task == "skills"
    assert calls_made[0].job_ids == ["skills-sse-1"]


def test_job_catch_up_lines_separate_fallback_from_org_links():
    """A model fallthrough must not be presented as '13/30 processed'."""
    from utils.catch_up import JobCatchUpResult, job_catch_up_lines

    result = JobCatchUpResult(
        llm_targeted=13,
        llm_written=13,
        provider_used="gemini-3.5-flash-lite",
        fallbacks=[{"provider": "gemini-3.6-flash", "reason": "free-tier daily quota"}],
        org_targeted=17,
        org_linked=17,
    )
    text = "\n".join(job_catch_up_lines(30, result, []))

    assert "LLM fields: 13/13 written via gemini-3.5-flash-lite" in text
    assert "gemini-3.6-flash (free-tier daily quota) → gemini-3.5-flash-lite" in text
    assert "organization_id: 17/17 linked" in text
    assert "Still unprocessed: 0" in text
    assert "13/30" not in text


def test_source_job_lines_include_posting_place_and_url():
    from utils.catch_up import source_job_lines

    lines = source_job_lines(
        {
            "job_title": "Call for Reviewers",
            "organization": "City of St. Catharines",
            "municipality": "Sainte-Catherine",
            "province": "QC",
            "listing_url": "https://workinculture.ca/jobs-and-more/city-of-st-catharines-other-call-for-reviewers",
            "description": "Call for Reviewers: St. Catharines Cultural Investment Program (SCCIP).",
        }
    )
    text = "\n".join(lines)
    assert "Call for Reviewers" in text
    assert "Sainte-Catherine, QC" in text
    assert "workinculture.ca" in text
    assert "St. Catharines Cultural Investment Program" in text


def test_relocate_org_jobs_only_touches_the_old_place(monkeypatch):
    import utils.catch_up as cu

    calls = []

    class _Query:
        def __init__(self):
            self.filters = {}

        def update(self, payload):
            calls.append(("update", payload))
            return self

        def eq(self, col, val):
            self.filters[col] = val
            calls.append(("eq", col, val))
            return self

        def execute(self):
            calls.append(("execute", dict(self.filters)))
            return type("R", (), {"data": [{"id": "j"}]})()

    monkeypatch.setattr(cu.supabase, "table", lambda _name: _Query())

    cu._relocate_org_jobs(
        5,
        {"municipality": "Sainte-Catherine", "province": "QC"},
        {"municipality": "St. Catharines", "province": "ON", "location": "St. Catharines, ON"},
    )
    executed = [c for c in calls if c[0] == "execute"][0][1]
    assert executed["organization_id"] == 5
    assert executed["province"] == "QC"
    assert executed["municipality"] == "Sainte-Catherine"


def test_relocate_org_jobs_blank_old_place_touches_nothing(monkeypatch):
    """A blank old place must never stamp the new place onto every job (multi-site safety)."""
    import utils.catch_up as cu

    calls = []

    class _Query:
        def update(self, payload):
            calls.append("update")
            return self

        def eq(self, col, val):
            return self

        def execute(self):
            calls.append("execute")
            return type("R", (), {"data": []})()

    monkeypatch.setattr(cu.supabase, "table", lambda _name: _Query())

    cu._relocate_org_jobs(
        5,
        {"municipality": None, "province": None},
        {"municipality": "Edmonton", "province": "AB", "location": "Edmonton, AB"},
    )
    assert calls == []  # no update/execute issued at all


def test_geocode_place_falls_back_to_province_centroid(monkeypatch):
    import utils.catch_up as cu

    monkeypatch.setattr(
        "utils.location_parser.parse_address_with_geocodio",
        lambda _q: {"municipality": "Elsewhere", "province": "ON"},
    )
    geo = cu._geocode_place("St. Catharines", "QC")
    assert geo["province"] == "QC"
    assert geo["municipality"] is None
    assert geo["lat"] is not None
    assert geo["geocode_accuracy_type"] == "state"


def test_parked_reply_action_maps_keys():
    from utils.catch_up import parked_reply_action

    assert parked_reply_action("parse_failed", "r") == "retry"
    assert parked_reply_action("parse_failed", "i") == "ignore"
    assert parked_reply_action("parse_failed", "") == "skip"
    assert parked_reply_action("parse_failed", "q") == "quit"
    assert parked_reply_action("private_residence", "r") == "again"
    assert parked_reply_action("private_residence", "i") == "ignore"
    assert parked_reply_action("location_mismatch", "c") == "correct"
    assert parked_reply_action("partial_fill", "c") == "correct"
    assert parked_reply_action("parse_failed", "c") == "again"


def test_parse_corrected_place_accepts_ontario_name():
    from utils.catch_up import parse_corrected_place, suggested_city

    assert parse_corrected_place("St. Catharines", "ON") == ("St. Catharines", "ON")
    assert parse_corrected_place("St. Catharines", "Ontario") == ("St. Catharines", "ON")
    assert parse_corrected_place("", "ON") is None
    assert parse_corrected_place("St. Catharines", "") is None
    assert suggested_city(
        {"location": "St. Catharines", "municipality": "Sainte-Catherine"}
    ) == "St. Catharines"
    assert suggested_city({"location": "Sainte-Catherine, QC", "municipality": "Sainte-Catherine"}) == ""
    # "La Salle MB" just restates the saved place, so it is not offered as a suggestion.
    assert suggested_city({"location": "La Salle MB", "municipality": "La Salle"}) == ""
    assert suggested_city({"location": "La Salle, MB", "municipality": "La Salle"}) == ""


def test_parked_intro_frames_the_location_decision():
    from utils.catch_up import _parked_intro

    intro = _parked_intro(
        {
            "assessment_skip_reason": "location_mismatch",
            "municipality": "La Salle",
            "province": "MB",
        }
    )
    assert "La Salle, MB" in intro
    assert "decide where it really is" in intro.lower()


def test_parked_intro_partial_fill_points_at_checklist_and_allows_multi_site():
    from utils.catch_up import _parked_intro, _profile_completeness_lines

    row = {
        "assessment_skip_reason": "partial_fill",
        "sector_id": "community-development-philanthropy-volunteering",
        "language": "en",
        "governance_subtype": None,
        "description_en": None,
        "description_fr": None,
        "values_list": [],
    }
    intro = _parked_intro(row)
    assert "still incomplete" in intro.lower()
    assert "checklist" in intro.lower()
    assert "home base" in intro.lower()
    assert "some fields" not in intro.lower()

    lines = "\n".join(_profile_completeness_lines(row))
    assert "Missing for a complete profile:" in lines
    assert "- governance subtype" in lines
    assert "- English description" in lines
    assert "- French description" in lines
    assert "Already present: sector, language" in lines


def test_parked_intro_incomplete_without_missing_fields_avoids_some_fields():
    from utils.catch_up import _parked_intro, _profile_completeness_lines

    row = {
        "assessment_skip_reason": "incomplete_backlog",
        "sector_id": "community-development-philanthropy-volunteering",
        "language": "en",
        "governance_subtype": "REGISTERED_CHARITY",
        "description_en": "English text",
        "description_fr": "Texte français",
        "values_list": ["equity"],
    }
    intro = _parked_intro(row)
    assert "some fields" not in intro.lower()
    assert "looks filled" in intro.lower()

    lines = "\n".join(_profile_completeness_lines(row))
    assert "every required field looks filled" in lines
    assert "Already present:" in lines
    assert "governance subtype" in lines


def test_print_parked_postings_shows_shared_blurb_once(monkeypatch, capsys):
    import utils.catch_up as cu

    job = {
        "job_title": "Adjoint.e administratif.ive",
        "municipality": "La Salle",
        "province": "MB",
        "listing_url": "https://macommunaute.ca/emplois/adjoint-1",
        "description": "La mission des Habitations Les Trinitaires est de créer un milieu de vie.",
    }
    other = dict(job, job_title="Soutien communautaire", listing_url="https://macommunaute.ca/emplois/soutien-2")
    monkeypatch.setattr(cu, "source_jobs_for_org", lambda _id: [job, other])

    cu._print_parked_postings(1)
    out = capsys.readouterr().out
    assert "From 2 posting(s) on macommunaute.ca:" in out
    assert "Adjoint.e administratif.ive — La Salle, MB" in out
    assert "https://macommunaute.ca/emplois/adjoint-1" in out
    assert "Soutien communautaire — La Salle, MB" in out
    assert "https://macommunaute.ca/emplois/soutien-2" in out
    # The identical blurb appears once, not per posting.
    assert out.count("La mission des Habitations") == 1


def test_print_parked_postings_notes_multi_site_jobs(monkeypatch, capsys):
    import utils.catch_up as cu

    edmonton = {
        "job_title": "Shift Leader",
        "municipality": "Edmonton",
        "province": "AB",
        "listing_url": "https://workinnonprofits.ca/jobs/1",
        "description": "UP Community Services empowers individuals.",
    }
    stony = {
        "job_title": "Child/Youth Care Worker",
        "municipality": "Stony Plain",
        "province": "AB",
        "listing_url": "https://workinnonprofits.ca/jobs/2",
        "description": "UP Community Services empowers individuals.",
    }
    monkeypatch.setattr(cu, "source_jobs_for_org", lambda _id: [edmonton, stony])

    cu._print_parked_postings(2578, org_place=None)
    out = capsys.readouterr().out
    assert "more than one city" in out
    assert "home base" in out.lower()
    assert "Edmonton, AB" in out
    assert "https://workinnonprofits.ca/jobs/1" in out
    assert "Stony Plain, AB" in out
    assert "https://workinnonprofits.ca/jobs/2" in out


def test_job_catch_up_lines_list_punctuation_duplicates_for_confirmation():
    from utils.catch_up import JobCatchUpResult, job_catch_up_lines

    result = JobCatchUpResult(org_targeted=2, org_unresolved=2)
    remaining = [({"id": "a"}, ["organization_id"]), ({"id": "b"}, ["organization_id"])]
    text = "\n".join(
        job_catch_up_lines(
            2,
            result,
            remaining,
            ["    Massey Hall & Roy / Massey Hall and Roy (ids 220, 1113)"],
        )
    )
    assert "listed under Manual review" in text
    assert "ids 220, 1113" in text


def test_job_catch_up_lines_tell_you_to_rerun_after_quota():
    from utils.catch_up import JobCatchUpResult, job_catch_up_lines

    result = JobCatchUpResult(
        llm_targeted=30,
        llm_written=13,
        llm_deferred=17,
        quota_exhausted=True,
        provider_used="gemini-3.5-flash-lite",
        fallbacks=[{"provider": "gemini-3.6-flash", "reason": "free-tier daily quota"}],
    )
    remaining = [({"id": f"j{i}"}, ["summary"]) for i in range(17)]
    text = "\n".join(job_catch_up_lines(30, result, remaining))

    assert "17 not written" in text
    assert "Still unprocessed: 17" in text
    assert "17 missing summary" in text
    assert "Re-run catch-up" in text


def test_link_job_organizations_writes_id():
    from utils.catch_up import link_job_organizations

    job = {
        "id": "abc-123",
        "organization": "Habitat",
        "job_title": "Coordinator",
        "municipality": "Montreal",
        "province": "QC",
        "location": None,
        "description": "Housing work",
    }
    resolver = MagicMock()
    resolver.resolve.return_value = 42
    table = MagicMock()

    with patch("utils.organization_resolver.create_resolver", return_value=resolver), patch(
        "utils.catch_up.supabase"
    ) as mock_sb:
        mock_sb.table.return_value = table
        stats = link_job_organizations([(job, ["organization_id"])])

    assert stats["linked"] == 1
    resolver.resolve.assert_called_once()
    table.update.assert_called_once_with({"organization_id": 42})
    table.update.return_value.eq.assert_called_once_with("id", "abc-123")


def test_sse_only_without_organization_is_not_sent_to_the_model():
    from utils.catch_up import process_unprocessed_jobs

    job = {
        "id": "sse-only",
        "summary": "Done",
        "values": ["V"],
        "is_sse": None,
        "language": "en",
        "organization_id": None,
        "organization": "Les YMCA du Québec",
        "skills": ["http://esco/x"],
        "skills_raw": ["counseling"],
        "description": "Youth work",
        "job_title": "Advisor",
    }
    calls = []

    def fake(opts):
        calls.append(opts)
        return {"processed": 1, "errors": 0, "provider_used": "gemini-3.6-flash", "fallbacks": []}

    resolver = MagicMock()
    resolver.resolve.return_value = None
    with patch("scripts.unified_post_processor.process_jobs_unified", side_effect=fake), patch(
        "utils.organization_resolver.create_resolver", return_value=resolver
    ):
        result = process_unprocessed_jobs([(job, ["sse", "organization_id"])], skip_esco=True)

    assert calls == []
    assert result.llm_targeted == 0
    assert result.org_unresolved == 1


def test_newly_linked_job_is_sent_for_deferred_sse():
    from utils.catch_up import process_unprocessed_jobs

    job = {
        "id": "sse-linked",
        "summary": "Done",
        "values": ["V"],
        "is_sse": None,
        "language": "en",
        "organization_id": None,
        "organization": "AECOM",
        "skills": ["http://esco/x"],
        "skills_raw": ["sampling"],
        "description": "Field work",
        "job_title": "Scientist",
    }
    calls = []

    def fake(opts):
        calls.append(opts)
        return {"processed": 1, "errors": 0, "provider_used": "gemini-3.6-flash", "fallbacks": []}

    resolver = MagicMock()
    resolver.resolve.return_value = 1314
    table = MagicMock()
    with patch("scripts.unified_post_processor.process_jobs_unified", side_effect=fake), patch(
        "utils.organization_resolver.create_resolver", return_value=resolver
    ), patch("utils.catch_up.supabase") as mock_sb:
        mock_sb.table.return_value = table
        result = process_unprocessed_jobs([(job, ["sse", "organization_id"])], skip_esco=True)

    assert result.org_linked == 1
    assert len(calls) == 1
    assert calls[0].task == "all"
    assert calls[0].job_ids == ["sse-linked"]


def test_link_job_organizations_skips_blank_name_without_resolver():
    from utils.catch_up import link_job_organizations

    job = {"id": "abc-123", "organization": "  ", "job_title": "Aide"}
    with patch("utils.organization_resolver.create_resolver") as mock_resolver:
        stats = link_job_organizations([(job, ["organization_id"])])

    assert stats["no_name"] == 1
    assert stats["linked"] == 0
    mock_resolver.assert_not_called()


def _persist_with_evidence(org, db_fields, *, update_data, values_data=None):
    """Run persist with an assessment carrying evidence; return the save call."""
    outcome = AssessmentOutcome(
        {"canonical_name": "X", "evidence": {"search_text": "snippets", "sources": []}}, None)
    table = MagicMock()
    table.update.return_value = table
    table.eq.return_value = table
    table.is_.return_value = table
    results = [MagicMock(data=update_data)]
    if values_data is not None:
        results.append(MagicMock(data=values_data))
    table.execute.side_effect = results

    with patch("utils.catch_up.supabase") as mock_sb, patch(
        "utils.catch_up._reload_org", return_value=dict(org)
    ), patch("utils.organization_assessment._result_to_db_fields", return_value=db_fields), patch(
        "utils.organization_repository.save_assessment_evidence"
    ) as save:
        mock_sb.table.return_value = table
        persist_org_assessment_outcome(org, outcome)
    return save, mock_sb


def test_persist_records_only_the_fields_this_run_filled():
    """An org missing only its sector: the run's mission and website are not
    written, so its evidence must not be filed against them."""
    org = _complete_org(id=8, sector_id=None, mission_statement_en="Old mission.",
                        website="https://old.example")
    db_fields = {"sector_id": "housing", "mission_statement_en": "New mission.",
                 "website": "https://new.example"}
    save, mock_sb = _persist_with_evidence(org, db_fields, update_data=[{}])

    save.assert_called_once()
    client, org_id, evidence, fields = save.call_args[0]
    assert (client, org_id) == (mock_sb, 8)
    assert evidence["search_text"] == "snippets"
    assert set(fields) == {"sector_id"}


def test_persist_saves_no_evidence_when_nothing_was_filled():
    org = _complete_org(id=8)
    save, _ = _persist_with_evidence(org, {"sector_id": "housing"}, update_data=[{}])
    save.assert_not_called()


def test_persist_leaves_out_values_another_writer_saved_first():
    org = _complete_org(id=8, sector_id=None, values_raw=None)
    db_fields = {"sector_id": "housing", "values_raw": ["Care"], "values_list": ["Help Others"]}
    save, _ = _persist_with_evidence(org, db_fields, update_data=[{}], values_data=[])

    fields = save.call_args[0][3]
    assert "sector_id" in fields
    assert not {"values_raw", "values_list"} & set(fields)


def test_persist_does_not_save_evidence_when_the_write_was_skipped():
    org = _complete_org(id=8, sector_id=None)
    save, _ = _persist_with_evidence(org, {"sector_id": "housing"}, update_data=[])
    save.assert_not_called()


def test_persist_keeps_evidence_for_committed_fields_when_the_values_write_fails():
    org = _complete_org(id=8, sector_id=None, values_raw=None)
    outcome = AssessmentOutcome(
        {"canonical_name": "X", "evidence": {"search_text": "snippets", "sources": []}}, None)
    table = MagicMock()
    table.update.return_value = table
    table.eq.return_value = table
    table.is_.return_value = table
    table.execute.side_effect = [MagicMock(data=[{}]), RuntimeError("values write failed")]
    db_fields = {"sector_id": "housing", "values_raw": ["Care"], "values_list": ["Help Others"]}

    with patch("utils.catch_up.supabase") as mock_sb, patch(
        "utils.catch_up._reload_org", return_value=dict(org)
    ), patch("utils.organization_assessment._result_to_db_fields", return_value=db_fields), patch(
        "utils.organization_repository.save_assessment_evidence"
    ) as save, pytest.raises(RuntimeError):
        mock_sb.table.return_value = table
        persist_org_assessment_outcome(org, outcome)

    save.assert_called_once()
    fields = save.call_args[0][3]
    assert "sector_id" in fields
    assert not {"values_raw", "values_list"} & set(fields)


def test_org_checked_and_found_no_description_of_its_own_is_complete():
    org = _complete_org(description_en=None, description=None, description_fr=None,
                        sse_details={"flags": ["description via=absent"]})
    assert find_missing_org_fields(org) == []


def test_no_description_found_is_recorded_on_existing_sse_details():
    org = _complete_org(description_en=None, description=None, description_fr=None,
                        sse_details={"flags": ["model:x", "description via=inferred"], "confidence": 0.8})
    outcome = AssessmentOutcome(
        {"canonical_name": "X", "flags": ["description via=absent", "description_unverified"]}, None)
    with patch("utils.organization_assessment._result_to_db_fields",
               return_value={"description_en": None, "sse_details": {"flags": []}}), patch(
        "utils.organization_assessment._attach_org_language", side_effect=lambda row, *a, **k: row,
    ):
        filtered = filter_assessment_update_fields(org, outcome)
    assert filtered["sse_details"]["flags"] == ["model:x", "description via=absent", "description_unverified"]
    assert filtered["sse_details"]["confidence"] == 0.8
    assert find_missing_org_fields({**org, **filtered}) == []


def test_catch_up_records_membership_even_when_details_are_stored():
    from types import SimpleNamespace

    from utils.catch_up import filter_assessment_update_fields

    org = {"name": "Shoresh", "description_en": "x", "sector_id": "education-knowledge",
           "governance_subtype": "GOV_4_1_MEMBER_NPO", "language": "en",
           "sse_details": {"flags": ["description via=extracted", "membership=unconfirmed"]}}
    result = {"canonical_name": "Shoresh", "slug": "shoresh", "website": None,
              "description_en": None, "description_fr": None, "sse_rating": "strong_yes",
              "flags": ["membership=open", "membership_source=https://shoresh.ca/membership"]}
    with patch("utils.organization_assessment._result_to_db_fields", return_value={}):
        fields = filter_assessment_update_fields(org, SimpleNamespace(result=result))
    flags = fields["sse_details"]["flags"]
    assert flags == ["description via=extracted", "membership=open",
                     "membership_source=https://shoresh.ca/membership"]
    assert "governance_subtype" not in fields


def _filter_with(org, flags, db_fields):
    outcome = AssessmentOutcome({"canonical_name": "X", "flags": flags}, None)
    with patch("utils.organization_assessment._result_to_db_fields", return_value=db_fields), patch(
        "utils.organization_assessment._attach_org_language", side_effect=lambda row, *a, **k: row,
    ):
        return filter_assessment_update_fields(org, outcome)


def test_a_filled_description_brings_its_source_page_onto_existing_sse_details():
    org = _complete_org(description_en=None, description=None, description_fr=None,
                        sse_details={"flags": ["model:x"], "confidence": 0.8})
    flags = ["description via=extracted", "description_source=https://x.ca/about"]
    filtered = _filter_with(org, flags, {"description_en": "X is a co-op.", "sse_details": {"flags": flags}})
    assert filtered["description_en"] == "X is a co-op."
    assert filtered["sse_details"]["flags"] == ["model:x", *flags]
    assert filtered["sse_details"]["confidence"] == 0.8


def test_no_description_found_is_recorded_when_only_french_was_missing():
    org = _complete_org(description_fr=None, sse_details={"flags": ["model:x"]})
    filtered = _filter_with(org, ["description via=absent"], {"description_fr": None, "sse_details": {"flags": []}})
    assert filtered["sse_details"]["flags"] == ["model:x", "description via=absent"]
    assert "description_fr" not in filtered
    assert find_missing_org_fields({**org, **filtered}) == []


def test_a_run_that_read_none_of_the_orgs_pages_records_no_absent_description():
    org = _complete_org(description_en=None, description=None, description_fr=None,
                        sse_details={"flags": ["model:x"]})
    flags = ["description via=absent", "own_pages_unread"]
    filtered = _filter_with(org, flags, {"description_en": None, "sse_details": {"flags": flags}})
    assert "sse_details" not in filtered
    assert find_missing_org_fields({**org, **filtered}) != []
    # A row whose sse_details came from such a run is not complete either.
    assert find_missing_org_fields({**org, "sse_details": {"flags": flags}}) != []


def test_filling_french_keeps_the_stored_english_descriptions_source():
    org = _complete_org(description_fr=None, sse_details={
        "flags": ["model:x", "description via=extracted", "description_source=https://x.ca/about"]})
    flags = ["description via=extracted", "description_source=https://x.ca/news", "description_translated=fr"]
    filtered = _filter_with(org, flags, {"description_en": "Other English.", "description_fr": "Traduit.",
                                         "sse_details": {"flags": flags}})
    assert "description_en" not in filtered and filtered["description_fr"] == "Traduit."
    got = filtered["sse_details"]["flags"]
    assert "description_source=https://x.ca/about" in got
    assert "description_source=https://x.ca/news" not in got
    assert "description_translated=fr" in got


def test_job_needs_skills_reads_label_and_quote_objects(monkeypatch):
    from utils.catch_up import job_needs_skills

    monkeypatch.setenv("SHOULD_TAG_SKILLS", "1")
    blank = [{"label": " ", "quote": None, "verified": False}]
    assert job_needs_skills({"skills_raw": blank, "skills": None, "description": "Full posting."}) is False
    real = [{"label": "grant writing", "quote": "grant writing", "verified": True}]
    assert job_needs_skills({"skills_raw": real, "skills": None, "is_sse": True, "description": "Full posting."}) is True


def _job_rows_for_selection():
    """One job per selection rule, plus jobs that need nothing."""
    done = {"summary": "s", "is_sse": True, "language": "en", "organization_id": 1,
            "description": "Full posting.", "skills_raw": [], "skills": None}
    return [
        {**done, "id": "complete"},
        {**done, "id": "no-summary", "summary": None},
        {**done, "id": "blank-summary", "summary": "   "},
        {**done, "id": "no-sse", "is_sse": None},
        {**done, "id": "no-language", "language": None},
        {**done, "id": "odd-language", "language": "de"},
        {**done, "id": "no-org", "organization_id": None},
        {**done, "id": "never-extracted", "skills_raw": None},
        {**done, "id": "never-extracted-no-text", "skills_raw": None, "description": "  "},
        {**done, "id": "odd-skills-raw", "skills_raw": "CRM"},
        {**done, "id": "awaiting-tag", "skills_raw": ["CRM"]},
        {**done, "id": "non-sse-phrases", "is_sse": False, "skills_raw": ["CRM"]},
        {**done, "id": "tagged-empty", "skills_raw": ["CRM"], "skills": []},
        {**done, "id": "no-text-and-no-org", "description": None, "skills_raw": None,
         "organization_id": None},
        {**done, "id": "many", "summary": "", "is_sse": None, "language": "xx",
         "organization_id": None, "skills_raw": None},
    ]


def _stub_job_tables(rows):
    """fetch_all_rows and supabase stand-ins that only return the columns asked for."""

    def project(row, columns):
        names = [c.strip() for c in columns.split(",")]
        return {k: v for k, v in row.items() if k in names}

    def fake_fetch_all_rows(table, columns, **_kwargs):
        assert table == "jobs"
        return [project(r, columns) for r in rows]

    class Query:
        def __init__(self, columns):
            self.columns, self.ids = columns, None

        def in_(self, column, ids):
            assert column == "id"
            self.ids = list(ids)
            return self

        def __getattr__(self, _name):  # order(), range() …: no effect here
            return lambda *a, **k: self

        def execute(self):
            return MagicMock(data=[project(r, self.columns) for r in rows
                                   if self.ids is None or r["id"] in self.ids])

    db = MagicMock()
    db.table.return_value.select.side_effect = Query
    return fake_fetch_all_rows, db


def test_find_unprocessed_jobs_selection_rules(monkeypatch):
    """Pins which jobs catch-up picks up, and why, so the query can change safely."""
    from utils.catch_up import find_unprocessed_jobs

    monkeypatch.setenv("SHOULD_TAG_SKILLS", "1")
    rows = _job_rows_for_selection()
    fake_fetch, db = _stub_job_tables(rows)
    with patch("utils.catch_up.fetch_all_rows", side_effect=fake_fetch), \
            patch("utils.catch_up.supabase", db):
        unprocessed = find_unprocessed_jobs()

    assert [(j["id"], needs) for j, needs in unprocessed] == [
        ("no-summary", ["summary"]),
        ("blank-summary", ["summary"]),
        ("no-sse", ["sse"]),
        ("no-language", ["language"]),
        ("odd-language", ["language"]),
        ("no-org", ["organization_id"]),
        ("never-extracted", ["skills"]),
        ("odd-skills-raw", ["skills"]),
        ("awaiting-tag", ["skills"]),
        ("no-text-and-no-org", ["organization_id"]),
        ("many", ["summary", "sse", "language", "skills", "organization_id"]),
    ]
    # Each job comes back whole: the next steps read its posting text.
    by_id = {r["id"]: r for r in rows}
    for job, _needs in unprocessed:
        assert job.get("description") == by_id[job["id"]]["description"]


@pytest.mark.parametrize("failure", [None, RuntimeError("db down")])
def test_jobs_of_newly_sse_employers_are_restored_before_the_job_pass(monkeypatch, failure):
    """Restored jobs need their skills matched, so they must be in this job pass."""
    import utils.catch_up as cu

    order = []

    def restore(_supabase):
        order.append("restore")
        if failure:
            raise failure
        return 1

    monkeypatch.setattr(cu, "find_unprocessed_organizations", lambda: order.append("orgs") or [])
    monkeypatch.setattr(cu, "maintain_organization_duplicates", lambda **_: order.append("merge") or [])
    monkeypatch.setattr(cu, "review_parked_organizations", lambda **_: order.append("review") or [])
    monkeypatch.setattr(cu, "restore_gated_jobs", restore)
    monkeypatch.setattr(cu, "find_unprocessed_jobs", lambda: order.append("jobs") or [])

    cu.catch_up_unprocessed()

    assert order == ["orgs", "merge", "review", "restore", "jobs"]
