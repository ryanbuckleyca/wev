"""Thin data-access layer for the organizations table.

Wraps Supabase client queries so OrganizationResolver can focus on
orchestration. Each method maps to one SQL operation — no orchestration,
no cache management, no logging beyond warning on unexpected DB errors.
"""

from __future__ import annotations

import logging
import re

from utils.organization_cache import (
    domains_match,
    evidence_domain_query_hosts,
    extract_domain,
)

logger = logging.getLogger(__name__)

_LIKE_SPECIAL = re.compile(r"[%_\\]")

_ORG_MATCH_COLUMNS = "id, name, location, website, alternative_names"

# DB-populated GENERATED ALWAYS columns — Postgres rejects any attempt to write
# them, so strip them from insert/update payloads before forwarding.
_GENERATED_ORG_COLUMNS = ("name_normalized", "alternative_names_normalized")


def _without_generated_columns(payload: dict) -> dict:
    """Drop generated columns so the DB stays responsible for populating them."""
    return {k: v for k, v in payload.items() if k not in _GENERATED_ORG_COLUMNS}


# Columns the values step's page text can back besides the values themselves:
# membership found there sets governance and can demote the SSE rating.
_GOVERNANCE_COLUMNS = frozenset({"governance_subtype", "governance_category", "is_sse", "sse_rating"})


def _values_back(evidence: dict, fields: list[str]) -> bool:
    if "values_raw" in fields:
        return True
    values = evidence.get("values")
    return bool(isinstance(values, dict) and values.get("page_excerpt") and _GOVERNANCE_COLUMNS & set(fields))


def fields_changed(org: dict, update: dict) -> list[str]:
    """The columns an update actually changes on *org*.

    assess_and_build_update also returns columns it only carries over (name,
    a kept description, the stored website); crediting the assessment with
    those would point a reviewer at evidence that did not produce them. A
    column *org* was not loaded with counts as changed: the stored value is
    unknown, and missing a write (a cleared value) is worse than crediting one.
    """
    return [key for key, value in update.items() if key not in org or value != org[key]]


def without_taken_name(client, org_id: int, updates: dict) -> dict:
    """*updates* without a new name that another organization already has.

    Names are unique per location, so one taken name would make the database
    refuse the whole update. The two records are left for the merge tool.
    """
    name = (updates.get("name") or "").strip()
    if not name:
        return updates
    same_name = (client.table("organizations").select("id, location")
                 .ilike("name", escape_like(name)).neq("id", org_id).execute()).data
    if not same_name:
        return updates
    if "location" in updates:
        location = updates["location"]
    else:
        own = client.table("organizations").select("location").eq("id", org_id).execute().data
        location = own[0].get("location") if own else None
    place = (location or "").strip().lower()
    taken = [row for row in same_name if (row.get("location") or "").strip().lower() == place]
    if not taken:
        return updates
    logger.warning("org_id=%s keeps its name: %r belongs to org_id=%s", org_id, name, taken[0]["id"])
    return {key: value for key, value in updates.items() if key != "name"}


def save_assessment_evidence(
    client, org_id: int, evidence: dict | None, fields_written,
) -> bool:
    """Store what the model read for one assessment of *org_id*.

    *evidence* is ``AssessedOrgResult["evidence"]``; *fields_written* are the
    organizations columns this assessment actually set, so each stored field
    can be checked against the evidence that produced it. Nothing is saved when
    the assessment wrote nothing. Never raises: losing the record must not stop
    the organization itself from being saved.
    """
    fields = sorted(set(fields_written or ()))
    if not evidence or not fields:
        return False
    row = {
        "organization_id": org_id,
        "fields_written": fields,
        "model": evidence.get("model"),
        "backend": evidence.get("backend"),
        "prompt_truncated": evidence.get("prompt_truncated"),
        "search_query": evidence.get("search_query"),
        "search_text": evidence.get("search_text"),
        "sources": evidence.get("sources") or [],
        # The values step runs every time, but its evidence only backs the
        # stored values when this run wrote them, or governance when its page
        # text can have confirmed or ruled out member voting.
        "values_evidence": evidence.get("values") if _values_back(evidence, fields) else None,
    }
    if not (row["search_text"] or row["values_evidence"]):
        return False
    try:
        client.table("organization_assessment_evidence").insert(row).execute()
        return True
    except Exception as exc:  # noqa: BLE001 - evidence is best effort
        logger.warning("save_assessment_evidence failed for org_id=%s: %s", org_id, exc)
        return False


def escape_like(s: str) -> str:
    """Escape % and _ for ILIKE so they're treated literally.

    PostgREST passes ILIKE values through to PostgreSQL, where % and _
    are LIKE wildcards. Backslash is Postgres's default escape character.
    """
    return _LIKE_SPECIAL.sub(lambda m: "\\" + m.group(0), s)


class OrganizationRepository:
    def __init__(self, supabase_client) -> None:
        self._supabase = supabase_client

    def find_by_name(self, name: str) -> list[dict]:
        """Match canonical name or alternative_names (case-insensitive exact)."""
        cleaned = (name or "").strip()
        if not cleaned:
            return []
        try:
            resp = self._supabase.rpc(
                "find_organizations_by_name",
                {"p_name": cleaned},
            ).execute()
            rows = getattr(resp, "data", None)
            if isinstance(rows, list):
                return rows
        except Exception as exc:
            logger.warning(
                "OrganizationRepository: find_organizations_by_name RPC failed for %r (%s); "
                "falling back to name ILIKE",
                name,
                exc,
            )
        try:
            resp = (
                self._supabase.table("organizations")
                .select(_ORG_MATCH_COLUMNS)
                .ilike("name", escape_like(cleaned))
                .execute()
            )
            return resp.data or []
        except Exception as exc:
            logger.warning("OrganizationRepository: find_by_name failed for %r: %s", name, exc)
            return []

    def find_by_domain(self, domain: str) -> list[dict]:
        """Find orgs whose website hostname matches ``domain`` (or a parent host).

        Callers should pass a normalized hostname (e.g. ``mindrift.ai``).
        ``careers.example.com`` also searches ``example.com`` so apex rows match.
        """
        cleaned = (domain or "").strip().lower()
        if not cleaned:
            return []
        try:
            by_id: dict[int, dict] = {}
            for host in evidence_domain_query_hosts(cleaned):
                resp = (
                    self._supabase.table("organizations")
                    .select(_ORG_MATCH_COLUMNS)
                    .ilike("website", f"%{escape_like(host)}%")
                    .execute()
                )
                for row in resp.data or []:
                    row_domain = extract_domain(row.get("website"))
                    if row_domain and domains_match(row_domain, cleaned):
                        by_id[row["id"]] = row
            return list(by_id.values())
        except Exception as exc:
            logger.warning(
                "OrganizationRepository: find_by_domain failed for %r: %s", domain, exc
            )
            return []

    def find_by_name_and_location(self, name: str, location: str | None = None) -> int | None:
        """Re-fetch an org ID by name + location after an insert conflict.

        Filters by location to match the unique index on (name, location) where
        both NULL and '' map to ''.
        """
        try:
            query = (
                self._supabase.table("organizations")
                .select("id")
                .ilike("name", escape_like(name.strip()))
            )
            if location is not None and location.strip():
                query = query.ilike("location", escape_like(location.strip()))
            else:
                # Both NULL and '' need to match because the unique identity index
                # treats them identically: coalesce(nullif(lower(btrim(location)), ''), '')
                query = query.or_("location.is.null,location.eq.")
            resp = query.execute()
            candidates = resp.data or []
            return candidates[0]["id"] if candidates else None
        except Exception as exc:
            logger.warning(
                "OrganizationRepository: find_by_name_and_location failed for %r: %s", name, exc
            )
            return None

    def slug_exists(self, slug: str) -> bool:
        try:
            resp = (
                self._supabase.table("organizations")
                .select("id")
                .eq("slug", slug)
                .execute()
            )
            return bool(resp.data)
        except Exception as exc:
            logger.warning(
                "OrganizationRepository: slug_exists failed for %r: %s", slug, exc
            )
            return False

    def find_existing_slugs(self, slugs: list[str]) -> set[str]:
        if not slugs:
            return set()
        try:
            resp = (
                self._supabase.table("organizations")
                .select("slug")
                .in_("slug", slugs)
                .execute()
            )
            return {row["slug"] for row in (resp.data or [])}
        except Exception as exc:
            logger.warning(
                "OrganizationRepository: find_existing_slugs failed: %s", exc
            )
            return set()

    def save_assessment_evidence(self, org_id: int, evidence: dict | None, fields_written) -> bool:
        return save_assessment_evidence(self._supabase, org_id, evidence, fields_written)

    def insert(self, row: dict) -> dict | None:
        row = _without_generated_columns(row)
        resp = self._supabase.table("organizations").insert(row).execute()
        data = (resp.data or [{}])[0] if resp.data else {}
        if data.get("id"):
            return data
        logger.warning(
            "OrganizationRepository: insert returned no id for %r — response data=%r",
            row.get("name"),
            resp.data,
        )
        return None

    def update_org(
        self,
        org_id: int,
        **updates,
    ) -> None:
        """Write arbitrary fields back to an organization row.

        Used by backfill Phase 2 to write values + SSE fields.
        """
        updates = _without_generated_columns(dict(updates))
        if not updates:
            return
        try:
            updates = without_taken_name(self._supabase, org_id, updates)
            if not updates:
                return
            resp = self._supabase.table("organizations").update(updates).eq("id", org_id).execute()
            if not resp.data:
                logger.warning(
                    "OrganizationRepository: update_org matched no rows for org_id=%s — updates=%s",
                    org_id, updates,
                )
        except Exception as exc:
            logger.error("OrganizationRepository: update_org failed for org_id=%s: %s", org_id, exc)
            raise

    def fetch_unrated_orgs(
        self,
        *,
        after_id: int = 0,
        limit: int = 50,
    ) -> list[dict]:
        """Fetch organizations with null sse_rating for Phase 2 backfill.

        Uses keyset pagination on id for consistency with Phase 1.

        Requirements: 5.5
        """
        try:
            resp = (
                self._supabase.table("organizations")
                .select(
                    "id, name, description, governance_subtype, website, values, "
                    "municipality, province, location, language, sse_details"
                )
                .is_("sse_rating", "null")
                .order("id")
                .gt("id", after_id)
                .limit(limit)
                .execute()
            )
            return resp.data or []
        except Exception as exc:
            logger.error(
                "OrganizationRepository: fetch_unrated_orgs failed: %s", exc,
            )
            raise
