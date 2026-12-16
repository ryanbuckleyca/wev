"""Centralized prompt templates and utilities for LLM providers.

This module contains reusable prompt components to avoid duplication across
different LLM provider implementations while allowing provider-specific
customization when needed.
"""

import os


def get_summary_prompt_base(max_words: int) -> str:
    """Get the base summary prompt that's common across all providers."""
    return (
        f"Write a single fluent sentence of no more than {max_words} words describing what this person will do and why it matters. "
        "Focus on the day-to-day work, its purpose, and its impact — not on hiring requirements or qualifications. "
        "Where the role serves a social, environmental, or community mission, make that the heart of the sentence. "
        "Do not mention or invent any organisation name, even if it appears in the text — omit the name entirely. "
        "Do not begin with the job title. Do not use phrases like 'This role requires', 'X role requires', or 'The role of X'. "
    )


def get_language_instruction() -> str:
    """Get the language detection and matching instruction."""
    return (
        "IMPORTANT: Detect the language of the job posting. Look for French words, phrases, or job titles. "
        "If the posting contains French content, you MUST write the summary in French. "
        "If the posting is in French, write your sentence in French. If in English, write in English. "
        "If the posting is written in both English and French, or explicitly requires both languages, "
        "you may write the summary in either language."
    )


def get_formatting_rules() -> str:
    """Get formatting rules for summaries."""
    return (
        "Plain prose only — no markdown, no bold, no bullet points, no quotation marks. "
        "No colons anywhere — use 'and', 'while', or a comma instead."
    )


def get_summary_system_prompt_base() -> str:
    """Get the base system prompt for summary generation."""
    return (
        "Output only the summary sentence. "
        "No preamble, no quotation marks, no explanation, no extra sentences, no markdown. "
        "NEVER use a colon. "
        "NEVER start with the job title or 'This role'. "
        "NEVER mention any organisation name. "
    )


def get_language_system_instruction() -> str:
    """Get the language instruction for system prompts."""
    return (
        "CRITICAL: Match the language of the job posting exactly. "
        "French job titles/descriptions → French summary. English → English. "
        "Look for French words, phrases, and job titles in the posting."
    )


def build_summary_prompt(max_words: int, job_title: str | None = None, include_formatting: bool = True) -> str:
    """Build a complete summary prompt from reusable components."""
    prompt_parts = [
        get_summary_prompt_base(max_words),
        get_language_instruction(),
    ]

    if include_formatting:
        prompt_parts.append(get_formatting_rules())

    prompt_parts.append("\n\n")  # Add spacing before the text content

    if job_title:
        prompt_parts.append(f"Job Title: {job_title}\n")

    return "".join(prompt_parts)


def build_summary_system_prompt() -> str:
    """Build a complete summary system prompt from reusable components."""
    return get_summary_system_prompt_base() + get_language_system_instruction()







# ---------------------------------------------------------------------------
# skills_raw extraction prompt variants
# Active variant: SKILLS_RAW_PROMPT_VARIANT=v3|v5|v6|v11 (default v6).
# V3: known-good fallback (simpler, more permissive).
# V5: previous default — two-pass tools/domains with eligibility/screening exclusions.
# V6: current default — {label, quote} per skill; credentials go to qualifications.
# V11: experimental — verbatim-quote grounding, strictest precision.
# ---------------------------------------------------------------------------

SKILLS_RAW_RULES_V3 = (
    "array of short competency phrases (ideally 2–4 words each) naming the "
    "distinct skills, tools, methods, licenses, and certifications that the "
    "posting EXPLICITLY requires or describes as part of the work. "
    "Each phrase should read like a reusable skill label (e.g. 'grant writing', "
    "'donor stewardship', 'CRM data management', 'valid driver's license', "
    "'urban agriculture', 'workshop facilitation'), not a duty sentence or org blurb. "
    "WHERE TO LOOK: pull from requirements/qualifications AND from responsibilities/"
    "duties when those sections name a concrete capability, tool, method, or domain "
    "(e.g. 'Sort donations' → 'donation sorting'; 'animer des ateliers en agriculture "
    "urbaine' → 'animation d'ateliers' and 'agriculture urbaine'; 'Manage cash register "
    "and cash reconciliation' → 'cash reconciliation' and 'point of sale systems'). "
    "Light normalization of explicit wording is OK; inventing capabilities is not. "
    "Do NOT invent soft skills from personality adjectives or vibes "
    "('souriante', 'à l'écoute', 'empathique', 'motivée', 'team player', "
    "'storyteller') and do NOT invent skills from the job title alone when the "
    "body has little content. "
    "THIN POSTINGS: if the ad is mostly a teaser that points to a website / "
    "'full posting elsewhere' with almost no skill content, return [] — never pad. "
    "DO include named tools, software, licenses, and professional certs when listed "
    "(Microsoft Office, Dynamics GP, driver's license, Zumba brevet, etc.). "
    "Do NOT list degrees, years of experience, immunization/proof-of-status, "
    "salary, benefits, location, employer/org names, or job titles as skills. "
    "A typical full posting has about 8–15 distinct competencies; "
    "short ads fewer, dense technical/admin ads sometimes more — calibration hint, "
    "not a hard cap. Prefer missing a borderline soft skill over dropping an "
    "explicitly named tool or core domain skill. "
    "Deduplicate and merge near-duplicates into one phrase. "
    "Match the language of the posting (French posting → French phrases)."
)


SKILLS_RAW_RULES_V5 = (
    "array of short skill-label phrases. Mentally extract in two passes, then merge: "
    "(1) TOOLS PASS — named software, systems, and occupational licenses/certs that "
    "are capabilities someone performs with (Office, Dynamics GP, Tessitura, "
    "driver's license, Zumba brevet, CPR, trade tickets, etc.). "
    "(2) DOMAIN PASS — distinct transferable domains/methods clearly required from "
    "duties or requirements (fundraising, urban agriculture, workshop facilitation, "
    "accounts payable, donor stewardship, etc.). "
    "Do not atomize every duty bullet into its own skill; merge related bullets "
    "into one domain label. "
    "Always keep what the posting requires the person to hold or speak: licences and "
    "certificates, named as the certificate itself (driver's licence / permis de "
    "conduire, food handler certificate / attestation en hygiène et salubrité "
    "alimentaire, first aid certificate), not as the activity ('food handling'), and "
    "required languages "
    "(français oral et écrit, bilingual French/English). "
    "CLASSIFY before including — omit entire categories that are not transferable skills: "
    "(a) ELIGIBILITY / SCREENING — anything that proves fitness to be hired rather than "
    "ability to do the work (background checks, vulnerable-sector checks, security "
    "clearances, proof of immunization/status, citizenship/work-permit attestations); "
    "(b) LEGAL INSTRUMENTS — titles of statutes, acts, regulations, or bylaws as labels; "
    "if the posting describes applied regulatory work, use a domain skill such as "
    "'regulatory compliance' instead of the instrument's name; "
    "(c) FORMAL EDUCATION CREDENTIALS — degrees, diplomas, and years-of-experience lines "
    "(our matcher targets ESCO skills/competences, not the ESCO qualifications pillar); "
    "(d) SOFT VIBES / META — personality adjectives, org names, job titles, salary/benefits. "
    "Keep occupational licenses and professional practice certs in (1); drop screening "
    "clearances even when listed under 'Requirements'. "
    "Thin teasers with almost no skill content → []. "
    "Calibration: aim for roughly 8–12 on a typical full posting after merging; "
    "short ads fewer. Prefer a slightly short precise list over a padded one. "
    "Write every label in the posting's own language: a French posting gets French "
    "labels ('préparation des aliments', not 'food preparation')."
)

# V6 (default): the skill definition agreed 2026-12-15. One label per skill the
# posting names, each with the words it came from; licences and certifications
# are qualifications (kind "credential"), not skills.
SKILLS_RAW_RULES_V6 = (
    "array of objects, one per skill: "
    '{"label": short skill name, "quote": the exact words from the job DESCRIPTION '
    "it comes from, copied character for character}. "
    "A skill is something a person can learn, show evidence of, and take to another "
    "job: knowledge of a field (trauma-informed care, fisheries governance), what "
    "they can do (bookkeeping, grant writing), named software and systems (Excel, "
    "Salesforce, CADAC). Languages are not skills here: they go in language_required. "
    "NAME each skill from the posting's own words, changed only as much as needed to "
    "make a skill name; never add anything the posting does not say "
    "('provide coaching, mentorship and training to front-line staff' → "
    "'staff coaching', 'staff mentoring', 'staff training'; 'You listen carefully' → "
    "'active listening'). "
    "ONE LABEL PER SKILL NAMED: when the posting names several skills in one sentence "
    "or list, give each its own label; do not merge different skills into one, and "
    "do not repeat one skill under two names. "
    "BE COMPLETE: go through every duty and every requirement, one by one, and list "
    "the skills each one needs; most skills are in the duties, not only the "
    "requirements. A long posting often has 20 or more. "
    "('Lead, coach and support a multidisciplinary team' → 'team leadership', "
    "'staff coaching', 'staff support'.) "
    "Duties count through the skill they need ('Manage program budgets' → "
    "'budget management'). In an 'or' list ('experience in program coordination, "
    "project management, or operations'), list each skill. "
    "OMIT: languages (français, English, bilingualism; they go in language_required); "
    "licences and certifications (CPR, first aid certificate, driver's licence, "
    "CPA, food handler certificate) — they go in qualifications as kind 'credential'; "
    "what one is about is a skill only when the posting asks for the ability itself "
    "('first aid' yes, 'CPR certification' no); degrees and years of experience; "
    "background checks, clearances, work permits and other eligibility conditions; "
    "things to own (a car, a laptop, internet); personality traits and attitudes "
    "(organized, patient, curious, community-minded, passionate); generic workplace "
    "skills nearly every job asks for (communication, teamwork, working "
    "independently, time management, problem solving, adaptability) unless the "
    "posting ties them to the work itself ('active listening' for a crisis line); "
    "skills the job says it will teach; titles of laws; the job title, the "
    "employer's name and program names. "
    "Every skill must come from the description itself, never from the job title. "
    "Thin teasers with almost no skill content → []. Never pad. "
    "Write every label in the posting's own language: a French posting gets French "
    "labels ('préparation des aliments', not 'food preparation'), and its quote is "
    "the French words."
)

# Inspired by the llm-extract tagger Phase 1: explicit asks only, each phrase
# must be supportable by a verbatim quote (quote is mental check — do not emit it).
SKILLS_RAW_RULES_V11 = (
    "array of short skill-label phrases (2–4 words) listing skills, tools, "
    "qualifications, certifications, and languages the posting EXPLICITLY asks for. "
    "Grounding rule: include a phrase ONLY if you can point to a verbatim quote in "
    "the posting that supports it — do not invent from vibes, job title alone, or "
    "topical adjacency. Do not emit the quote; emit the normalized skill label only. "
    "This is extraction, not taxonomy recall — never invent ESCO/occupation labels "
    "the posting did not ask for. "
    "Normalize lightly ('Experience with Salesforce' → 'Salesforce'; "
    "'Sort donations' → 'donation sorting'). "
    "Merge near-duplicates; do not atomize every duty bullet. "
    "Omit: personality adjectives, degrees-as-skills, years-of-experience lines, "
    "immunization/proof-of-status, salary/benefits, org names, job titles. "
    "Thin teasers that point to a website with almost no skill content → []. "
    "Calibration: typical full posting ≈ 8–12 after merging; short ads fewer; "
    "dense tool lists may go higher when each tool is named. Match posting language."
)

_SKILLS_RAW_RULES_BY_VARIANT = {
    "v3": SKILLS_RAW_RULES_V3,
    "v5": SKILLS_RAW_RULES_V5,
    "v11": SKILLS_RAW_RULES_V11,
    "v6": SKILLS_RAW_RULES_V6,
}

_SKILLS_BIT_BY_VARIANT = {
    "v3": (
        "2) Skills (explicit competencies / tools / licenses from requirements AND "
        "duties — short skill-label phrases; never invent from personality vibes or "
        "thin teasers; include named software/licenses and core domain skills stated "
        "in the posting; omit degrees and years-of-experience lines)"
    ),
    "v5": (
        "2) Skills (two-pass tools/occupational-certs then domain skills; classify and "
        "omit eligibility/screening, legal-instrument titles, and formal education "
        "credentials — matcher is ESCO skills not qualifications; thin → [])"
    ),
    "v6": (
        "2) Skills (one {label, quote} per skill the posting names, labels from its own "
        "words; licences and certifications go to qualifications as 'credential'; "
        "languages go to language_required; no traits or generic skills; thin → [])"
    ),
    "v11": (
        "2) Skills (explicit asks only — each phrase must be supportable by a verbatim "
        "quote in the posting; tools/quals/languages included; no taxonomy hallucination; "
        "thin → []; ~8–12 after merging)"
    ),
}


def get_skills_raw_prompt_variant() -> str:
    """Return active skills_raw prompt variant (default v6; v5 is the previous one)."""
    raw = (os.environ.get("SKILLS_RAW_PROMPT_VARIANT") or "v6").strip().lower()
    return raw if raw in _SKILLS_RAW_RULES_BY_VARIANT else "v6"


def get_skills_raw_extraction_rules() -> str:
    """Quality-focused rules for jobs.skills_raw phrase extraction.

    Phrases are later 1:1 embedded and matched to ESCO — junk phrases crowd out
    real competencies, so prefer sparse, distinct skill labels over exhaustive
    dump of job-ad wording.

    Select variant via SKILLS_RAW_PROMPT_VARIANT (v3|v5|v6|v11). Default: v6, which
    returns {label, quote} objects; the others return plain labels.
    Set SKILLS_RAW_PROMPT_VARIANT=v3 to use the simpler fallback rules.
    Set SKILLS_RAW_PROMPT_VARIANT=v11 for experimental verbatim-quote grounding.
    """
    return _SKILLS_RAW_RULES_BY_VARIANT[get_skills_raw_prompt_variant()]


# What a job asks of the person in languages, kept apart from the language the
# posting is written in (jobs.language, decided from the text by code).
LANGUAGE_REQUIRED_RULES = (
    "array of the languages the job asks the person to speak, read or write, as the "
    "posting states them. Each item is "
    '{"language": ISO 639-1 code ("fr", "en", "es", ...), "level": "required" or '
    '"asset", "quote": the exact words from the job DESCRIPTION, copied character for '
    "character}. Use \"mul\" for other languages the posting does not name "
    "('another language an asset'). "
    "'Bilingual' / 'bilingue' / 'bilinguisme' in a Canadian posting means French and "
    "English: give one item for fr and one for en, with the same quote. "
    "Level is 'asset' when the posting says so ('an asset', 'un atout', 'preferred', "
    "'souhaité', 'un plus', 'would be an advantage'); otherwise 'required'. When it "
    "asks for one language and calls another an asset ('maîtrise du français; anglais, "
    "un atout'), give each its own level. "
    "Only what the posting says: do not infer a language from the language the posting "
    "is written in or from the employer's location. Empty array when the posting names "
    "no language."
)


def get_unified_system_prompt(include_sse: bool = False) -> str:
    """Get system prompt for unified job processing."""
    base_parts = [
        "You are an expert job analyst. For each job, provide:",
        "- summary: 1 sentence describing the work and its impact",
        "- language: string - 'en' or 'fr', the language the posting is WRITTEN in "
        "(not the languages it asks for: those go in language_required)",
        f"- language_required: {LANGUAGE_REQUIRED_RULES}",
        f"- skills_raw: {get_skills_raw_extraction_rules()}",
        "- benefits: array of benefits the posting explicitly offers. Each item is "
        '{"label": short name, "quote": verbatim words from the posting}. '
        "Empty array when none are stated. Never infer a benefit that is not written.",
        "- qualifications: array of education, experience and credential requirements "
        'the posting explicitly states. Each item is {"kind": "education", "experience" '
        'or "credential", "label": short name, "quote": verbatim words from the posting}. '
        "A credential is a licence or certification (CPR, first aid certificate, "
        "driver's licence, CPA, food handler certificate). "
        "Empty array when none are stated. A skill is not a qualification.",
    ]

    if include_sse:
        base_parts.extend([
            "- is_sse: boolean - true only for social/solidarity economy employers "
            "(nonprofit, cooperative, mutual, union, etc.). "
            "false for government/public-sector employers and conventional for-profits",
            "- sse_confidence: float 0-1 for classification confidence",
        ])

    base_parts.extend([
        "CRITICAL: Match the language of each job posting exactly, job by job (a batch "
        "mixes English and French postings). ",
        "A French posting gets a French summary AND French skills_raw, benefits and "
        "qualifications labels; an English posting gets English. Never translate a "
        "French posting's skills into English. ",
        "Look for French words, phrases, and job titles in the posting. ",
        "Output a raw JSON array only. No markdown, no code fences, no explanation."
    ])

    return "\n".join(base_parts)


def get_unified_prompt_instructions(include_sse: bool = False) -> str:
    """Get the main instructions for unified processing prompts."""
    skills_bit = _SKILLS_BIT_BY_VARIANT[get_skills_raw_prompt_variant()]
    if include_sse:
        return (
            "For each job, extract: 1) Summary (1 sentence), "
            f"{skills_bit}, "
            "3) SSE classification."
        )
    else:
        return (
            "For each job, extract: 1) Summary (1 sentence), "
            f"{skills_bit}. "
            "Skip SSE classification."
        )
