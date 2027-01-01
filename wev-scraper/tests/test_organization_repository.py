"""Tests for OrganizationRepository.

Validates: Requirements 2.5, 2.7
"""

from unittest.mock import MagicMock

from utils.organization_repository import (
    OrganizationRepository,
    escape_like,
    fields_changed,
    save_assessment_evidence,
    without_taken_name,
)

# ── escape_like ────────────────────────────────────────────────────────────────


class TestEscapeLike:
    def test_no_special_chars(self):
        assert escape_like("hello") == "hello"

    def test_escapes_percent(self):
        assert escape_like("100% Organic") == r"100\% Organic"

    def test_escapes_underscore(self):
        assert escape_like("test_name") == r"test\_name"

    def test_escapes_backslash(self):
        assert escape_like("foo\\bar") == r"foo\\bar"

    def test_mixed_special_chars(self):
        assert escape_like("100%_organic") == r"100\%\_organic"


# ── find_by_name_and_location ───────────────────────────────────────────────────


class TestFindByNameAndLocation:
    def test_with_location_matches(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = [{"id": 77}]
        query = MagicMock()
        query.ilike.return_value = query
        query.execute.return_value = resp
        sb.table.return_value.select.return_value = query
        repo = OrganizationRepository(sb)
        assert repo.find_by_name_and_location("Test Org", "Montreal, QC") == 77

    def test_no_match_returns_none(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = []
        query = MagicMock()
        query.ilike.return_value = query
        query.execute.return_value = resp
        sb.table.return_value.select.return_value = query
        repo = OrganizationRepository(sb)
        assert repo.find_by_name_and_location("Unknown Org", "Nowhere") is None

    def test_with_location_none_uses_or_filter(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = [{"id": 42}]
        query = MagicMock()
        query.ilike.return_value = query
        query.or_.return_value = query
        query.execute.return_value = resp
        sb.table.return_value.select.return_value = query

        repo = OrganizationRepository(sb)
        result = repo.find_by_name_and_location("Test Org", None)

        assert result == 42
        query.or_.assert_called_once_with("location.is.null,location.eq.")

    def test_with_empty_location_uses_or_filter(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = [{"id": 42}]
        query = MagicMock()
        query.ilike.return_value = query
        query.or_.return_value = query
        query.execute.return_value = resp
        sb.table.return_value.select.return_value = query

        repo = OrganizationRepository(sb)
        result = repo.find_by_name_and_location("Test Org", "")

        assert result == 42
        query.or_.assert_called_once_with("location.is.null,location.eq.")

    def test_db_error_returns_none(self):
        sb = MagicMock()
        sb.table.return_value.select.return_value.ilike.side_effect = Exception("DB down")
        repo = OrganizationRepository(sb)
        assert repo.find_by_name_and_location("Test Org", "QC") is None

    def test_db_error_in_or_path_returns_none(self):
        sb = MagicMock()
        select = sb.table.return_value.select.return_value
        select.ilike.return_value = select
        select.or_.side_effect = Exception("DB down")
        repo = OrganizationRepository(sb)
        assert repo.find_by_name_and_location("Test Org", None) is None

    def test_db_error_in_or_path_empty_location_returns_none(self):
        sb = MagicMock()
        select = sb.table.return_value.select.return_value
        select.ilike.return_value = select
        select.or_.side_effect = Exception("DB down")
        repo = OrganizationRepository(sb)
        assert repo.find_by_name_and_location("Test Org", "") is None


# ── find_by_name with special chars ─────────────────────────────────────────────


class TestFindByName:
    def test_percent_in_name_is_escaped(self):
        sb = MagicMock()
        # Force ILIKE fallback path (RPC unavailable in unit tests).
        sb.rpc.side_effect = Exception("no rpc")
        resp = MagicMock()
        resp.data = [{"id": 10, "name": "100% Organic", "location": "QC"}]
        sb.table.return_value.select.return_value.ilike.return_value.execute.return_value = resp
        repo = OrganizationRepository(sb)
        result = repo.find_by_name("100% Organic")
        assert len(result) == 1
        assert result[0]["id"] == 10
        sb.table.return_value.select.return_value.ilike.assert_called()
        args, _kwargs = sb.table.return_value.select.return_value.ilike.call_args
        assert args[1] == r"100\% Organic"

    def test_underscore_in_name_is_escaped(self):
        sb = MagicMock()
        sb.rpc.side_effect = Exception("no rpc")
        resp = MagicMock()
        resp.data = [{"id": 20, "name": "Test_Name", "location": "ON"}]
        sb.table.return_value.select.return_value.ilike.return_value.execute.return_value = resp
        repo = OrganizationRepository(sb)
        result = repo.find_by_name("Test_Name")
        assert len(result) == 1
        assert result[0]["id"] == 20
        args, _kwargs = sb.table.return_value.select.return_value.ilike.call_args
        assert args[1] == r"Test\_Name"

    def test_rpc_path_returns_alias_hits(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = [
            {
                "id": 212,
                "name": "Canadian Cancer Society",
                "alternative_names": ["Société canadienne du cancer"],
            }
        ]
        sb.rpc.return_value.execute.return_value = resp
        repo = OrganizationRepository(sb)
        result = repo.find_by_name("Société canadienne du cancer")
        assert result[0]["id"] == 212
        sb.table.assert_not_called()


class TestFindByDomain:
    def test_filters_to_matching_hostname(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = [
            {"id": 1, "name": "Mindrift", "website": "https://mindrift.ai"},
            {"id": 2, "name": "Other", "website": "https://notmindrift.ai"},
        ]
        sb.table.return_value.select.return_value.ilike.return_value.execute.return_value = resp
        repo = OrganizationRepository(sb)
        result = repo.find_by_domain("mindrift.ai")
        assert len(result) == 1
        assert result[0]["id"] == 1

    def test_empty_domain_returns_empty(self):
        sb = MagicMock()
        repo = OrganizationRepository(sb)
        assert repo.find_by_domain("") == []
        sb.table.assert_not_called()

    def test_db_error_returns_empty(self):
        sb = MagicMock()
        sb.table.return_value.select.return_value.ilike.side_effect = Exception("DB down")
        repo = OrganizationRepository(sb)
        assert repo.find_by_domain("mindrift.ai") == []

    def test_careers_subdomain_matches_apex_row(self):
        sb = MagicMock()
        apex = MagicMock()
        apex.data = [{"id": 10, "name": "Hatch", "website": "https://www.hatch.com"}]
        careers = MagicMock()
        careers.data = []
        # Query order: careers.hatch.com then parent hatch.com
        sb.table.return_value.select.return_value.ilike.return_value.execute.side_effect = [
            careers,
            apex,
        ]
        repo = OrganizationRepository(sb)
        result = repo.find_by_domain("careers.hatch.com")
        assert len(result) == 1
        assert result[0]["id"] == 10


def _make_repo_sb(data: list | None = None) -> MagicMock:
    """Build a Supabase mock with a query chain that always returns ``data``."""
    sb = MagicMock()
    resp = MagicMock()
    resp.data = data or []
    sb.table.return_value.select.return_value.is_.return_value.order.return_value.gt.return_value.limit.return_value.execute.return_value = resp
    return sb


# ── generated-column stripping ───────────────────────────────────────────────


class TestGeneratedColumnStripping:
    def test_insert_strips_generated_columns(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = [{"id": 5}]
        sb.table.return_value.insert.return_value.execute.return_value = resp
        repo = OrganizationRepository(sb)

        repo.insert(
            {
                "name": "Foo",
                "slug": "foo",
                "name_normalized": "foo",
                "alternative_names_normalized": ["foo"],
            }
        )

        forwarded = sb.table.return_value.insert.call_args[0][0]
        assert "name_normalized" not in forwarded
        assert "alternative_names_normalized" not in forwarded
        assert forwarded == {"name": "Foo", "slug": "foo"}

    def test_update_org_strips_generated_columns(self):
        sb = MagicMock()
        resp = MagicMock()
        resp.data = [{"id": 7}]
        sb.table.return_value.update.return_value.eq.return_value.execute.return_value = resp
        repo = OrganizationRepository(sb)

        repo.update_org(7, website="https://x.io", name_normalized="x")

        forwarded = sb.table.return_value.update.call_args[0][0]
        assert forwarded == {"website": "https://x.io"}

    def test_update_org_noop_when_only_generated_columns(self):
        sb = MagicMock()
        repo = OrganizationRepository(sb)

        repo.update_org(7, name_normalized="x", alternative_names_normalized=["x"])

        sb.table.return_value.update.assert_not_called()


# ── sse methods ─────────────────────────────────────────────────────────────

class TestSSEMethods:
    def test_fetch_unrated_orgs(self):
        sb = _make_repo_sb([{"id": 456, "name": "Test Org"}])
        repo = OrganizationRepository(sb)

        rows = repo.fetch_unrated_orgs(after_id=400, limit=10)

        assert rows == [{"id": 456, "name": "Test Org"}]
        sb.table.assert_called_with("organizations")
        sb.table.return_value.select.assert_called_with(
            "id, name, description, governance_subtype, website, values, "
            "municipality, province, location, language, sse_details"
        )


# ── save_assessment_evidence ──────────────────────────────────────────────────

_EVIDENCE = {
    "model": "gemini-test",
    "search_query": '"Park People" Toronto',
    "search_text": "Park People | https://parkpeople.ca\nParks for all.",
    "sources": [{"url": "https://parkpeople.ca", "title": "Park People", "preferred": True}],
    "values": {"status": "absent", "reason": "no_employer_pages"},
}


def test_save_assessment_evidence_writes_one_row():
    from utils.organization_repository import save_assessment_evidence

    client = MagicMock()
    assert save_assessment_evidence(client, 7, _EVIDENCE, ["sse_rating", "values_raw"]) is True

    client.table.assert_called_once_with("organization_assessment_evidence")
    row = client.table.return_value.insert.call_args[0][0]
    assert row == {
        "organization_id": 7,
        "fields_written": ["sse_rating", "values_raw"],
        "model": "gemini-test",
        "backend": None,
        "prompt_truncated": None,
        "search_query": '"Park People" Toronto',
        "search_text": _EVIDENCE["search_text"],
        "sources": _EVIDENCE["sources"],
        "values_evidence": _EVIDENCE["values"],
    }


def test_save_assessment_evidence_skips_when_nothing_was_read():
    from utils.organization_repository import save_assessment_evidence

    client = MagicMock()
    assert save_assessment_evidence(client, 7, None, ["name"]) is False
    assert save_assessment_evidence(client, 7, {"model": "m", "sources": []}, ["name"]) is False
    # Evidence alone is not enough: it must have produced at least one field.
    assert save_assessment_evidence(client, 7, _EVIDENCE, []) is False
    client.table.assert_not_called()


def test_save_assessment_evidence_never_raises():
    from utils.organization_repository import save_assessment_evidence

    client = MagicMock()
    client.table.return_value.insert.return_value.execute.side_effect = RuntimeError("down")
    assert save_assessment_evidence(client, 7, _EVIDENCE, ["name"]) is False


def test_save_assessment_evidence_keeps_values_evidence_only_when_values_were_written():
    from utils.organization_repository import save_assessment_evidence

    client = MagicMock()
    assert save_assessment_evidence(client, 7, _EVIDENCE, ["description_fr"]) is True
    assert client.table.return_value.insert.call_args[0][0]["values_evidence"] is None

    # Values evidence alone, for values this run did not write, is not saved.
    client = MagicMock()
    no_search = {**_EVIDENCE, "search_text": None}
    assert save_assessment_evidence(client, 7, no_search, ["description_fr"]) is False
    client.table.assert_not_called()


def test_fields_changed_leaves_out_carried_over_columns():
    org = {"name": "Co-op", "website": "https://coop.ca", "description": "Old", "sector_id": None}
    update = {"name": "Co-op", "website": "https://coop.ca", "description": "New", "sector_id": 4}
    assert fields_changed(org, update) == ["description", "sector_id"]


def test_fields_changed_counts_a_column_that_was_not_loaded():
    # description_fr was not fetched: a cleared or equal value can't be told apart.
    assert fields_changed({"name": "Co-op"}, {"name": "Co-op", "description_fr": None}) == ["description_fr"]


def _saved_row(evidence, fields):
    client = MagicMock()
    save_assessment_evidence(client, 7, evidence, fields)
    return client.table.return_value.insert.call_args.args[0]


def test_values_excerpt_is_kept_for_a_governance_only_write():
    evidence = {"search_text": None, "values": {"page_excerpt": "Only directors are members."}}
    row = _saved_row(evidence, ["governance_subtype", "sse_rating"])
    assert row["values_evidence"] == evidence["values"]


def test_values_evidence_is_left_out_when_neither_values_nor_governance_was_written():
    evidence = {"search_text": "read", "values": {"page_excerpt": "We value care."}}
    assert _saved_row(evidence, ["description"])["values_evidence"] is None


class TestNameAlreadyTaken:
    @staticmethod
    def _client(rows, own_location=None):
        sb = MagicMock()
        select = sb.table.return_value.select.return_value
        select.ilike.return_value.neq.return_value.execute.return_value.data = rows
        select.eq.return_value.execute.return_value.data = [{"location": own_location}]
        return sb

    def test_taken_name_is_left_out_and_the_rest_is_saved(self):
        sb = self._client([{"id": 9, "location": " Ottawa"}], own_location="ottawa")
        OrganizationRepository(sb).update_org(7, name="Turtle Centre (OTCC)", website="https://x.ca")
        sb.table.return_value.update.assert_called_once_with({"website": "https://x.ca"})

    def test_free_name_is_kept(self):
        updates = {"name": "Turtle Centre (OTCC)", "website": "https://x.ca"}
        assert without_taken_name(self._client([]), 7, updates) == updates

    def test_same_name_in_another_place_is_not_taken(self):
        sb = self._client([{"id": 9, "location": "Toronto"}], own_location="Ottawa")
        assert without_taken_name(sb, 7, {"name": "Arts Council (ACL)"}) == {"name": "Arts Council (ACL)"}
        moved = without_taken_name(sb, 7, {"name": "Arts Council (ACL)", "location": "Toronto"})
        assert moved == {"location": "Toronto"}

    def test_two_records_without_a_place_share_the_name(self):
        sb = self._client([{"id": 9, "location": ""}])
        assert without_taken_name(sb, 7, {"name": "Arts Council (ACL)"}) == {}

    def test_no_lookup_without_a_name(self):
        sb = MagicMock()
        assert without_taken_name(sb, 7, {"website": "https://x.ca"}) == {"website": "https://x.ca"}
        sb.table.assert_not_called()
