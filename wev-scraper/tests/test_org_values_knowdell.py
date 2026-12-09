"""Optional Knowdell mapping for published values (no network)."""

from __future__ import annotations

import pytest

from utils import org_values_knowdell as kd


def _fake_embed(table):
    """Embed texts as fixed vectors; unknown text maps to a far-away vector."""
    def embed(texts):
        return [table.get(t.split(":")[0].split(" (")[0], [0.0, 0.0, 1.0]) for t in texts]
    return embed


def test_gloss_query_adds_english_for_french_labels():
    assert kd.gloss_query("L’égalité").startswith("L’égalité (equality")
    assert kd.gloss_query("La solidarité") == "La solidarité (solidarity community help others)"
    assert kd.gloss_query("Stewardship") == "Stewardship"


def test_floor_and_margin_gate_labels(monkeypatch):
    pytest.importorskip("numpy")  # the similarity math uses numpy (optional dependency)
    labels = [e["label"] for e in kd.load_taxonomy()]
    table = {lab: [0.0, 0.0, 1.0] for lab in labels}
    table["Community"] = [1.0, 0.0, 0.0]
    table["Help Others"] = [0.0, 1.0, 0.0]
    table["Community Building"] = [0.95, 0.05, 0.0]   # clear Community
    table["Partnership"] = [0.7, 0.7, 0.0]            # ambiguous → margin fails
    embed = _fake_embed(table)
    kd._TAX_CACHE.clear()
    matches = {m["phrase"]: m for m in kd.match_phrases(["Community Building", "Partnership"], embed=embed)}
    assert matches["Community Building"]["label"] == "Community"
    assert matches["Community Building"]["keep"] is True
    assert matches["Partnership"]["keep"] is False
    assert kd.knowdell_labels(["Community Building", "Partnership"], embed=embed) == ["Community"]


def test_embedding_failure_returns_empty():
    def broken(texts):
        raise RuntimeError("no network")

    kd._TAX_CACHE.clear()
    assert kd.knowdell_labels(["Integrity"], embed=broken) == []


def test_no_embedder_returns_empty(monkeypatch):
    monkeypatch.setattr(kd, "_jina_embedder", lambda: None)
    assert kd.knowdell_labels(["Integrity"]) == []
