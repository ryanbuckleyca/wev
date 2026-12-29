"""The sector re-sort keeps stored sectors unless the model names a different one,
and only writes a change while the organization is still in its old sector."""

import json
from unittest.mock import MagicMock, patch

import scripts.resort_org_sectors as rs

HOUSING = "housing-collective-real-estate"
SOCIAL = "social-health-care-services"


def _orgs():
    return [
        {"id": 1, "name": "Le Chaînon", "sector_id": HOUSING},
        {"id": 2, "name": "Bâtir son quartier", "sector_id": HOUSING},
        {"id": 3, "name": "Unsure", "sector_id": HOUSING},
        {"id": 4, "name": "Skipped by the model", "sector_id": HOUSING},
    ]


def test_changes_keep_the_sector_unless_a_different_one_is_named():
    changes, tally, listed = rs.changes_from(_orgs(), {1: SOCIAL, 2: HOUSING, 3: None})
    assert changes == [{"id": 1, "name": "Le Chaînon", "old": HOUSING, "new": SOCIAL}]
    assert tally == {"moved": 1, "unchanged": 1, "model gave no sector (kept)": 1, "no answer": 1}
    assert [e["id"] for e in listed["model gave no sector (kept)"]] == [3]


def test_plan_is_written_as_json_and_markdown(tmp_path):
    changes, tally, listed = rs.changes_from(_orgs(), {1: SOCIAL, 3: None})
    with patch.object(rs, "REVIEWS", tmp_path):
        path = rs.write_plan(changes, tally, "Housing", rs.Counter({1: 38}), listed)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["changes"][0]["new"] == SOCIAL and saved["changes"][0]["sse_postings"] == 38
    md = path.with_suffix(".md").read_text(encoding="utf-8")
    assert "Housing & Collective Real Estate → Social, Health & Care Services (1 organizations, 38 SSE postings)" in md
    assert "- Unsure (#3): stays Housing & Collective Real Estate" in md


def test_apply_only_writes_while_the_old_sector_is_stored(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"database": rs.database(), "changes": [
        {"id": 1, "name": "Le Chaînon", "old": HOUSING, "new": SOCIAL},
        {"id": 2, "name": "Moved since", "old": HOUSING, "new": SOCIAL},
        {"id": 3, "name": "Bad id", "old": HOUSING, "new": "not-a-sector"},
        {"id": 4, "name": "Edited to null", "old": HOUSING, "new": None},
    ]}))
    calls = []

    def table(_name):
        query = MagicMock()
        call = {"filters": []}
        query.update.side_effect = lambda values: (call.__setitem__("set", values), query)[1]
        query.eq.side_effect = lambda col, val: (call["filters"].append((col, val)), query)[1]

        def execute():
            calls.append(call)
            landed = ("id", 1) in call["filters"]  # org 2's sector changed since the plan
            return MagicMock(data=[{}] if landed else [])

        query.execute.side_effect = execute
        return query

    with patch.object(rs.supabase, "table", side_effect=table):
        assert rs.apply_plan(plan) == 1  # something was skipped
    assert calls == [
        {"set": {"sector_id": SOCIAL}, "filters": [("id", 1), ("sector_id", HOUSING), ("is_sse", True)]},
        {"set": {"sector_id": SOCIAL}, "filters": [("id", 2), ("sector_id", HOUSING), ("is_sse", True)]},
    ]  # a bad or empty sector id is never sent; an org no longer SSE is never moved


def test_both_spellings_of_apply_plan_count_as_writing():
    assert rs._writes(["--prod", "--apply-plan", "x.json"])
    assert rs._writes(["--prod", "--apply-plan=x.json"])
    assert not rs._writes(["--prod", "--sector", "housing-collective-real-estate"])


def test_a_sector_a_person_decided_is_never_moved():
    changes, tally, listed = rs.changes_from(_orgs(), {1: SOCIAL, 2: SOCIAL}, keep={2})
    assert [c["id"] for c in changes] == [1]
    assert [e["id"] for e in listed["kept by a person"]] == [2]
    assert tally["kept by a person"] == 1


def test_the_keep_list_holds_the_organizations_kept_in_housing():
    assert {2030, 2203} <= rs.kept_by_a_person()


def test_a_failed_update_does_not_stop_the_rest(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"database": rs.database(), "changes": [
        {"id": 1, "name": "Fails", "old": HOUSING, "new": SOCIAL},
        {"id": 2, "name": "Lands", "old": HOUSING, "new": SOCIAL},
    ]}))
    tried = []

    def table(_name):
        query = MagicMock()
        ids = []
        query.update.return_value = query
        query.eq.side_effect = lambda col, val: (ids.append(val) if col == "id" else None, query)[1]

        def execute():
            tried.append(ids[0])
            if ids[0] == 1:
                raise RuntimeError("network")
            return MagicMock(data=[{}])

        query.execute.side_effect = execute
        return query

    with patch.object(rs.supabase, "table", side_effect=table):
        assert rs.apply_plan(plan) == 1
    assert tried == [1, 2]


def test_an_unfinished_assessment_still_writes_the_plan_and_fails(tmp_path):
    assessor = MagicMock()
    assessor.return_value.assess_batch.side_effect = [{1: SOCIAL}, {}]
    with (patch.object(rs, "REVIEWS", tmp_path), patch.object(rs, "fetch_orgs", return_value=_orgs()),
          patch.object(rs, "sse_posting_counts", return_value=rs.Counter()),
          patch("utils.sector_assessor.SectorBatchAssessor", assessor)):
        assert rs.main(["--sector", HOUSING, "--batch-size", "2"]) == 1
    assert list(tmp_path.glob("sector_resort_*.json"))


def _plan(tmp_path, changes, database=None):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"database": database or rs.database(), "changes": changes}), encoding="utf-8")
    return plan


def test_a_plan_from_another_database_is_refused(tmp_path):
    plan = _plan(tmp_path, [{"id": 1, "name": "Le Chaînon", "old": HOUSING, "new": SOCIAL}], "other.supabase.co")
    table = MagicMock()
    with patch.object(rs.supabase, "table", table):
        assert rs.apply_plan(plan) == 1
    table.assert_not_called()


def test_apply_skips_an_organization_a_person_has_since_kept(tmp_path):
    plan = _plan(tmp_path, [{"id": 2030, "name": "Bellwoods", "old": HOUSING, "new": SOCIAL}])
    table = MagicMock()
    with patch.object(rs.supabase, "table", table):
        assert rs.apply_plan(plan) == 1
    table.assert_not_called()


def test_an_id_the_model_made_up_is_not_an_answer(tmp_path):
    assessor = MagicMock()
    # The second batch names org 1, which it was not given: its first answer stands.
    assessor.return_value.assess_batch.side_effect = [{1: SOCIAL, 2: HOUSING}, {1: HOUSING, 3: SOCIAL, 4: SOCIAL}]
    with (patch.object(rs, "REVIEWS", tmp_path), patch.object(rs, "fetch_orgs", return_value=_orgs()),
          patch.object(rs, "sse_posting_counts", return_value=rs.Counter()),
          patch("utils.sector_assessor.SectorBatchAssessor", assessor)):
        rs.main(["--sector", HOUSING, "--batch-size", "2"])
    saved = json.loads(next(tmp_path.glob("sector_resort_*.json")).read_text(encoding="utf-8"))
    assert {c["id"]: c["new"] for c in saved["changes"]} == {1: SOCIAL, 3: SOCIAL, 4: SOCIAL}


def test_batches_with_only_made_up_ids_count_as_no_answer(tmp_path):
    # Every batch names only ids it was not given: after three, the run stops
    # instead of spending a call on every remaining batch.
    orgs = [{"id": i, "name": f"Org {i}", "sector_id": HOUSING} for i in range(1, 6)]
    assessor = MagicMock()
    assessor.return_value.assess_batch.return_value = {999: SOCIAL}
    with (patch.object(rs, "REVIEWS", tmp_path), patch.object(rs, "fetch_orgs", return_value=orgs),
          patch.object(rs, "sse_posting_counts", return_value=rs.Counter()),
          patch("utils.sector_assessor.SectorBatchAssessor", assessor)):
        assert rs.main(["--sector", HOUSING, "--batch-size", "1"]) == 1
    assert assessor.return_value.assess_batch.call_count == 3


def test_a_failed_count_does_not_lose_the_plan(tmp_path):
    def table(_name):
        query = MagicMock()
        for name in ("select", "eq"):
            getattr(query, name).return_value = query
        query.execute.side_effect = RuntimeError("network")
        return query

    with patch.object(rs.supabase, "table", side_effect=table):
        counts = rs.sse_posting_counts([1])
    changes, tally, listed = rs.changes_from(_orgs(), {1: SOCIAL})
    with patch.object(rs, "REVIEWS", tmp_path):
        path = rs.write_plan(changes, tally, "Housing", counts, listed)
    assert "(#1, ? postings)" in path.with_suffix(".md").read_text(encoding="utf-8")


def test_two_plans_in_the_same_second_get_their_own_files(tmp_path):
    changes, tally, listed = rs.changes_from(_orgs(), {1: SOCIAL})
    with patch.object(rs, "REVIEWS", tmp_path):
        first = rs.write_plan(changes, tally, "Housing", rs.Counter(), listed)
        second = rs.write_plan(changes, tally, "Housing", rs.Counter(), listed)
    assert first != second and first.exists() and second.exists()


def test_a_keep_decision_made_during_apply_is_honoured(tmp_path):
    plan = _plan(tmp_path, [
        {"id": 1, "name": "First", "old": HOUSING, "new": SOCIAL},
        {"id": 2, "name": "Kept meanwhile", "old": HOUSING, "new": SOCIAL},
    ])
    keep_file = tmp_path / "keep.json"
    keep_file.write_text("{}")
    sent = []

    def table(_name):
        query = MagicMock()
        query.update.return_value = query
        query.eq.side_effect = lambda col, val: (sent.append(val) if col == "id" else None, query)[1]

        def execute():
            keep_file.write_text(json.dumps({"2": "a person decided"}))  # recorded mid-run
            return MagicMock(data=[{}])

        query.execute.side_effect = execute
        return query

    with patch.object(rs, "KEEP", keep_file), patch.object(rs.supabase, "table", side_effect=table):
        rs.apply_plan(plan)
    assert sent == [1]


def test_a_plan_name_another_run_holds_is_not_reused(tmp_path):
    changes, tally, listed = rs.changes_from(_orgs(), {1: SOCIAL})
    stamp = rs.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    (tmp_path / f"sector_resort_{stamp}.md").write_text("another run's report, its plan not written yet")
    with patch.object(rs, "REVIEWS", tmp_path):
        path = rs.write_plan(changes, tally, "Housing", rs.Counter(), listed)
    assert path.name != f"sector_resort_{stamp}.json"
    assert (tmp_path / f"sector_resort_{stamp}.md").read_text().startswith("another run")
