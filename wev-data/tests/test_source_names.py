"""job_boards: a job saved once counts for every board it was seen on."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import source_names  # noqa: E402


def test_a_job_counts_for_every_board_it_was_seen_on(monkeypatch):
    monkeypatch.setattr(source_names, "_names", lambda: {"b1": "GoodWork", "b2": "CharityVillage"})
    monkeypatch.setattr(source_names, "_sightings", lambda: {"j1": frozenset({"b1", "b2"})})
    assert source_names.job_boards({"id": "j1", "source_id": "b2"}) == ["CharityVillage", "GoodWork"]


def test_without_sightings_a_job_counts_for_its_own_board(monkeypatch):
    monkeypatch.setattr(source_names, "_names", lambda: {"b1": "GoodWork"})
    monkeypatch.setattr(source_names, "_sightings", lambda: {})
    assert source_names.job_boards({"id": "j2", "source_id": "b1"}) == ["GoodWork"]
    assert source_names.job_boards({"id": "j3", "source_id": None}) == ["Unknown source"]
