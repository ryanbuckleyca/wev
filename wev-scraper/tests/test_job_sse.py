"""Tests for job SSE eligibility gated on organization SSE."""

import json
from unittest.mock import MagicMock

from utils.job_sse import (
    ORG_SSE_GATE_FLAG,
    ORG_SSE_GATE_REASON_PREFIX,
    ORG_SSE_RESTORED_FLAG,
    annotate_sse_details_flags,
    apply_job_sse_org_gate,
    demote_org_job_sse,
    gated_sse_reasoning,
    job_sse_was_deferred,
    job_sse_was_gated,
    org_is_sse_from_job_row,
    resolve_job_is_sse,
    restore_gated_jobs,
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


def _gated_job(job_id, **details):
    stored = {
        "confidence": 0.9,
        "reasoning": f"{ORG_SSE_GATE_REASON_PREFIX} Runs a food bank.",
        "flags": [ORG_SSE_GATE_FLAG, "model:m"],
        "reviewed": False,
        **details,
    }
    return {"id": job_id, "sse_details": json.dumps(stored)}


def _jobs_table(rows, *, fail_on=()):
    """Supabase stand-in: serves *rows* and records updates by job id."""
    updates = {}
    reads = MagicMock()
    for name in ("select", "eq", "order"):
        getattr(reads, name).return_value = reads
    reads.range.side_effect = lambda first, last: MagicMock(
        execute=lambda: MagicMock(data=rows[first:last + 1])
    )

    def update(payload):
        def by_id(_column, job_id):
            def execute():
                if job_id in fail_on:
                    raise RuntimeError("db down")
                updates[job_id] = payload
                return MagicMock(data=[{"id": job_id}])

            return MagicMock(eq=lambda *_: MagicMock(execute=execute))

        return MagicMock(eq=by_id)

    reads.update.side_effect = update
    supabase = MagicMock()
    supabase.table.return_value = reads
    return supabase, reads, updates


def test_restore_gated_jobs_undoes_the_employer_gate():
    supabase, reads, updates = _jobs_table([_gated_job("a")])

    assert restore_gated_jobs(supabase) == 1
    # Only non-SSE jobs of employers that are SSE now are looked at.
    reads.eq.assert_any_call("is_sse", False)
    reads.eq.assert_any_call("organizations.is_sse", True)

    assert updates["a"]["is_sse"] is True
    assert updates["a"]["skills"] is None  # null sends it to the ESCO tagger
    details = json.loads(updates["a"]["sse_details"])
    assert details["reasoning"] == "Runs a food bank."
    assert details["flags"] == ["model:m", ORG_SSE_RESTORED_FLAG]
    assert details["confidence"] == 0.9


def test_restore_gated_jobs_leaves_other_decisions_alone():
    supabase, _, updates = _jobs_table([
        _gated_job("model_said_no", flags=["model:m"]),
        _gated_job("reviewed_by_a_person", reviewed=True),
        {"id": "no_details", "sse_details": None},
        {"id": "unreadable", "sse_details": "not json"},
    ])

    assert restore_gated_jobs(supabase) == 0
    assert updates == {}


def test_restore_gated_jobs_can_be_limited_to_some_jobs():
    supabase, _, updates = _jobs_table([_gated_job("a"), _gated_job("b")])

    assert restore_gated_jobs(supabase, ["b"]) == 1
    assert list(updates) == ["b"]


def test_restore_gated_jobs_reads_every_page_and_survives_a_failed_write():
    rows = [_gated_job(i) for i in range(1002)]
    supabase, _, updates = _jobs_table(rows, fail_on={0})

    assert restore_gated_jobs(supabase) == 1001
    assert 1001 in updates
