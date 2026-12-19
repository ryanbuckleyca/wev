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


def _plan(tmp_path, plain=(), to_confirm=()):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"plain": list(plain), "to_confirm": list(to_confirm)}))
    return path


def test_similar_titles_wait_for_confirmation():
    plain, to_confirm = remove_reposts.plan_reposts(
        [_job("a", "09-04", job_title="Manager of Training"), _job("b", "12-01", job_title="Manager in Training")]
    )
    assert plain == [] and "title worded differently" in to_confirm[0]["why"]


def test_another_province_is_a_separate_opening_and_an_unknown_one_waits():
    no_city = {"location": None, "municipality": None}
    assert remove_reposts.plan_reposts(
        [_job("a", "09-04", **no_city, province="ON"), _job("b", "12-01", **no_city)]
    ) == ([], [])
    for a_prov, b_prov in ((None, "AB"), (None, None)):
        plain, to_confirm = remove_reposts.plan_reposts(
            [_job("a", "09-04", **no_city, province=a_prov), _job("b", "12-01", **no_city, province=b_prov)]
        )
        assert plain == [] and "province" in to_confirm[0]["why"]


def test_premarking_compares_the_whole_description():
    intro = "Our organization serves communities with inclusive programs. " * 50
    a = _job("a", "09-04", desc=intro + "You will drive the delivery van and load food boxes. " * 30)
    b = _job("b", "12-01", desc=intro + "You will lead fundraising campaigns and write grants. " * 30)
    _, to_confirm = remove_reposts.plan_reposts([a, b])
    assert to_confirm[0]["confirmed"] is False


def _apply(tmp_path, plain=(), to_confirm=(), current=None, removed=True):
    """Run apply_plan with rows as they are now (default: as planned)."""
    rows = current or {}
    def now(summary):
        return rows.get(summary["id"], {**summary, "job_title": "Child/Youth Care Worker", "province": "AB",
                                         "municipality": "Edmonton", "location": "Edmonton"})
    with patch.object(remove_reposts, "_current", side_effect=now), \
         patch.object(remove_reposts, "_remove", return_value=removed) as remove:
        code = remove_reposts.apply_plan(_plan(tmp_path, plain, to_confirm))
    return code, [c.args[1]["id"] for c in remove.call_args_list]


def test_apply_deletes_plain_and_confirmed_copies_only(tmp_path):
    plain, _ = remove_reposts.plan_reposts([_job("a", "09-04"), _job("b", "12-01")])
    _, unconfirmed = remove_reposts.plan_reposts([_job("c", "09-04", pay=2500), _job("d", "12-01", pay=2649)])
    assert _apply(tmp_path, plain, unconfirmed) == (0, ["a"])


def test_apply_skips_a_copy_changed_since_the_plan(tmp_path):
    plain, _ = remove_reposts.plan_reposts([_job("a", "09-04", updated_at="t1"), _job("b", "12-01")])
    assert _apply(tmp_path, plain, current={"a": None}) == (1, [])
    moved = {"id": "a", "listing_url": "https://example.org/a", "date_posted": "2026-09-04", "updated_at": "t2"}
    assert _apply(tmp_path, plain, current={"a": moved}) == (1, [])


def test_apply_rechecks_old_plain_entries_with_the_stricter_rules(tmp_path):
    plain, _ = remove_reposts.plan_reposts([_job("a", "09-04"), _job("b", "12-01")])
    other_title = {"id": "a", "listing_url": "https://example.org/a", "date_posted": "2026-09-04",
                   "job_title": "Child/Youth Care Worker (Nights)", "province": "AB",
                   "municipality": "Edmonton", "location": "Edmonton"}
    assert _apply(tmp_path, plain, current={"a": other_title}) == (1, [])


def test_apply_counts_a_copy_that_moved_during_removal_as_skipped(tmp_path):
    plain, _ = remove_reposts.plan_reposts([_job("a", "09-04"), _job("b", "12-01")])
    assert _apply(tmp_path, plain, removed=False) == (1, ["a"])


def test_remove_moves_sightings_back_when_the_delete_hits_nothing():
    client = MagicMock()
    table = client.table.return_value
    table.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = [
        {"id": 7}
    ]
    delete = table.delete.return_value.eq.return_value.eq.return_value.eq.return_value
    delete.execute.return_value.data = []
    with patch.object(remove_reposts, "supabase", client):
        ok = remove_reposts._remove("b", {"id": "a", "listing_url": "https://example.org/a", "date_posted": "2026-09-04"})
    assert ok is False
    assert [c.args[0] for c in table.update.call_args_list] == [{"job_id": "b"}, {"job_id": "a"}]


def test_remove_moves_every_page_of_sightings():
    """A copy with more sightings than one request returns still has them all moved."""
    client = MagicMock()
    table = client.table.return_value
    page = table.select.return_value.eq.return_value.order.return_value.limit.return_value
    first = list(range(1, remove_reposts.PAGE + 1))
    page.execute.return_value.data = [{"id": i} for i in first]
    page.gt.return_value.execute.return_value.data = [{"id": remove_reposts.PAGE + 1}]
    table.delete.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = [{"id": "a"}]
    with patch.object(remove_reposts, "supabase", client), patch.object(remove_reposts, "_move_bookmarks"):
        ok = remove_reposts._remove("b", {"id": "a", "listing_url": "https://example.org/a", "date_posted": "2026-09-04"})
    assert ok is True
    page.gt.assert_called_once_with("id", remove_reposts.PAGE)
    moved = [i for c in table.update.return_value.in_.call_args_list for i in c.args[1]]
    assert moved == first + [remove_reposts.PAGE + 1]
    assert all(c.args[0] == {"job_id": "b"} for c in table.update.call_args_list)
    # Both batches are sent, not just built: unsent ones would go with the copy.
    assert table.update.return_value.in_.return_value.execute.call_count == 2


def _bookmarks_client(on_copy, on_kept):
    client = MagicMock()
    table = client.table.return_value
    def select_eq(_col, value):
        if value == "a":  # bookmarks on the removed copy
            return MagicMock(execute=MagicMock(return_value=MagicMock(data=on_copy)))
        return MagicMock(eq=MagicMock(return_value=MagicMock(
            execute=MagicMock(return_value=MagicMock(data=on_kept)))))
    table.select.return_value.eq.side_effect = select_eq
    return client, table


def test_a_bookmark_on_the_copy_moves_to_the_kept_job():
    client, table = _bookmarks_client([{"user_id": "u1", "job_id": "a", "notes": "call Fri", "tags": ["x"]}], [])
    with patch.object(remove_reposts, "supabase", client):
        remove_reposts._move_bookmarks("b", "a")
    table.update.assert_called_once_with({"job_id": "b"})
    table.delete.assert_not_called()


def test_someone_who_saved_both_keeps_one_bookmark_with_both_notes_and_tags():
    client, table = _bookmarks_client(
        [{"user_id": "u1", "job_id": "a", "notes": "call Fri", "tags": ["x"]}],
        [{"user_id": "u1", "job_id": "b", "notes": None, "tags": ["y"]}],
    )
    with patch.object(remove_reposts, "supabase", client):
        remove_reposts._move_bookmarks("b", "a")
    table.update.assert_called_once_with({"notes": "call Fri", "tags": ["x", "y"]})
    table.delete.assert_called_once()
