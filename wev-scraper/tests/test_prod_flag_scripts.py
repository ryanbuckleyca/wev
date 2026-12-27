"""Production is only changed by npm run publish:prod, never by a script."""

import runpy
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from settings import PROD_IS_PUBLISHED

SCRIPTS = sorted(
    f"scripts.{path.stem}"
    for path in (Path(__file__).parents[1] / "scripts").glob("*.py")
    if "--prod" in path.read_text() or "bootstrap_prod_from_argv" in path.read_text()
)


@pytest.mark.parametrize("module", SCRIPTS)
def test_prod_flag_is_refused(module, monkeypatch):
    monkeypatch.setenv("CONFIRM_PROD_RUN", "YES")
    monkeypatch.setattr(sys, "argv", [module, "--prod"])
    # A script may rely on another one's check, which only runs on first import.
    for name in [name for name in sys.modules if name.startswith("scripts.")]:
        monkeypatch.delitem(sys.modules, name)
    with patch.dict("os.environ"), pytest.raises(SystemExit) as stopped:
        runpy.run_module(module, run_name="__main__")
    assert PROD_IS_PUBLISHED in str(stopped.value.code)


def test_database_name_without_credentials(monkeypatch):
    import settings
    from utils.prod_env import database_name

    monkeypatch.setattr(settings, "_ENV_LOADED", True)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    assert "SUPABASE_URL is not set" in database_name()
