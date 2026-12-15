"""--prod must load .env.production, not only flip USE_PROD_DB.

These scripts used to set USE_PROD_DB=1 without loading .env.production, so a
"production" run quietly used the local database from .env.
"""

import os
import runpy
import sys
from unittest.mock import patch

import pytest

import settings

SCRIPTS = [
    "scripts.calculate_matches",
    "scripts.classify_existing_jobs",
    "scripts.cleanup_job_duplicates",
    "scripts.geocode_existing_jobs",
    "scripts.matching_engine",
    "scripts.seed_esco_embeddings",
]


@pytest.mark.parametrize("module", SCRIPTS)
def test_prod_flag_loads_production_settings(module, monkeypatch):
    calls = []
    monkeypatch.setattr("utils.prod_env.confirm_prod_run", lambda **k: calls.append("confirm"))
    monkeypatch.setattr(
        "utils.prod_env.bootstrap_prod_from_argv",
        lambda argv, script_file: calls.append(("bootstrap", list(argv))),
    )
    monkeypatch.setattr(sys, "argv", [module, "--prod"])
    monkeypatch.delitem(sys.modules, module, raising=False)

    # calculate_matches handles --prod only when run as a script (its main()
    # then just prints usage); the others handle it on import, and running
    # their main() would do real work.
    run_name = "__main__" if module == "scripts.calculate_matches" else module
    with patch.dict(os.environ):
        runpy.run_module(module, run_name=run_name)

    assert calls == ["confirm", ("bootstrap", ["--prod"])]


def test_production_url_cannot_be_local(monkeypatch):
    monkeypatch.setattr(settings, "_ENV_LOADED", True)
    monkeypatch.delenv("SUPABASE_PROD_URL", raising=False)
    monkeypatch.delenv("SUPABASE_PROD_SECRET_KEY", raising=False)
    monkeypatch.setenv("USE_PROD_DB", "1")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "k")
    for url in ("http://localhost:54321", "http://127.0.0.1:54321", "http://127.0.0.2:54321",
                "http://[::1]:54321", "http://0.0.0.0:54321", "http://db.localhost:54321"):
        monkeypatch.setenv("SUPABASE_URL", url)
        with pytest.raises(ValueError, match="local"):
            settings.get_supabase_settings()

    monkeypatch.setenv("SUPABASE_URL", "https://abc.supabase.co")
    assert settings.get_supabase_settings().url == "https://abc.supabase.co/"


def test_reprocess_prod_shell_script_uses_production_database(tmp_path):
    """Sourcing .env after .env.production put the local DB URL back.

    Runs the script's env loading with stand-in env files: the production
    database settings must win, and .env keeps everything else (ENV_MODE).
    """
    import subprocess
    from pathlib import Path

    script = (Path(__file__).resolve().parents[1] / "run_reprocess_by_model_prod.sh").read_text()
    env_part = script[: script.index("# Enable production database")]
    (tmp_path / ".env").write_text(
        "DB_HOST=localhost:54321\nSUPABASE_URL=http://localhost:54321\n"
        "SUPABASE_SECRET_KEY=local\nENV_MODE=local\n"
    )
    # SUPABASE_URL refers to another variable that .env changes: the value
    # production evaluated to must still win.
    (tmp_path / ".env.production").write_text(
        "DB_HOST=prod.supabase.co\nSUPABASE_URL=https://$DB_HOST\n"
        "SUPABASE_SECRET_KEY=prod\nENV_MODE=prod\n"
    )
    work = tmp_path / "wev-scraper"
    work.mkdir()
    (work / "env.sh").write_text(env_part + 'echo "$SUPABASE_URL $SUPABASE_SECRET_KEY $ENV_MODE"\n')
    out = subprocess.run(["bash", str(work / "env.sh")], capture_output=True, text=True, check=True)
    assert out.stdout.strip().splitlines()[-1] == "https://prod.supabase.co prod local"
