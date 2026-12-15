"""Shared Tavily web evidence for grounded LLM tasks.

Used by the SSE fallback chain so Gemini, Groq, and Ollama all see the *same*
search snippets instead of divergent Google Search tool results (or none).

Search evidence is **secondary** to the primary source in the prompt (job
posting text or ORGANIZATION DATA). Models must not replace the named
employer/role with a different org found in snippets.

Env:
  TAVILY_API_KEY          — required for evidence fetch
  TAVILY_MAX_RESULTS      — default 10
  TAVILY_SEARCH_DEPTH     — basic | advanced (default basic)
  TAVILY_MAX_CHARS        — default 4500 (cloud); Ollama uses a tighter trim
  TAVILY_OLLAMA_MAX_CHARS — default 1800
  TAVILY_TIMEOUT_SEC      — per-request search timeout (default 30)
  TAVILY_MAX_RETRIES      — retries after first failure (default 2)
  MAX_GROUNDED_PROMPT_CHARS — default 100000; head+tail cap for Gemini/Groq
                              combined prompt+evidence (Ollama uses its own budget)
"""

from __future__ import annotations

import logging
import os
import re
import time
from functools import lru_cache
from urllib.parse import urlparse

from llm.base import LLMProviderError

logger = logging.getLogger(__name__)

_WWW = re.compile(r"^www\.", re.I)

# Cloud backends (Gemini/Groq) get large context windows; still cap combined
# grounded prompts so runaway job text + evidence cannot grow unbounded.
# Ollama keeps its tighter path (trim_evidence + OLLAMA_MAX_PROMPT_CHARS).
DEFAULT_MAX_GROUNDED_PROMPT_CHARS = 100_000
DEFAULT_TAVILY_TIMEOUT_SEC = 30.0
DEFAULT_TAVILY_MAX_RETRIES = 2


class TavilyGroundingError(LLMProviderError):
    """Raised when Tavily grounding fails and is required for the operation."""
    pass

_TRUNCATE_MARK = (
    "\n\n…[middle truncated — use rules above + data below]\n\n"
)

# Search is supporting context only — primary source lives in the prompt body.
_EVIDENCE_HEADER = """SUPPORTING WEB EVIDENCE (secondary — from search):
PRIORITY RULES (mandatory):
1. Interpretive fields (is_sse / rating, sector, language, governance_subtype_code,
   mission, values, website) MUST come from official-website / this web research —
   never from a stored org blurb or job-listing SOURCE DESCRIPTION.
2. description_* may be taken from SOURCE DESCRIPTION when present; only when
   SOURCE DESCRIPTION is absent may these snippets supply description text.
3. NEVER substitute a different organization found in search for the one named
   in the prompt (ignore unrelated co-ops, NGOs, or similarly themed hits).
4. Prefer null / "no" over inventing facts not present in web research about
   that same named organization.
5. If snippets conflict with Known website / ORGANIZATION DATA identity fields,
   trust the named organization identity; still do not score SSE from listing copy.

"""


def tavily_api_key() -> str:
    return (os.environ.get("TAVILY_API_KEY") or "").strip()


def is_tavily_available() -> bool:
    return bool(tavily_api_key())


def _host(url: str | None) -> str | None:
    if not url or not str(url).strip():
        return None
    raw = str(url).strip()
    if "://" not in raw:
        raw = "https://" + raw
    host = (urlparse(raw).hostname or "").lower().strip(".")
    if not host:
        return None
    return _WWW.sub("", host) or None


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _tavily_timeout_sec() -> float:
    """Bounded per-request timeout for Tavily search (seconds)."""
    try:
        return max(1.0, float(os.environ.get("TAVILY_TIMEOUT_SEC", str(DEFAULT_TAVILY_TIMEOUT_SEC))))
    except (TypeError, ValueError):
        return DEFAULT_TAVILY_TIMEOUT_SEC


def _tavily_max_retries() -> int:
    """Retries after the first failed search attempt (capped)."""
    try:
        return max(0, min(5, int(os.environ.get("TAVILY_MAX_RETRIES", str(DEFAULT_TAVILY_MAX_RETRIES)))))
    except (TypeError, ValueError):
        return DEFAULT_TAVILY_MAX_RETRIES


@lru_cache(maxsize=1)
def _client():
    from tavily import TavilyClient

    key = tavily_api_key()
    if not key:
        raise LLMProviderError("TAVILY_API_KEY not set")
    return TavilyClient(api_key=key)


_TOKEN_RE = re.compile(r"[a-z0-9àâäæçéèêëïîôœùûüÿ]{3,}", re.I)
_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "inc",
        "ltd",
        "llc",
        "corp",
        "canada",
        "canadian",
        "official",
        "website",
        "mission",
        "governance",
    }
)


def entity_require_terms(name: str | None) -> list[str]:
    """Significant tokens from an org/employer name for snippet filtering."""
    if not name or not str(name).strip():
        return []
    seen: set[str] = set()
    out: list[str] = []
    for tok in _TOKEN_RE.findall(str(name).lower()):
        if tok in _STOP or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
    return out[:8]


# Results that are not a page anyone can open and cite: Tavily's own generated
# company profiles (tavily.com/knowledge/...) summarize other sources.
_NOT_CITABLE_HOSTS = frozenset({"tavily.com"})


def _snippet_max_chars(preferred: bool) -> int:
    """Longest snippet kept, so one long page (e.g. a whole social post with
    its comments) cannot fill the evidence budget on its own. The employer's
    own pages get more room: they are where a mission is stated."""
    if preferred:
        return _env_int("TAVILY_PREFERRED_SNIPPET_MAX_CHARS", 1800)
    return _env_int("TAVILY_SNIPPET_MAX_CHARS", 900)


def _max_results_per_host(preferred: bool) -> int:
    """How many results one site may contribute: more for the employer's own."""
    if preferred:
        return _env_int("TAVILY_MAX_PER_PREFERRED_HOST", 4)
    return _env_int("TAVILY_MAX_PER_HOST", 2)


def _shorten(text: str, max_chars: int) -> str:
    """At most *max_chars* characters, the "…" included, cut at a word if possible."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    cut = text[: max_chars - 1]
    return (cut.rsplit(" ", 1)[0] or cut) + "…"


def _search_with_retries(q: str, search_kwargs: dict, *, required: bool) -> dict | None:
    """One Tavily search with retries; None on soft failure (raises when *required*)."""
    max_retries = _tavily_max_retries()
    results: dict | None = None
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            results = _client().search(q, **search_kwargs)
            break
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries:
                backoff = min(2.0, 0.5 * (2**attempt))
                logger.warning(
                    "Tavily search failed (attempt %s/%s): %s — retrying in %.1fs",
                    attempt + 1,
                    max_retries + 1,
                    exc,
                    backoff,
                )
                time.sleep(backoff)
                continue
            logger.error(
                "Tavily search failed after %s attempts: %s",
                max_retries + 1,
                exc,
            )
            if required:
                raise TavilyGroundingError(
                    f"Tavily search failed after {max_retries + 1} attempts: {exc}"
                ) from exc
            logger.info("Continuing without evidence (required=False)")
            return None

    if results is None:
        msg = f"Tavily search returned no response ({last_exc})"
        if required:
            logger.error(msg)
            raise TavilyGroundingError(msg)
        logger.warning(msg + " — continuing without evidence")
        return None

    return results


def fetch_tavily_context(
    query: str,
    *,
    max_results: int | None = None,
    max_chars: int | None = None,
    include_domains: list[str] | None = None,
    prefer_hosts: list[str] | None = None,
    require_terms: list[str] | None = None,
    required: bool = False,
    sources_out: list[dict] | None = None,
) -> str:
    """Return concatenated Tavily snippets for *query*, or '' on soft failure.

    When *sources_out* is a list, one ``{url, title, preferred}`` dict is
    appended for each snippet that made it into the returned text, in order, so
    callers can record what the model read.

    When *prefer_hosts* / *include_domains* are set (e.g. known employer site),
    matching URLs are ranked first so models see the right org before noise.

    When *require_terms* is set, drop snippets that mention none of those terms
    (soft: if every hit would be dropped, keep the unfiltered ranked list).

    When *required* is True, raises TavilyGroundingError on failure instead of
    returning empty string (use when grounding is mandatory for the operation).
    """
    q = (query or "").strip()
    if not q:
        if required:
            msg = "Empty query provided for Tavily search but grounding is required"
            logger.error(msg)
            raise TavilyGroundingError(msg)
        return ""
    if not is_tavily_available():
        msg = "Tavily unavailable (TAVILY_API_KEY missing) — no shared evidence"
        if required:
            logger.error(msg)
            raise TavilyGroundingError(msg)
        logger.warning(msg)
        return ""

    if max_chars is None:
        max_chars = _env_int("TAVILY_MAX_CHARS", 4500)

    prefer = {
        _WWW.sub("", h.lower().strip("."))
        for h in (prefer_hosts or [])
        if h and str(h).strip()
    }
    prefer |= {
        _host(d) or _WWW.sub("", d.lower().strip("."))
        for d in (include_domains or [])
        if d and str(d).strip()
    }
    prefer.discard(None)  # type: ignore[arg-type]
    prefer_hosts_norm = {h for h in prefer if h}

    terms = [t.lower().strip() for t in (require_terms or []) if t and str(t).strip()]
    terms = list(dict.fromkeys(terms))  # stable unique

    n = max_results if max_results is not None else _env_int("TAVILY_MAX_RESULTS", 10)
    depth = (os.environ.get("TAVILY_SEARCH_DEPTH") or "basic").strip().lower()
    if depth not in ("basic", "advanced"):
        depth = "basic"

    search_kwargs: dict = {
        "search_depth": depth,
        "max_results": max(1, n),
        # TavilyClient.search(timeout=…) — fail fast so SSE chain continues
        # without evidence (same pattern as requests timeout= on Groq/Jina).
        "timeout": _tavily_timeout_sec(),
    }
    # Bias the API toward the employer domain when we know it.
    domains = []
    for d in include_domains or []:
        host = _host(d) or str(d).strip().lower()
        if host:
            domains.append(host)
    if domains:
        search_kwargs["include_domains"] = domains[:5]

    results = _search_with_retries(q, search_kwargs, required=required)
    if results is None:
        return ""

    # The employer's own site is the best evidence for mission, description
    # and website. When the open search found none of its pages, ask once
    # more within that site (one extra search, only in that case).
    own_hosts = sorted(prefer_hosts_norm)
    if own_hosts and not domains and _env_int("TAVILY_OWN_SITE_FOLLOWUP", 1):
        found = results.get("results") or []
        if not any(_host(item.get("url")) in prefer_hosts_norm for item in found):
            own = _search_with_retries(
                q, {**search_kwargs, "include_domains": own_hosts[:5]}, required=False
            )
            if own:
                results = {**results, "results": [*(own.get("results") or []), *found]}

    try:
        ranked: list[tuple[int, str, dict]] = []
        for item in results.get("results") or []:
            content = (item.get("content") or "").strip()
            url = (item.get("url") or "").strip()
            # Some titles are a whole post: keep one short line.
            title = _shorten(" ".join((item.get("title") or "").split()), 120)
            if not content:
                continue
            host = _host(url)
            if host in _NOT_CITABLE_HOSTS:
                continue
            # Prefer known employer hosts (0), then everything else (1).
            rank = 0 if host and host in prefer_hosts_norm else 1
            header = " | ".join(p for p in (title, url) if p)
            content = _shorten(content, _snippet_max_chars(rank == 0))
            block = f"{header}\n{content}" if header else content
            ranked.append((rank, block, {"url": url, "title": title, "preferred": rank == 0}))

        ranked.sort(key=lambda pair: pair[0])
        if terms:
            filtered = [
                pair
                for pair in ranked
                if any(t in pair[1].lower() for t in terms)
            ]
            dropped = len(ranked) - len(filtered)
            if filtered:
                ranked = filtered
                if dropped:
                    logger.info(
                        "tavily: dropped %s snippets missing require_terms=%s",
                        dropped,
                        terms[:5],
                    )
            else:
                logger.info(
                    "tavily: require_terms=%s matched 0/%s — keeping unfiltered",
                    terms[:5],
                    len(ranked),
                )

        # Cap each site's share so one site cannot fill the evidence (the
        # ranking above already put the employer's own site first).
        per_host: dict[str, int] = {}
        varied: list[tuple[int, str, dict]] = []
        for rank, block, source in ranked:
            host = _host(source["url"]) or source["url"]
            if per_host.get(host, 0) >= _max_results_per_host(rank == 0):
                continue
            per_host[host] = per_host.get(host, 0) + 1
            varied.append((rank, block, source))
        ranked = varied

        pieces = [block for _, block, _ in ranked]
        text = "\n\n".join(pieces).strip()
        if len(text) > max_chars:
            text = text[:max_chars].rsplit(" ", 1)[0] + "…"
        if sources_out is not None:
            # A snippet counts as read when it starts inside the capped text.
            offset = 0
            for block, (_, _, source) in zip(pieces, ranked, strict=True):
                if offset >= len(text):
                    break
                sources_out.append(source)
                offset += len(block) + 2
        logger.info(
            "tavily: query_chars=%s results=%s preferred_hits=%s context_chars=%s",
            len(q),
            len(pieces),
            sum(1 for r, _, _ in ranked if r == 0),
            len(text),
        )
        return text
    except Exception as exc:
        logger.warning("Tavily result processing failed: %s", exc)
        return ""


class TavilySearchError(RuntimeError):
    """Every Tavily search attempt failed (not the same as no results)."""


def fetch_tavily_pages(
    query: str,
    *,
    include_domains: list[str],
    max_results: int = 5,
    max_page_chars: int = 60000,
) -> list[dict]:
    """Return ``[{url, title, text}]`` for *query* restricted to *include_domains*.

    Unlike :func:`fetch_tavily_context` this keeps results separate (so a
    caller can tie extracted text to the page it came from) and asks Tavily
    for each page's full text, falling back to the snippet. Returns [] when
    the search ran and found nothing; raises ``TavilySearchError`` when Tavily
    is not configured or every attempt failed, so callers can tell an outage
    from "no pages".
    """
    q = (query or "").strip()
    domains = [d for d in ((_host(x) or str(x).strip().lower()) for x in include_domains or []) if d]
    if not q or not domains:
        return []
    if not is_tavily_available():
        # Not "no results": callers must not treat a skipped search as a miss.
        raise TavilySearchError("Tavily unavailable (TAVILY_API_KEY missing)")
    depth = (os.environ.get("TAVILY_SEARCH_DEPTH") or "basic").strip().lower()
    if depth not in ("basic", "advanced"):
        depth = "basic"
    kwargs: dict = {
        "search_depth": depth,
        "max_results": max(1, max_results),
        "include_domains": domains[:5],
        "include_raw_content": "text",
        "timeout": _tavily_timeout_sec(),
    }
    results: dict | None = None
    for attempt in range(_tavily_max_retries() + 1):
        try:
            try:
                results = _client().search(q, **kwargs)
            except TypeError:
                # Older clients only accept a boolean.
                kwargs["include_raw_content"] = True
                results = _client().search(q, **kwargs)
            break
        except Exception as exc:
            logger.warning("tavily pages: search failed (attempt %s): %s", attempt + 1, exc)
            if attempt < _tavily_max_retries():  # no sleep after the last attempt
                time.sleep(min(2.0, 0.5 * (2**attempt)))
    if results is None:
        raise TavilySearchError(f"tavily search failed after {_tavily_max_retries() + 1} attempts")
    pages: list[dict] = []
    for item in results.get("results") or []:
        url = (item.get("url") or "").strip()
        text = (item.get("raw_content") or "").strip() or (item.get("content") or "").strip()
        if url and text:
            pages.append({
                "url": url,
                "title": (item.get("title") or "").strip(),
                "text": text[:max_page_chars],
            })
    logger.info("tavily pages: query_chars=%s domains=%s pages=%s", len(q), domains[:5], len(pages))
    return pages


def trim_evidence(evidence: str, *, max_chars: int) -> str:
    """Hard-trim evidence for small-context backends (Ollama)."""
    text = (evidence or "").strip()
    if not text or len(text) <= max_chars:
        return text
    return text[:max_chars].rsplit(" ", 1)[0] + "…"


def ollama_evidence_budget() -> int:
    return _env_int("TAVILY_OLLAMA_MAX_CHARS", 1800)


def max_grounded_prompt_chars() -> int:
    """Max chars for combined prompt+evidence on cloud (Gemini/Groq) backends."""
    return _env_int("MAX_GROUNDED_PROMPT_CHARS", DEFAULT_MAX_GROUNDED_PROMPT_CHARS)


def truncate_keep_ends(text: str, max_chars: int, *, head_ratio: float = 0.2) -> str:
    """Keep prompt head (instructions) and tail (entity data / JSON schema).

    Head-only truncation drops the payload models must answer from. Prompts
    put anything that must survive truncation (e.g. the org type-rules recap)
    in the tail rather than relying on this function to splice it back in.
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    mark = _TRUNCATE_MARK
    budget = max_chars - len(mark)
    if budget < 64:
        return text[: max(0, max_chars - 1)] + "…"
    head_len = max(32, int(budget * head_ratio))
    tail_len = budget - head_len
    if tail_len < 32:
        head_len = budget // 2
        tail_len = budget - head_len
    return text[:head_len] + mark + text[-tail_len:]


def inject_grounding_evidence(prompt: str, evidence: str) -> str:
    """Prepend shared evidence block so every backend sees identical context."""
    evidence = (evidence or "").strip()
    if not evidence:
        return prompt
    return f"{_EVIDENCE_HEADER}{evidence}\n\n---\n\n{prompt}"
