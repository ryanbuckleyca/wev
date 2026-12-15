"""Gemini asks for JSON output on job processing, never on grounded calls."""

import logging
from unittest.mock import MagicMock

import pytest
from google.genai import types

from llm.gemini import GeminiProvider
from llm.unified_provider import UnifiedJobProcessor, _describe_json_failure


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-1234")
    monkeypatch.setenv("GEMINI_HEARTBEAT_SEC", "0")
    monkeypatch.delenv("FORCE_GROUNDING", raising=False)
    p = GeminiProvider(model="gemini-3.5-flash-lite")
    client = MagicMock()
    client.models.generate_content.return_value = MagicMock(text="[]", candidates=[])
    p._client = client
    p._types = types
    return p


def _sent_config(provider) -> types.GenerateContentConfig:
    return provider._client.models.generate_content.call_args.kwargs["config"]


def test_unified_task_asks_for_json(provider):
    provider.complete("jobs", system="sys", task="unified")
    config = _sent_config(provider)
    assert config.response_mime_type == "application/json"
    assert not config.tools


def test_grounded_call_never_asks_for_json(provider):
    provider.complete("org", task="sse", use_grounding=True)
    config = _sent_config(provider)
    assert config.response_mime_type is None
    assert config.tools


def test_forced_grounding_on_unified_drops_json(provider, monkeypatch):
    monkeypatch.setenv("FORCE_GROUNDING", "1")
    provider.complete("jobs", task="unified")
    config = _sent_config(provider)
    assert config.response_mime_type is None
    assert config.tools


@pytest.mark.parametrize("kwargs", [{}, {"task": "org_values"}, {"json_mode": False}])
def test_other_calls_stay_plain_text(provider, kwargs):
    provider.complete("hello", **kwargs)
    assert _sent_config(provider).response_mime_type is None


def test_caller_can_turn_json_off_for_unified(provider):
    provider.complete("jobs", task="unified", json_mode=False)
    assert _sent_config(provider).response_mime_type is None


def test_describe_json_failure_points_at_the_error():
    text = '[{"index": 1, "summary": "Runs the "food bank" program"}]'
    msg = _describe_json_failure(text)
    assert "at char" in msg
    assert "<<HERE>>" in msg
    assert "food bank" in msg


def test_describe_json_failure_names_a_non_array():
    assert "dict, not an array" in _describe_json_failure('{"index": 1}')
    assert _describe_json_failure("  ") == "empty reply"


def test_unreadable_reply_logs_where_it_broke(caplog):
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    bad = '```json\n[{"index": 1, "summary": "Says "hi" to members"}]\n```'
    with caplog.at_level(logging.ERROR, logger="llm.unified_provider"):
        parsed = processor._parse_unified_response(bad, 1)
    assert parsed["results"] == []
    assert "Failed to parse unified response" in caplog.text
    assert "<<HERE>>" in caplog.text
