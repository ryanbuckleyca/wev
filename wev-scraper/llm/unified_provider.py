"""Unified LLM provider with multi-tier fallback for complete job processing.

Tries backends in order:
  gemini-3.6-flash → gemini-3.5-flash-lite → [groq] → ollama
When ``ENV_MODE=local`` Ollama moves to the front instead:
  ollama → gemini-3.6-flash → gemini-3.5-flash-lite → [groq]
Ollama is only included when ``ENABLE_LOCAL_FALLBACK`` is set. Groq is omitted
by default for job assessment (set ``UNIFIED_INCLUDE_GROQ=1`` to re-enable;
``UNIFIED_SKIP_GROQ=1`` still wins). Hard daily/free-tier 429s burn that backend
for the process; the run aborts only once every usable API backend in the chain
has hit one (permission-denied backends are not counted).

Each call uses ``task=unified``: summary + values + SSE fields are all inferred
from the job text in one JSON payload.

Live **Google Search** in the Gemini SDK is off for ``task=unified`` unless
``FORCE_GROUNDING=1`` — that is independent of whether SSE columns appear in the prompt.
"""

import logging
import os
import re
import time
from typing import Any, Dict, List

from llm.base import BaseLLMProvider, LLMProviderError, error_suggests_try_next_provider
from llm.config import should_use_grounding
from llm.cooldown import (
    DailyQuotaExhaustedError,
    ProviderCooldownMixin,
    fallback_reason,
    format_fallback_chain,
    get_cooldown_seconds,
    is_daily_quota_exhausted_error,
    is_provider_daily_exhausted,
    is_provider_permission_denied,
    is_quota_exhausted_error,
    mark_provider_daily_exhausted,
    permission_key,
)
from llm.gemini import GeminiProvider
from llm.gemini_fallback import gemini_sse_lite_model, gemini_sse_primary_model
from llm.groq import GroqProvider
from llm.local_grounded import LocalGroundedProvider
from llm.prompts import (
    get_unified_prompt_instructions,
    get_unified_system_prompt,
)
from settings import is_local_env

logger = logging.getLogger(__name__)

# Single prompt shape for every backend: always request SSE *fields* (model infers from text).
UNIFIED_INCLUDE_SSE_FIELDS = True

# Transient Gemini capacity (503 / high demand): retry same model before falling through.
_GEMINI_TRANSIENT_RETRIES = 4
_GEMINI_TRANSIENT_BACKOFF_S = 15.0


# Characters of each posting's text (HTML removed, utils.job_quality.description_text)
# the model sees. Both passes read whole postings: 8,000 cut 21% of English
# postings, whose requirements usually come last. complete_batch splits a batch
# that goes over the token budget, so a batch of long postings takes several
# calls (each counts toward the daily request quota).
UNIFIED_MAX_DESC_CHARS = 100000
TERMS_MAX_DESC_CHARS = UNIFIED_MAX_DESC_CHARS

# Most tokens of postings sent in one call: about 3 typical postings, and a long
# one alone. Measured on flash-lite (2026-12-16, same 20 postings): 86% of
# reviewed skills found in small calls vs 74% with 10 postings per call. Costs
# about 4x the requests. 0 = the provider's own budget (about 50,000 on Gemini).
UNIFIED_BATCH_TOKENS = int(os.getenv("UNIFIED_BATCH_TOKENS", "4000") or 0)


# English words or endings: a label without them ("animation", "Excel") is not
# counted as English, so French labels without accents are not flagged.
_ENGLISH_HINT = re.compile(
    r"\b(?:and|of|the|for|with)\b|\w{3,}ing\b|\b(?:management|planning|food|customer|safety"
    r"|support|skills?|knowledge|writing|maintenance|storage|cleaning|preparation|approach)\b",
    re.IGNORECASE)


def skills_in_english(language: str | None, skills: list[str]) -> bool:
    """A French posting whose skills are mostly English labels (more than half
    show English words, with at least two to judge)."""
    if language != "fr" or len(skills) < 2:
        return False
    return sum(1 for s in skills if _ENGLISH_HINT.search(s)) > len(skills) / 2


# Field names the unified answer uses (top level, and inside skills_raw,
# language_required, qualifications, benefits).
_ANSWER_KEYS = (
    "index", "summary", "language", "language_required", "skills_raw", "benefits",
    "qualifications", "is_sse", "sse_confidence", "label", "quote", "level", "kind",
    "reasoning",
)
# One of those names at the start of a line with its quote marks missing, as in
#     language_required: [],
# The answer is pretty-printed, and a line break inside a string is written \n,
# so a name at a line start is always a key, never part of a value.
_BARE_KEY = re.compile(r"^([ \t]*)(" + "|".join(_ANSWER_KEYS) + r")[ \t]*:", re.MULTILINE)


def _answer_number(item: Any) -> int | None:
    """The JOB number an answer says it is for (its "index"), or None."""
    if not isinstance(item, dict):
        return None
    value = item.get("index")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value.strip())
    return None


def _bind_answers(items: list, expected: int) -> list:
    """Put each answer at its job's place in the batch (JOB n -> position n-1).

    The prompt numbers the postings JOB 1..n and each answer repeats its number
    as "index". When every answer has a distinct number in that range, the
    numbers decide, so a skipped or reordered answer cannot land on another job.
    Without usable numbers, answers are taken in order only when there is one
    per job and no number says otherwise (each is missing or matches its place,
    1-based, or all 0-based in order); otherwise none is used (which answer is
    whose is a guess), and the batch is left for the retry or the next run.
    """
    numbers = [_answer_number(item) for item in items]
    if (
        items
        and all(n is not None and 1 <= n <= expected for n in numbers)
        and len(set(numbers)) == len(numbers)
    ):
        bound: list = [None] * expected
        for n, item in zip(numbers, items, strict=True):
            bound[n - 1] = item
        return bound
    if len(items) == expected and (
        all(n is None or n == place + 1 for place, n in enumerate(numbers))
        or numbers == list(range(expected))
    ):
        return items
    logger.warning(
        "Unified reply has %d answer(s) for %d job(s) and no JOB numbers that place them; "
        "none used, so no answer lands on the wrong job",
        len(items),
        expected,
    )
    return [None] * expected


def _quote_bare_keys(text: str) -> str:
    """Put back the quote marks the model left off known field names.

    Only the format is mended: no value is added, removed or changed.
    """
    return _BARE_KEY.sub(r'\1"\2":', text)


def _describe_json_failure(text: str, window: int = 150) -> str:
    """Say why text is not a JSON array: the error, where it is, and the text around it."""
    import json

    text = text.strip()
    if not text:
        return "empty reply"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        before = text[max(0, e.pos - window):e.pos]
        after = text[e.pos:e.pos + window]
        return (
            f"{e.msg} at char {e.pos} of {len(text)} (line {e.lineno} col {e.colno}); "
            f"around it: {before!r} <<HERE>> {after!r}"
        )
    return f"valid JSON but a {type(parsed).__name__}, not an array ({len(text)} chars)"


def _is_gemini_provider_name(name: str) -> bool:
    return "gemini" in (name or "").lower()




class UnifiedJobProcessor(ProviderCooldownMixin):
    """Unified job processor with intelligent fallback chain."""

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key
        # Track providers with quota exhaustion and when they can be retried
        self._exhausted_until: dict[str, float] = {}
        self._cooldown_seconds = get_cooldown_seconds()

        primary = gemini_sse_primary_model()
        lite = gemini_sse_lite_model()

        # When ENV_MODE=local, prefer Ollama early for unified batches (no API spend).
        local_first = [
            ("ollama", lambda: LocalGroundedProvider(), "Ollama (local LLM)"),
        ] if is_local_env() else []

        # Assessment stays on Gemini (+ optional Ollama). Opt in to Groq explicitly.
        include_groq = os.environ.get("UNIFIED_INCLUDE_GROQ", "").strip().lower() in (
            "1", "true", "yes", "on",
        )
        # Legacy: UNIFIED_SKIP_GROQ=1 remains an explicit skip even if INCLUDE is set.
        skip_groq = os.environ.get("UNIFIED_SKIP_GROQ", "").strip().lower() in (
            "1", "true", "yes", "on",
        )

        candidates = [
            *local_first,
            (primary, lambda: GeminiProvider(api_key=api_key, model=primary), f"Gemini ({primary})"),
            (lite, lambda: GeminiProvider(api_key=api_key, model=lite), f"Gemini ({lite})"),
        ]
        if include_groq and not skip_groq:
            candidates.append(("groq", lambda: GroqProvider(), "Groq"))
        elif skip_groq:
            logger.warning("Skipping LLM provider groq (UNIFIED_SKIP_GROQ is set)")
        else:
            logger.warning(
                "Skipping LLM provider groq (set UNIFIED_INCLUDE_GROQ=1 to enable for unified)"
            )
        # Always append Ollama last when not already first (API-exhausted fallback).
        if not is_local_env():
            candidates.append(
                ("ollama", lambda: LocalGroundedProvider(), "Ollama (local LLM)"),
            )

        enable_local = os.environ.get("ENABLE_LOCAL_FALLBACK", "").strip().lower() in ("1", "true", "yes", "on")

        self.providers = []
        for name, factory, description in candidates:
            if not enable_local and name == "ollama":
                logger.warning("Skipping LLM provider ollama (ENABLE_LOCAL_FALLBACK not set)")
                continue
            try:
                provider = factory()
                if not provider.is_available():
                    logger.warning("Skipping LLM provider %s (not available)", name)
                    continue
                self.providers.append({
                    "name": name,
                    "provider": provider,
                    "description": description,
                })
            except Exception as e:
                logger.warning("Skipping LLM provider %s (not usable): %s", name, e)

        self.last_successful_provider = None
        self.max_desc_chars = UNIFIED_MAX_DESC_CHARS

    @staticmethod
    def _perm_key(provider_info: dict) -> str:
        return permission_key(provider_info["name"], provider_info["provider"])

    def _api_providers(self) -> list[dict]:
        """Backends that count toward 'all models exhausted'.

        Excludes ollama and tiers disabled by a 403 this process: those cannot
        recover with a quota reset, so they must not block the daily-quota abort.
        """
        return [
            p
            for p in self.providers
            if p["name"] != "ollama"
            and not is_provider_permission_denied(self._perm_key(p))
        ]

    def _api_provider_names(self) -> list[str]:
        return [p["name"] for p in self._api_providers()]

    def _all_api_daily_quotas_exhausted(self) -> bool:
        providers = self._api_providers()
        return bool(providers) and all(
            is_provider_daily_exhausted(self._perm_key(p)) for p in providers
        )

    def _raise_if_all_daily_quotas_exhausted(
        self,
        cause: Exception | None = None,
        fallbacks: list[dict] | None = None,
    ) -> None:
        if self._all_api_daily_quotas_exhausted():
            exhausted = self._api_provider_names()
            logger.error(
                "All LLM backends hit daily/free-tier quota — aborting run. "
                "Exhausted: %s. Swap GEMINI_API_KEY / GROQ_API_KEY (new projects) "
                "or enable billing, then resume.",
                ", ".join(exhausted),
            )
            err = DailyQuotaExhaustedError(exhausted, cause)
            err.fallbacks = list(fallbacks or [])
            if cause is not None:
                raise err from cause
            raise err



    def _try_provider(self, provider_info: dict, jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Try a specific provider for job processing."""
        provider = provider_info["provider"]
        if not provider.is_available():
            raise LLMProviderError(f"Provider {provider_info['name']} not available")
        try:
            return self._process_with_provider(
                jobs, provider, include_sse=UNIFIED_INCLUDE_SSE_FIELDS,
            )
        except Exception as e:
            logger.warning(f"Provider {provider_info['name']} failed: {e}")
            raise

    def _process_with_provider(self, jobs: List[Dict], provider: BaseLLMProvider, include_sse: bool) -> Dict[str, Any]:
        """Build prompt, call provider, and parse response."""
        prompt = self._build_unified_prompt(jobs, include_sse=include_sse)
        result = provider.complete(
            prompt,
            system=get_unified_system_prompt(include_sse=include_sse),
            task="unified",
        )
        return self._parse_unified_response(result, len(jobs))

    def _build_unified_prompt(self, jobs: List[Dict], include_sse: bool = False) -> str:
        """Build comprehensive prompt for unified processing."""
        from utils.job_values_prompts import format_job_chunks

        prompt_parts = [
            get_unified_prompt_instructions(include_sse),
            "IMPORTANT: 'language' is the language each posting is written in ('fr' or "
            "'en'). The languages the job asks the person to speak go in "
            "language_required, never in skills_raw.",
        ]

        job_chunks = format_job_chunks(jobs, max_desc_chars=self.max_desc_chars)
        for chunk in job_chunks:
            prompt_parts.append(f"\n{chunk}")

        fields = (
            "index, summary, language, language_required, skills_raw, benefits, "
            "qualifications, is_sse, sse_confidence"
            if include_sse
            else "index, summary, language, language_required, skills_raw, benefits, qualifications"
        )
        prompt_parts.append(f"\n\nOutput JSON array with objects containing: {fields}")

        return "".join(prompt_parts)

    def _parse_unified_response(self, response: str, expected_jobs: int) -> Dict[str, Any]:
        """Parse the unified response into structured results.

        Handles all LLM output styles:
        - Raw JSON array
        - JSON wrapped in ```json ... ``` or ``` ... ``` fences
        - JSON with leading/trailing prose
        """
        import json
        import re

        from utils.skill_quotes import skill_entries

        VALID_LANGUAGES = frozenset({"en", "fr", "bilingual"})

        def try_parse(text: str):
            text = text.strip()
            # Direct parse
            try:
                result = json.loads(text)
                if isinstance(result, list):
                    return result
            except json.JSONDecodeError:
                pass
            # Extract first [...] block
            match = re.search(r'\[.*\]', text, re.DOTALL)
            if match:
                try:
                    result = json.loads(match.group(0))
                    if isinstance(result, list):
                        return result
                except json.JSONDecodeError:
                    pass
            return None

        def enforce_limits(items: list) -> list:
            """Validate language and drop fields this pass no longer owns."""
            for item in items:
                # A job's work values are its employer's (organization assessment),
                # never read from the posting: discard any the model volunteers.
                if isinstance(item, dict):
                    item.pop("values", None)
                    item.pop("values_rated", None)
                if isinstance(item, dict) and "language" in item:
                    raw_lang = item.get("language")
                    if not isinstance(raw_lang, str):
                        logger.warning(
                            "Unexpected language value from LLM (not a string): %r — omitting",
                            raw_lang,
                        )
                        item.pop("language", None)
                    else:
                        lang = raw_lang.lower()
                        if lang in VALID_LANGUAGES:
                            item["language"] = lang
                        else:
                            logger.warning(
                                "Unexpected language value from LLM: %r — omitting", lang
                            )
                            item.pop("language", None)
                if isinstance(item, dict) and "skills_raw" in item:
                    raw_skills = item.get("skills_raw")
                    if isinstance(raw_skills, list):
                        # {label, quote} objects (v6) or plain labels (older variants).
                        item["skills_raw"] = [
                            {"label": e["label"], "quote": e["quote"]}
                            for e in skill_entries(raw_skills)
                        ]
                        labels = [e["label"] for e in item["skills_raw"]]
                        if skills_in_english(item.get("language"), labels):
                            # Kept (better than none), but logged: the prompt says
                            # a French posting gets French labels.
                            logger.warning("French posting got English skills: %s", labels)
                    else:
                        logger.warning(
                            "Unexpected skills_raw value from LLM (not a list): %r — omitting",
                            raw_skills,
                        )
                        item.pop("skills_raw", None)
            return items

        # 1. Try raw response first
        def answers(items: list) -> Dict[str, Any]:
            bound = _bind_answers(enforce_limits(items), expected_jobs)
            return {"results": bound, "count": sum(1 for item in bound if item is not None)}

        result = try_parse(response)
        if result is not None:
            return answers(result)

        # 2. Strip markdown fences and retry
        stripped = re.sub(r"^```(?:json)?\s*", "", response.strip(), flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped.strip())
        result = try_parse(stripped)
        if result is not None:
            return answers(result)

        # 3. Put back quote marks the model left off a field name, and retry
        mended = _quote_bare_keys(stripped)
        if mended != stripped:
            result = try_parse(mended)
            if result is not None:
                logger.warning("Unified response had field names without quote marks; mended them")
                return answers(result)

        logger.error(
            "Failed to parse unified response: %s... (%s)",
            response[:200],
            _describe_json_failure(stripped),
        )
        return {"results": [], "count": 0, "error": "Failed to parse response"}

    def process_jobs(self, jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Process jobs with intelligent fallback chain, using token-aware batching."""
        if not jobs:
            return {"results": [], "count": 0, "provider": None}

        last_error = None
        attempted_providers = []
        fallbacks: list[dict] = []

        def _remember(name: str, reason: str) -> None:
            note = {"provider": name, "reason": reason}
            if note not in fallbacks:
                fallbacks.append(note)

        logger.info(f"Processing {len(jobs)} jobs with unified processor")

        # Answers kept as each call succeeds, by position in *jobs*: a retry or the
        # next backend is sent only the jobs still unanswered, never the calls
        # that already worked (that multiplied requests while Gemini was busy).
        # Each answer keeps the provider that gave it: one batch can now mix them.
        answered: dict[int, tuple[Any, str]] = {}
        position = {id(job): i for i, job in enumerate(jobs)}

        for provider_info in self.providers:
            provider_name = provider_info['name']
            perm_key = self._perm_key(provider_info)

            # Skip backends whose key already hit its daily/free-tier quota this
            # process (here or in another chain sharing the same key).
            if is_provider_daily_exhausted(perm_key):
                attempted_providers.append(f"{provider_name} (daily quota)")
                _remember(provider_name, "free-tier daily quota")
                continue

            # Skip providers in cooldown / permission-denied disable
            if self._is_provider_in_cooldown(provider_name, perm_key=perm_key):
                skip_reason = self._provider_skip_reason(provider_name, perm_key=perm_key)
                label = (
                    "permission denied"
                    if skip_reason == "permission denied"
                    else "cooldown"
                )
                attempted_providers.append(f"{provider_name} ({label})")
                _remember(provider_name, skip_reason)
                continue

            attempted_providers.append(provider_name)

            try:
                logger.info(f"🔄 Trying provider: {provider_info['description']} ({provider_name})")
                provider = provider_info["provider"]
                if not provider.is_available():
                    raise LLMProviderError(f"Provider {provider_name} not available")

                system = get_unified_system_prompt(include_sse=UNIFIED_INCLUDE_SSE_FIELDS)

                def build_prompt(batch: List[Dict], _sse: bool = UNIFIED_INCLUDE_SSE_FIELDS) -> str:
                    return self._build_unified_prompt(batch, include_sse=_sse)

                def parse_response(raw: str, batch: List[Dict], _name: str = provider_name) -> List[Any]:
                    parsed = self._parse_unified_response(raw, len(batch))
                    results = parsed.get("results", [])
                    # Pad to batch length if needed
                    while len(results) < len(batch):
                        results.append(None)
                    results = results[:len(batch)]
                    for job, result in zip(batch, results, strict=False):
                        # Only a real answer counts: an unreadable reply, or one with
                        # nothing but the job's index, is left for the retry or the
                        # next backend.
                        if isinstance(result, dict) and any(k != "index" for k in result):
                            answered[position[id(job)]] = (result, _name)
                    return results

                # On Gemini, retry transient 503/high-demand before falling to the next backend.
                attempts = (
                    _GEMINI_TRANSIENT_RETRIES if _is_gemini_provider_name(provider_name) else 1
                )
                all_results = None
                for attempt in range(attempts):
                    try:
                        remaining = [job for i, job in enumerate(jobs) if i not in answered]
                        # The setting only ever shrinks a provider's own batch
                        # (Ollama sends one posting per call and cuts long prompts).
                        own = (provider.get_token_limits() or {}).get("recommended_batch_size")
                        budget = min(UNIFIED_BATCH_TOKENS, own) if UNIFIED_BATCH_TOKENS and own else None
                        if remaining:
                            provider.complete_batch(
                                items=remaining,
                                build_prompt=build_prompt,
                                parse_response=parse_response,
                                system=system,
                                task="unified",
                                raise_for_fallback=True,
                                token_budget=budget or UNIFIED_BATCH_TOKENS or None,
                            )
                        all_results = [(answered.get(i) or (None, None))[0] for i in range(len(jobs))]
                        all_providers = [(answered.get(i) or (None, None))[1] for i in range(len(jobs))]
                        break
                    except Exception as e:
                        transient = error_suggests_try_next_provider(e)
                        if (
                            transient
                            and _is_gemini_provider_name(provider_name)
                            and attempt < attempts - 1
                            and not is_quota_exhausted_error(e)
                        ):
                            wait = _GEMINI_TRANSIENT_BACKOFF_S * (attempt + 1)
                            logger.warning(
                                "Gemini %s transient error (attempt %s/%s): %s — retrying in %.0fs",
                                provider_name,
                                attempt + 1,
                                attempts,
                                e,
                                wait,
                            )
                            print(
                                f"  ⏳ Gemini busy ({provider_name}), retrying in {wait:.0f}s "
                                f"(attempt {attempt + 1}/{attempts})…",
                                flush=True,
                            )
                            time.sleep(wait)
                            continue
                        raise

                self.last_successful_provider = provider_name
                _gs = should_use_grounding("unified")
                logger.info(
                    "✅ Success with %s: processed %s jobs (google_search_grounding=%s)",
                    provider_name,
                    len(all_results),
                    _gs,
                )

                if attempted_providers[0] != provider_name:
                    logger.info(f"🔄 Fallback successful: {attempted_providers[0]} → {provider_name}")

                return {
                    "results": all_results,
                    # Who answered each job (a retry can move later jobs to the next backend).
                    "providers": all_providers,
                    "count": len(all_results),
                    "provider": provider_name,
                    "uses_google_search_grounding": _gs,
                    # Backward compat: real web search only when FORCE_GROUNDING / task enables it
                    "has_grounding": _gs,
                    "attempted_providers": attempted_providers,
                    "fallbacks": list(fallbacks),
                }

            except Exception as e:
                last_error = e
                error_msg = str(e).lower()

                # Hard daily/free-tier 429: burn this backend for the run, try the next
                # (including Ollama). Final exhaustion check runs after the loop.
                if is_daily_quota_exhausted_error(e):
                    mark_provider_daily_exhausted(perm_key)
                    _remember(provider_name, "free-tier daily quota")
                    print(
                        f"  ⚠️ Daily/free-tier quota hit on {provider_name} — trying next backend…",
                        flush=True,
                    )
                    continue

                # Soft RPM/TPM or auth: cooldown / process-disable, then next provider
                _remember(provider_name, fallback_reason(e))
                if self._mark_provider_failure(provider_name, e, perm_key=perm_key):
                    continue
                if "not available" in error_msg:
                    logger.warning(f"❌ Provider {provider_name} not available: {e}")
                else:
                    logger.warning(f"💥 Failed with {provider_name}: {e}")
                continue

        # Some calls worked before every backend failed (often: the daily quota ran
        # out mid-batch). Keep those answers; the rest come back None and are
        # retried next run. If every backend is out of quota, the next batch aborts.
        if answered:
            logger.warning(
                "Kept %s of %s answers before every provider failed: %s",
                len(answered), len(jobs), last_error,
            )
            kept = [answered.get(i) or (None, None) for i in range(len(jobs))]
            return {
                "results": [result for result, _ in kept],
                "providers": [name for _, name in kept],
                "count": len(jobs),
                "provider": next(name for _, name in reversed(kept) if name),
                "attempted_providers": attempted_providers,
                "fallbacks": list(fallbacks),
            }

        # If every API backend burned daily quota while others were mid-cooldown, abort now.
        self._raise_if_all_daily_quotas_exhausted(last_error, fallbacks)

        if not last_error:
            skipped = format_fallback_chain(fallbacks) or "no providers configured"
            error_msg = f"All providers skipped before any call: {skipped}"
        else:
            error_msg = f"All providers failed. Last error: {last_error}"
        logger.error(f"❌ {error_msg}")
        logger.error(f"📊 Attempted providers in order: {' → '.join(attempted_providers)}")

        return {
            "results": [],
            "count": 0,
            "provider": None,
            "attempted_providers": attempted_providers,
            "fallbacks": list(fallbacks),
            "error": error_msg
        }

    def get_token_limits(self) -> dict:
        """Return token limits for the best available provider."""
        for provider_info in self.providers:
            try:
                if provider_info["provider"].is_available():
                    return provider_info["provider"].get_token_limits()
            except Exception:
                continue

        # Fallback defaults
        return {
            "max_tokens_per_request": 8000,
            "tokens_per_minute": 60000,
            "recommended_batch_size": 4000
        }
