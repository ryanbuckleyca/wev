"""Saved cross-language verdicts apply without embeddings; the file is written safely."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import skill_canon  # noqa: E402

EN, FR = "food storage", "entreposage des aliments"


@pytest.fixture
def no_embeddings(tmp_path, monkeypatch):
    """No embedding model, no overrides; the review file lives in tmp_path."""
    monkeypatch.setattr(skill_canon, "embed_phrases", lambda *a, **k: None)
    monkeypatch.setattr(skill_canon, "OVERRIDES_PATH", tmp_path / "none.json")
    path = tmp_path / "pairs.json"
    monkeypatch.setattr(skill_canon._review_crosslang, "__defaults__", (path,))
    return path


def _save(path, *pairs):
    path.write_text(json.dumps({"pairs": [
        {"en": en, "fr": fr, "decision": decision} for en, fr, decision in pairs
    ]}))


def test_an_approved_merge_applies_without_embeddings(no_embeddings):
    _save(no_embeddings, (EN, FR, "merge"))
    before = no_embeddings.read_bytes()
    canon = skill_canon.build_canonicalizer([[EN], [FR], [FR]], verbose=False)
    assert canon.canonical(EN) == canon.canonical(FR)
    assert no_embeddings.read_bytes() == before  # read, not rewritten


def test_a_rejected_pair_stays_apart_without_embeddings(no_embeddings):
    # "budget" and "budgets" merge on their own (same core words) unless ruled apart.
    _save(no_embeddings, ("budget", "budgets", "reject"))
    canon = skill_canon.build_canonicalizer([["budget"], ["budgets"]], verbose=False)
    assert canon.canonical("budget") != canon.canonical("budgets")


def test_a_failed_write_keeps_the_old_file(tmp_path):
    path = tmp_path / "pairs.json"
    path.write_text("old")
    with pytest.raises(UnicodeEncodeError):
        skill_canon._write_text_atomic(path, "new \ud800")  # cannot be encoded
    assert path.read_text() == "old"
    assert list(tmp_path.iterdir()) == [path]  # no temp file left behind


def test_a_successful_write_replaces_the_file(tmp_path):
    path = tmp_path / "pairs.json"
    path.write_text("old")
    skill_canon._write_text_atomic(path, "new")
    assert path.read_text() == "new"
    assert list(tmp_path.iterdir()) == [path]
