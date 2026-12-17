"""Load the postings and organizations, and merge skill wordings.

Reads the database backups in supabase/backups/, keeps the SSE postings,
turns each posting's raw skill phrases into merged skills (skill_canon.py)
and joins each posting to its organization's sector and governance type.
"""

from __future__ import annotations

from collections.abc import Callable

import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from scraper_checks import grounded_skills
from reposts import drop_reposts
from skill_shape import skill_names
from skill_canon import (
    PhraseLanguageDetector,
    SkillCanonicalizer,
    build_canonicalizer,
    normalize_phrase,
)

BACKUPS = Path(__file__).resolve().parents[1] / "supabase" / "backups"


@dataclass
class Dataset:
    all_jobs: list[dict]  # every posting in the backup, SSE or not
    orgs_df: pd.DataFrame  # every organization
    jobs_df: pd.DataFrame  # SSE postings with at least one skill
    jobs_with_orgs: pd.DataFrame  # jobs_df joined to organization fields
    canonicalizer: SkillCanonicalizer  # raw phrase -> merged skill (skill_canon.py)
    raw_phrase_count: int  # distinct skill phrases before merging
    n_jobs: int
    n_reposts: int  # older SSE copies of a reposted ad, counted once
    n_jobs_with_org: int
    mentions_total: int  # skill mentions stored for SSE postings, before the check
    unsupported_total: int  # mentions dropped: no word of the skill is in the posting
    unsupported_by_language: dict[str, int]  # the same, for en and fr postings
    translations: Callable[[str], list[str]]  # phrase -> other-language wordings


def english_share_in_french(data: "Dataset") -> float:
    """Share of the skills listed in French postings that are written in English.

    The language is read off each wording (skill_canon), not off the posting.
    Product names such as Excel count as English, so this never reaches 0.
    """
    french = data.jobs_df[data.jobs_df["language"] == "fr"]["skills_raw"]
    languages = [
        data.canonicalizer.phrase_language(normalize_phrase(label))
        for labels in french
        for label in labels
    ]
    known = [lang for lang in languages if lang in ("en", "fr")]
    return known.count("en") / len(known) if known else 0.0


def _mentions(raw) -> int:
    """Distinct skill phrases stored for one posting, ignoring case."""
    return (
        len({str(s).strip().lower() for s in raw if str(s).strip()})
        if isinstance(raw, list)
        else 0
    )


def _translations(canonicalizer: SkillCanonicalizer):
    """phrase -> its wordings in the other language, from the merged groups.

    Only other-language wordings count: same-language ones are rewordings,
    and letting them pass would undo the check for loosely merged skills.
    """

    def other_language(phrase: str) -> list[str]:
        key = normalize_phrase(phrase)
        language = canonicalizer.phrase_language(key)
        if language not in ("en", "fr"):
            return []
        canonical = canonicalizer.canonical(key)
        # The group's own name is one of its wordings too (aliases() leaves it
        # out), and usually the most common one, so the likeliest to be quoted.
        wordings = [canonical, *canonicalizer.aliases(canonical)]
        return [
            a
            for a in wordings
            if a != key
            if canonicalizer.phrase_language(a) not in (language, "?")
        ]

    return other_language


def with_orgs(jobs_df: pd.DataFrame, orgs_df: pd.DataFrame) -> pd.DataFrame:
    """Postings joined to organization fields; a posting with no org is kept."""
    return jobs_df.merge(
        orgs_df[
            ["id", "name", "sector_id", "governance_category", "governance_subtype"]
        ],
        left_on="organization_id",
        right_on="id",
        how="left",
        suffixes=("", "_org"),
    )


def all_sse_postings(all_jobs: list[dict], orgs_df: pd.DataFrame) -> pd.DataFrame:
    """Every SSE posting joined to organization fields, skills or not.

    jobs_with_orgs keeps only postings with a skill left after the word check,
    which is right for counting skills but not for contracts or pay: a posting
    states its terms whether or not a skill was found in it. Reposts are
    already counted once in Dataset.all_jobs (load).
    """
    jobs = pd.DataFrame([j for j in all_jobs if j.get("is_sse") is True])
    if jobs.empty:
        return jobs
    return with_orgs(jobs, orgs_df)


def load() -> Dataset:
    with (BACKUPS / "backup_public_jobs.json").open() as f:
        jobs = json.load(f)
    with (BACKUPS / "backup_public_organizations.json").open() as f:
        organizations = json.load(f)

    # One row per ad: reposts under a new listing id count once (reposts.py).
    n_sse_rows = sum(1 for j in jobs if j.get("is_sse") is True)
    jobs = [j for j in jobs if j.get("is_sse") is not True] + drop_reposts(
        [j for j in jobs if j.get("is_sse") is True]
    )
    jobs_df = pd.DataFrame(jobs)
    orgs_df = pd.DataFrame(organizations)

    # Filter for SSE jobs with skills (null is_sse treated as non-SSE)
    jobs_df = jobs_df[jobs_df["is_sse"].eq(True)].copy()
    # Skill names only: skills_raw may hold {label, quote, verified} objects.
    jobs_df["skills_raw"] = jobs_df["skills_raw"].apply(skill_names)

    # Drop stored skills that share no word with their posting (the report's
    # word check, stricter than production's quote flag; see scraper_checks.py). A
    # skill written in the other language ("food storage" on a French posting)
    # is kept when one of its wordings in the posting's language, taken from
    # the merged skill groups, is in the text.
    language_detector = PhraseLanguageDetector(
        jobs_df["description"], jobs_df["language"]
    )
    translate = _translations(
        build_canonicalizer(
            jobs_df["skills_raw"],
            languages=jobs_df["language"],
            detector=language_detector,
            verbose=False,
        )
    )
    before = jobs_df["skills_raw"].apply(_mentions)
    jobs_df["skills_raw"] = [
        grounded_skills(raw, desc or "", alternatives=translate)
        if isinstance(raw, list)
        else raw
        for raw, desc in zip(jobs_df["skills_raw"], jobs_df["description"], strict=True)
    ]
    dropped = before - jobs_df["skills_raw"].apply(_mentions)
    unsupported = {
        language: int(dropped[jobs_df["language"] == language].sum())
        for language in ("en", "fr")
    }
    unsupported_total = int(dropped.sum())
    mentions_total = int(before.sum())

    # Postings name the same skill many ways ("excel", "microsoft excel",
    # "spreadsheets", "tableur"), so phrases are merged into canonical skills
    # before anything is counted.
    print("Merging synonymous skill phrases (first run embeds every phrase)...")
    canonicalizer = build_canonicalizer(
        jobs_df["skills_raw"], languages=jobs_df["language"], detector=language_detector
    )
    raw_phrase_count = len(canonicalizer.phrases)

    jobs_df["skills"] = jobs_df["skills_raw"].apply(canonicalizer.apply)
    jobs_df = jobs_df[jobs_df["skills"].str.len() > 0]

    jobs_with_orgs = with_orgs(jobs_df, orgs_df)

    return Dataset(
        all_jobs=jobs,
        orgs_df=orgs_df,
        jobs_df=jobs_df,
        jobs_with_orgs=jobs_with_orgs,
        canonicalizer=canonicalizer,
        raw_phrase_count=raw_phrase_count,
        n_jobs=len(jobs_with_orgs),
        n_reposts=n_sse_rows - sum(1 for j in jobs if j.get("is_sse") is True),
        n_jobs_with_org=int(jobs_with_orgs["organization_id"].notna().sum()),
        mentions_total=mentions_total,
        unsupported_total=unsupported_total,
        unsupported_by_language=unsupported,
        translations=translate,
    )
