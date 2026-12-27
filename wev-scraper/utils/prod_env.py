"""Which database a scraper script may use: main (local) or staging, never prod."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlparse

from settings import (
    PROD_IS_PUBLISHED,
    ensure_env_loaded,
    get_supabase_settings,
    load_env_file,
)


def database_name() -> str:
    """The database this run uses, for printing before it changes anything."""
    ensure_env_loaded()
    if not os.environ.get("SUPABASE_URL"):
        return "no database yet (SUPABASE_URL is not set)"
    url = get_supabase_settings().url
    host = urlparse(url)
    if host.hostname not in ("localhost", "127.0.0.1"):
        return f"staging ({host.hostname})"
    return "the test database" if host.port == 55321 else "main (the local database)"


def refuse_prod() -> NoReturn:
    """Stop a script that asked for production (--prod, --publish, --env prod)."""
    sys.exit(f"❌ {PROD_IS_PUBLISHED}")


def confirm_prod_run(*, full_prod: bool) -> NoReturn:
    """Scripts call this when asked for production, which none may change."""
    refuse_prod()


def resolve_staging_env_path(script_file: Path) -> Path:
    """Return the path to .env.staging (repo root, scraper package, or repo parent)."""
    scraper_dir = script_file.resolve().parent
    if scraper_dir.name == "scripts":
        root_dir = scraper_dir.parent.parent
        scraper_pkg = scraper_dir.parent
    else:
        root_dir = scraper_dir.parent
        scraper_pkg = scraper_dir
    for candidate in (
        root_dir / ".env.staging",
        scraper_pkg / ".env.staging",
        root_dir.parent / ".env.staging",
    ):
        if candidate.exists():
            return candidate
    return root_dir / ".env.staging"


def _argv_env_value(argv: list[str]) -> str | None:
    if "--env" not in argv:
        return None
    index = argv.index("--env")
    if index + 1 >= len(argv):
        return None
    return argv[index + 1]


def bootstrap_staging_from_argv(argv: list[str], script_file: Path) -> None:
    """Apply --staging / --env staging overrides before DB/LLM imports."""
    env = _argv_env_value(argv)
    if "--staging" not in argv and env != "staging":
        return
    if "--prod" in argv or "--publish" in argv or env in ("prod", "publish"):
        print(
            "Error: --staging cannot be combined with --prod or --publish.",
            file=sys.stderr,
        )
        sys.exit(2)

    staging_env = resolve_staging_env_path(script_file)
    if staging_env.exists():
        print(f"▶ Loading staging overrides from {staging_env.name}")
        load_env_file(staging_env)
    else:
        print(
            f"⚠️ Warning: --staging flag used but {staging_env} not found.",
            file=sys.stderr,
        )


def bootstrap_prod_from_argv(argv: list[str], script_file: Path) -> None:
    """Refuse --prod / --publish / --env prod|publish; otherwise do nothing."""
    if "--prod" in argv or "--publish" in argv or _argv_env_value(argv) in ("prod", "publish"):
        refuse_prod()
