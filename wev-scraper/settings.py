"""Centralized runtime settings for wev-scraper.

Loads .env at most once per process via ensure_env_loaded().
Use load_env_file(path) to explicitly load an override file (e.g. .env.staging).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from utils.env import is_truthy_env

SCRAPER_ROOT = Path(__file__).resolve().parent
_ENV_LOADED = False


def ensure_env_loaded() -> None:
    """Load base .env file(s) exactly once per process via dotenv discovery.

    Subsequent calls are no-ops. Use load_env_file() to explicitly load
    an override file (e.g. .env.staging) on top of the base env.

    When both the discovered/root .env and wev-scraper/.env exist (common for
    root-launched scrapes), load both. Duplicate keys keep established
    precedence: earlier loads win (``load_dotenv`` default ``override=False``),
    so package-only keys in wev-scraper/.env still fill in after a root .env.
    """
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    try:
        discovered = find_dotenv(usecwd=True)
    except TypeError:
        # Tests may stub find_dotenv without kwargs.
        discovered = find_dotenv()

    candidates: list[Path] = []
    seen: set[Path] = set()

    def _add(path: Path | str | None) -> None:
        if not path:
            return
        resolved = Path(path).expanduser().resolve()
        if resolved in seen or not resolved.is_file():
            return
        seen.add(resolved)
        candidates.append(resolved)

    _add(discovered)
    # Always consider package + monorepo root so a root .env does not block
    # scraper-only keys, and a scraper cwd still picks up shared root secrets.
    _add(SCRAPER_ROOT / ".env")
    _add(SCRAPER_ROOT.parent / ".env")
    if not candidates:
        _add(SCRAPER_ROOT.parent.parent / ".env")

    for path in candidates:
        load_dotenv(path)
    _ENV_LOADED = True


def load_env_file(env_file: str | Path) -> None:
    """Load a specific env file with override=True.

    Unlike ensure_env_loaded(), this always runs and is intended for
    layering environment-specific overrides (staging) on top of
    the base env. May be called multiple times with different files.
    """
    load_dotenv(env_file, override=True)


def get_env(name: str, default: str | None = None) -> str | None:
    """Read a raw environment variable after ensuring env is loaded."""
    ensure_env_loaded()
    return os.environ.get(name, default)


def get_stripped_env(name: str) -> str:
    """Read and strip an environment variable, returning an empty string if absent."""
    value = get_env(name)
    return value.strip() if isinstance(value, str) else ""


def get_env_mode() -> str:
    """Return ENV_MODE normalized to lowercase."""
    return get_stripped_env("ENV_MODE").lower()


def is_local_env() -> bool:
    """Return True when running in ENV_MODE=local."""
    return get_env_mode() == "local"


@dataclass(frozen=True)
class SupabaseSettings:
    url: str
    secret_key: str


def _strip_trailing_slash(value: str | None) -> str:
    return ((value or "").rstrip("/") + "/") if value else ""


PROD_PROJECT_REF = "teuvfoftdjfsnkkbnzps"
PROD_IS_PUBLISHED = (
    "Production is a published copy of the main local database, so scripts can't "
    "use it directly. Run this without --prod, then: npm run publish:prod"
)


def get_supabase_settings() -> SupabaseSettings:
    """Return the Supabase credentials: main (local) or staging, never production."""
    url = _strip_trailing_slash(get_env("SUPABASE_URL"))
    secret_key = get_env("SUPABASE_SECRET_KEY") or ""
    if is_truthy_env("USE_PROD_DB") or PROD_PROJECT_REF in url.lower():
        raise ValueError(PROD_IS_PUBLISHED)
    if not url or not secret_key:
        raise ValueError("SUPABASE_URL or SUPABASE_SECRET_KEY not set")
    return SupabaseSettings(url=url, secret_key=secret_key)


def get_geocodio_api_key() -> str:
    """Return the configured Geocodio API key or an empty string."""
    return get_stripped_env("GEOCODIO_API_KEY")


def get_gemini_api_key() -> str:
    """Return the configured Gemini API key or an empty string."""
    return get_stripped_env("GEMINI_API_KEY")


def get_groq_api_key() -> str:
    """Return the configured Groq API key or an empty string."""
    return get_stripped_env("GROQ_API_KEY")


def get_jina_api_key() -> str:
    """Return the configured Jina API key or an empty string."""
    return get_stripped_env("JINA_API_KEY")
