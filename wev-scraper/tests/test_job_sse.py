"""Tests for job SSE eligibility gated on organization SSE."""

from unittest.mock import MagicMock

from utils.job_sse import (
    ORG_SSE_GATE_FLAG,
    ORG_SSE_GATE_REASON_PREFIX,
    annotate_sse_details_flags,
    apply_job_sse_org_gate,
    demote_org_job_sse,
    gated_sse_reasoning,
    job_sse_was_deferred,
    job_sse_was_gated,
    org_is_sse_from_job_row,
    resolve_job_is_sse,
)


def test_resolve_job_is_sse_requires_org_yes():
    assert resolve_job_is_sse(True, True) is True
    assert resolve_job_is_sse(True, False) is False
    assert resolve_job_is_sse(True, None) is None
    assert resolve_job_is_sse(False, True) is False
    assert resolve_job_is_sse(False, False) is False
    assert resolve_job_is_sse(False, None) is False
    assert resolve_job_is_sse(None, True) is None


def test_gate_helpers():
    assert job_sse_was_gated(True, False) is True
    assert job_sse_was_gated(True, True) is False
    assert job_sse_was_deferred(True, None) is True
    assert job_sse_was_deferred(True, False) is False
    flags = annotate_sse_details_flags(["a"], gated=True)
    assert flags == ["a", ORG_SSE_GATE_FLAG]
    assert gated_sse_reasoning("Mission-aligned role.", gated=True).startswith(
        ORG_SSE_GATE_REASON_PREFIX
    )
    assert gated_sse_reasoning("Mission-aligned role.", gated=False) == "Mission-aligned role."


def test_apply_job_sse_org_gate():
    resolved, flags, deferred = apply_job_sse_org_gate(
        proposed_is_sse=True, org_is_sse=False, flags=["x"]
    )
    assert resolved is False
    assert deferred is False
    assert ORG_SSE_GATE_FLAG in flags

    resolved, flags, deferred = apply_job_sse_org_gate(
        proposed_is_sse=True, org_is_sse=None
    )
    assert resolved is None
    assert deferred is True


def test_org_is_sse_from_job_row():
    assert org_is_sse_from_job_row({"organizations": {"is_sse": True}}) is True
    assert org_is_sse_from_job_row({"organizations": {"is_sse": False}}) is False
    assert org_is_sse_from_job_row({"organizations": {"is_sse": None}}) is None
    assert org_is_sse_from_job_row({"org_is_sse": True}) is True
    assert org_is_sse_from_job_row({}) is None
    assert org_is_sse_from_job_row(None) is None


def test_demote_org_job_sse():
    select_execute = MagicMock(return_value=MagicMock(data=[{"id": "a"}, {"id": "b"}]))
    select_eq_sse = MagicMock(return_value=MagicMock(execute=select_execute))
    select_eq_org = MagicMock(return_value=MagicMock(eq=select_eq_sse))
    select = MagicMock(return_value=MagicMock(eq=select_eq_org))

    update_execute = MagicMock(return_value=MagicMock(data=[{"id": "a"}, {"id": "b"}]))
    update_eq_sse = MagicMock(return_value=MagicMock(execute=update_execute))
    update_eq_org = MagicMock(return_value=MagicMock(eq=update_eq_sse))
    update = MagicMock(return_value=MagicMock(eq=update_eq_org))

    delete_execute = MagicMock(return_value=MagicMock(data=[]))
    delete_in = MagicMock(return_value=MagicMock(execute=delete_execute))
    delete = MagicMock(return_value=MagicMock(in_=delete_in))

    def table_side_effect(name):
        if name == "job_skills":
            return MagicMock(delete=delete)
        return MagicMock(select=select, update=update)

    supabase = MagicMock()
    supabase.table.side_effect = table_side_effect

    assert demote_org_job_sse(supabase, 7) == 2
    delete_in.assert_called_with("job_id", ["a", "b"])
    update.assert_called_with({"is_sse": False, "skills": []})
    update_eq_org.assert_called_with("organization_id", 7)
    update_eq_sse.assert_called_with("is_sse", True)

    assert demote_org_job_sse(supabase, None) == 0

    select_execute.side_effect = RuntimeError("db down")
    assert demote_org_job_sse(supabase, 7) == 0


def test_demote_org_job_sse_changes_nothing_when_tags_cannot_be_cleared(capsys):
    """A failed job_skills delete leaves the jobs SSE, so the next assessment
    retries; demoting anyway would strand their tag rows."""
    select_execute = MagicMock(return_value=MagicMock(data=[{"id": "a"}]))
    select = MagicMock(
        return_value=MagicMock(eq=MagicMock(return_value=MagicMock(
            eq=MagicMock(return_value=MagicMock(execute=select_execute))))))
    update = MagicMock()
    delete_in = MagicMock(return_value=MagicMock(execute=MagicMock(side_effect=RuntimeError("db down"))))
    delete = MagicMock(return_value=MagicMock(in_=delete_in))

    supabase = MagicMock()
    supabase.table.side_effect = lambda name: (
        MagicMock(delete=delete) if name == "job_skills" else MagicMock(select=select, update=update)
    )

    assert demote_org_job_sse(supabase, 7) == 0
    update.assert_not_called()
    assert "non-SSE org 7" in capsys.readouterr().out
