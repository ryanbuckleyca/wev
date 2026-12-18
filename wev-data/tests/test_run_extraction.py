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
    cooldown = types.ModuleType("llm.cooldown")
    vars(cooldown).update(DailyQuotaExhaustedError=type("DailyQuotaExhaustedError", (Exception,), {}))
    monkeypatch.setitem(sys.modules, "llm", types.ModuleType("llm"))
    monkeypatch.setitem(sys.modules, "llm.factory", factory)
    monkeypatch.setitem(sys.modules, "llm.cooldown", cooldown)
    monkeypatch.setattr(sys, "path", list(sys.path))  # the module adds the scraper's path
    spec = importlib.util.spec_from_file_location(
        "run_extraction_under_test", HERE / "checks" / "tools" / "skills" / "run_extraction.py"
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


def test_quota_running_out_keeps_the_answers_so_far(extraction, monkeypatch):
    jobs = [{"id": f"j{n}", "description": LONG} for n in range(4)]
    calls = []

    class Processor:
        def process_jobs(self, batch):
            calls.append(batch)
            if len(calls) > 1:
                raise extraction.DailyQuotaExhaustedError("all keys used")
            return {"results": [{"skills_raw": []} for _ in batch], "provider": "test"}

    monkeypatch.setattr(extraction, "BATCH", 2)
    monkeypatch.setattr(extraction, "get_unified_processor", Processor)
    monkeypatch.setattr(extraction, "kept_skills", lambda raw, text: [])
    out = extraction.run("v6", jobs)
    assert sorted(out) == ["j0", "j1"]
    assert len(calls) == 2  # stopped after the quota error


def test_batches_do_not_depend_on_status_prefixes(extraction, tmp_path, monkeypatch):
    """A file renamed from 1-todo_ to 3-done_ must not change how postings are batched."""
    import json

    backup = tmp_path / "jobs.json"
    backup.write_text(json.dumps([{"id": f"j{i}"} for i in range(6)]))
    from checks.tools import review_files

    folder = tmp_path / "jobs"
    for i in range(6):
        review_files.write_block(folder / f"1-todo_en-j{i}.md", "skills", f"# t\n\nid: j{i}\nreviewed: no\n\n## Skills the model listed\n")
    monkeypatch.setattr(extraction, "JOBS", backup)
    monkeypatch.setattr(extraction, "POSTINGS", folder)
    before = [j["id"] for j in extraction.sample_jobs()]
    (folder / "1-todo_en-j3.md").rename(folder / "3-done_en-j3.md")
    assert [j["id"] for j in extraction.sample_jobs()] == before
