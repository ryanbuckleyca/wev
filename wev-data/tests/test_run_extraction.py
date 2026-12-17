"""A missing or broken skills_raw is no answer, not "no skills"."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent


@pytest.fixture
def extraction(monkeypatch):
    # The scraper's model code is not needed to judge the answers.
    factory = types.ModuleType("llm.factory")
    vars(factory).update(get_unified_processor=None)
    monkeypatch.setitem(sys.modules, "llm", types.ModuleType("llm"))
    monkeypatch.setitem(sys.modules, "llm.factory", factory)
    monkeypatch.setattr(sys, "path", list(sys.path))  # the module adds the scraper's path
    spec = importlib.util.spec_from_file_location(
        "run_extraction_under_test", HERE / "skill_check" / "run_extraction.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_POSTING_TEXT", lambda text: text)
    monkeypatch.setattr(module, "_MIN_CHARS", 20)
    return module


LONG = "A posting long enough to carry skills."


def test_only_a_list_counts_as_an_answer(extraction):
    assert extraction.answered([], LONG)
    assert extraction.answered(["budgeting"], LONG)
    assert not extraction.answered(None, LONG)
    assert not extraction.answered("budgeting", LONG)
    assert extraction.answered(None, "short")  # thin: no skills either way


def test_a_broken_answer_is_left_out_of_the_run(extraction, monkeypatch):
    class Processor:
        def process_jobs(self, batch):
            return {"results": [{"skills_raw": None}, {"skills_raw": []}], "provider": "p"}

    monkeypatch.setattr(extraction, "get_unified_processor", Processor)
    monkeypatch.setattr(extraction, "_GROUNDED", None)
    jobs = [{"id": "broken", "description": LONG}, {"id": "empty", "description": LONG}]
    assert list(extraction.run("v", jobs)) == ["empty"]
