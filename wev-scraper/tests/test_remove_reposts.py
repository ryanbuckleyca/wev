"""scripts/remove_reposts: find reposted ads; only plain or confirmed copies are deleted."""

import json
from unittest.mock import MagicMock, patch

from scripts import remove_reposts

DESC = "We are hiring a child and youth care worker to support young people in our group homes. " * 3


def _job(jid, day, city="Edmonton", desc=DESC, pay=2649, **extra):
    return {
        "id": jid, "organization_id": "o1", "organization": "MpowR", "job_title": "Child/Youth Care Worker",
        "is_sse": True, "listing_url": f"https://example.org/{jid}", "date_posted": f"2026-{day}",
        "scraped_at": f"2026-{day}", "location": city, "municipality": city, "province": "AB",
        "employment_type": "full_time", "description": desc, "unit_text": "HOUR", "min_value": pay,
        "max_value": None, **extra,
    }


def test_identical_copies_are_plain_and_the_newest_is_kept():
    plain, to_confirm = remove_reposts.plan_reposts([_job("a", "09-04"), _job("b", "12-01"), _job("c", "10-05")])
    assert to_confirm == []
    assert {e["remove"]["id"] for e in plain} == {"a", "c"}
    assert {e["keep"]["id"] for e in plain} == {"b"}


def test_another_city_is_a_separate_opening():
    assert remove_reposts.plan_reposts([_job("a", "09-04"), _job("b", "12-01", city="Wetaskiwin")]) == ([], [])


def test_a_changed_pay_waits_for_confirmation():
    plain, to_confirm = remove_reposts.plan_reposts([_job("a", "09-04", pay=2500), _job("b", "12-01")])
    assert plain == []
    assert to_confirm[0]["confirmed"] is False and "pay differs" in to_confirm[0]["why"]


def test_a_near_identical_rewording_is_premarked():
    plain, to_confirm = remove_reposts.plan_reposts([_job("a", "09-04", desc=DESC + " Apply by Friday."), _job("b", "12-01")])
    assert plain == []
    assert to_confirm[0]["confirmed"] is True and to_confirm[0]["premarked"] is True


def test_a_heavy_rewording_is_not_premarked():
    other = "Join our team as a relief worker on evenings and weekends, mentoring youth in crisis. " * 3
    _, to_confirm = remove_reposts.plan_reposts([_job("a", "09-04", desc=other), _job("b", "12-01")])
    assert to_confirm[0]["confirmed"] is False


def _client(found_rows):
    client = MagicMock()
    select = client.table.return_value.select.return_value.eq.return_value
    select.execute.return_value.data = found_rows
    return client


def _plan(tmp_path, plain=(), to_confirm=()):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"plain": list(plain), "to_confirm": list(to_confirm)}))
    return path


def test_apply_deletes_plain_and_confirmed_copies_only(tmp_path):
    plain, _ = remove_reposts.plan_reposts([_job("a", "09-04"), _job("b", "12-01")])
    _, unconfirmed = remove_reposts.plan_reposts([_job("c", "09-04", pay=2500), _job("d", "12-01", pay=2649)])
    row = {"listing_url": None, "date_posted": None}
    client = MagicMock()
    client.table.return_value.select.return_value.eq.side_effect = lambda _f, jid: MagicMock(
        execute=MagicMock(return_value=MagicMock(data=[{**row, "listing_url": f"https://example.org/{jid}",
                                                        "date_posted": {"a": "2026-09-04", "b": "2026-12-01"}.get(jid)}]))
    )
    with patch.object(remove_reposts, "supabase", client):
        assert remove_reposts.apply_plan(_plan(tmp_path, plain, unconfirmed)) == 0
    deleted = [c.args for c in client.table.return_value.delete.return_value.eq.call_args_list]
    assert deleted == [("id", "a")]
    # The copy's links move to the kept job before it is deleted.
    client.table.return_value.update.assert_called_once_with({"job_id": "b"})
    client.table.return_value.update.return_value.eq.assert_called_once_with("job_id", "a")


def test_apply_skips_a_copy_changed_since_the_plan(tmp_path):
    plain, _ = remove_reposts.plan_reposts([_job("a", "09-04"), _job("b", "12-01")])
    with patch.object(remove_reposts, "supabase", _client([])):
        assert remove_reposts.apply_plan(_plan(tmp_path, plain)) == 1
