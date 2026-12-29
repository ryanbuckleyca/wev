"""Tests for centralized scraper settings."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

import settings


@pytest.fixture(autouse=True)
def reset_settings_state(monkeypatch):
    monkeypatch.setattr(settings, "_ENV_LOADED", False)


def test_ensure_env_loaded_only_loads_dotenv_once(monkeypatch, tmp_path):
    calls: list[str | None] = []
    scraper_env = tmp_path / "wev-scraper" / ".env"
    root_env = tmp_path / ".env"
    scraper_env.parent.mkdir()
    scraper_env.write_text("SCRAPER_ONLY=1\n")
    root_env.write_text("ROOT_ONLY=1\nSHARED=root\n")

    def fake_load_dotenv(path: str | None = None):
        calls.append(str(path) if path is not None else None)
        return True

    def fake_find_dotenv(*_args, **_kwargs):
        return str(root_env)

    monkeypatch.setattr(settings, "SCRAPER_ROOT", scraper_env.parent)
    monkeypatch.setattr(settings, "load_dotenv", fake_load_dotenv)
    monkeypatch.setattr(settings, "find_dotenv", fake_find_dotenv)

    settings.ensure_env_loaded()
    settings.ensure_env_loaded()

    assert calls == [str(root_env.resolve()), str(scraper_env.resolve())]


def test_ensure_env_loaded_fills_package_keys_after_root(monkeypatch, tmp_path):
    scraper_env = tmp_path / "wev-scraper" / ".env"
    root_env = tmp_path / ".env"
    scraper_env.parent.mkdir()
    scraper_env.write_text("SCRAPER_ONLY=from-scraper\nSHARED=from-scraper\n")
    root_env.write_text("ROOT_ONLY=from-root\nSHARED=from-root\n")

    monkeypatch.setattr(settings, "SCRAPER_ROOT", scraper_env.parent)
    monkeypatch.setattr(
        settings,
        "find_dotenv",
        lambda *args, **kwargs: str(root_env),
    )
    # The real loader writes these keys into os.environ. patch.dict puts the
    # environment back as it was afterwards, so they don't leak into other tests.
    with patch.dict(os.environ):
        for key in ("SCRAPER_ONLY", "ROOT_ONLY", "SHARED"):
            os.environ.pop(key, None)

        settings.ensure_env_loaded()

        assert os.environ["ROOT_ONLY"] == "from-root"
        assert os.environ["SCRAPER_ONLY"] == "from-scraper"
        # First load wins for duplicates (established precedence).
        assert os.environ["SHARED"] == "from-root"


@pytest.mark.parametrize(
    "env",
    [
        {"USE_PROD_DB": "1", "SUPABASE_URL": "http://localhost:54321"},
        {"USE_PROD_DB": "0", "SUPABASE_URL": f"https://{settings.PROD_PROJECT_REF}.supabase.co"},
    ],
)
def test_production_is_refused(monkeypatch, env):
    monkeypatch.setattr(settings, "_ENV_LOADED", True)
    for key, value in {**env, "SUPABASE_SECRET_KEY": "k"}.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match="publish:prod"):
        settings.get_supabase_settings()


def test_staging_is_allowed(monkeypatch):
    monkeypatch.setattr(settings, "_ENV_LOADED", True)
    monkeypatch.setenv("USE_PROD_DB", "0")
    monkeypatch.setenv("SUPABASE_URL", "https://abc.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "k")
    assert settings.get_supabase_settings().url == "https://abc.supabase.co/"


def test_get_geocodio_api_key_reads_from_shared_settings():
    with patch.dict(os.environ, {"GEOCODIO_API_KEY": " test-key "}, clear=False):
        assert settings.get_geocodio_api_key() == "test-key"


def test_get_stripped_env_reads_from_shared_settings():
    with patch.dict(os.environ, {"JINA_API_KEY": " test-key "}, clear=False):
        assert settings.get_jina_api_key() == "test-key"


def test_get_groq_api_key_strips_whitespace():
    with patch.dict(os.environ, {"GROQ_API_KEY": " gsk_test "}, clear=False):
        assert settings.get_groq_api_key() == "gsk_test"


def test_utils_db_import_does_not_create_supabase_client(monkeypatch):
    import importlib
    from unittest.mock import MagicMock

    import supabase as supabase_lib

    import utils.db as db

    calls: list[tuple[str, str]] = []

    def fake_create_client(url: str, key: str):
        calls.append((url, key))
        client = MagicMock()
        client.table = MagicMock()
        return client

    monkeypatch.setattr(supabase_lib, "create_client", fake_create_client)
    monkeypatch.setattr(settings, "_ENV_LOADED", False)
    monkeypatch.setenv("USE_PROD_DB", "0")
    monkeypatch.setenv("SUPABASE_URL", "http://localhost:54321")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "test-secret-key")

    db = importlib.reload(db)

    assert calls == []

    _ = db.supabase.table

    assert calls == [("http://localhost:54321/", "test-secret-key")]


def test_production_is_refused_in_any_case(monkeypatch):
    monkeypatch.setattr(settings, "_ENV_LOADED", True)
    monkeypatch.setenv("USE_PROD_DB", "0")
    monkeypatch.setenv("SUPABASE_URL", f"https://{settings.PROD_PROJECT_REF.upper()}.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "k")
    with pytest.raises(ValueError, match="publish:prod"):
        settings.get_supabase_settings()
