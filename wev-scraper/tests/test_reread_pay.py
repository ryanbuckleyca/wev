"""scripts/reread_pay: plan only real changes; interpreted ones wait for a person."""

import json
from unittest.mock import MagicMock, patch

from scripts import reread_pay


def _job(wage, unit=None, low=None, high=None, hours=None, sse=True):
    return {
        "id": "job-1", "job_title": "Coordinator", "organization": "Org", "is_sse": sse,
        "wage": wage, "unit_text": unit, "min_value": low, "max_value": high, "hours_per_week": hours,
    }


def test_a_plainly_read_fix_is_a_change():
    changes, to_confirm, refused = reread_pay.plan_changes([_job("$16.74/hour plus 4% vacation pay", "HOUR", 400, 1674)])
    assert (to_confirm, refused) == ([], [])
    assert changes[0]["new"] == {"unit_text": "HOUR", "min_value": 1674, "max_value": None, "hours_per_week": None}


def test_an_interpreted_fix_waits_for_confirmation():
    changes, to_confirm, refused = reread_pay.plan_changes([_job("$78-$80,000", "HOUR", 7800, 8_000_000)])
    assert (changes, refused) == ([], [])
    entry = to_confirm[0]
    assert entry["new"] == {"unit_text": "YEAR", "min_value": 7_800_000, "max_value": 8_000_000, "hours_per_week": None}
    assert entry["confirmed"] is False
    assert "78" in entry["why"]


def test_plan_leaves_out_a_posting_already_read_correctly():
    assert reread_pay.plan_changes([_job("25,53 $/heure", "HOUR", 2553)]) == ([], [], [])


def _fake_update(returned_rows):
    """A supabase stand-in recording the filters an update was sent with."""
    calls = []
    query = MagicMock()
    query.eq.side_effect = lambda field, value: calls.append(("eq", field, value)) or query
    query.is_.side_effect = lambda field, value: calls.append(("is", field, value)) or query
    query.execute.return_value.data = returned_rows
    client = MagicMock()
    client.table.return_value.update.return_value = query
    return client, calls


def _plan_file(tmp_path, changes=(), to_confirm=()):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"changes": list(changes), "to_confirm": list(to_confirm)}))
    return path


def test_apply_writes_only_where_wage_and_pay_are_unchanged(tmp_path):
    changes, _, _ = reread_pay.plan_changes([_job("$16.74/hour plus 4% vacation pay", "HOUR", 400, 1674)])
    client, calls = _fake_update([{"id": "job-1"}])
    with patch.object(reread_pay, "supabase", client):
        assert reread_pay.apply_plan(_plan_file(tmp_path, changes)) == 0
    sent = client.table.return_value.update.call_args.args[0]
    assert sent["min_value"] == 1674 and sent["max_value"] is None
    assert ("eq", "wage", "$16.74/hour plus 4% vacation pay") in calls
    assert ("eq", "min_value", 400) in calls
    assert ("is", "hours_per_week", "null") in calls


def test_apply_never_writes_an_unconfirmed_entry(tmp_path):
    _, to_confirm, _ = reread_pay.plan_changes([_job("$78-$80,000", "HOUR", 7800, 8_000_000)])
    client, _ = _fake_update([{"id": "job-1"}])
    with patch.object(reread_pay, "supabase", client):
        reread_pay.apply_plan(_plan_file(tmp_path, to_confirm=to_confirm))
    client.table.return_value.update.assert_not_called()


def test_apply_writes_a_confirmed_entry(tmp_path):
    _, to_confirm, _ = reread_pay.plan_changes([_job("$78-$80,000", "HOUR", 7800, 8_000_000)])
    to_confirm[0]["confirmed"] = True
    client, _ = _fake_update([{"id": "job-1"}])
    with patch.object(reread_pay, "supabase", client):
        assert reread_pay.apply_plan(_plan_file(tmp_path, to_confirm=to_confirm)) == 0
    sent = client.table.return_value.update.call_args.args[0]
    assert sent["unit_text"] == "YEAR"
    assert sent["compensation_meta"]["notes"].startswith("confirmed by a person: ")
    assert sent["compensation_meta"]["confidence"] == 1.0


def test_apply_skips_a_hand_correction_that_breaks_a_database_rule(tmp_path):
    _, to_confirm, _ = reread_pay.plan_changes([_job("$78-$80,000", "HOUR", 7800, 8_000_000)])
    to_confirm[0].update(confirmed=True)
    to_confirm[0]["new"]["min_value"] = 9_000_000  # above max_value
    client, _ = _fake_update([{"id": "job-1"}])
    with patch.object(reread_pay, "supabase", client):
        assert reread_pay.apply_plan(_plan_file(tmp_path, to_confirm=to_confirm)) == 1
    client.table.return_value.update.assert_not_called()


def test_apply_skips_a_posting_changed_since_the_plan(tmp_path):
    changes, _, _ = reread_pay.plan_changes([_job("$16.74/hour plus 4% vacation pay", "HOUR", 400, 1674)])
    client, _ = _fake_update([])
    with patch.object(reread_pay, "supabase", client):
        assert reread_pay.apply_plan(_plan_file(tmp_path, changes)) == 1


def test_a_held_guess_is_listed_for_confirmation():
    """A new posting saved with its guessed salary held back shows up to confirm."""
    changes, to_confirm, refused = reread_pay.plan_changes([_job("$78-$80,000")])
    assert (changes, refused) == ([], [])
    assert to_confirm[0]["new"]["min_value"] == 7_800_000
    assert to_confirm[0]["confirmed"] is False


def test_a_confirmed_salary_is_never_re_read():
    confirmed = {**_job("$16.74/hour plus 4% vacation pay", "HOUR", 400, 1674),
                 "compensation_meta": {"notes": "confirmed by a person: hand-corrected"}}
    assert reread_pay.plan_changes([confirmed]) == ([], [], [])


def test_apply_skips_a_posting_a_person_confirmed_since_the_plan(tmp_path):
    """Confirming changes only the note: an older plan must not write over it."""
    changes, _, _ = reread_pay.plan_changes([_job("$16.74/hour plus 4% vacation pay", "HOUR", 400, 1674)])
    client, calls = _fake_update([{"id": "job-1"}])
    with patch.object(reread_pay, "supabase", client):
        reread_pay.apply_plan(_plan_file(tmp_path, changes))
    assert ("is", "compensation_meta->>notes", "null") in calls


def test_apply_skips_a_plan_made_without_the_note(tmp_path):
    changes, _, _ = reread_pay.plan_changes([_job("$16.74/hour plus 4% vacation pay", "HOUR", 400, 1674)])
    del changes[0]["old_notes"]
    client, _ = _fake_update([{"id": "job-1"}])
    with patch.object(reread_pay, "supabase", client):
        assert reread_pay.apply_plan(_plan_file(tmp_path, changes)) == 1
    client.table.return_value.update.assert_not_called()
