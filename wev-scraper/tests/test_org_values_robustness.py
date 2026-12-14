"""Review fixes for the published-values step: evidence, retries, concurrency (no network, no DB)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

import utils.org_values as ov
import utils.org_values_knowdell as kd
from utils.org_values import ValuesPage, extract_published_values, finalize_extraction


def test_statement_kind_and_heading_come_from_the_page():
    page = ValuesPage("https://org.example/about", "Our Mission\nFeed every family.\nOur Vision\nA city without hunger.")
    data = {"has_values": False, "statements": [
        {"kind": "mission", "heading": "Our Mission", "text": "A city without hunger."},  # mislabelled
        {"kind": "vision", "heading": "Our Vision", "text": "Lorem ipsum dolor sit."},  # not on the page
    ]}
    out = finalize_extraction(data, [page]).statements
    assert out == [{"kind": "vision", "described_as": None, "heading": "Our Vision", "text": "A city without hunger.",
                    "url": "https://org.example/about"}]


def test_labels_outside_the_values_section_are_dropped():
    page = ValuesPage("https://org.example/about",
                      "Appointments\nDonations\nOur Values\nIntegrity\nCare\nRespect")
    data = {"has_values": True, "values": ["Appointments", "Integrity", "Care", "Respect"]}
    out = finalize_extraction(data, [page])
    assert out.status == "extracted" and out.items == ["Integrity", "Care", "Respect"]
    assert "Appointments" in out.dropped


def test_blank_pages_are_an_error_not_absent():
    out = extract_published_values("Org", "https://org.example", pages=[ValuesPage("https://org.example/", "  ")],
                                   fetch_direct=lambda u: ValuesPage(u, ""), complete=lambda *a: "{}")
    assert out.status == "error" and out.reason == "no_employer_pages"


def test_failed_follow_up_search_keeps_the_org_retryable():
    calls = []

    def fetch(query, hosts):
        calls.append(query)
        if len(calls) > 1:
            raise RuntimeError("tavily down")
        return [ValuesPage("https://org.example/", "Welcome to our organization. We help people.")]

    out = extract_published_values("Org", "https://org.example", fetch_pages=fetch,
                                   fetch_direct=lambda u: None, complete=lambda *a: '{"has_values": false}')
    assert out.status == "error"


def test_tavily_pages_raise_when_every_attempt_fails(monkeypatch):
    import llm.tavily_grounding as tg

    client = MagicMock()
    client.search.side_effect = RuntimeError("503")
    monkeypatch.setattr(tg, "_client", lambda: client)
    monkeypatch.setattr(tg, "is_tavily_available", lambda: True)
    monkeypatch.setattr(tg, "_tavily_max_retries", lambda: 0)
    monkeypatch.setattr(tg.time, "sleep", lambda s: None)
    with pytest.raises(tg.TavilySearchError):
        tg.fetch_tavily_pages("org values", include_domains=["org.example"])
    client.search.side_effect = None
    client.search.return_value = {"results": []}
    assert tg.fetch_tavily_pages("org values", include_domains=["org.example"]) == []


def test_direct_fetch_stops_at_the_overall_deadline(monkeypatch):
    monkeypatch.setenv("ORG_VALUES_ALLOW_FETCH_IN_TESTS", "1")
    monkeypatch.setattr(ov, "_safe_public_url", lambda u: True)
    monkeypatch.setattr(ov, "DIRECT_TIMEOUT_SEC", 0)
    assert ov.http_page_fetcher("https://org.example/") is None


def test_taxonomy_vectors_belong_to_the_embedder_that_made_them():
    pytest.importorskip("numpy")  # the similarity math uses numpy (optional dependency)
    kd._TAX_CACHE.clear()
    labels = [e["label"] for e in kd.load_taxonomy()]

    def make(target):
        def embed(texts):
            return [[1.0, 0.0] if t.split(":")[0].split(" (")[0] == target else [0.0, 1.0] for t in texts]
        return embed

    first, second = make("Community"), make("Adventure")
    assert labels and kd.knowdell_labels(["Community"], embed=first) == ["Community"]
    # A different embedder must not reuse the first one's taxonomy vectors.
    assert kd.knowdell_labels(["Adventure"], embed=second) == ["Adventure"]


def test_backfill_writes_nothing_when_mapping_fails(monkeypatch):
    import scripts.backfill_org_published_values as backfill

    monkeypatch.setattr(backfill, "knowdell_labels", lambda items: None)
    ex = ov.ValuesExtraction("extracted", items=["Respect", "Equity"], source_url="https://org.example/about")
    # Saving the new list beside the old labels would mismatch them; retry later instead.
    assert backfill.update_for(ex) is None


def test_assessment_leaves_values_unchecked_when_mapping_fails(monkeypatch):
    from tests.test_organization_assessment import _assessment_json, _extraction
    from utils.organization_assessment import (
        _parse_response,
        _result_to_db_fields,
        apply_values_extraction,
    )

    monkeypatch.setattr(kd, "knowdell_labels", lambda items: None)
    base = _parse_response(_assessment_json(), "Org")
    result = apply_values_extraction(base, _extraction("extracted", items=["Integrity", "Respect"],
                                                       url="https://org.example/about"))
    fields = _result_to_db_fields(result)
    for key in ("values_raw", "values_source_url", "values", "values_list", "values_rated"):
        assert key not in fields
    assert "values_absent_reason=knowdell_mapping_failed" in result["flags"]


def test_review_write_reports_mapping_failure(monkeypatch, capsys):
    import scripts.review_org_values as review

    monkeypatch.setattr(review, "update_for", lambda ex: None)
    row = {"id": 7, "name": "Org", "website": "https://org.example", "values_raw": None}
    ex = ov.ValuesExtraction("extracted", items=["Respect"], source_url="https://org.example/about")
    assert review.write(row, ex, ["Respect"], dry_run=False) == "mapping_failed"
    assert "nothing written" in capsys.readouterr().out


def test_eval_metrics_are_undefined_without_denominators():
    from scripts.eval_org_values import org_metrics

    assert org_metrics(0, 0, 0) == (None, None)
    assert org_metrics(3, 1, 0) == (0.75, 1.0)


def test_catch_up_values_write_requires_values_still_unchecked():
    from utils.catch_up import persist_org_assessment_outcome
    from utils.organization_assessment import AssessmentOutcome

    org = {"id": 9, "name": "Org", "values_raw": None, "assessment_skip_reason": None}
    payloads, filters = [], []
    table = MagicMock()
    table.update.side_effect = lambda p: (payloads.append(p), table)[1]
    table.eq.return_value = table
    table.is_.side_effect = lambda col, v: (filters.append((col, v)), table)[1]
    table.execute.side_effect = [MagicMock(data=[{}]), MagicMock(data=[])]  # values update loses the race
    fields = {"sector_id": "housing", "values_raw": ["Respect", "Equity"], "values_source_url": "u",
              "values": "Respect; Equity", "values_list": [], "values_rated": None}
    with patch("utils.catch_up.supabase") as sb, patch("utils.catch_up._reload_org", return_value=dict(org)), \
            patch("utils.organization_assessment._result_to_db_fields", return_value=fields):
        sb.table.return_value = table
        write = persist_org_assessment_outcome(org, AssessmentOutcome({"canonical_name": "Org"}, None))
    assert "values_raw" not in payloads[0] and payloads[1]["values_raw"] == ["Respect", "Equity"]
    assert ("values_raw", "null") in filters  # second update requires values_raw IS NULL
    assert "values_raw" not in write.filtered  # a reviewer's values won


def test_assessment_extracts_from_the_website_it_settled_on():
    from tests.test_organization_assessment import _assessment_json, _extraction
    from utils.organization_assessment import OrganizationAssessor, _parse_response

    seen = {}

    def fake(name, *websites, pages=None):
        seen["websites"] = websites
        return _extraction("absent")

    result = {**_parse_response(_assessment_json(), "Org"), "website": "https://right.org"}
    with patch.object(OrganizationAssessor, "_values_extractor", staticmethod(fake)):
        OrganizationAssessor.__new__(OrganizationAssessor)._attach_published_values(result, "Org", "https://wrong.org")
    assert seen["websites"] == ("https://right.org",)


def test_alternate_language_page_must_stay_on_employer_hosts():
    from utils.org_profile import published_counterpart

    primary = ov.ValuesExtraction("extracted", items=["Integrity", "Care"])
    elsewhere = ValuesPage("https://other.example/fr/valeurs", "Nos valeurs\nIntégrité\nSoin")
    assert published_counterpart("Org", primary, elsewhere, lambda *a: "{}", {"org.example"}) is None


def test_translation_shape_is_validated():
    from utils.org_profile import machine_translate

    payload = {"labels": [], "definitions": [], "statements": ["Plant trees."]}
    ok = machine_translate(payload, "en", "fr", lambda *a: json.dumps({"statements": ["Planter des arbres."]}))
    assert ok == {"labels": [], "definitions": [], "statements": ["Planter des arbres."]}
    assert machine_translate(payload, "en", "fr", lambda *a: json.dumps({"statements": "Planter"})) is None


def test_intro_line_list_reaches_the_model_through_extraction():
    page = ValuesPage("https://dhyana.example/our-approach",
                      "With this vision in mind, we approach house cleaning with the following as guide:\n"
                      "We clean with humility\nWe clean with integrity\nWe clean with mastery")
    reply = json.dumps({"has_values": True, "source_url": page.url, "values": ["humility", "integrity", "mastery"]})
    out = extract_published_values("Dhyana", "https://dhyana.example", pages=[page],
                                   fetch_direct=lambda u: None, complete=lambda *a: reply)
    assert out.status == "extracted" and out.items == ["humility", "integrity", "mastery"]


def test_page_with_a_values_heading_beats_one_with_more_prose_mentions():
    prose = ValuesPage("https://org.example/news", "We value integrity, care, respect and growth in all we do.")
    listed = ValuesPage("https://org.example/about", "Our Values\nIntegrity\nCare\nRespect")
    data = {"has_values": True, "source_url": prose.url, "values": ["integrity", "care", "respect", "growth"]}
    out = finalize_extraction(data, [prose, listed])
    assert out.source_url == "https://org.example/about"


def test_review_limit_zero_and_redo(monkeypatch):
    import scripts.review_org_values as review

    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org"} for i in range(1, 4)]
    seen = {}

    def fetch(ids, limit, recheck, after_id=0):
        seen["recheck"] = recheck
        return [r for r in rows if r["id"] > after_id][:limit]

    monkeypatch.setattr(review, "fetch_rows", fetch)
    monkeypatch.setattr(review, "extract_published_values", lambda *a: review.ValuesExtraction("absent"))
    monkeypatch.setattr(review, "load_decided", lambda path: set())
    monkeypatch.setattr("sys.argv", ["review_org_values", "--limit", "0"])
    review.main()
    assert seen == {}  # limit 0 reads nothing
    monkeypatch.setattr("sys.argv", ["review_org_values", "--redo"])
    review.main()
    assert seen["recheck"] is True  # --redo includes already-checked rows
    assert len(list(review.candidate_rows(None, False, set()))) == 3


def test_incomplete_embedding_batch_is_a_mapping_failure():
    pytest.importorskip("numpy")
    kd._TAX_CACHE.clear()

    def short(texts):
        return [[1.0, 0.0]] * (len(texts) - 1)  # one vector missing

    assert kd.knowdell_labels(["Community"], embed=short) is None
    assert kd._TAX_CACHE == []  # nothing cached from a partial batch


def test_definition_must_follow_its_own_label():
    page = ValuesPage("https://org.example/about",
                      "Our Values\nIntegrity\nWe keep our word.\nCare\nWe look after each other.")
    data = {"has_values": True, "values": [
        {"label": "Integrity", "definition": "We look after each other."},  # belongs to Care
        {"label": "Care", "definition": "We look after each other."},
    ]}
    out = finalize_extraction(data, [page])
    assert out.items == ["Integrity", "Care"]
    assert out.definitions == [None, "We look after each other."]


def test_a_later_section_heading_ends_the_values_section():
    page = ValuesPage("https://org.example/about",
                      "Our Values\nIntegrity\nRespect\nOur Services\nCounselling\nTransportation")
    data = {"has_values": True, "values": ["Integrity", "Respect", "Counselling", "Transportation"]}
    out = finalize_extraction(data, [page])
    assert out.items == ["Integrity", "Respect"]


def test_statements_are_deduplicated_after_their_kind_is_derived():
    page = ValuesPage("https://org.example/about", "Our Vision\nA city without hunger.")
    data = {"has_values": False, "statements": [
        {"kind": "vision", "heading": "Our Vision", "text": "Not on this page at all."},
        {"kind": "vision", "heading": "Our Vision", "text": "A city without hunger."},
    ]}
    assert [s["text"] for s in finalize_extraction(data, [page]).statements] == ["A city without hunger."]


def test_model_answer_without_has_values_is_retryable():
    page = ValuesPage("https://org.example/about", "Our Values\nIntegrity\nRespect")
    out = ov._ask_model("Org", [page], lambda *a: json.dumps({"values": []}))
    assert out.status == "error"


def test_search_unavailable_keeps_a_negative_result_retryable():
    def down(query, hosts):
        raise RuntimeError("Tavily unavailable")

    home = ValuesPage("https://org.example/", "Welcome. We run food programs across the region.")
    out = extract_published_values("Org", "https://org.example", fetch_pages=down,
                                   fetch_direct=lambda u: home if u.rstrip("/") == "https://org.example" else None,
                                   complete=lambda *a: '{"has_values": false}')
    assert out.status == "error"


def test_search_unavailable_still_allows_direct_evidence():
    def down(query, hosts):
        raise RuntimeError("Tavily unavailable")

    about = ValuesPage("https://org.example/about", "Our Values\nIntegrity\nRespect")
    reply = json.dumps({"has_values": True, "source_url": about.url, "values": ["Integrity", "Respect"]})
    out = extract_published_values("Org", "https://org.example", fetch_pages=down,
                                   fetch_direct=lambda u: about if u.endswith("/about") else None,
                                   complete=lambda *a: reply)
    assert out.status == "extracted" and out.items == ["Integrity", "Respect"]


def test_url_key_keeps_query_and_path_case():
    assert ov._url_key("https://org.example/Page?id=2") != ov._url_key("https://org.example/page?id=3")
    assert ov._url_key("https://org.example/a#frag") == ov._url_key("https://org.example/a")


def test_review_edit_accepts_the_source_pages_own_host(monkeypatch, tmp_path):
    import builtins

    import scripts.review_org_values as review

    row = {"id": 7, "name": "Cooke", "website": "https://cooke.com"}
    ex = ov.ValuesExtraction("extracted", items=["Belonging", "Respect"],
                             source_url="https://cookeseafood.com/about")
    answers = iter(["https://cookeseafood.com/values"])
    monkeypatch.setattr(builtins, "input", lambda *_: next(answers))
    assert review.source_for(row, ex, ask=True) == "https://cookeseafood.com/values"


def test_profile_skips_failed_translations(monkeypatch):
    from utils.org_profile import profile_value_labels

    doc = {"values": {"items": [{"en": {"label": "Care"}}]}}
    assert profile_value_labels(doc, "fr") == []


def test_tavily_does_not_sleep_after_the_last_attempt(monkeypatch):
    import llm.tavily_grounding as tg

    client = MagicMock()
    client.search.side_effect = RuntimeError("503")
    sleeps = []
    monkeypatch.setattr(tg, "_client", lambda: client)
    monkeypatch.setattr(tg, "is_tavily_available", lambda: True)
    monkeypatch.setattr(tg, "_tavily_max_retries", lambda: 0)
    monkeypatch.setattr(tg.time, "sleep", sleeps.append)
    with pytest.raises(tg.TavilySearchError):
        tg.fetch_tavily_pages("org values", include_domains=["org.example"])
    assert sleeps == []
    monkeypatch.setattr(tg, "is_tavily_available", lambda: False)
    with pytest.raises(tg.TavilySearchError):  # not configured is not "no results"
        tg.fetch_tavily_pages("org values", include_domains=["org.example"])


def test_eval_list_score_counts_matches_and_extras():
    from scripts.eval_org_values import list_score

    gold = {"values_raw": ["Respect", "Équité"], "values_raw_en": [None, "Equity"]}
    assert list_score(gold, ["Respect", "Equity"]) == (2, 0)
    # A detected list with the wrong labels scores zero, not a hit.
    assert list_score(gold, ["Innovation", "Growth"]) == (0, 2)
    assert list_score(gold, ["respect", "Équité", "Fun"]) == (2, 1)
    # The better-matching alternate list counts, scaled to the main list's size.
    alt = {"values_raw": ["A", "B", "C", "D"], "values_raw_alt": ["X", "Y"]}
    assert list_score(alt, ["X", "Y"]) == (4, 0)
    # Returning both lists is not an exact match for either one.
    hits, extra = list_score(alt, ["A", "B", "C", "D", "X", "Y"])
    assert hits == 4 and extra == 2
    hits, extra = list_score(alt, ["X", "Y", "A"])
    assert hits == 4 and extra == 1
    assert list_score(gold, []) == (0, 0)
    # A label and its gloss match one gold label: the second form is an extra.
    assert list_score(gold, ["Respect", "Équité", "Equity"]) == (2, 1)
    # Overlapping spellings: label 1 accepts A or B, label 2 only A. Returning A and B
    # must match both, not let label 1 take A and leave label 2 unmatched.
    overlap = {"values_raw": ["A", "Z"], "values_raw_en": ["B", "A"]}
    assert list_score(overlap, ["A", "B"]) == (2, 0)


def test_eval_exact_list_needs_complete_gold_and_no_extras():
    from scripts.eval_org_values import list_exact

    gold = {"values_raw": ["Respect", "Equity"], "complete": True}
    assert list_exact(gold, ["Respect", "Equity"], on_site=True) is True
    assert list_exact(gold, ["Respect", "Equity", "Fun"], on_site=True) is False
    assert list_exact(gold, ["Respect", "Equity"], on_site=False) is False
    assert list_exact(gold, [], on_site=True) is False
    glossed = {"values_raw": ["Respect", "Équité"], "values_raw_en": [None, "Equity"]}
    assert list_exact(glossed, ["Respect", "Équité", "Equity"], on_site=True) is False
    # A partial gold list can't confirm an exact match, extras or not.
    partial = {**gold, "complete": False}
    assert list_exact(partial, ["Respect", "Equity"], on_site=True) is None
    assert list_exact(partial, ["Respect", "Equity", "Fun"], on_site=True) is None
