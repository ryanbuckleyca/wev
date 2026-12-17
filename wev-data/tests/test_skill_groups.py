"""Hand merges and splits hold for every member of a group, not only its leader (#300)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import skill_canon  # noqa: E402


@pytest.fixture
def overrides(tmp_path, monkeypatch):
    """No embedding model and no saved review; overrides written per test."""
    monkeypatch.setattr(skill_canon, "embed_phrases", lambda *a, **k: None)
    monkeypatch.setattr(skill_canon._review_crosslang, "__defaults__", (tmp_path / "pairs.json",))
    path = tmp_path / "overrides.json"
    monkeypatch.setattr(skill_canon, "OVERRIDES_PATH", path)

    def write(**data):
        path.write_text(json.dumps(data))

    return write


def test_split_pair_stays_apart_through_a_shared_wording(overrides):
    overrides(split=[["microsoft office", "google office suite"]])
    assert skill_canon.core_key("advanced microsoft office") == skill_canon.core_key("google office suite")
    canon = skill_canon.build_canonicalizer(
        [["advanced microsoft office"], ["advanced microsoft office"],
         ["google office suite"], ["microsoft office"]],
        verbose=False,
    )
    assert canon.canonical("microsoft office") != canon.canonical("google office suite")


def test_hand_merge_holds_when_another_wording_leads(overrides):
    overrides(merge=[["excel", "tableurs"]])
    canon = skill_canon.build_canonicalizer(
        [["advanced excel"], ["advanced excel"], ["excel"], ["tableurs"]], verbose=False
    )
    assert canon.canonical("tableurs") == canon.canonical("excel") == canon.canonical("advanced excel")
