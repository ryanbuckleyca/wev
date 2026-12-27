"""A review plan is one markdown file; apply reads the JSON block at the end."""

import json

import pytest

from utils.review_plan import load_plan, text_block, write_plan_file


def test_markdown_plan_round_trips(tmp_path):
    path = tmp_path / "plan.md"
    write_plan_file(path, "# Plan\n\nSee the payload.", {"changes": [{"id": 1}]})
    assert load_plan(path) == {"changes": [{"id": 1}]}
    assert "```json" in path.read_text(encoding="utf-8")


def test_older_json_plan_still_loads(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"changes": []}))
    assert load_plan(path) == {"changes": []}


def test_markdown_without_payload_is_refused(tmp_path):
    path = tmp_path / "plan.md"
    path.write_text("# Plan\n")
    with pytest.raises(ValueError):
        load_plan(path)


def test_description_with_backticks_stays_inside_its_fence():
    block = text_block("use ```code``` here")
    assert block.startswith("````\n")
    assert block.endswith("\n````")
