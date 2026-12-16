"""Tests for OrganizationResolver.

Validates: Requirements 2.2, 2.3, 2.4, 2.6, 2.7, 2.11
"""

from unittest.mock import MagicMock

from utils.organization_cache import OrganizationCache
from utils.organization_repository import OrganizationRepository
from utils.organization_resolver import OrganizationResolver


def _make_repo(**kwargs) -> MagicMock:
    repo = MagicMock(spec=OrganizationRepository)
    repo.find_by_name.return_value = kwargs.get("find_by_name", [])
    repo.find_by_domain.return_value = kwargs.get("find_by_domain", [])
    repo.slug_exists.return_value = kwargs.get("slug_exists", False)
    repo.find_existing_slugs.return_value = kwargs.get("find_existing_slugs", set())
    insert_val = kwargs.get("insert", {"id": 42})
    if isinstance(insert_val, Exception):
        repo.insert.side_effect = insert_val
    else:
        repo.insert.return_value = insert_val
    repo.find_by_name_and_location.return_value = kwargs.get("find_by_name_and_location")
    # Resolver identity search uses repo._supabase directly (not on the spec).
    sb = MagicMock()
    empty = MagicMock()
    empty.data = []
    sb.table.return_value.select.return_value.ilike.return_value.execute.return_value = empty
    # Bypass MagicMock(spec=...) attribute lock for private collaborator.
    object.__setattr__(repo, "_supabase", sb)
    return repo


def _make_resolver(repo=None, cache=None, assessor=None):
    if repo is None:
        repo = _make_repo()
    if cache is None:
        cache = OrganizationCache()
    return OrganizationResolver(repo=repo, cache=cache, assessor=assessor)


def _make_assessor(return_value):
    assessor = MagicMock()
    assessor.assess_and_build_row.return_value = return_value
    return assessor


# ── Cache hit path ────────────────────────────────────────────────────────────


class TestCacheHitPath:
    def test_cache_hit_returns_cached_id_without_db_call(self):
        cache = OrganizationCache()
        cache.set("test org", 99)

        repo = _make_repo()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        result = resolver.resolve("Test Org", "Montreal", "QC")

        assert result == 99
        repo.find_by_name.assert_not_called()


# ── DB match path ─────────────────────────────────────────────────────────────


class TestDBMatchPath:
    def test_single_compatible_match_returned_and_cached(self):
        org_rows = [{"id": 10, "name": "Test Org", "location": "Montreal QC"}]
        repo = _make_repo(find_by_name=org_rows)
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        result = resolver.resolve("Test Org", "Montreal", "QC")

        assert result == 10
        assert cache.get("test org") == 10

    def test_ambiguous_match_does_not_create(self):
        org_rows = [
            {"id": 10, "name": "Test Org", "location": "Montreal QC", "website": None},
            {"id": 11, "name": "Test Org", "location": "Toronto ON", "website": None},
        ]
        repo = _make_repo(find_by_name=org_rows, insert={"id": 99})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Test Org", "Montreal", "QC")

        assert result is None
        repo.insert.assert_not_called()

    def test_ambiguous_match_is_cached_as_blocked(self):
        org_rows = [
            {"id": 10, "name": "Test Org", "location": "Montreal QC", "website": None},
            {"id": 11, "name": "Test Org", "location": "Toronto ON", "website": None},
        ]
        repo = _make_repo(find_by_name=org_rows)
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        assert resolver.resolve("Test Org", "Montreal", "QC") is None
        assert resolver.resolve("Test Org", "Vancouver", "BC") is None

        assert repo.find_by_name.call_count == 1
        assert cache.is_blocked("test org")

    def test_no_candidates_falls_to_minimal(self):
        repo = _make_repo(find_by_name=[], insert={"id": 55})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Unknown Org", "City", "ON")

        assert result == 55

    def test_same_org_different_location_reuses_existing(self):
        """Mindrift in Québec and Mindrift in Toronto share one organization_id."""
        org_rows = [{"id": 107, "name": "Mindrift", "location": "Québec", "website": None}]
        repo = _make_repo(find_by_name=org_rows)
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        result = resolver.resolve("Mindrift", "Toronto", "ON")

        assert result == 107
        assert cache.get("mindrift") == 107
        repo.insert.assert_not_called()

    def test_national_org_same_domain_merges_across_cities(self):
        org_rows = [
            {
                "id": 107,
                "name": "Mindrift",
                "location": "Québec",
                "website": "https://mindrift.ai/",
            },
            {
                "id": 461,
                "name": "Mindrift",
                "location": "Toronto ON",
                "website": None,
            },
        ]
        repo = _make_repo(find_by_name=org_rows)
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "Mindrift",
            "Toronto",
            "ON",
            website="https://mindrift.ai",
        )

        assert result == 107
        repo.insert.assert_not_called()
        assert resolver._cache.get("mindrift|mindrift.ai") == 107

    def test_same_name_matching_domain_merges_to_domain_owner(self):
        org_rows = [
            {
                "id": 1,
                "name": "ABC Autobody",
                "location": "Québec",
                "website": "https://abcquebec.ca",
            },
            {
                "id": 2,
                "name": "ABC Autobody",
                "location": "Ontario",
                "website": "https://abcautobodyontario.ca",
            },
        ]
        repo = _make_repo(find_by_name=org_rows, insert={"id": 99})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "ABC Autobody",
            "Toronto",
            "ON",
            website="https://abcautobodyontario.ca",
        )

        assert result == 2
        repo.insert.assert_not_called()

    def test_same_name_conflicting_domain_vs_single_candidate_allows_create(self):
        org_rows = [
            {
                "id": 1,
                "name": "ABC Autobody",
                "location": "Québec",
                "website": "https://abcquebec.ca",
            },
        ]
        repo = _make_repo(find_by_name=org_rows, insert={"id": 99})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "ABC Autobody",
            "Toronto",
            "ON",
            website="https://abcautobodyontario.ca",
        )

        assert result == 99
        repo.insert.assert_called_once()

    def test_domain_aware_cache_does_not_reuse_across_conflicting_domains(self):
        """Same scrape session: Quebec domain then Ontario domain must not share cache."""
        quebec_row = {
            "id": 1,
            "name": "ABC Autobody",
            "location": "Québec",
            "website": "https://abcquebec.ca",
        }
        repo = _make_repo(find_by_name=[quebec_row])
        repo.insert.side_effect = [{"id": 99}]
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        first = resolver.resolve(
            "ABC Autobody",
            "Montreal",
            "QC",
            website="https://abcquebec.ca",
        )
        second = resolver.resolve(
            "ABC Autobody",
            "Toronto",
            "ON",
            website="https://abcautobodyontario.ca",
        )

        assert first == 1
        assert second == 99
        assert cache.get("abc autobody|abcquebec.ca") == 1
        assert cache.get("abc autobody|abcautobodyontario.ca") == 99
        assert cache.get("abc autobody") is None
        repo.insert.assert_called_once()

    def test_ambiguous_without_domain_evidence_does_not_merge_or_create(self):
        org_rows = [
            {
                "id": 1,
                "name": "ABC Autobody",
                "location": "Québec",
                "website": "https://abcquebec.ca",
            },
            {
                "id": 2,
                "name": "ABC Autobody",
                "location": "Ontario",
                "website": "https://abcautobodyontario.ca",
            },
        ]
        repo = _make_repo(find_by_name=org_rows, insert={"id": 99})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("ABC Autobody", "Toronto", "ON")

        assert result is None
        repo.insert.assert_not_called()

    def test_multi_match_all_domains_conflict_allows_create(self):
        """Third same-name employer with its own domain is a new org, not blocked."""
        org_rows = [
            {
                "id": 1,
                "name": "ABC Autobody",
                "location": "Québec",
                "website": "https://abcquebec.ca",
            },
            {
                "id": 2,
                "name": "ABC Autobody",
                "location": "Ontario",
                "website": "https://abcautobodyontario.ca",
            },
        ]
        repo = _make_repo(find_by_name=org_rows, insert={"id": 99})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "ABC Autobody",
            "Toronto",
            "ON",
            website="https://abc-third.ca",
        )

        assert result == 99
        repo.insert.assert_called_once()

    def test_multi_match_partial_domain_still_blocks(self):
        """If any same-name candidate lacks domain evidence, stay ambiguous."""
        org_rows = [
            {
                "id": 1,
                "name": "ABC Autobody",
                "location": "Québec",
                "website": "https://abcquebec.ca",
            },
            {
                "id": 2,
                "name": "ABC Autobody",
                "location": "Ontario",
                "website": None,
            },
        ]
        repo = _make_repo(find_by_name=org_rows, insert={"id": 99})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "ABC Autobody",
            "Toronto",
            "ON",
            website="https://abc-third.ca",
        )

        assert result is None
        repo.insert.assert_not_called()

    def test_llm_retry_ambiguous_with_identity_creates_new_org(self):
        """With identity tracking, ambiguous name match but unique identity creates new org."""
        org_rows = [
            {
                "id": 1,
                "name": "ABC Autobody",
                "location": "Québec",
                "website": "https://abcquebec.ca",
            },
            {
                "id": 2,
                "name": "ABC Autobody",
                "location": "Ontario",
                "website": "https://abcautobodyontario.ca",
            },
        ]
        assessor_result = {
            "name": "ABC Autobody",
            "slug": "abc-autobody",
            "location": "Toronto ON",
            "website": "https://facebook.com/abc-third",
            "description": None,
            "mission_statement": None,
            "values": None,
            "values_list": [],
            "values_rated": None,
            "sse_rating": "no",
            "is_sse": False,
            "sse_details": None,
        }
        repo = _make_repo(find_by_name=org_rows, insert={"id": 99})
        # Mock find_by_identity to return no matches (unique identity)
        repo.find_by_identity = MagicMock(return_value=[])
        assessor = _make_assessor(assessor_result)
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=assessor)

        result = resolver.resolve(
            "ABC Autobody",
            "Toronto",
            "ON",
            website="https://abc-third.ca",
            job_title="Tech",
            description="desc",
        )

        # With identity tracking, unique Facebook URL creates new org
        assert result == 99
        repo.insert.assert_called_once()

    def test_alias_match_reuses_org(self):
        """Scraped aka name should reuse org that lists it in alternative_names."""
        org_rows = [
            {
                "id": 212,
                "name": "Canadian Cancer Society",
                "location": "Toronto ON",
                "website": "https://cancer.ca",
                "alternative_names": ["Société canadienne du cancer"],
            }
        ]
        repo = _make_repo(find_by_name=org_rows)
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "Société canadienne du cancer",
            "Montreal",
            "QC",
            website="https://cancer.ca",
        )

        assert result == 212
        repo.insert.assert_not_called()

    def test_domain_only_different_name_does_not_reuse(self):
        """Job name Acme + mindrift.ai must not attach to Mindrift org."""
        mindrift = {
            "id": 107,
            "name": "Mindrift",
            "location": "Québec",
            "website": "https://mindrift.ai",
        }
        repo = _make_repo(
            find_by_name=[],
            find_by_domain=[mindrift],
            insert={"id": 99},
        )
        resolver = _make_resolver(repo=repo, assessor=None)

        # Identity search goes through repo._supabase; return the Mindrift row.
        execute = MagicMock()
        execute.data = [mindrift]
        repo._supabase.table.return_value.select.return_value.ilike.return_value.execute.return_value = (
            execute
        )

        result = resolver.resolve(
            "Acme Corp",
            "Toronto",
            "ON",
            website="https://mindrift.ai",
        )

        assert result == 99
        repo.insert.assert_called_once()

    def test_shared_domain_is_ignored_as_merge_evidence(self):
        other = {
            "id": 50,
            "name": "Other Org",
            "location": "Toronto ON",
            "website": "https://facebook.com/other",
        }
        repo = _make_repo(
            find_by_name=[],
            find_by_domain=[other],
            insert={"id": 99},
        )
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "Acme Corp",
            "Toronto",
            "ON",
            website="https://facebook.com/acme",
        )

        assert result == 99
        repo.find_by_domain.assert_not_called()
        repo.insert.assert_called_once()

    def test_llm_path_persists_shared_ctx_website_for_identity(self):
        """Context website (even shared host) is now persisted for org identity tracking."""
        assessor_result = {
            "name": "Acme Corp",
            "slug": "acme-corp",
            "location": "Toronto ON",
            "website": None,
            "description": None,
            "mission_statement": None,
            "values": None,
            "values_list": [],
            "values_rated": None,
            "sse_rating": "no",
            "is_sse": False,
            "sse_details": None,
        }
        assessor = _make_assessor(assessor_result)
        repo = _make_repo(find_by_name=[], insert={"id": 77})
        # Mock find_by_identity to return no matches
        repo.find_by_identity = MagicMock(return_value=[])
        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=assessor
        )

        result = resolver.resolve(
            "Acme Corp",
            "Toronto",
            "ON",
            website="https://facebook.com/acme",
            job_title="Engineer",
            description="desc",
        )

        assert result == 77
        # Context website is now persisted for identity tracking
        assert repo.insert.call_args[0][0].get("website") == "https://facebook.com/acme"

    def test_province_substring_does_not_inflate_score(self):
        resolver = _make_resolver(assessor=None)
        org = {"id": 1, "name": "Test Org", "location": "Montreal QC", "website": None}
        from utils.organization_resolver import JobContext

        ctx = JobContext(
            raw_name="Test Org",
            municipality="Montreal",
            province="on",
            location=None,
            website=None,
            job_title=None,
            description=None,
            job_id=None,
        )
        # Name match (50) + municipality (5) only — province "on" must not
        # match the letters inside "montreal".
        assert resolver._score_organization_match(org, ctx) == 55

    def test_subdomain_does_not_conflict_with_apex(self):
        org_rows = [
            {
                "id": 10,
                "name": "Hatch",
                "location": "Mississauga ON",
                "website": "https://www.hatch.com",
            },
        ]
        repo = _make_repo(find_by_name=org_rows)
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "Hatch",
            "Mississauga",
            "ON",
            website="https://careers.hatch.com",
        )

        assert result == 10
        repo.insert.assert_not_called()

    def test_minimal_fallback_accepts_shared_website_for_identity(self):
        """Minimal fallback now accepts shared website for org identity tracking."""
        repo = _make_repo(find_by_name=[], insert={"id": 55})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve(
            "Unknown Org",
            "City",
            "ON",
            website="https://facebook.com/unknown-org",
        )

        assert result == 55
        row = repo.insert.call_args[0][0]
        # Context website is now persisted for identity tracking
        assert row.get("website") == "https://facebook.com/unknown-org"


# ── LLM success path ──────────────────────────────────────────────────────────


class TestLLMSuccessPath:
    def test_llm_success_inserts_new_org_and_caches(self):
        assessor_result = {
            "name": "Le Depot Community",
            "slug": "le-depot-community",
            "location": "Montreal QC",
            "website": "https://depot.ca",
            "description": "A community food centre",
            "mission_statement": None,
            "governance_subtype": "GOV_4_1_MEMBER_NPO",
            "values": None,
            "values_list": [],
            "values_rated": None,
            "sse_rating": "no",
            "is_sse": False,
            "sse_details": None,
        }
        assessor = _make_assessor(assessor_result)
        repo = _make_repo(find_by_name=[], insert={"id": 201})
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=assessor)

        result = resolver.resolve("Le Depot", "Montreal", "QC", job_title="Food Coordinator", description="description here")

        assert result == 201
        assert cache.get("le depot") == 201
        assessor.assess_and_build_row.assert_called_once()

    def test_llm_slug_empty_uses_canonical_name(self):
        assessor_result = {
            "name": "My New Org",
            "slug": "",
            "location": "City QC",
            "website": None,
            "description": None,
            "mission_statement": None,
            "values": None,
            "values_list": [],
            "values_rated": None,
            "sse_rating": "no",
            "is_sse": False,
            "sse_details": None,
        }
        assessor = _make_assessor(assessor_result)
        repo = _make_repo(find_by_name=[], slug_exists=False, insert={"id": 300})
        resolver = OrganizationResolver(repo=repo, cache=OrganizationCache(), assessor=assessor)

        result = resolver.resolve("My New Org", "City", "QC")

        assert result == 300
        # Should check slug against "my-new-org" (from canonical_name, not empty slug)
        repo.slug_exists.assert_called_with("my-new-org")


# ── Exact name+location duplicate-guard conflict path ─────────────────────────


class TestIdentityConflictPath:
    def test_insert_conflict_reselects_and_returns_existing(self):
        repo = _make_repo(
            find_by_name=[],
            insert=Exception("duplicate key value violates unique constraint"),
            find_by_name_and_location=55,
        )
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Existing Org", "Montreal", "QC")

        assert result == 55
        repo.find_by_name_and_location.assert_called_once_with("Existing Org", "Montreal QC")

    def test_insert_conflict_without_reselect_returns_none(self):
        repo = _make_repo(
            find_by_name=[],
            insert=Exception(
                'duplicate key value violates unique constraint "organizations_identity_key"'
            ),
            find_by_name_and_location=None,
        )
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Existing Org", "Montreal", "QC")

        assert result is None
        repo.find_by_name_and_location.assert_called_once()

    def test_slug_conflict_retries_with_new_slug(self):
        repo = _make_repo(
            find_by_name=[],
            find_by_name_and_location=None,
            find_existing_slugs=set(),
        )
        state = {"inserts": 0}
        inserted_slugs: list[str] = []
        repo.slug_exists.side_effect = (
            lambda slug: slug == "slug-race-org" and state["inserts"] > 0
        )

        def insert_row(row):
            # Capture now — resolver mutates the same row dict on retry.
            inserted_slugs.append(row["slug"])
            state["inserts"] += 1
            if state["inserts"] == 1:
                raise Exception(
                    'duplicate key value violates unique constraint "organizations_slug_key"'
                )
            return {"id": 88}

        repo.insert.side_effect = insert_row
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Slug Race Org", "City", "ON")

        assert result == 88
        assert state["inserts"] == 2
        assert inserted_slugs[0] == "slug-race-org"
        assert inserted_slugs[1] != inserted_slugs[0]

    def test_slug_detail_conflict_retries_with_new_slug(self):
        """Postgres DETAIL Key (slug)=... must classify as slug, not identity."""
        repo = _make_repo(
            find_by_name=[],
            find_by_name_and_location=None,
            find_existing_slugs=set(),
        )
        state = {"inserts": 0}
        inserted_slugs: list[str] = []
        repo.slug_exists.side_effect = (
            lambda slug: slug == "slug-race-org" and state["inserts"] > 0
        )

        def insert_row(row):
            inserted_slugs.append(row["slug"])
            state["inserts"] += 1
            if state["inserts"] == 1:
                raise Exception(
                    "duplicate key value violates unique constraint "
                    "DETAIL:  Key (slug)=(slug-race-org) already exists."
                )
            return {"id": 89}

        repo.insert.side_effect = insert_row
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Slug Race Org", "City", "ON")

        assert result == 89
        assert state["inserts"] == 2
        assert inserted_slugs[0] != inserted_slugs[1]
        repo.find_by_name_and_location.assert_not_called()

    def test_non_duplicate_insert_error_returns_none(self):
        repo = _make_repo(
            find_by_name=[],
            insert=Exception("connection timeout"),
        )
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Some Org", "City", "ON")

        assert result is None


# ── LLM failure path ──────────────────────────────────────────────────────────


class TestLLMFailurePath:
    def test_llm_none_result_uses_minimal_fallback(self):
        assessor = _make_assessor(None)
        repo = _make_repo(find_by_name=[], insert={"id": 500})
        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=assessor
        )

        result = resolver.resolve("Some Org", "City", "ON", job_title="Title", description="desc")

        assert result == 500

    def test_assessor_none_skips_llm_goes_to_minimal(self):
        repo = _make_repo(find_by_name=[], insert={"id": 600})
        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=None
        )

        result = resolver.resolve("Some Org", "City", "ON")

        assert result == 600

    def test_minimal_uses_repo_slug_exists(self):
        repo = _make_repo(find_by_name=[], slug_exists=True, find_existing_slugs={"minimal-org-2"}, insert={"id": 700})
        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=None
        )

        result = resolver.resolve("Minimal Org", "City", "ON")

        assert result == 700
        repo.slug_exists.assert_called()
        repo.find_existing_slugs.assert_called()

    def test_find_available_slug_empty_base_uses_seed(self):
        repo = _make_repo(find_by_name=[], slug_exists=False, find_existing_slugs=set(), insert={"id": 800})
        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=None
        )
        result = resolver.resolve("!!!", "Gatineau", "QC", job_id="seed-val")
        assert result == 800
        slug_arg = repo.slug_exists.call_args[0][0]
        assert "unnamed" in slug_arg


# ── Unexpected exception path ─────────────────────────────────────────────────


class TestUnexpectedExceptionPath:
    def test_unexpected_exception_logs_error_and_returns_none(self, caplog):
        import logging

        repo = _make_repo()
        repo.find_by_name.side_effect = RuntimeError("something exploded")
        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=None
        )

        with caplog.at_level(logging.ERROR):
            result = resolver.resolve("Some Org", "City", "ON", job_id="job-123")

        assert result is None
        assert any("job-123" in r.message for r in caplog.records)

    def test_unexpected_exception_does_not_raise(self):
        repo = _make_repo()
        repo.find_by_name.side_effect = RuntimeError("kaboom")
        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=None
        )

        result = resolver.resolve("Org", "City", "ON")
        assert result is None


# ── Same run dedup (requirement 2.11) ─────────────────────────────────────────


class TestSameRunDedup:
    def test_same_normalized_key_second_call_uses_cache(self):
        repo = _make_repo(find_by_name=[{"id": 77, "name": "Centraide", "location": "Montreal QC"}])
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        id1 = resolver.resolve("Centraide", "Montreal", "QC")
        id2 = resolver.resolve("Centraide", "Montreal", "QC")

        assert id1 == id2
        # Second call hit the cache — find_by_name only called once
        repo.find_by_name.assert_called_once()

    def test_same_org_different_location_second_call_uses_cache(self):
        repo = _make_repo(find_by_name=[{"id": 107, "name": "Mindrift", "location": "Québec"}])
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        id1 = resolver.resolve("Mindrift", "Québec", "QC")
        id2 = resolver.resolve("Mindrift", "Toronto", "ON")

        assert id1 == id2 == 107
        repo.find_by_name.assert_called_once()
        repo.insert.assert_not_called()


# ── Location-only path (no municipality/province) ─────────────────────────────


class TestLocationOnlyPath:
    def test_cache_hit_with_location_only(self):
        cache = OrganizationCache()
        cache.set("test org", 99)
        repo = _make_repo()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        result = resolver.resolve("Test Org", location="Montreal QC")

        assert result == 99
        repo.find_by_name.assert_not_called()

    def test_db_match_with_location_only(self):
        org_rows = [{"id": 10, "name": "Test Org", "location": "Montreal QC"}]
        repo = _make_repo(find_by_name=org_rows)
        cache = OrganizationCache()
        resolver = OrganizationResolver(repo=repo, cache=cache, assessor=None)

        result = resolver.resolve("Test Org", location="Montreal QC")

        assert result == 10
        assert cache.get("test org") == 10

    def test_different_location_still_reuses_single_name_match(self):
        org_rows = [{"id": 10, "name": "Test Org", "location": "Vancouver BC"}]
        repo = _make_repo(find_by_name=org_rows)
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Test Org", location="Montreal QC")

        assert result == 10
        repo.insert.assert_not_called()

    def test_location_fallback_in_canonical_location(self):
        repo = _make_repo(find_by_name=[], insert={"id": 88})
        resolver = _make_resolver(repo=repo, assessor=None)

        result = resolver.resolve("Org", location="Montreal QC")

        assert result == 88
        # minimal inserts with canonical_loc="Montreal QC"
        repo.insert.assert_called_once()
        assert repo.insert.call_args[0][0]["location"] == "Montreal QC"


# ── LLM resolve path ────────────────────────────────────────────────────────────


class TestLLMResolvePath:
    _ASSESS_RESULT = {
        "name": "Test Org AI",
        "slug": "test-org-ai",
        "location": "City ON",
        "website": "https://test.ai",
        "description": "An AI org.",
        "mission_statement": None,
        "governance_subtype": "GOV_4_1_MEMBER_NPO",
        "values": "Values.",
        "values_list": ["Creativity"],
        "values_rated": [{"value": "Creativity", "rank": 1}],
        "sse_rating": "no",
        "is_sse": False,
        "sse_details": None,
    }

    def test_llm_resolve_saves_evidence_for_a_new_row(self):
        repo = _make_repo(insert={"id": 999})
        evidence = {"search_text": "snippets", "sources": []}
        assessor = MagicMock()
        assessor.assess_and_build_row.return_value = {**self._ASSESS_RESULT, "_evidence": evidence}

        resolver = OrganizationResolver(repo=repo, cache=OrganizationCache(), assessor=assessor)
        assert resolver.resolve("Test Org AI", "City", "ON") == 999

        inserted = repo.insert.call_args[0][0]
        assert "_evidence" not in inserted
        org_id, saved, fields = repo.save_assessment_evidence.call_args[0]
        assert (org_id, saved) == (999, evidence)
        assert set(fields) == set(inserted)

    def test_a_new_org_keeps_the_postings_spelling_as_an_alternative_name(self):
        repo = _make_repo(insert={"id": 999})
        assessor = MagicMock()
        assessor.assess_and_build_row.return_value = {**self._ASSESS_RESULT, "name": "Test Org"}

        resolver = OrganizationResolver(repo=repo, cache=OrganizationCache(), assessor=assessor)
        assert resolver.resolve("Test Org Inc.", "City", "ON") == 999
        inserted = repo.insert.call_args[0][0]
        assert inserted["name"] == "Test Org"
        assert inserted["alternative_names"] == ["Test Org Inc."]

    def test_no_alternative_name_when_the_posting_uses_the_same_name(self):
        repo = _make_repo(insert={"id": 999})
        assessor = MagicMock()
        assessor.assess_and_build_row.return_value = {**self._ASSESS_RESULT, "name": "Test Org AI"}

        resolver = OrganizationResolver(repo=repo, cache=OrganizationCache(), assessor=assessor)
        assert resolver.resolve("Test Org AI", "City", "ON") == 999
        assert "alternative_names" not in repo.insert.call_args[0][0]

    def test_llm_resolve_does_not_save_evidence_when_an_existing_org_wins(self):
        conflict = Exception('duplicate key value violates unique constraint "organizations_identity_unique_idx"')
        repo = _make_repo(insert=conflict, find_by_name_and_location=555)
        assessor = MagicMock()
        assessor.assess_and_build_row.return_value = {
            **self._ASSESS_RESULT, "_evidence": {"search_text": "snippets"}}

        resolver = OrganizationResolver(repo=repo, cache=OrganizationCache(), assessor=assessor)
        assert resolver.resolve("Test Org AI", "City", "ON") == 555
        repo.save_assessment_evidence.assert_not_called()

    def test_llm_resolve_success(self):
        repo = _make_repo(find_by_name=[], slug_exists=False, find_existing_slugs=set(), insert={"id": 999})
        assessor = MagicMock()
        assessor.assess_and_build_row.return_value = self._ASSESS_RESULT

        resolver = OrganizationResolver(
            repo=repo, cache=OrganizationCache(), assessor=assessor
        )

        result = resolver.resolve(
            "Test Org AI",
            "City",
            "ON",
            website="https://scraped-employer.example",
        )

        assert result == 999
        assessor.assess_and_build_row.assert_called_once()
        assert assessor.assess_and_build_row.call_args.kwargs["known_website"] == (
            "https://scraped-employer.example"
        )
        repo.insert.assert_called_once()

        call_kwargs = repo.insert.call_args[0][0]
        assert call_kwargs["name"] == "Test Org AI"
        assert call_kwargs["slug"] == "test-org-ai"
        assert call_kwargs["website"] == "https://test.ai"
        assert call_kwargs["governance_subtype"] == "GOV_4_1_MEMBER_NPO"
        assert "type" not in call_kwargs
        assert call_kwargs["values"] == "Values."
        assert call_kwargs["values_list"] == ["Creativity"]
        assert call_kwargs["values_rated"] == [{"value": "Creativity", "rank": 1}]
