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


def test_reply_with_a_bare_field_name_is_mended(caplog):
    # Seen live (December 2026): one key lost its quote marks.
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    reply = """[
  {
    "index": 1,
    "summary": "Does field investigations for EXP's projects.",
    "language": "en",
    language_required: [],
    "skills_raw": [
      {
        label: "field investigations",
        "quote": "completion of various field investigations"
      }
    ]
  }
]"""
    with caplog.at_level(logging.WARNING, logger="llm.unified_provider"):
        parsed = processor._parse_unified_response(reply, 1)
    assert parsed["count"] == 1
    item = parsed["results"][0]
    assert item["summary"] == "Does field investigations for EXP's projects."
    assert item["language_required"] == []
    assert item["skills_raw"] == [
        {"label": "field investigations", "quote": "completion of various field investigations"}
    ]
    assert "mended" in caplog.text


def test_mending_leaves_values_that_look_like_keys_alone():
    # Only a name at the start of a line is a key; text inside a value is untouched.
    from llm.unified_provider import _quote_bare_keys

    text = '[{"index": 1, "summary": "Note, summary: keep this; language: fr"}]'
    assert _quote_bare_keys(text) == text
    assert _quote_bare_keys('  summary: "x"') == '  "summary": "x"'
    assert _quote_bare_keys('  "summary": "x"') == '  "summary": "x"'


def test_reply_still_broken_after_mending_is_not_used(caplog):
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    reply = '[\n  {\n    summary: "Says "hi" to members"\n  }\n]'
    with caplog.at_level(logging.ERROR, logger="llm.unified_provider"):
        parsed = processor._parse_unified_response(reply, 1)
    assert parsed["results"] == []
    assert "Failed to parse unified response" in caplog.text


def test_mending_never_reads_a_raw_line_break_inside_a_value_as_a_key():
    # The safety of mending rests on strict JSON: a raw line break inside a
    # string is invalid, so "language: fr" there can never become a field.
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    reply = '[\n  {\n    "index": 1,\n    "summary": "Does X.\nlanguage: fr",\n    "language": "en"\n  }\n]'
    assert processor._parse_unified_response(reply, 1)["results"] == []


def test_answers_go_to_the_job_their_number_names():
    # JOB 2's answer comes first, and JOB 1's is missing: nothing lands on the wrong job.
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    reply = '[{"index": 2, "summary": "Second job."}, {"index": 3, "summary": "Third job."}]'
    parsed = processor._parse_unified_response(reply, 3)
    assert [r and r["summary"] for r in parsed["results"]] == [None, "Second job.", "Third job."]
    assert parsed["count"] == 2


def test_a_short_reply_without_numbers_is_not_used():
    # Two answers for three jobs and no JOB numbers: which is whose is a guess.
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    reply = '[{"summary": "A."}, {"summary": "B."}]'
    parsed = processor._parse_unified_response(reply, 3)
    assert parsed["results"] == [None, None, None] and parsed["count"] == 0


def test_one_answer_per_job_without_numbers_is_taken_in_order():
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    parsed = processor._parse_unified_response('[{"summary": "A."}, {"summary": "B."}]', 2)
    assert [r["summary"] for r in parsed["results"]] == ["A.", "B."]


def test_duplicate_numbers_fall_back_to_order_only_when_counts_match():
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    reply = '[{"index": 1, "summary": "A."}, {"index": 1, "summary": "B."}]'
    assert processor._parse_unified_response(reply, 3)["results"] == [None, None, None]



def test_answers_in_order_are_not_used_when_a_number_says_otherwise():
    processor = UnifiedJobProcessor.__new__(UnifiedJobProcessor)
    # One answer per job, but the first says it is JOB 2: order would put it on JOB 1.
    reply = '[{"index": 2, "summary": "B."}, {"summary": "A."}]'
    assert processor._parse_unified_response(reply, 2)["results"] == [None, None]
    # Duplicates with one answer per job, and 0-based but reordered: not used either.
    assert processor._parse_unified_response('[{"index": 1, "summary": "A."}, {"index": 1, "summary": "B."}]', 2)["results"] == [None, None]
    assert processor._parse_unified_response('[{"index": 1, "summary": "B."}, {"index": 0, "summary": "A."}]', 2)["results"] == [None, None]
    # 0-based in order is fine.
    zero = processor._parse_unified_response('[{"index": 0, "summary": "A."}, {"index": 1, "summary": "B."}]', 2)
    assert [r["summary"] for r in zero["results"]] == ["A.", "B."]


def test_an_odd_digit_character_is_not_a_job_number():
    from llm.unified_provider import _answer_number

    assert _answer_number({"index": "\u00b2"}) is None
    assert _answer_number({"index": " 3 "}) == 3
    assert _answer_number({"index": True}) is None
