"""Find and process unprocessed orgs and jobs.

Reusable helpers used by scrape.py and by ad-hoc scripts like process_unprocessed.py.
- An "unprocessed job" lacks any of: summary, is_sse, valid language, skills,
  or organization_id. Skills uses the skills_raw / jobs.skills contract — see
  job_needs_skills. organization_id is resolved here, not left for a separate backfill.
- An "unprocessed organization" lacks any of: sector_id, governance_subtype,
  description_en/description_fr, valid language, or values_list

Organizations are assessed at most once per catch-up. Any attempt that does not
complete the org writes organizations.assessment_skip_reason, which parks the row
so later runs skip it instead of re-spending LLM credits. Admins clear the reason
from the admin organizations page to grant another attempt.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, NamedTuple, Tuple

from utils.db import fetch_all_rows, supabase
from utils.env import is_truthy_env
from utils.governance_taxonomy import EXCLUDED_SUBTYPE, resolve_governance
from utils.job_sse import restore_gated_jobs
from utils.log import scraper_log as _log

VALID_LANGUAGES = frozenset({"en", "fr", "bilingual"})
PAGE_SIZE = 1000

# Assessment ran but left the org short of complete. Written here rather than by
# the assessor, which cannot see what the DB already had.
SKIP_REASON_NO_NEW_FIELDS = "no_new_fields"
SKIP_REASON_PARTIAL_FILL = "partial_fill"
SKIP_REASON_EXCEPTION = "exception"
# Written by the 20260901120000 migration for the pre-existing backlog.
SKIP_REASON_INCOMPLETE_BACKLOG = "incomplete_backlog"
# Admin chose to stop surfacing this org in the review queue.
SKIP_REASON_IGNORED = "ignored"

DEFAULT_CATCH_UP_ORG_LIMIT = 20

_ORG_BOOL_FIELDS = frozenset({"is_sse"})
_ORG_LIST_FIELDS = frozenset({"values_list", "values_rated", "must_haves_met", "nice_to_haves_met", "skills"})
_ORG_LANGUAGE_FIELDS = frozenset({"language"})
# Published values (utils.org_values) are written as one unit, and only when the
# assessment actually checked them; see filter_assessment_update_fields.
_ORG_VALUES_GROUP = ("values_raw", "values_source_url", "values", "values_list", "values_rated")


def _is_org_field_missing(org: Dict[str, Any], field: str) -> bool:
    """Field-aware "is missing" predicate for org rows that matches the
    incomplete-record scan semantics, while preserving explicit booleans.
    """
    if field in _ORG_BOOL_FIELDS:
        return org.get(field) is None
    if field in _ORG_LANGUAGE_FIELDS:
        return org.get(field) not in VALID_LANGUAGES
    if field in _ORG_LIST_FIELDS:
        return not org.get(field)
    value = org.get(field)
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def esco_tagging_enabled() -> bool:
    """ESCO vector tagging is opt-in via ``SHOULD_TAG_SKILLS`` (skills_raw is separate)."""
    return is_truthy_env("SHOULD_TAG_SKILLS")


def job_needs_skills(job: Dict[str, Any]) -> bool:
    """True when this job still needs skills_raw extract and/or ESCO tagging.

    Contract:
    - no description → False (nothing to extract; matches _needs_skills_reextract guard)
    - ``skills_raw is None`` → never extracted (needs unified extract, then optional tag)
    - ``skills_raw == []`` (or only blank strings) → extract finished empty; done
    - phrases present + ``SHOULD_TAG_SKILLS`` off → raw extract is enough; done
    - phrases present + ``is_sse is False`` → non-SSE jobs are never ESCO/vectorized; done
    - phrases present + ``is_sse is None`` → defer ESCO (sse need keeps catch-up); recheck after classify
    - phrases present + ``is_sse is True`` + ``skills is None`` → awaiting ESCO tag
    - phrases present + ``skills == []`` → tagged, zero ESCO hits; done (durable)
    - phrases present + non-empty ``skills`` → tagged; done
    """
    if not (job.get("description") or "").strip():
        return False
    skills_raw = job.get("skills_raw")
    if skills_raw is None:
        return True
    if not isinstance(skills_raw, list):
        return True
    from utils.skill_quotes import skill_labels

    if not skill_labels(skills_raw):
        return False
    if not esco_tagging_enabled():
        return False
    # skills=[] (zero hits) or URI list → already through the tagger; durable.
    if job.get("skills") is not None:
        return False
    # Non-SSE jobs keep skills_raw but never ESCO / Jina vectorize.
    if job.get("is_sse") is False:
        return False
    if job.get("is_sse") is not True:
        # SSE still unknown — do not count as runnable ESCO work; the ``sse``
        # need keeps the job in catch-up until classify settles, then recheck.
        return False
    return True


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------


_JOB_COLUMNS = (
    "id, listing_url, summary, is_sse, language, skills, skills_raw, "
    "organization_id, job_title, organization, municipality, province, "
    "location, scraped_at"
)
# Rows per request when fetching posting text by id (keeps the URL short).
_DESCRIPTION_CHUNK = 100


def _job_needs(job: Dict[str, Any]) -> List[str]:
    """What this job is still missing. Reads the posting text for the skills check."""
    needs: List[str] = []
    if not (job.get("summary") or "").strip():
        needs.append("summary")
    if job.get("is_sse") is None:
        needs.append("sse")
    if job.get("language") not in VALID_LANGUAGES:
        needs.append("language")
    if job_needs_skills(job):
        needs.append("skills")
    if job.get("organization_id") is None:
        needs.append("organization_id")
    return needs


def _fetch_descriptions(ids: List[Any]) -> Dict[Any, Any]:
    """Posting text for these jobs, by id."""
    found: Dict[Any, Any] = {}
    for start in range(0, len(ids), _DESCRIPTION_CHUNK):
        chunk = ids[start:start + _DESCRIPTION_CHUNK]
        resp = supabase.table("jobs").select("id, description").in_("id", chunk).execute()
        for row in resp.data or []:
            found[row["id"]] = row.get("description")
    return found


def find_unprocessed_jobs() -> List[Tuple[Dict[str, Any], List[str]]]:
    """Return (job, needs[]) tuples for every job that is missing post-processing fields.

    Posting text is the largest column, so it is not read for every job. First
    every job is read without it; jobs that could still need something (with
    a stand-in text for the skills check) then get their real text, and the
    full check runs on those alone. Same answer as checking every job with
    its text, for far less data.
    """
    jobs: List[dict] = fetch_all_rows("jobs", _JOB_COLUMNS, order_by="scraped_at", desc=False)
    candidates = [j for j in jobs if _job_needs({**j, "description": "text"})]
    if not candidates:
        return []
    descriptions = _fetch_descriptions([j["id"] for j in candidates])
    unprocessed: List[Tuple[Dict[str, Any], List[str]]] = []
    for j in candidates:
        if j["id"] not in descriptions:
            continue  # deleted since the first read
        job = {**j, "description": descriptions[j["id"]]}
        needs = _job_needs(job)
        if needs:
            unprocessed.append((job, needs))
    return unprocessed


_DESCRIPTION_ABSENT_FLAG = "description via=absent"
_OWN_PAGES_UNREAD = "own_pages_unread"  # organization_assessment.OWN_PAGES_UNREAD
_DESCRIPTION_PAGES_UNREAD = "description_pages_unread"  # organization_assessment.DESCRIPTION_PAGES_UNREAD
_MEMBERSHIP_PREFIXES = ("membership=", "membership_source=", "membership_unverified")


def _description_checked_absent(org: Dict[str, Any]) -> bool:
    """The last assessment looked and found no description in the org's own words."""
    details = org.get("sse_details")
    flags = details.get("flags") if isinstance(details, dict) else None
    # Not when that assessment could not read the org's pages: nothing was checked.
    return (isinstance(flags, list) and _DESCRIPTION_ABSENT_FLAG in flags
            and _OWN_PAGES_UNREAD not in flags and _DESCRIPTION_PAGES_UNREAD not in flags)


def find_missing_org_fields(org: Dict[str, Any]) -> List[str]:
    """Return the required assessed fields this organization is still missing.

    An organization with no missing fields is complete and must never be queued
    for assessment.
    """
    needs: List[str] = []
    if not org.get("sector_id"):
        needs.append("sector_id")
    # Governance taxonomy replaced the legacy `type` axis as the required
    # governance field. EXCLUDED_NON_SSE counts as classified (non-SSE orgs are
    # complete); only a genuinely unclassified org (null subtype) needs assessment.
    if not org.get("governance_subtype"):
        needs.append("governance_subtype")
    # Descriptions are the organization's own words. One that publishes none
    # (checked: "description via=absent") is complete without one.
    if not _description_checked_absent(org):
        desc_en = org.get("description_en") or org.get("description")
        if not (desc_en or "").strip():
            needs.append("description_en")
        if not (org.get("description_fr") or "").strip():
            needs.append("description_fr")
    if org.get("language") not in VALID_LANGUAGES:
        needs.append("language")
    # No "values" need: most organizations publish no values list, and an empty
    # list is a complete answer. scripts/backfill_org_published_values.py fills
    # values_raw for rows never checked (values_raw IS NULL).
    return needs


def is_non_sse_org(org: Dict[str, Any]) -> bool:
    """Already assessed as not social economy.

    Such organizations stay out of the assessment backlog: re-assessing them
    spends model quota on employers outside the site's focus, and the sector
    list has no place for some of them (a provincial government, a city).
    """
    return org.get("governance_subtype") == EXCLUDED_SUBTYPE


def find_unprocessed_organizations(
    *, include_parked: bool = False
) -> List[Tuple[Dict[str, Any], List[str]]]:
    """Return (org, needs[]) tuples for organizations eligible for assessment.

    Eligible means incomplete, not parked, and not already assessed as non
    social economy (see ``is_non_sse_org``). A row is parked once
    assessment_skip_reason is set, which happens after any attempt that failed to
    complete it; only an admin (or include_parked) brings it back.
    """
    # Try full select first; fall back to the column set we know always exists.
    try:
        orgs: List[dict] = fetch_all_rows("organizations", "*", order_by="id", desc=False)
    except Exception as e:
        # Only swallow missing-column/schema errors; let auth/network errors bubble up.
        msg = str(e).lower()
        expected_failure = any(
            marker in msg for marker in ("column", "does not exist", "42703", "undefined")
        )
        if not expected_failure:
            raise
        orgs = fetch_all_rows(
            "organizations",
            "id,name,sector_id,governance_subtype,description,description_en,description_fr,website,location,is_sse,sse_rating,"
            "mission_statement,values_list,values_rated,language,municipality,province,"
            "lat,lng,geocode_accuracy_type,created_at,updated_at,slug,assessment_skip_reason",
            order_by="id",
            desc=False,
        )

    unprocessed: List[Tuple[Dict[str, Any], List[str]]] = []
    for o in orgs:
        # fetch_all_rows only supports equality filters, so parked rows are
        # filtered here rather than pushed down to PostgREST.
        if not include_parked and o.get("assessment_skip_reason") is not None:
            continue
        if is_non_sse_org(o):
            continue
        needs = find_missing_org_fields(o)
        if needs:
            unprocessed.append((o, needs))
    return unprocessed


def resolve_org_skip_reason(
    org: Dict[str, Any],
    outcome: Any,
    filtered: Dict[str, Any],
) -> str | None:
    """Decide what to write to assessment_skip_reason after one attempt.

    Returns None when the org came out complete (clearing any prior reason), or
    the reason that parks it for human review. Order-independent: it merges
    *filtered* over *org* itself rather than trusting the caller to have done so.

    Completeness is checked before "did we contribute anything", so an org that is
    already complete clears its reason even when the assessment had nothing new to
    add. Ordering it the other way parked rows an admin had just finished filling in.
    """
    if outcome.result is None:
        return outcome.skip_reason or SKIP_REASON_EXCEPTION
    if not find_missing_org_fields({**org, **filtered}):
        return None
    return SKIP_REASON_PARTIAL_FILL if filtered else SKIP_REASON_NO_NEW_FIELDS


@dataclass(frozen=True)
class OrgAssessmentWriteResult:
    """Result of filtering and persisting one assessment outcome."""

    filtered: Dict[str, Any]
    reason: str | None
    applied: bool


def _is_description_flag(flag: object) -> bool:
    return isinstance(flag, str) and (flag.strip().lower().startswith(("description via=", "description_"))
                                      or flag in (_OWN_PAGES_UNREAD, _DESCRIPTION_PAGES_UNREAD))


def _merged_description_flags(stored: list, result: list, org: Dict[str, Any], filtered: Dict[str, Any]) -> list:
    """The row's flags with this run's description provenance.

    When a locale is kept from the row (fill-only), its stored provenance
    stays and this run's flags are scoped to the locale it wrote: a source
    found for new English text must not certify the English already stored.
    """
    kept_locales = [lang for lang in ("en", "fr") if not _is_org_field_missing(org, f"description_{lang}")]
    written = [lang for lang in ("en", "fr") if f"description_{lang}" in filtered]
    if not (kept_locales and written):
        return [*(f for f in stored if not _is_description_flag(f)), *(f for f in result if _is_description_flag(f))]
    source = next((f.split("=", 1)[1] for f in result if isinstance(f, str) and f.startswith("description_source=")), None)
    new: list = []
    for lang in written:
        translated = f"description_translated={lang}"
        if translated in result:
            new.append(translated)
        elif source:
            new.append(f"description_source_{lang}={source}")
        new += [f for f in result if isinstance(f, str) and f.startswith(f"description_source_{lang}=")]
    replaced = tuple(f"description_translated={lang}" for lang in written) + tuple(
        f"description_source_{lang}=" for lang in written)
    old = [f for f in stored if not (isinstance(f, str) and (f.startswith(replaced) or f == _DESCRIPTION_ABSENT_FLAG))]
    return [*old, *dict.fromkeys(new)]


def filter_assessment_update_fields(
    org: Dict[str, Any],
    outcome: Any,
) -> Dict[str, Any]:
    """Return assessor DB fields to write — only those still missing on *org*."""
    from utils.organization_assessment import (
        AssessmentOutcome,
        _attach_org_language,
        _result_to_db_fields,
        keep_stored_membership,
        name_with_found_initials,
    )

    filtered: Dict[str, Any] = {}
    if not outcome.result:
        return filtered
    # A run that read none of the org's pages keeps its verified membership.
    outcome = AssessmentOutcome(keep_stored_membership(outcome.result, org), getattr(outcome, "skip_reason", None))
    db_fields = _result_to_db_fields(outcome.result)

    # Catch-up used to skip name-based language classification; LLM public_language
    # alone left French-named orgs (e.g. Habitations Les Trinitaires) with null language.
    # Do not seed draft["language"] from public_language — that short-circuits
    # classify_org_language. Pass public_language as the soft tiebreaker instead so a
    # French name can beat a soft English public_language guess.
    if _is_org_field_missing(org, "language"):
        draft = {
            "name": org.get("name") or outcome.result.get("canonical_name"),
            "website": db_fields.get("website") or org.get("website"),
            "language": None,
            "sse_details": dict(db_fields.get("sse_details") or {}),
        }
        _attach_org_language(
            draft,
            outcome.result.get("public_language"),
            fetch_web=False,
        )
        if draft.get("language"):
            db_fields["language"] = draft["language"]
        # Only fold language provenance into sse_details when the assessor already
        # produced one — avoid inventing an empty sse_details write.
        if "sse_details" in db_fields and isinstance(draft.get("sse_details"), dict):
            db_fields["sse_details"] = draft["sse_details"]

    for field_name, value in db_fields.items():
        if field_name in _ORG_VALUES_GROUP:
            continue
        if value is not None and _is_org_field_missing(org, field_name):
            filtered[field_name] = value

    saved_name = org.get("name") or ""
    if (name := name_with_found_initials(saved_name, outcome.result)) != saved_name:
        filtered["name"] = name

    # Description provenance goes with the row's existing sse_details (which
    # the fill-only filter above would otherwise keep as it was): either the
    # page a filled description came from, or that the org was checked and
    # publishes none, so it is complete without one.
    # A run that read none of the org's pages checked nothing: no absence is
    # recorded, so the org stays incomplete and is tried again.
    result_flags = outcome.result.get("flags") or []
    unread = _OWN_PAGES_UNREAD in result_flags or _DESCRIPTION_PAGES_UNREAD in result_flags
    description_missing = any(_is_org_field_missing(org, f) for f in ("description_en", "description_fr"))
    description_filled = any(f in filtered for f in ("description_en", "description_fr", "description"))
    checked_absent = _DESCRIPTION_ABSENT_FLAG in result_flags and description_missing and not unread
    if ((description_filled or checked_absent)
            and "sse_details" not in filtered and isinstance(org.get("sse_details"), dict)):
        stored = dict(org["sse_details"])
        stored["flags"] = _merged_description_flags(stored.get("flags") or [], result_flags, org, filtered)
        filtered["sse_details"] = stored

    # Membership (who votes, for non-profits): record what this run found even
    # when the row already has sse_details, so the review list stays current.
    # Governance itself is not changed here (catch-up fills missing fields only).
    membership = [f for f in result_flags if isinstance(f, str) and f.startswith(_MEMBERSHIP_PREFIXES)]
    if membership:
        base = filtered.get("sse_details") or org.get("sse_details")
        if isinstance(base, dict):
            stored = dict(base)
            kept = [f for f in stored.get("flags") or []
                    if not (isinstance(f, str) and f.startswith(_MEMBERSHIP_PREFIXES))]
            stored["flags"] = [*kept, *membership]
            stored["membership"] = (db_fields.get("sse_details") or {}).get("membership")
            filtered["sse_details"] = stored

    # Values: replace the whole group when this run checked published values
    # and the row never had (values_raw NULL). That also clears Knowdell lists
    # inferred by older assessments.
    if "values_raw" in db_fields and org.get("values_raw") is None:
        for key in _ORG_VALUES_GROUP:
            if key in db_fields:
                filtered[key] = db_fields[key]

    # is_sse defaults to false in the DB, so the missing-predicate treats it as
    # already set. Keep the boolean locked to whatever rating this write leaves
    # on the row — never flip is_sse from a new assessment while preserving an
    # older conflicting sse_rating.
    if "sse_rating" in filtered:
        rating = filtered["sse_rating"]
        expected = db_fields.get("is_sse")
        filtered["is_sse"] = (
            bool(expected) if expected is not None else rating in ("strong_yes", "weak_yes")
        )
    elif "sse_details" in filtered:
        preserved = org.get("sse_rating")
        if preserved is not None:
            filtered["is_sse"] = preserved in ("strong_yes", "weak_yes")

    # Governance fields form one coherent classification (subtype, its category,
    # confidence, reasoning). Two rules keep them honest:
    #   1. A stored subtype is authoritative — never overwrite it, and don't fill
    #      confidence/reasoning piecemeal with model metadata that may describe a
    #      *different* subtype. So if the org already has a subtype, drop every
    #      governance key from this write.
    #   2. Otherwise reconcile the model's governance against the is_sse this write
    #      actually leaves on the row (e.g. a preserved admin decision) so it can
    #      never contradict that gate. If the gate changes the subtype, drop the
    #      model confidence/reasoning that described the old one; if it leaves no
    #      usable subtype, drop governance entirely so the row stays incomplete.
    _gov_keys = (
        "governance_subtype",
        "governance_category",
        "governance_confidence",
        "governance_reasoning",
    )
    if org.get("governance_subtype"):
        for key in _gov_keys:
            filtered.pop(key, None)
    elif any(key in filtered for key in _gov_keys):
        if "is_sse" in filtered:
            override_is_sse = filtered["is_sse"]
        elif org.get("sse_rating") is not None:
            override_is_sse = org.get("sse_rating") in ("strong_yes", "weak_yes")
        else:
            override_is_sse = None
        if override_is_sse is not None:
            original_subtype = filtered.get(
                "governance_subtype", db_fields.get("governance_subtype")
            )
            subtype, category = resolve_governance(
                original_subtype,
                filtered.get("governance_category", db_fields.get("governance_category")),
                is_sse=override_is_sse,
            )
            if subtype is None:
                for key in _gov_keys:
                    filtered.pop(key, None)
            else:
                filtered["governance_subtype"] = subtype
                filtered["governance_category"] = category
                if subtype != original_subtype:
                    filtered.pop("governance_confidence", None)
                    filtered.pop("governance_reasoning", None)

    return filtered


def _reload_org(oid: Any) -> Dict[str, Any] | None:
    """Re-read one organization row. None means gone, or unreadable right now."""
    try:
        resp = (
            supabase.table("organizations").select("*").eq("id", oid).limit(1).execute()
        )
    except Exception as e:
        _log(f"  ⚠️  Could not re-read org {oid} before writing: {e}")
        return None
    rows = resp.data or []
    return rows[0] if rows else None


def _require_unchanged_reason(query: Any, read_reason: str | None) -> Any:
    """Constrain an organizations update to rows whose skip reason still matches.

    Stands in for a row-version compare-and-swap, which organizations cannot support
    because it has no updated_at column. Stops a write from overwriting an admin
    decision — a Retry that cleared the reason, or an Ignore.
    """
    # PostgREST needs is.null rather than eq for an unset reason.
    if read_reason is None:
        return query.is_("assessment_skip_reason", "null")
    return query.eq("assessment_skip_reason", read_reason)


def persist_org_assessment_outcome(
    org: Dict[str, Any],
    outcome: Any,
) -> OrgAssessmentWriteResult:
    """Filter fields, resolve the skip reason, and write, guarded against races.

    Assessment takes seconds to minutes of LLM and search calls, so the row is
    re-read immediately before writing and the outcome is resolved against that
    fresh copy. Deciding from the snapshot we started with would park an org an
    admin had completed in the meantime, bouncing it back into the review queue.

    Returns applied=False when the row vanished or another writer changed its skip
    reason since the re-read.
    """
    oid = org["id"]
    current = _reload_org(oid)
    if current is None:
        return OrgAssessmentWriteResult({}, None, False)

    from utils.organization_repository import without_taken_name

    filtered = without_taken_name(supabase, oid, filter_assessment_update_fields(current, outcome))
    reason = resolve_org_skip_reason(current, outcome, filtered)
    # The values group goes in a second update that requires values_raw to be
    # NULL when it commits, so values a reviewer saved after the reload win.
    values_part = {k: filtered[k] for k in _ORG_VALUES_GROUP if k in filtered}
    payload = {**{k: v for k, v in filtered.items() if k not in values_part}, "assessment_skip_reason": reason}

    query = supabase.table("organizations").update(payload).eq("id", oid)
    query = _require_unchanged_reason(query, current.get("assessment_skip_reason"))
    resp = query.execute()

    if not resp.data:
        return OrgAssessmentWriteResult(filtered, reason, False)
    def save_evidence(written) -> None:
        # Only fields still missing are filled, so record which ones this run
        # set: the rest were written by an earlier assessment with its own evidence.
        result = getattr(outcome, "result", None)
        if result and written:
            from utils.organization_repository import save_assessment_evidence

            save_assessment_evidence(supabase, oid, result.get("evidence"), written)

    if values_part:
        try:
            vresp = (supabase.table("organizations").update(values_part).eq("id", oid)
                     .is_("values_raw", "null").execute())
        except Exception:
            # The first update is committed: keep the evidence for its fields.
            save_evidence([k for k in filtered if k not in values_part])
            raise
        if not vresp.data:
            for key in values_part:  # someone else checked the values meanwhile
                filtered.pop(key, None)

    save_evidence(list(filtered))

    # Reflect both the admin's concurrent edits and our own write, so callers log
    # what is actually missing now rather than what was missing at selection time.
    org.update(current)
    org.update(filtered)
    org["assessment_skip_reason"] = reason

    # SSE is an employer property: when the org is non-SSE, demote any jobs that
    # still claim is_sse=true (write-time job gate only covers new classifications).
    if org.get("is_sse") is False:
        from utils.job_sse import demote_org_job_sse

        demoted = demote_org_job_sse(supabase, oid)
        if demoted:
            _log(f"  ↳ Demoted is_sse on {demoted} job(s) for non-SSE org {oid}")

    return OrgAssessmentWriteResult(filtered, reason, True)


def _park_org(org: Dict[str, Any], reason: str | None) -> None:
    """Write assessment_skip_reason on its own, tolerating DB failure.

    Only for exception handlers: a failed park must not abort the remaining orgs.

    Conditioned on the reason we read, so parking cannot overwrite an administrative
    decision taken while the assessment was running — an admin Retry that cleared the
    reason, or an Ignore. Guarding on assessment_skip_reason rather than on the row
    version like persist_org_assessment_outcome does is deliberate: organizations has
    no updated_at column, so a row-level compare-and-swap has nothing to compare.
    """
    oid = org["id"]
    read_reason = org.get("assessment_skip_reason")
    try:
        query = supabase.table("organizations").update(
            {"assessment_skip_reason": reason}
        ).eq("id", oid)
        resp = _require_unchanged_reason(query, read_reason).execute()
        if not resp.data:
            _log(
                f"  ⚠️  Did not park org {oid} as {reason!r}: "
                f"assessment_skip_reason changed since read (was {read_reason!r})"
            )
    except Exception as e:
        _log(f"  ⚠️  Could not park org {oid} as {reason!r}: {e}")


def org_batch_limit() -> int:
    """Max orgs to assess per catch-up run. 0 or negative means no cap."""
    raw = os.environ.get("CATCH_UP_ORG_LIMIT", str(DEFAULT_CATCH_UP_ORG_LIMIT))
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_CATCH_UP_ORG_LIMIT


# ---------------------------------------------------------------------------
# Processing helpers
# ---------------------------------------------------------------------------

_LLM_ID_CHUNK = 100
_NON_SKILLS_NEEDS = frozenset({"summary", "sse", "language"})


class OrgPassResult(NamedTuple):
    """Outcome of one organization catch-up pass."""

    success: int
    errors: int
    parked: int
    parked_reasons: tuple[str, ...] = ()
    hard_errors: int = 0
    fallbacks: tuple[dict, ...] = ()
    provider_used: str | None = None


@dataclass
class JobCatchUpResult:
    """What the job catch-up actually did, split by kind of work."""

    llm_targeted: int = 0
    llm_written: int = 0
    llm_deferred: int = 0
    llm_errors: int = 0
    esco_targeted: int = 0
    esco_written: int = 0
    esco_errors: int = 0
    org_targeted: int = 0
    org_linked: int = 0
    org_unresolved: int = 0
    org_no_name: int = 0
    org_errors: int = 0
    fallbacks: list = field(default_factory=list)
    provider_used: str | None = None
    quota_exhausted: bool = False
    unresolved_labels: list = field(default_factory=list)
    unresolved_org_names: list = field(default_factory=list)


def _merge_fallback_notes(dest: list, items) -> None:
    for item in items or []:
        if isinstance(item, dict) and item not in dest:
            dest.append(item)


def _job_label(job: Dict[str, Any]) -> str:
    title = (job.get("job_title") or "").strip() or "(no title)"
    org = (job.get("organization") or "").strip() or "(no organization name)"
    return f"{str(job.get('id', ''))[:8]}… {title[:48]} ({org[:48]})"


def _reason_counts(reasons: List[str] | tuple[str, ...]) -> str:
    counts = Counter(reasons)
    return ", ".join(
        f"{n}× {reason}" if n > 1 else reason
        for reason, n in counts.most_common()
    )


def org_catch_up_lines(
    total: int,
    ok: int,
    parked: int,
    reasons: List[str] | tuple[str, ...],
    hard_errors: int,
    fallbacks: list | tuple,
    provider_used: str | None,
) -> List[str]:
    """Lines for the organization section of the catch-up summary."""
    reason_bit = f" ({_reason_counts(reasons)})" if reasons else ""
    line = f"Organizations: {ok}/{total} completed, {parked} parked{reason_bit}"
    if hard_errors:
        line += f", {hard_errors} errors"
    lines = [line]
    if fallbacks:
        from llm.cooldown import format_fallback_chain

        succeeded = provider_used if provider_used and "," not in provider_used else None
        lines.append("  fallback: " + format_fallback_chain(list(fallbacks), succeeded))
    return lines


def job_catch_up_lines(
    found: int,
    result: JobCatchUpResult,
    remaining: List[Tuple[Dict[str, Any], List[str]]],
    name_reviews: List[str] | None = None,
) -> List[str]:
    """Explain which jobs were written, which fell through a model, and what is left."""
    from llm.cooldown import format_fallback_chain

    lines = [f"Jobs: {found} unprocessed"]
    if result.llm_targeted:
        via = f" via {result.provider_used}" if result.provider_used else ""
        lines.append(f"  LLM fields: {result.llm_written}/{result.llm_targeted} written{via}")
        if result.fallbacks:
            succeeded = result.provider_used if result.provider_used and "," not in result.provider_used else None
            lines.append("    fallback: " + format_fallback_chain(result.fallbacks, succeeded))
        if result.llm_deferred:
            lines.append(
                f"    {result.llm_deferred} not written — every configured model hit a free-tier daily quota"
            )
        if result.llm_errors:
            lines.append(f"    {result.llm_errors} errors")
    else:
        lines.append("  LLM fields: none needed")

    if result.esco_targeted:
        lines.append(f"  Skills/ESCO: {result.esco_written}/{result.esco_targeted} tagged")
        if result.esco_errors:
            lines.append(f"    {result.esco_errors} errors")
    else:
        lines.append("  Skills/ESCO: none needed")

    if result.org_targeted:
        bits = [f"{result.org_linked}/{result.org_targeted} linked"]
        if result.org_unresolved:
            bits.append(f"{result.org_unresolved} unresolved")
        if result.org_no_name:
            bits.append(f"{result.org_no_name} with no organization name")
        if result.org_errors:
            bits.append(f"{result.org_errors} errors")
        lines.append("  organization_id: " + ", ".join(bits))
        shown = result.unresolved_labels[:8]
        for label in shown:
            lines.append(f"    unresolved: {label}")
        extra = len(result.unresolved_labels) - len(shown)
        if extra > 0:
            lines.append(f"    … and {extra} more unresolved")
    else:
        lines.append("  organization_id: none missing")

    by_need: Dict[str, int] = {}
    for _job, needs in remaining:
        for need in needs:
            by_need[need] = by_need.get(need, 0) + 1
    still = len(remaining)
    if still == 0:
        lines.append("  Still unprocessed: 0 — nothing further to run")
    else:
        lines.append(f"  Still unprocessed: {still}")
        for need in sorted(by_need):
            lines.append(f"    {by_need[need]} missing {need}")
        if result.quota_exhausted:
            lines.append(
                "  Re-run catch-up after updating the API key or when the quota resets. "
                "Jobs already written are skipped."
            )
        elif result.org_unresolved or result.org_no_name:
            notes: List[str] = []
            if result.org_unresolved:
                notes.append(
                    "Some jobs are still unlinked because that employer name matches more than one organization. "
                    "Exact duplicates are merged earlier in this run. Pairs that still need a yes are listed under Manual review."
                )
            if name_reviews:
                notes.append(
                    "These names differ only by punctuation or & / and:"
                )
            if result.org_no_name:
                notes.append(
                    "A job with no organization name cannot be linked until that name is filled in."
                )
            if by_need.get("sse"):
                notes.append(
                    "SSE is left unset until an employer is linked, and those jobs are not sent back to the model in the meantime."
                )
            lines.append("  " + " ".join(notes))
            for review in name_reviews or []:
                lines.append(review)
        else:
            lines.append("  These stay queued and are retried on the next catch-up.")
    return lines


def link_job_organizations(
    unprocessed: List[Tuple[Dict[str, Any], List[str]]],
) -> Dict[str, Any]:
    """Resolve and write organization_id for jobs that are still unlinked.

    Uses the same resolver as job insert. A null result leaves the job queued.
    """
    targets = [job for job, needs in unprocessed if "organization_id" in needs]
    stats: Dict[str, Any] = {
        "targeted": len(targets),
        "linked": 0,
        "unresolved": 0,
        "no_name": 0,
        "errors": 0,
        "unresolved_labels": [],
        "unresolved_org_names": [],
    }
    if not targets:
        return stats

    named: List[Dict[str, Any]] = []
    for job in targets:
        if (job.get("organization") or "").strip():
            named.append(job)
            continue
        label = _job_label(job)
        stats["no_name"] += 1
        stats["unresolved_labels"].append(f"{label} — no organization name")
        _log(f"  organization_id: {label} — no organization name")
    if not named:
        return stats

    from utils.organization_resolver import create_resolver

    try:
        resolver = create_resolver()
    except Exception as exc:
        _log(f"❌ Organization resolver unavailable: {exc}")
        stats["errors"] = len(named)
        stats["unresolved_labels"].extend(
            f"{_job_label(job)} — resolver unavailable" for job in named
        )
        return stats

    _log(f"Linking organization_id on {len(named)} jobs...")
    for job in named:
        label = _job_label(job)
        name = (job.get("organization") or "").strip()
        try:
            org_id = resolver.resolve(
                raw_name=name,
                municipality=job.get("municipality"),
                province=job.get("province"),
                location=job.get("location"),
                job_title=job.get("job_title") or "",
                description=job.get("description") or "",
                job_id=job.get("id"),
            )
        except Exception as exc:
            stats["errors"] += 1
            stats["unresolved_labels"].append(f"{label} — {exc}")
            _log(f"  organization_id: {label} — error: {exc}")
            continue
        if org_id is None:
            stats["unresolved"] += 1
            stats["unresolved_labels"].append(label)
            stats["unresolved_org_names"].append(name)
            _log(f"  organization_id: {label} — no match")
            continue
        try:
            supabase.table("jobs").update({"organization_id": org_id}).eq("id", job["id"]).execute()
        except Exception as exc:
            stats["errors"] += 1
            stats["unresolved_labels"].append(f"{label} — write failed: {exc}")
            _log(f"  organization_id: {label} — write failed: {exc}")
            continue
        stats["linked"] += 1
        job["organization_id"] = org_id
        _log(f"  organization_id: {label} → {org_id}")
    return stats


def process_unprocessed_jobs(
    unprocessed: List[Tuple[Dict[str, Any], List[str]]],
    skip_esco: bool = False,
) -> JobCatchUpResult:
    """Link organizations, then run the unified post-processor and ESCO tagger.

    Jobs that only lack organization_id are linked here. They are not sent to
    the LLM. Jobs that need summary, SSE, or language go through
    task="all". Jobs that only need skills_raw go through task="skills".
    """
    outcome = JobCatchUpResult()
    if not unprocessed:
        return outcome

    _log(f"Processing {len(unprocessed)} previously-unprocessed jobs...")

    org_stats = link_job_organizations(unprocessed)
    outcome.org_targeted = org_stats["targeted"]
    outcome.org_linked = org_stats["linked"]
    outcome.org_unresolved = org_stats["unresolved"]
    outcome.org_no_name = org_stats["no_name"]
    outcome.org_errors = org_stats["errors"]
    outcome.unresolved_labels = list(org_stats["unresolved_labels"])
    outcome.unresolved_org_names = list(org_stats["unresolved_org_names"])

    def _deferred_sse_until_org(job: Dict[str, Any], needs: List[str]) -> bool:
        # is_sse cannot be stored until an employer is linked. Sending the job
        # to the model again would spend a call and still leave is_sse null.
        llm = [req for req in needs if req in _NON_SKILLS_NEEDS]
        return llm == ["sse"] and job.get("organization_id") is None

    def _needs_llm(job: Dict[str, Any], needs: List[str]) -> bool:
        llm = [req for req in needs if req in _NON_SKILLS_NEEDS]
        if _deferred_sse_until_org(job, needs):
            return False
        return bool(llm)

    all_task_ids = [
        j["id"] for j, needs in unprocessed
        if _needs_llm(j, needs)
    ]
    # Skills can still run when the only non-skills need is deferred SSE.
    skills_only_ids = [
        j["id"] for j, needs in unprocessed
        if "skills" in needs
        and (
            not any(req in needs for req in _NON_SKILLS_NEEDS)
            or _deferred_sse_until_org(j, needs)
        )
    ]
    outcome.llm_targeted = len(all_task_ids) + len(skills_only_ids)

    from llm.cooldown import DailyQuotaExhaustedError
    from scripts.unified_post_processor import ProcessingOptions, process_jobs_unified

    providers: List[str] = []
    quota_hit = False

    def _consume(task: str, ids: List[str]) -> None:
        nonlocal quota_hit
        if not ids:
            return
        if quota_hit:
            outcome.llm_deferred += len(ids)
            return
        for offset in range(0, len(ids), _LLM_ID_CHUNK):
            if quota_hit:
                outcome.llm_deferred += len(ids) - offset
                return
            chunk = ids[offset:offset + _LLM_ID_CHUNK]
            try:
                raw = process_jobs_unified(
                    ProcessingOptions(
                        task=task,
                        page_limit=None,
                        job_ids=chunk,
                        dry_run=False,
                        verbose=False,
                    )
                )
            except DailyQuotaExhaustedError as exc:
                partial = getattr(exc, "partial", None) or {}
                outcome.llm_written += partial.get("processed", 0)
                outcome.llm_errors += partial.get("errors", 0)
                outcome.llm_deferred += partial.get("deferred", len(chunk))
                outcome.llm_deferred += len(ids) - (offset + len(chunk))
                _merge_fallback_notes(outcome.fallbacks, partial.get("fallbacks"))
                _merge_fallback_notes(outcome.fallbacks, getattr(exc, "fallbacks", None))
                if partial.get("provider_used"):
                    providers.append(partial["provider_used"])
                outcome.quota_exhausted = True
                quota_hit = True
                _log(f"❌ Unified post-processor (task={task}) stopped: {exc}")
                return
            except Exception as exc:
                _log(f"❌ Unified post-processor (task={task}) failed: {exc}")
                outcome.llm_errors += len(chunk)
                continue
            outcome.llm_written += raw.get("processed", 0)
            outcome.llm_errors += raw.get("errors", 0)
            _merge_fallback_notes(outcome.fallbacks, raw.get("fallbacks"))
            if raw.get("provider_used"):
                providers.append(raw["provider_used"])

    _consume("all", all_task_ids)
    _consume("skills", skills_only_ids)
    seen: List[str] = []
    for name in providers:
        if name not in seen:
            seen.append(name)
    outcome.provider_used = ", ".join(seen) if seen else None

    # ESCO / Jina vectorize: SHOULD_TAG_SKILLS on. Pass skills-needing ids; the
    # tagger re-reads is_sse from the DB so jobs classified SSE in this same
    # pass are included, and non-SSE are skipped (no embed).
    run_esco = (not skip_esco) and esco_tagging_enabled()
    # Only confirmed SSE jobs are runnable ESCO work (unset is deferred above).
    esco_ids = [
        j["id"]
        for j, needs in unprocessed
        if "skills" in needs and j.get("is_sse") is True
    ]
    if run_esco:
        outcome.esco_targeted = len(esco_ids)
    if esco_ids and run_esco:
        try:
            from scripts.tag_esco_skills_vector import tag_esco_skills_vector

            esco = tag_esco_skills_vector(job_ids=esco_ids)
            outcome.esco_written = esco.get("processed", 0)
            outcome.esco_errors = esco.get("errors", 0)
        except Exception as exc:
            _log(f"❌ ESCO tagging failed: {exc}")
            outcome.esco_errors = len(esco_ids)
    elif not run_esco:
        skipped = sum(1 for _j, needs in unprocessed if "skills" in needs)
        if skipped:
            reason = "skip_esco" if skip_esco else "SHOULD_TAG_SKILLS off"
            _log(
                f"{reason} — skipping ESCO for {skipped} job(s); "
                "skills_raw extract still applies."
            )

    return outcome


def process_unprocessed_organizations(
    unprocessed: List[Tuple[Dict[str, Any], List[str]]],
) -> OrgPassResult:
    """Assess every (org, needs[]) once and write both fields and skip reason.

    Every attempt writes assessment_skip_reason — NULL when the org came out
    complete, otherwise the reason it parked. Writing on failure is the point:
    previously a failed assessment wrote nothing, so the same orgs were retried
    on every scrape forever.

    Returns an OrgPassResult. ``errors`` counts failed assessments (including
    parks whose result is empty) so existing callers keep the same meaning.
    ``hard_errors`` is only unexpected exceptions and rows that changed mid-run.
    """
    if not unprocessed:
        return OrgPassResult(0, 0, 0)

    _log(f"Assessing {len(unprocessed)} previously-incomplete organizations...")

    from llm.tavily_grounding import is_tavily_available
    from utils.organization_assessment import OrganizationAssessor

    if not is_tavily_available():
        _log("⚠️  Tavily not available — organization assessment may produce degraded results")

    assessor = OrganizationAssessor()

    success = 0
    errors = 0
    parked = 0
    hard_errors = 0
    parked_reasons: List[str] = []
    for i, (org, _needs) in enumerate(unprocessed, 1):
        name = org.get("name") or "(unnamed)"

        if i % 25 == 0:
            _log(
                f"  Orgs: {i}/{len(unprocessed)} | success={success} | "
                f"parked={parked} | errors={errors}"
            )

        try:
            existing_description = org.get("description_en") or org.get("description")
            outcome = assessor.assess_with_outcome(
                raw_name=name,
                municipality=org.get("municipality"),
                province=org.get("province"),
                job_title="",
                description="",
                known_website=org.get("website"),
                existing_description=existing_description,
            )

            write = persist_org_assessment_outcome(org, outcome)
            reason = write.reason

            if not write.applied:
                _log(f"  ⚠️  Org [{name}] skipped: row changed since read")
                errors += 1
                hard_errors += 1
                continue

            if reason is None:
                success += 1
            else:
                parked += 1
                parked_reasons.append(reason)
                if outcome.result is None:
                    errors += 1
                _log(f"  ⏸  Org [{name}] parked: {reason}")
        except Exception as e:
            _log(f"  Org [{name}] error: {e}")
            errors += 1
            hard_errors += 1
            parked += 1
            parked_reasons.append(SKIP_REASON_EXCEPTION)
            _park_org(org, SKIP_REASON_EXCEPTION)

        # Gentle rate limit — Gemini free tier ~15 RPM; keep well under to avoid
        # 429/503 spikes that trigger long cooldowns. Override via
        # ORG_ASSESS_DELAY_SECONDS=0 for zero-delay runs against paid quota.
        try:
            delay_s = float(os.environ.get("ORG_ASSESS_DELAY_SECONDS", "2.5"))
        except ValueError:
            delay_s = 2.5
        if delay_s > 0:
            time.sleep(delay_s)

    provider = getattr(assessor, "provider", None)
    fallbacks = getattr(provider, "fallback_notes", None)
    provider_used = getattr(provider, "_last_successful", None)
    if not isinstance(fallbacks, list):
        fallbacks = []
    if not isinstance(provider_used, str):
        provider_used = None

    return OrgPassResult(
        success,
        errors,
        parked,
        tuple(parked_reasons),
        hard_errors,
        tuple(fallbacks),
        provider_used,
    )


# ---------------------------------------------------------------------------
# Main entry point used by scrape.py
# ---------------------------------------------------------------------------


_PARKED_PLAIN = {
    "private_residence": "This name is a home, so there is no organization profile to fill in.",
    "location_mismatch": (
        "The assessment found a different place than the one saved here, "
        "so it did not write a profile."
    ),
    "parse_failed": "The last assessment reply could not be read.",
    "llm_error": "The assessment service failed before it could fill in the profile.",
    "empty_response": "The assessment came back empty.",
    "no_new_fields": "The assessment had nothing new to add, and the profile is still incomplete.",
    "partial_fill": "Part of the profile was filled in. The rest is still missing.",
    "exception": "The assessment crashed before it could finish.",
    "incomplete_backlog": "An earlier pass left this profile incomplete.",
}


def _listed_parked_rows(rows: List[dict]) -> List[dict]:
    """The parked organizations worth a person's decision.

    Left out: an explicit Ignore, and organizations already assessed as not
    social economy. Catch-up deliberately spends no assessments on those
    (is_non_sse_org), so they are not worth a decision here; listing them
    repeated the same rows after every scrape.
    """
    return [
        row for row in rows
        if row.get("assessment_skip_reason") not in (None, "", SKIP_REASON_IGNORED)
        and not is_non_sse_org(row)
    ]


def _load_parked_org_rows() -> List[dict]:
    """Organizations whose assessment_skip_reason is set, as _listed_parked_rows keeps them."""
    resp = (
        supabase.table("organizations")
        .select(
            "id, name, municipality, province, location, website, assessment_skip_reason, "
            "sector_id, governance_subtype, description, description_en, description_fr, language, values_list, "
            # sse_details holds "description via=absent": an org checked and found
            # to publish no description is not listed as missing one.
            "sse_details"
        )
        .not_.is_("assessment_skip_reason", "null")
        .order("id")
        .execute()
    )
    return _listed_parked_rows(resp.data or [])


def _parked_place(row: Dict[str, Any]) -> str | None:
    place = ", ".join(
        part for part in (row.get("municipality"), row.get("province")) if part
    )
    return place or row.get("location") or None


def source_jobs_for_org(org_id: Any, *, limit: int = 3) -> List[dict]:
    """Jobs already linked to this organization, so a review can show where the name came from."""
    try:
        resp = (
            supabase.table("jobs")
            .select(
                "job_title,organization,municipality,province,location,listing_url,description"
            )
            .eq("organization_id", org_id)
            .limit(limit)
            .execute()
        )
    except Exception:
        return []
    return [
        row for row in (resp.data or [])
        if row.get("job_title") or row.get("listing_url")
    ]


def source_job_lines(job: Dict[str, Any]) -> List[str]:
    """Short posting context: title, the place stored on the job, the url, and the opening text."""
    place = _parked_place(job) or job.get("location") or "no place stored"
    lines = [
        f"  Job: {job.get('job_title') or '(untitled)'}",
        f"  Employer on the posting: {job.get('organization') or '(blank)'}",
        f"  Place stored on the job: {place}",
    ]
    if job.get("listing_url"):
        lines.append(f"  {job['listing_url']}")
    description = " ".join((job.get("description") or "").split())
    if description:
        snippet = description[:400]
        if len(description) > 400:
            snippet += "…"
        lines.append(f"  {snippet}")
    return lines


def _parked_sentence(row: Dict[str, Any]) -> str:
    reason = row.get("assessment_skip_reason") or ""
    sentence = _PARKED_PLAIN.get(
        reason, f"The scraper stopped on this organization ({reason})."
    )
    if reason == "location_mismatch":
        place = _parked_place(row) or "none saved"
        sentence = f"Saved place is {place}. {sentence}"
    return sentence


def _allows_place_correction(reason: str) -> bool:
    """Place correction is for location mismatches and incomplete profiles (set HQ)."""
    return reason in {
        "location_mismatch",
        SKIP_REASON_PARTIAL_FILL,
        SKIP_REASON_NO_NEW_FIELDS,
        SKIP_REASON_INCOMPLETE_BACKLOG,
    }


def parked_reply_action(reason: str, reply: str) -> str:
    """Map one keypress to ignore, retry, correct, skip, quit, or again."""
    reply = reply.strip().lower()
    if reply in {"q", "quit"}:
        return "quit"
    if reply in {"i", "ignore"}:
        return "ignore"
    if reply in {"c", "correct"}:
        if _allows_place_correction(reason):
            return "correct"
        return "again"
    if reply in {"r", "retry"}:
        if reason == "private_residence":
            return "again"
        return "retry"
    if reply == "":
        return "skip"
    return "again"


def suggested_city(row: Dict[str, Any]) -> str:
    """A genuinely different city stored on the row, not just a restatement of the saved place.

    The ``location`` string often repeats the saved municipality with a province tacked
    on (``"La Salle MB"`` for municipality ``"La Salle"``). That is not a useful
    suggestion, so strip a trailing province token and only return a city that differs
    from the saved municipality.
    """
    from utils.location_parser import _normalize_ca_province_code, is_province_like_municipality

    location = " ".join((row.get("location") or "").split())
    municipality = " ".join((row.get("municipality") or "").split())
    if not location:
        return ""
    # Drop a trailing province token so "City, QC" / "City MB" compare as the city alone.
    for sep in (",", " "):
        head, found, tail = location.rpartition(sep)
        if found and head and (_normalize_ca_province_code(tail.strip()) or is_province_like_municipality(tail.strip())):
            location = head.strip()
            break
    if not location or "," in location:
        return ""
    if municipality and location.casefold() == municipality.casefold():
        return ""
    return location


def parse_corrected_place(city: str, province: str) -> tuple[str, str] | None:
    """Return (municipality, province code) when both are a city and a Canadian province."""
    from utils.location_parser import _normalize_ca_province_code, is_province_like_municipality

    municipality = " ".join((city or "").split())
    code = _normalize_ca_province_code(province)
    if not municipality or not code or is_province_like_municipality(municipality):
        return None
    return municipality, code


def _set_parked_reason(row: Dict[str, Any], new_reason: str | None) -> bool:
    oid = row["id"]
    read_reason = row.get("assessment_skip_reason")
    query = (
        supabase.table("organizations")
        .update({"assessment_skip_reason": new_reason})
        .eq("id", oid)
    )
    resp = _require_unchanged_reason(query, read_reason).execute()
    return bool(resp.data)


def _read_review_line(prompt: str) -> str | None:
    try:
        return input(prompt)
    except EOFError:
        print("\n(end of input)")
        return None


def _ask_corrected_place(row: Dict[str, Any]) -> tuple[str, str] | None | str:
    """Ask for a city and province. None cancels. ``quit`` leaves the review."""
    suggestion = suggested_city(row)
    city_prompt = f"  City [{suggestion}]: " if suggestion else "  City: "
    city_raw = _read_review_line(city_prompt)
    if city_raw is None:
        return "quit"
    province_raw = _read_review_line("  Province (ON, QC, BC, …): ")
    if province_raw is None:
        return "quit"
    parsed = parse_corrected_place(city_raw.strip() or suggestion, province_raw)
    if parsed is None:
        print("  Need a city and a province. The saved place was left as it is.")
        return None
    return parsed


def _geocode_place(city: str, province: str) -> Dict[str, Any]:
    """Coordinates for a city the reviewer typed.

    When the geocoder agrees on the province, its point is used. When it does
    not, the province centroid is kept (accuracy ``state``) so the row still has
    coordinates rather than null lat/lng until the next geocode pass.
    """
    from utils.location_parser import (
        _CA_PROVINCE_CENTROIDS,
        _normalize_ca_province_code,
        parse_address_with_geocodio,
    )

    try:
        geo = parse_address_with_geocodio(f"{city}, {province}") or {}
    except Exception as exc:
        _log(f"  Could not geocode {city}, {province}: {exc}")
        geo = {}
    found = _normalize_ca_province_code(geo.get("province"))
    if found == province and geo.get("municipality"):
        return geo

    latlng = _CA_PROVINCE_CENTROIDS.get(province)
    if latlng:
        return {
            "municipality": None,
            "province": province,
            "lat": latlng[0],
            "lng": latlng[1],
            "geocode_accuracy_type": "state",
        }
    return {}


def _relocate_org_jobs(org_id: Any, old_place: Dict[str, Any], job_payload: Dict[str, Any]) -> None:
    """Move only the jobs that shared the organization's old mismatched place.

    An employer can post in more than one city, so correcting the organization's
    place must not stamp the new city onto a posting that was somewhere else. The
    update matches jobs for this org whose stored municipality and province equal
    the place being corrected. Filters are only added for the parts of the old
    place that are set: if the org had a province but no municipality, every job
    for it in that province moves; a job that stores a *different* municipality is
    never touched.
    """
    old_muni = old_place.get("municipality")
    old_prov = old_place.get("province")
    if not old_muni and not old_prov:
        # No old place to match on — refuse to touch any jobs rather than stamp the
        # new place onto every posting for a multi-site employer.
        return
    query = supabase.table("jobs").update(job_payload).eq("organization_id", org_id)
    if old_prov:
        query = query.eq("province", old_prov)
    if old_muni:
        query = query.eq("municipality", old_muni)
    query.execute()


def _correct_parked_place(row: Dict[str, Any], city: str, province: str) -> str:
    """Write the corrected place onto the organization and its matching jobs, then assess once.

    Jobs are only relocated for a ``location_mismatch`` — there the saved place was
    wrong and the postings that shared it should move with it. For an incomplete
    profile the reviewer is setting the organization's home base (HQ), which is
    independent of each job's own site, so the postings are left untouched.
    """
    name = row.get("name") or "(unnamed)"
    reason = row.get("assessment_skip_reason") or ""
    old_place = {
        "municipality": row.get("municipality"),
        "province": row.get("province"),
    }
    geo = _geocode_place(city, province)
    if geo.get("municipality"):
        city = geo["municipality"]
    location = f"{city}, {province}"
    payload: Dict[str, Any] = {
        "municipality": city,
        "province": province,
        "location": location,
        "lat": geo.get("lat"),
        "lng": geo.get("lng"),
        "geocode_accuracy_type": geo.get("geocode_accuracy_type"),
        "assessment_skip_reason": None,
    }
    query = supabase.table("organizations").update(payload).eq("id", row["id"])
    resp = _require_unchanged_reason(query, row.get("assessment_skip_reason")).execute()
    if not resp.data:
        return f"Could not update {name}. It stays listed."

    if reason == "location_mismatch":
        job_payload = {
            key: payload[key]
            for key in ("municipality", "province", "location", "lat", "lng", "geocode_accuracy_type")
        }
        try:
            _relocate_org_jobs(row["id"], old_place, job_payload)
        except Exception as exc:
            _log(f"  Updated {name}, but could not update its jobs: {exc}")

    fresh = _reload_org(row["id"])
    if not fresh:
        return f"Set {name} to {location}, but could not read it back to assess."
    needs = find_missing_org_fields(fresh)
    if not needs:
        return f"Set {name} to {location}. The profile was already complete."
    result = process_unprocessed_organizations([(fresh, needs)])
    if result.success:
        return f"Set {name} to {location} and filled in the profile."
    reason = result.parked_reasons[0] if result.parked_reasons else "unknown"
    detail = _PARKED_PLAIN.get(reason, reason)
    return f"Set {name} to {location}. Assessment is still waiting: {detail}"


def _retry_parked_org(row: Dict[str, Any], outcome: Dict[str, Any] | None = None) -> str:
    """Clear the flag and assess this organization once, in this run.

    ``outcome``, when given, gets ``reason``: why the retry was parked again
    (None when it was filled, or could not be tried).
    """
    name = row.get("name") or "(unnamed)"
    if not _set_parked_reason(row, None):
        return f"Could not retry {name}. It stays listed."
    fresh = _reload_org(row["id"])
    if not fresh:
        return f"Cleared {name}, but could not read it back to assess."
    needs = find_missing_org_fields(fresh)
    if not needs:
        return f"{name} already has a full profile. It is off the list."
    before = _parked_missing_labels(fresh)
    original_reason = row.get("assessment_skip_reason")
    try:
        result = process_unprocessed_organizations([(fresh, needs)])
    except Exception as exc:  # noqa: BLE001 - put it back on the list, then report
        # The flag was cleared above; without this the org would leave the
        # list while the message says it stayed.
        _park_org(fresh, original_reason)
        return f"Tried {name} again, but it failed ({exc}). {_listing_status(row['id'])}"
    after_row = _reload_org(row["id"]) or {}
    still_missing = _parked_missing_labels(after_row) if after_row else before
    filled = [label for label in before if label not in still_missing]
    added = _added_values(filled, after_row)
    label = name.rstrip(".")
    if result.success:
        return f"Filled in {label}.{added} It is off the list."
    reason = result.parked_reasons[0] if result.parked_reasons else "unknown"
    if outcome is not None:
        outcome["reason"] = reason
    detail = _PARKED_PLAIN.get(reason, reason)
    missing = (
        f" Still missing: {', '.join(still_missing)}."
        if still_missing else ""
    )
    return f"Tried {label} again. {detail}{added}{missing} {_listing_status(row['id'], after_row)}"


_ADDED_VALUE_WIDTH = 90


def _added_values(labels: List[str], row: Dict[str, Any]) -> str:
    """' Added: sector → x, …' with each filled field's new value, one line each."""
    if not labels:
        return ""
    field_for = {label: field for field, label in _MISSING_FIELD_LABELS.items()}
    parts = []
    for label in labels:
        value = " ".join(str(row.get(field_for.get(label, ""), "") or "").split())
        if len(value) > _ADDED_VALUE_WIDTH:
            value = value[: _ADDED_VALUE_WIDTH - 1].rstrip() + "…"
        parts.append(f"\n      {label} → {value}" if value else f"\n      {label}")
    return " Added:" + "".join(parts) + "\n   "


def _listing_status(oid: Any, row: Dict[str, Any] | None = None) -> str:
    """Say whether the org is back on the review list, from what the DB now holds."""
    row = row if row else _reload_org(oid)
    if not row:
        return "Could not check whether it is still listed."
    if row.get("assessment_skip_reason"):
        return "It stays listed."
    return "It goes back to the normal assessment queue."


# Required assessed fields → labels shown in the parked-org completeness checklist.
_MISSING_FIELD_LABELS = {
    "sector_id": "sector",
    "governance_subtype": "governance subtype",
    "description_en": "English description",
    "description_fr": "French description",
    "language": "language",
}
_REQUIRED_PROFILE_FIELDS = tuple(_MISSING_FIELD_LABELS.keys())


def _parked_missing_labels(row: Dict[str, Any]) -> List[str]:
    """Human labels for the profile fields this parked org still lacks."""
    return [_MISSING_FIELD_LABELS.get(f, f) for f in find_missing_org_fields(row)]


def _parked_present_labels(row: Dict[str, Any]) -> List[str]:
    """Human labels for required profile fields that are already set."""
    missing = set(find_missing_org_fields(row))
    return [
        _MISSING_FIELD_LABELS[field]
        for field in _REQUIRED_PROFILE_FIELDS
        if field not in missing
    ]


def _profile_completeness_lines(row: Dict[str, Any]) -> List[str]:
    """Lines naming what is missing vs already set for a complete org profile."""
    missing = _parked_missing_labels(row)
    present = _parked_present_labels(row)
    lines: List[str] = []
    if missing:
        lines.append("  Missing for a complete profile:")
        lines.extend(f"    - {label}" for label in missing)
    else:
        lines.append(
            "  Missing for a complete profile: (none — every required field looks filled)"
        )
    if present:
        lines.append(f"  Already present: {', '.join(present)}")
    return lines


def _incomplete_profile_intro(row: Dict[str, Any], *, partial: bool) -> str:
    """Short reason sentence; the checklist lists the concrete missing fields."""
    missing = _parked_missing_labels(row)
    multi_site = (
        " Job posting places can differ from the organization's home base — that is fine."
        if partial
        else ""
    )
    if missing:
        started = (
            "Assessment started but the profile is still incomplete"
            if partial
            else "The profile is still incomplete"
        )
        return (
            f"{started}.{multi_site} "
            "See the checklist below. Retry the assessment, set the org place, "
            "or set it aside."
        )
    # Parked as incomplete, but required columns look filled (stale flag / race).
    return (
        "This organization is still marked incomplete, but every required profile "
        "field looks filled now. Retry to clear the flag, or set it aside."
    )


def _parked_intro(row: Dict[str, Any]) -> str:
    """One plain sentence saying what is uncertain and what the person is deciding."""
    reason = row.get("assessment_skip_reason") or ""
    if reason == "location_mismatch":
        place = _parked_place(row) or "an unknown place"
        return (
            f"We saved this employer in {place}, but researching the organization did not "
            "confirm that location — so its profile was left blank. Using the posting(s) "
            "below, decide where it really is."
        )
    if reason == "private_residence":
        return (
            "This name looks like a private home, not an organization, so there is no "
            "profile to fill in."
        )
    if reason in (
        SKIP_REASON_PARTIAL_FILL,
        SKIP_REASON_NO_NEW_FIELDS,
        SKIP_REASON_INCOMPLETE_BACKLOG,
    ):
        return _incomplete_profile_intro(
            row, partial=(reason == SKIP_REASON_PARTIAL_FILL)
        )
    return (
        _parked_sentence(row)
        + " You can try the assessment again or set it aside."
    )


# Reasons whose non-terminal listing (the scrape's summary) includes the
# checklist. The interactive review shows it for every reason but a private
# home: knowing what is missing is what lets a person look it up.
_SUMMARY_CHECKLIST_REASONS = frozenset({
    SKIP_REASON_PARTIAL_FILL,
    SKIP_REASON_NO_NEW_FIELDS,
    SKIP_REASON_INCOMPLETE_BACKLOG,
    "location_mismatch",
})


def _shows_profile_completeness(reason: str, *, interactive: bool = True) -> bool:
    """Whether this parked reason should print the missing/present field checklist."""
    if interactive:
        return reason != "private_residence"
    return reason in _SUMMARY_CHECKLIST_REASONS


def _posting_source(url: str) -> str:
    """The job-board domain from a listing url, e.g. 'macommunaute.ca'."""
    from urllib.parse import urlparse

    host = urlparse(url or "").netloc
    return host[4:] if host.startswith("www.") else host


def _job_place_set(jobs: List[dict]) -> List[str]:
    """Distinct places stored on the linked jobs, in stable order."""
    seen: List[str] = []
    for job in jobs:
        place = _parked_place(job) or job.get("location")
        if place and place not in seen:
            seen.append(place)
    return seen


def _print_parked_postings(org_id: Any, *, org_place: str | None = None) -> None:
    """Show the distinct postings this org came from, printing shared posting text once."""
    jobs = source_jobs_for_org(org_id)
    if not jobs:
        print("  No job posting is linked to this organization.")
        return
    source = _posting_source(jobs[0].get("listing_url", ""))
    where = f" on {source}" if source else ""
    print(f"  From {len(jobs)} posting(s){where}:")
    snippets = set()
    for job in jobs:
        title = job.get("job_title") or "(untitled)"
        place = _parked_place(job) or job.get("location") or "no place stored"
        print(f"    • {title} — {place}")
        if job.get("listing_url"):
            print(f"      {job['listing_url']}")
    # These postings usually repeat the same employer blurb, so show it only once.
    for job in jobs:
        description = " ".join((job.get("description") or "").split())
        if not description:
            continue
        snippet = description[:300] + ("…" if len(description) > 300 else "")
        if snippet in snippets:
            continue
        snippets.add(snippet)
        print(f'    "{snippet}"')
    job_places = _job_place_set(jobs)
    if len(job_places) > 1:
        print(
            "  Note: these jobs are in more than one city. That is normal for a "
            "multi-site employer — each job keeps its own place; the organization "
            "place is the home base (HQ), not every job site."
        )


def _prompt_parked_org(row: Dict[str, Any]) -> str:
    reason = row.get("assessment_skip_reason") or ""
    name = row.get("name") or "(unnamed)"
    org_place = _parked_place(row)
    print(f"\n{name}")
    print(f"  {_parked_intro(row)}")
    if _shows_profile_completeness(reason):
        for line in _profile_completeness_lines(row):
            print(line)
    _print_parked_postings(row.get("id"), org_place=org_place)
    if row.get("website"):
        print(f"  Website: {row['website']}")
    elif reason != "private_residence":
        print("  Website: (none)")
    if reason != "private_residence":
        print(f"  Organization home base on file: {org_place or '(none yet)'}")

    print("\n  What do you want to do?")
    if reason == "location_mismatch":
        saved = org_place or "the saved place"
        suggestion = suggested_city(row)
        hint = f" (maybe {suggestion}?)" if suggestion else ""
        print(f"    c  Saved place is wrong — type the correct city + province{hint}, then re-assess")
        print(f"    r  {saved} is correct — just assess this organization again")
        print("    i  Not really a place problem — stop listing it")
    elif reason == "private_residence":
        print("    i  Agreed, it is a private home — stop listing it")
    else:
        if _allows_place_correction(reason):
            if org_place:
                print(f"    c  Set / correct the organization home base (currently {org_place}), then re-assess")
            else:
                print("    c  Set the organization home base (city + province), then re-assess")
        print("    r  Try the assessment again now")
        print("    i  Stop listing it")
    print("    Enter  Decide later — kept for the next scrape")
    print("    q  Stop reviewing the rest")

    while True:
        try:
            reply = input("> ")
        except EOFError:
            print("\n(end of input)")
            return "quit"
        action = parked_reply_action(reason, reply)
        if action == "correct":
            place = _ask_corrected_place(row)
            if place == "quit":
                return "quit"
            if place is None:
                continue
            city, province = place
            row["_corrected_place"] = (city, province)
            return "correct"
        if action != "again":
            return action
        if reason == "private_residence" and reply.strip().lower() in {"r", "retry"}:
            print("  Assessing this again would stop for the same reason. Use i to take it off the list.")
        elif _allows_place_correction(reason):
            print("  Please type c, r, i, q, or press Enter.")
        else:
            print("  Please type r, i, q, or press Enter.")


# Parked because the AI service had a bad moment (busy, an empty or unreadable
# reply), not because the organization is hard to assess: the review assesses
# these once more by itself and asks a person only about what is still missing.
_RETRY_BY_ITSELF = frozenset({"llm_error", "empty_response", "parse_failed"})


def _retry_service_failures(rows: List[dict]) -> tuple[List[str], List[dict]]:
    """Assess once more, without asking, the rows parked by an AI service failure.

    Returns (what happened to each, the rows still listed afterwards). One try
    per run: a row that fails again stays listed for a person, with what is
    still missing. At most one catch-up batch (CATCH_UP_ORG_LIMIT) is tried,
    and none after a retry fails the same way again: the service is still
    down, so the rest would fail too. Rows not tried are tried next run.
    """
    retry = [row for row in rows if row.get("assessment_skip_reason") in _RETRY_BY_ITSELF]
    if not retry:
        return [], rows
    limit = org_batch_limit()
    if limit > 0:
        retry = retry[:limit]
    _log(
        f"Assessing {len(retry)} organization(s) again by themselves: "
        "the AI service failed on them last time."
    )
    lines: List[str] = []
    for row in retry:
        outcome: Dict[str, Any] = {}
        try:
            line = _retry_parked_org(row, outcome)
        except Exception as exc:  # noqa: BLE001 - one org must not stop the others
            line = f"Could not retry {row.get('name') or '(unnamed)'} ({exc}). It stays listed."
        print(f"  → {line}")
        lines.append(line)
        if outcome.get("reason") in _RETRY_BY_ITSELF:
            _log("  The AI service is still failing; the rest are left for a person or the next run.")
            break
    return lines, _load_parked_org_rows()


def review_parked_organizations(*, interactive: bool, retry_failures: bool = True) -> List[str]:
    """List organizations the scraper has stopped assessing, and choose when a terminal is attached.

    Those parked by an AI service failure are first assessed once more without
    asking (_retry_service_failures); only what is still parked is listed.
    retry_failures=False skips that automatic assessment (the run was told to
    leave organizations alone) and just lists them.
    ``r`` clears the flag and assesses that organization once in this run.
    ``i`` writes ``ignored`` so later runs leave it off the list.
    Enter leaves the flag in place for the next scrape.
    """
    rows = _load_parked_org_rows()
    if not rows:
        return []
    retried: List[str] = []
    if retry_failures:
        retried, rows = _retry_service_failures(rows)
    if not rows:
        return retried
    if not interactive:
        lines = retried + [
            "Organizations the scraper will not assess again until you choose:"
        ]
        for row in rows:
            lines.append(f"  {row.get('name') or '(unnamed)'} — {_parked_sentence(row)}")
            reason = row.get("assessment_skip_reason") or ""
            if _shows_profile_completeness(reason, interactive=False):
                lines.extend(_profile_completeness_lines(row))
            for job in source_jobs_for_org(row.get("id")):
                lines.extend(source_job_lines(job))
        lines.append(
            "This run is not a terminal, so nothing was chosen. "
            "Re-run the scraper in a terminal: c corrects the place, r assesses once more, "
            "i stops listing it."
        )
        return lines

    print(
        f"\n{len(rows)} organization(s) need a quick decision before their employer profile "
        "can be filled in.\nThe jobs are already saved and nothing is deleted — this only "
        "affects the organization profile.\nSkip any you are unsure about; they come back next scrape."
    )
    lines: List[str] = list(retried)
    for row in rows:
        name = row.get("name") or "(unnamed)"
        action = _prompt_parked_org(row)
        if action == "quit":
            lines.append(
                "Stopped the organization review. The rest stay listed for the next scrape."
            )
            break
        try:
            line = _apply_parked_action(row, action)
        except Exception as exc:  # noqa: BLE001 - one org must not end the review
            line = (
                f"Could not finish {name} ({exc}). It stays listed; "
                "the review goes on."
            )
        # Shown now, so the result is next to the choice that caused it; also
        # kept for the summary at the end.
        print(f"  → {line}")
        lines.append(line)
    return lines


def _apply_parked_action(row: Dict[str, Any], action: str) -> str:
    """Carry out one review choice and say what happened."""
    name = row.get("name") or "(unnamed)"
    if action == "ignore":
        if _set_parked_reason(row, SKIP_REASON_IGNORED):
            return f"Stopped listing {name}."
        return f"Could not update {name}. It stays listed."
    if action == "retry":
        return _retry_parked_org(row)
    if action == "correct":
        city, province = row.get("_corrected_place") or (None, None)
        if city and province:
            return _correct_parked_place(row, city, province)
    return f"Left {name} for the next scrape."


def maintain_organization_duplicates(*, interactive: bool) -> List[str]:
    """Merge exact duplicate organizations, then surface anything a person must confirm.

    Exact same name and compatible website are merged here. ``&`` / ``and`` and
    apostrophe variants are not merged until someone answers ``y`` in the terminal.
    """
    from scripts.merge_duplicate_organizations import (
        apply_auto_merges,
        build_decisions,
        describe_duplicate_reviews,
        review_interactively,
    )

    decisions = build_decisions(log=_log)
    auto_count = sum(1 for decision in decisions if decision.bucket == "auto-merge")
    lines: List[str] = []
    if auto_count:
        _log(
            f"Merging {auto_count} exact duplicate organization pair(s) "
            "(same name, same website)..."
        )
        apply_auto_merges(decisions)
        lines.append(f"Merged {auto_count} exact duplicate organization pair(s).")

    review_summary = describe_duplicate_reviews(decisions)
    reviews = [
        decision
        for decision in decisions
        if decision.bucket in ("review", "skip")
    ]
    if reviews and interactive:
        # Summary is captured before prompts; skip clusters may merge during review.
        if review_summary:
            lines.append("Pre-review state:")
            lines.extend(review_summary)
        _log("These organization pairs need a yes or a skip before the jobs can link.")
        review_interactively(decisions, apply=True)
        lines.append("Those pairs were prompted in this run.")
    else:
        lines.extend(review_summary)
        if reviews:
            lines.append(
                "This run is not a terminal, so those pairs were not prompted. "
                "Re-run the scraper in a terminal, or: "
                "python -m scripts.merge_duplicate_organizations --needs-review --interactive"
            )
    return lines


def _refresh_job_catch_up(
    unprocessed_jobs: List[Tuple[Dict[str, Any], List[str]]],
    started: float,
) -> tuple[JobCatchUpResult, List[Tuple[Dict[str, Any], List[str]]], List[str]]:
    """Run job catch-up and return the result, what's still missing, and summary lines."""
    job_result = process_unprocessed_jobs(unprocessed_jobs)
    original_ids = {job["id"] for job, _needs in unprocessed_jobs}
    remaining = [
        (job, needs)
        for job, needs in find_unprocessed_jobs()
        if job["id"] in original_ids
    ]
    name_reviews: List[str] = []
    if job_result.unresolved_org_names:
        try:
            from scripts.merge_duplicate_organizations import review_lines_for_names

            name_reviews = review_lines_for_names(job_result.unresolved_org_names)
        except Exception as exc:
            _log(f"  Could not list near-duplicate organization names: {exc}")
    job_lines = job_catch_up_lines(
        len(unprocessed_jobs), job_result, remaining, name_reviews
    )
    job_lines[0] += f" ({time.time() - started:.1f}s)"
    return job_result, remaining, job_lines


def catch_up_unprocessed(*, skip_orgs: bool = False, skip_jobs: bool = False) -> Dict[str, Any]:
    """Find any unprocessed orgs/jobs in the DB and process them after scraping.

    Used automatically by the scraper at the end of each run. Returns a dict
    with counts for logging/reporting.

    Set skip_orgs/skip_jobs to True to disable that pass (useful when you only
    want to scrape new data).
    """
    report: Dict[str, Any] = {
        "orgs_total": 0,
        "orgs_processed": 0,
        "orgs_parked": 0,
        "orgs_errors": 0,
        "jobs_total": 0,
        "jobs_processed": 0,
        "jobs_errors": 0,
        "jobs_still": 0,
        "org_lines": [],
        "job_lines": [],
        "review_lines": [],
    }

    # Short-circuit if the feature is explicitly disabled
    if os.environ.get("SCRAPER_SHOULD_CATCH_UP", "1").strip().lower() in ("0", "false", "no", "off"):
        _log("SCRAPER_SHOULD_CATCH_UP=0 — skipping unprocessed catch-up pass.")
        return report

    # ── 1. Organizations first (so jobs can resolve organization_id properly) ──
    if not skip_orgs:
        t0 = time.time()
        eligible_orgs = find_unprocessed_organizations()
        limit = org_batch_limit()
        if limit > 0 and len(eligible_orgs) > limit:
            # Ordered by id, so the backlog drains deterministically across runs
            # instead of blocking the scrape behind hundreds of LLM calls.
            _log(
                f"Found {len(eligible_orgs)} eligible incomplete orgs — "
                f"processing first {limit} (CATCH_UP_ORG_LIMIT={limit})"
            )
            unprocessed_orgs = eligible_orgs[:limit]
        else:
            unprocessed_orgs = eligible_orgs
            if unprocessed_orgs:
                _log(
                    f"Found {len(unprocessed_orgs)} eligible incomplete orgs — "
                    "processing after scraping new data"
                )
        report["orgs_total"] = len(unprocessed_orgs)
        if unprocessed_orgs:
            org_result = process_unprocessed_organizations(unprocessed_orgs)
            report["orgs_processed"] = org_result.success
            report["orgs_errors"] = org_result.errors
            report["orgs_parked"] = org_result.parked
            org_lines = org_catch_up_lines(
                len(unprocessed_orgs),
                org_result.success,
                org_result.parked,
                org_result.parked_reasons,
                org_result.hard_errors,
                org_result.fallbacks,
                org_result.provider_used,
            )
            org_lines[0] += f" ({time.time() - t0:.1f}s)"
            report["org_lines"] = org_lines
            for line in org_lines:
                _log(line)
        else:
            _log("✅ No organizations eligible for assessment.")

    # ── 2. Exact duplicate orgs, then anything a person still has to confirm ──
    if not skip_jobs:
        import sys

        review_lines: List[str] = []
        try:
            review_lines.extend(
                maintain_organization_duplicates(interactive=sys.stdin.isatty())
            )
        except Exception as exc:
            _log(f"Organization duplicate check failed: {exc}")
        review_failed = False
        try:
            review_lines.extend(
                review_parked_organizations(
                    interactive=sys.stdin.isatty(),
                    # With skip_orgs set, no organization is assessed by itself.
                    retry_failures=not skip_orgs,
                )
            )
        except Exception as exc:
            review_failed = True
            review_lines.append(
                f"Could not list parked organizations ({exc}). They are still "
                "listed; run the review again."
            )
        if not review_failed and not any(line.strip() for line in review_lines):
            review_lines = ["Manual review: nothing waiting."]
        else:
            review_lines = ["Manual review", *review_lines]
        report["review_lines"] = review_lines
        for line in review_lines:
            _log(line)

        # After every step that can make an employer SSE, and before the job pass
        # so the restored jobs get their skills in this run.
        try:
            restored = restore_gated_jobs(supabase)
            if restored:
                _log(f"Restored {restored} job(s) whose employer is now SSE.")
        except Exception as exc:
            _log(f"Could not check for jobs whose employer is now SSE: {exc}")

        t0 = time.time()
        unprocessed_jobs = find_unprocessed_jobs()
        report["jobs_total"] = len(unprocessed_jobs)
        if unprocessed_jobs:
            _log(f"Found {len(unprocessed_jobs)} unprocessed jobs — processing after scraping new data")
            job_result, remaining, job_lines = _refresh_job_catch_up(unprocessed_jobs, t0)
            report["job_lines"] = job_lines
            report["jobs_processed"] = len(unprocessed_jobs) - len(remaining)
            report["jobs_still"] = len(remaining)
            report["jobs_errors"] = (
                job_result.llm_errors + job_result.esco_errors + job_result.org_errors
            )
            for line in job_lines:
                _log(line)
        else:
            _log("✅ All jobs already processed.")

    return report
