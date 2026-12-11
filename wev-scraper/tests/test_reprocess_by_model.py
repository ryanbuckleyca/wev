"""Tests for reprocess_by_model.py's --org-id selection."""

from unittest.mock import MagicMock, patch

import pytest

import reprocess_by_model as rbm


def test_parse_org_ids_absent_flag_is_none():
    assert rbm.parse_org_ids(["groq", "--limit", "5"]) is None


def test_parse_org_ids_accepts_commas_and_repeats_and_dedupes():
    assert rbm.parse_org_ids(["--org-id", "147,205", "--org-id", "251,147", "--yes"]) == [147, 205, 251]


@pytest.mark.parametrize("argv", [
    ["--org-id"],
    ["--org-id", "--yes"],
    ["--org-id", "abc"],
    ["--org-id", "0"],
    ["--org-id", "-3"],
    ["--org-id", ","],
])
def test_parse_org_ids_rejects_bad_values(argv):
    with pytest.raises(ValueError):
        rbm.parse_org_ids(argv)


def test_get_orgs_by_ids_keeps_requested_order_and_reports_missing(capsys):
    client = MagicMock()
    client.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(
        data=[{"id": 205, "name": "B"}, {"id": 147, "name": "A"}])
    with patch.object(rbm, "supabase", client):
        orgs = rbm.get_orgs_by_ids([147, 999, 205])

    client.table.return_value.select.return_value.in_.assert_called_once_with("id", [147, 999, 205])
    assert [o["id"] for o in orgs] == [147, 205]
    assert "999" in capsys.readouterr().out


def test_main_with_org_id_selects_by_id_not_by_model():
    with patch.object(rbm.sys, "argv", ["reprocess_by_model.py", "--org-id", "147,205", "--yes"]), \
         patch.object(rbm, "is_tavily_available", return_value=True), \
         patch.object(rbm, "get_orgs_by_ids", return_value=[]) as by_ids, \
         patch.object(rbm, "get_orgs_by_model") as by_model:
        rbm.main()

    by_ids.assert_called_once_with([147, 205])
    by_model.assert_not_called()


def test_main_rejects_a_bad_org_id_before_touching_the_database():
    with patch.object(rbm.sys, "argv", ["reprocess_by_model.py", "--org-id", "abc"]), \
         patch.object(rbm, "get_orgs_by_ids") as by_ids, pytest.raises(SystemExit):
        rbm.main()
    by_ids.assert_not_called()
