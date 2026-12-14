"""Organization-published values: windows, verification, orchestration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from utils.org_values import (
    ABSENT_NO_HEADING,
    ABSENT_NO_HOST,
    ABSENT_TOO_FEW,
    ABSENT_UNVERIFIED,
    FLAG_LONE_SENTENCE,
    SHORT_PAGE_CHARS,
    ValuesPage,
    build_values_prompt,
    candidate_pages,
    extract_published_values,
    finalize_extraction,
    html_to_page,
    normalize_for_match,
    prompt_pages,
    retry_delay_seconds,
    values_windows,
    verify_items,
)

FIXTURES = Path(__file__).parent / "fixtures"
GOLD = {o["id"]: o for o in json.loads((FIXTURES / "org_values_gold.json").read_text(encoding="utf-8"))["orgs"]}
PAGES = {p["id"]: p for p in json.loads((FIXTURES / "org_values_pages.json").read_text(encoding="utf-8"))["pages"]}


# ── verification ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("org_id", [530, 1902, 3270, 8, 605, 2090, 2587])
def test_gold_labels_verify_against_their_page(org_id):
    """Every published label the gold set records is found verbatim in the page."""
    kept, dropped = verify_items(GOLD[org_id]["values_raw"], PAGES[org_id]["text"])
    assert dropped == []
    assert kept == GOLD[org_id]["values_raw"]


def test_verify_ignores_case_accents_and_curly_quotes():
    text = "Nos valeurs | L’ÉGALITÉ | CULTURE OF CARE"
    kept, dropped = verify_items(["L'egalite", "Culture of Care"], text)
    assert kept == ["L'egalite", "Culture of Care"]
    assert dropped == []


def test_verify_drops_translations_and_paraphrases():
    page = PAGES[530]["text"]
    kept, dropped = verify_items(["Equality", "Respect for all", "Le respect"], page)
    assert kept == ["Le respect"]
    assert dropped == ["Equality", "Respect for all"]


def test_verify_needs_whole_words():
    kept, _ = verify_items(["Care"], "We are committed to careful work")
    assert kept == []


def test_verify_strips_bullets_and_label_punctuation():
    kept, _ = verify_items(["• Integrity:", "2) Intention."], PAGES[8]["text"])
    assert kept == ["Integrity", "Intention"]


def test_normalize_for_match_keeps_ampersand():
    assert normalize_for_match("Diversity, Equity & Inclusion") == "diversity equity & inclusion"


# ── page selection ─────────────────────────────────────────────────────────


def test_windows_found_on_values_page_and_not_on_mission_only_page():
    assert values_windows(PAGES[530]["text"])
    assert values_windows(PAGES[1480]["text"]) == []


def test_candidate_pages_keep_only_employer_hosts():
    pages = [
        ValuesPage("https://news.example.com/story", "Our values | Integrity | Care"),
        ValuesPage("https://www.canoe.org/mission-vision-values", PAGES[3270]["text"]),
        ValuesPage("https://fr.canoe.org/a-propos", "Nos valeurs | Équité | Soin"),
    ]
    got = candidate_pages(pages, {"canoe.org"})
    assert [p.url for p in got] == [
        "https://www.canoe.org/mission-vision-values",
        "https://fr.canoe.org/a-propos",
    ]


def test_candidate_pages_rank_values_paths_first():
    pages = [
        ValuesPage("https://x.org/", "Our values | A | B"),
        ValuesPage("https://x.org/about", "Our values | A | B"),
        ValuesPage("https://x.org/our-values", "Our values | A | B"),
    ]
    assert [p.url for p in candidate_pages(pages, {"x.org"})] == [
        "https://x.org/our-values", "https://x.org/about", "https://x.org/",
    ]


HALTON_NO_HEADING = (
    "We connect Halton students with healthy food in school.\n"
    "Community Building: We believe that sharing food is a powerful way to build community.\n"
    "Universality: We strive to connect all students to nutritious food without barriers.\n"
    "Partnership: We convene unique and valuable partnerships that connect students to food.\n"
    "Leading The Way To A Healthier Halton"
)


def test_label_run_opens_window_without_heading():
    windows = values_windows(HALTON_NO_HEADING)
    assert len(windows) == 1 and "Partnership: We convene" in windows[0]


def test_two_label_lines_are_not_a_run():
    text = "Phone: call us any time of the day.\nEmail: write to us at any time you like."
    assert values_windows(text) == []


def test_subunit_about_page_is_skipped():
    pages = [
        ValuesPage("https://www.kidsability.ca/kidsability-school/about-us", "Our Values | A | B"),
        ValuesPage("https://www.kidsability.ca/en/about-us/who-we-are", "Our Values | A | B"),
        ValuesPage("https://www.moelleepiniere.com/organisme/a-propos/mission-valeurs-histoire/",
                   "Nos valeurs | A | B"),
    ]
    assert [p.url for p in candidate_pages(pages, {"kidsability.ca", "moelleepiniere.com"})] == [
        "https://www.moelleepiniere.com/organisme/a-propos/mission-valeurs-histoire/",
        "https://www.kidsability.ca/en/about-us/who-we-are",
    ]


def test_values_path_page_without_heading_is_kept():
    got = candidate_pages([ValuesPage("https://x.org/our-values", "Integrity\nCare\nCourage")], {"x.org"})
    assert [p.url for p in got] == ["https://x.org/our-values"]


def test_prompt_prefers_pages_with_a_heading_line():
    careers = ValuesPage("https://x.org/a-propos/emplois",
                         "Notre travail est ancré dans ces valeurs que sont le respect et l'égalité.")
    about = ValuesPage("https://x.org/about", "Our Story\nWhat We Stand For\nLocal communities know best.")
    assert prompt_pages([careers, about]) == [about]
    assert prompt_pages([careers]) == [careers]


def test_html_to_page_text_and_links():
    page = html_to_page(
        "https://x.org/",
        "<html><head><title>t</title><script>var a='Our values'</script></head><body>"
        "<nav><a href='/about-us'>About</a> <a href='mailto:a@x.org'>Mail</a></nav>"
        "<h2>Our Values</h2><ul><li>Integrity</li><li>Care &amp; Respect</li></ul></body></html>",
    )
    assert page.text.splitlines() == ["About Mail", "Our Values", "Integrity", "Care & Respect"]
    assert page.links == ("https://x.org/about-us",)


def test_retry_delay_uses_gemini_retry_info():
    exc = RuntimeError("429 RESOURCE_EXHAUSTED ... {'@type': 'type.googleapis.com/google.rpc.RetryInfo', "
                       "'retryDelay': '11s'}]}}")
    assert retry_delay_seconds(exc, 0) == 12.0
    assert retry_delay_seconds(RuntimeError("503"), 0) == 2.0


# ── finalize (model output → verified result) ──────────────────────────────


def _pages(org_id):
    return [ValuesPage(PAGES[org_id]["url"], PAGES[org_id]["text"])]


def test_finalize_keeps_verbatim_items_and_source():
    data = {"has_values": True, "source_url": PAGES[1902]["url"], "heading": "Our Values",
            "values": GOLD[1902]["values_raw"]}
    out = finalize_extraction(data, _pages(1902))
    assert out.status == "extracted"
    assert out.items == GOLD[1902]["values_raw"]
    assert out.source_url == PAGES[1902]["url"]
    assert out.flag == "values via=extracted"


def test_finalize_rejects_invented_list():
    data = {"has_values": True, "source_url": PAGES[1480]["url"],
            "values": ["Excellence", "Heritage", "Creativity"]}
    out = finalize_extraction(data, [ValuesPage(PAGES[1480]["url"], PAGES[1480]["text"] + " Our values")])
    assert out.status == "absent"
    assert out.reason == ABSENT_UNVERIFIED


def test_finalize_rejects_mostly_invented_list():
    data = {"has_values": True, "values": ["Integrity", "Joy", "Hope", "Grit"]}
    assert finalize_extraction(data, _pages(8)).status == "absent"


def test_finalize_needs_two_items():
    data = {"has_values": True, "values": ["CONSULTING"]}
    out = finalize_extraction(data, [ValuesPage(PAGES[1046]["url"], PAGES[1046]["text"])])
    assert out.status == "absent"
    assert out.reason == ABSENT_TOO_FEW


_LONE_MISSION = (
    "We help individuals with intellectual disabilities develop the skills necessary "
    "for independence and active involvement in our community."
)
_LONE_VALUES = (
    "We respect the individuality and diversity of each person by encouraging the "
    "understanding and acceptance of individuals with intellectual disabilities."
)
# Tabbed "Mission, Vision & Values" block, as idsbc.org's about page reads.
_LONE_PAGE = ValuesPage(
    "https://ids.example.org/about",
    "Mission, Vision & Values\nOur Mission\nOur Vision\nOur Values\n"
    f"Our Mission\n{_LONE_MISSION}\nOur Vision\nWe envision an inclusive community.\n"
    f"Our Values\n{_LONE_VALUES}\nLeadership\nJane Doe\nExecutive Director",
)


def _lone(item, page=_LONE_PAGE):
    data = {
        "has_values": True, "source_url": page.url, "heading": "Our Values",
        "values": [{"label": item, "definition": None}],
        "statements": [{"kind": "mission", "described_as": None, "heading": "Our Mission", "text": _LONE_MISSION}],
    }
    return finalize_extraction(data, [page])


def test_finalize_keeps_a_values_section_that_is_one_sentence():
    out = _lone(_LONE_VALUES)
    assert out.status == "extracted"
    assert out.items == [_LONE_VALUES.rstrip(".")]
    assert out.source_url == _LONE_PAGE.url
    assert FLAG_LONE_SENTENCE in out.flags


def test_finalize_lone_sentence_that_is_the_mission_is_not_a_value():
    out = _lone(_LONE_MISSION)
    assert out.status == "absent"
    assert out.reason == ABSENT_TOO_FEW


def test_finalize_lone_sentence_not_under_a_values_heading_is_not_kept():
    page = ValuesPage("https://ids.example.org/about", f"About us\n{_LONE_VALUES}\nOur team")
    assert _lone(_LONE_VALUES, page).reason == ABSENT_TOO_FEW


def test_finalize_lone_sentence_after_a_values_intro_line_is_not_kept():
    page = ValuesPage("https://ids.example.org/about", f"Our work is guided by these values:\n{_LONE_VALUES}")
    assert _lone(_LONE_VALUES, page).reason == ABSENT_TOO_FEW


def test_finalize_lone_sentence_on_a_news_page_is_not_kept():
    page = ValuesPage("https://ids.example.org/news/2024/our-anniversary", f"Our Values\n{_LONE_VALUES}")
    assert _lone(_LONE_VALUES, page).reason == ABSENT_TOO_FEW


def test_finalize_lone_survivor_of_a_longer_list_is_not_kept():
    data = {
        "has_values": True, "source_url": _LONE_PAGE.url, "heading": "Our Values",
        "values": [{"label": _LONE_VALUES, "definition": None},
                   {"label": "We celebrate every member of our community", "definition": None}],
    }
    out = finalize_extraction(data, [_LONE_PAGE])
    assert out.status == "absent"
    assert out.reason == ABSENT_TOO_FEW


def test_finalize_lone_sentence_wrapped_over_lines_is_kept():
    head, tail = _LONE_VALUES.split(" encouraging ", 1)
    page = ValuesPage("https://ids.example.org/about", f"Our Values\n{head}\nencouraging {tail}\nOur team")
    assert _lone(_LONE_VALUES, page).status == "extracted"


def test_finalize_lone_sentence_on_a_news_plan_page_is_not_kept():
    page = ValuesPage("https://ids.example.org/news/strategic-plan", f"Our Values\n{_LONE_VALUES}")
    assert _lone(_LONE_VALUES, page).reason == ABSENT_TOO_FEW


def test_finalize_lone_sentence_that_is_its_own_heading_is_not_kept():
    item = "Our values guide everything we do for our community."
    page = ValuesPage("https://ids.example.org/about", f"About us\n{item}\nOur team")
    assert _lone(item, page).reason == ABSENT_TOO_FEW


def test_finalize_explanation_under_a_value_label_is_not_kept():
    page = ValuesPage("https://ids.example.org/about", f"Our Values\nRespect\n{_LONE_VALUES}\nOur team")
    assert _lone(_LONE_VALUES, page).reason == ABSENT_TOO_FEW


def test_finalize_lone_short_phrase_is_not_kept():
    page = ValuesPage("https://ids.example.org/about", "Our Values\nRespect for every person\nOur team")
    assert _lone("Respect for every person", page).reason == ABSENT_TOO_FEW


def test_finalize_falls_back_to_page_that_contains_items():
    pages = [ValuesPage("https://x.org/a", "Our values | nothing here"), *_pages(2090)]
    data = {"has_values": True, "source_url": "https://x.org/a", "values": GOLD[2090]["values_raw"]}
    out = finalize_extraction(data, pages)
    assert out.status == "extracted"
    assert out.source_url == PAGES[2090]["url"]


def test_finalize_has_values_false_is_absent():
    assert finalize_extraction({"has_values": False, "values": []}, _pages(530)).status == "absent"


# ── orchestration ──────────────────────────────────────────────────────────


def test_no_employer_host_is_absent_without_search():
    called = []
    out = extract_published_values("X", None, fetch_pages=lambda *a: called.append(a) or [])
    assert out.status == "absent" and out.reason == ABSENT_NO_HOST
    assert called == []


def test_shared_hosts_are_not_employer_hosts():
    out = extract_published_values("X", "https://www.facebook.com/x", fetch_pages=lambda *a: [])
    assert out.reason == ABSENT_NO_HOST


def test_no_values_heading_asks_only_for_statements():
    calls = []

    def model(prompt, system):
        calls.append(prompt)
        return json.dumps({"has_values": False, "values": [], "statements": [
            {"kind": "mission", "heading": "Mission", "text": "not on the page at all"}]})

    out = extract_published_values(
        "MUMAQ", "https://www.mumaq.com",
        pages=[ValuesPage(PAGES[1480]["url"], PAGES[1480]["text"])],
        fetch_direct=lambda url: None,
        complete=model,
    )
    assert out.status == "absent" and out.reason == ABSENT_NO_HEADING
    assert len(calls) == 1  # the statements-only call
    assert out.statements == []  # the invented statement is not verbatim


def test_statements_kept_when_no_values_list():
    page = ValuesPage("https://x.org/about", "About us\nOur Mission\nTo plant trees in the city.\nContact")

    def model(prompt, system):
        return json.dumps({"has_values": False, "values": [], "language": "en", "statements": [
            {"kind": "mission", "heading": "Our Mission", "text": "To plant trees in the city."}]})

    out = extract_published_values("X", "https://x.org", pages=[page], fetch_direct=lambda u: None,
                                   complete=model)
    assert out.status == "absent"
    # The page could not be refetched for its language: the values step's own.
    assert out.statements == [{"kind": "mission", "described_as": None, "heading": "Our Mission",
                               "text": "To plant trees in the city.", "url": page.url,
                               "lang": "en"}]


def test_mission_inside_a_sentence_is_not_a_statement_heading():
    from utils.org_values import statement_windows

    assert statement_windows("Learn about our mission, values and team.\nDonate") == []
    assert statement_windows("Notre mission\nOffrir un milieu de vie.")


def test_end_to_end_with_fake_model():
    def fake_model(prompt, system):
        assert "Go Jeunesse" in prompt and "PAGE 1" in prompt
        return json.dumps({"has_values": True, "source_url": PAGES[530]["url"],
                           "heading": "Des valeurs qui inspirent chacune de nos actions",
                           "values": GOLD[530]["values_raw"]})

    out = extract_published_values(
        "Go Jeunesse", "https://gojeunesse.org",
        fetch_pages=lambda q, hosts: [ValuesPage(PAGES[530]["url"], PAGES[530]["text"])],
        complete=fake_model,
    )
    assert out.status == "extracted"
    assert out.items == GOLD[530]["values_raw"]


def test_llm_failure_is_error_not_absent():
    def boom(*a):
        raise RuntimeError("503")

    out = extract_published_values("Go Jeunesse", "https://gojeunesse.org", pages=_pages(530), complete=boom)
    assert out.status == "error"
    assert not out.checked


def test_unparseable_output_is_error():
    out = extract_published_values("Go Jeunesse", "https://gojeunesse.org", pages=_pages(530),
                                   complete=lambda *a: "sorry, I can't")
    assert out.status == "error"


def test_fetch_failure_is_error():
    def boom(*a):
        raise TimeoutError

    assert extract_published_values("X", "https://x.org", fetch_pages=boom).status == "error"


def test_short_tavily_page_is_refetched_directly():
    snippet = ValuesPage("https://rohmi.ca/raison-detre-et-mission", "Valeurs | La démocratie")
    full = ValuesPage("https://rohmi.ca/raison-detre-et-mission/", PAGES[605]["text"])
    fetched = []

    def direct(url):
        fetched.append(url)
        return full if url == snippet.url else None

    def fake_model(prompt, system):
        assert "La justice sociale" in prompt
        return json.dumps({"has_values": True, "source_url": full.url, "values": GOLD[605]["values_raw"]})

    out = extract_published_values("ROHMI", "https://rohmi.ca", fetch_pages=lambda q, h: [snippet],
                                   fetch_direct=direct, complete=fake_model)
    # The short page is refetched once; with no mission found, the mission
    # lookup then tries the homepage.
    assert fetched == [snippet.url, "https://rohmi.ca"]
    assert out.status == "extracted" and out.items == GOLD[605]["values_raw"]


def test_second_pass_follows_homepage_redirect_and_links():
    queries = []

    def search(query, hosts):
        queries.append((query, hosts))
        return [ValuesPage("https://www.cookeaquaculture.com", "Cultivate. Nourish. Provide." * 30)]

    site = {
        "https://www.cookeaquaculture.com": ValuesPage(
            "https://cookeseafood.com", "Our Story", links=("https://cookeseafood.com/about-cooke/",
                                                            "https://elsewhere.com/values")),
        "https://cookeseafood.com/about-cooke/": ValuesPage(
            "https://cookeseafood.com/about-cooke/",
            "Our\nValues\nBelonging to a greater family.\nRespect for people and their hard work."),
    }

    def fake_model(prompt, system):
        assert "about-cooke" in prompt and "elsewhere" not in prompt
        return json.dumps({"has_values": True, "source_url": "https://cookeseafood.com/about-cooke/",
                           "values": ["Belonging to a greater family", "Respect for people and their hard work"]})

    out = extract_published_values("Cooke", "https://www.cookeaquaculture.com", fetch_pages=search,
                                   fetch_direct=site.get, complete=fake_model)
    assert out.status == "extracted" and out.source_url == "https://cookeseafood.com/about-cooke/"
    assert len(queries) == 2 and "cookeseafood.com" in queries[1][1]


def test_second_pass_skips_values_model_when_nothing_new():
    calls = []
    out = extract_published_values(
        "MUMAQ", "https://www.mumaq.com",
        pages=[ValuesPage(PAGES[1480]["url"], PAGES[1480]["text"])],
        fetch_direct=lambda url: None,
        complete=lambda *a: calls.append(a) or "{}",
    )
    assert out.status == "absent"
    assert len(calls) == 1  # statements-only call, no values call


# ── prompt rules ───────────────────────────────────────────────────────────


def test_prompt_rules():
    prompt = build_values_prompt("Halton Food for Thought", _pages(1902))
    assert '"Equity, Diversity, and Inclusion" is ONE item' in prompt
    assert "mission statement, vision statement" in prompt
    assert "program, school, camp or event" in prompt
    assert "explicitly declares the organization's values" in prompt
    assert "Mission, Vision & Values" in prompt
    assert "Never add items" in prompt
    assert PAGES[1902]["url"] in prompt


# ── definitions, statements, bold labels, languages ────────────────────────


def test_finalize_keeps_verbatim_definitions_and_statements():
    page = ValuesPage("https://x.org/about", "Our Mission\nTo feed every child.\nOur Values\n"
                      "Dignity: We treat everyone with respect.\nCourage")
    data = {"has_values": True, "source_url": page.url, "heading": "Our Values", "kind": "values",
            "language": "en",
            "values": [{"label": "Dignity", "definition": "We treat everyone with respect."},
                       {"label": "Courage", "definition": "We are brave."}],
            "statements": [{"kind": "mission", "described_as": None, "heading": "Our Mission", "text": "To feed every child."},
                           {"kind": "vision", "heading": "Our Vision", "text": "A world with no hunger."}]}
    out = finalize_extraction(data, [page])
    assert out.items == ["Dignity", "Courage"]
    assert out.definitions == ["We treat everyone with respect.", None]  # invented one dropped
    assert out.statements == [{"kind": "mission", "described_as": None, "heading": "Our Mission",
                               "text": "To feed every child.", "url": page.url}]
    assert out.language == "en" and out.kind == "values"


def test_bold_markers_survive_and_verify():
    page = html_to_page("https://cookeseafood.com/about-cooke/",
                        "<h2>Our<br/>Values</h2><p><strong>Belonging</strong> to a greater family.<br/>"
                        "<strong>Respect</strong> for people.</p>")
    assert "**Belonging** to a greater family." in page.text
    kept, _ = verify_items(["Belonging", "Respect"], page.text)
    assert kept == ["Belonging", "Respect"]


def test_html_lang_and_alternates():
    page = html_to_page(
        "https://www.missionoldbrewery.ca/en/about",
        '<html lang="en-CA"><head><link rel="alternate" hreflang="fr" href="/fr/a-propos"></head>'
        '<body><a href="/fr/a-propos">Français</a><a href="/en/about">EN</a></body></html>',
    )
    assert page.lang == "en"
    assert page.alternates == (("fr", "https://www.missionoldbrewery.ca/fr/a-propos"),)


def test_org_name_in_slug_does_not_rank_as_about_page():
    pages = [
        ValuesPage("https://www.missionoldbrewery.ca/en/galerie-mission-old-brewery", "Our values\nX"),
        ValuesPage("https://www.missionoldbrewery.ca/en/about", "Our values\nX"),
    ]
    got = candidate_pages(pages, {"missionoldbrewery.ca"})
    assert got[0].url.endswith("/en/about")


def test_profile_uses_published_translation_then_machine():
    from utils.org_profile import build_published_profile

    en = ValuesPage("https://x.org/en/about", "Our Values\nWelcome: All are welcome here.\nCare\n"
                    "Our Mission\nTo end homelessness.", lang="en",
                    alternates=(("fr", "https://x.org/fr/a-propos"),))
    fr = ValuesPage("https://x.org/fr/a-propos", "Nos valeurs\nAccueil : Tous sont les bienvenus.\nSoin",
                    lang="fr")
    site = {en.url: en, fr.url: fr}

    def model(prompt, system):
        if "Translate" in prompt:
            return json.dumps({"labels": [], "definitions": [], "statements": ["Mettre fin à l'itinérance."]})
        if "PAGE 1 — https://x.org/fr" in prompt:
            return json.dumps({"has_values": True, "source_url": fr.url, "heading": "Nos valeurs",
                               "language": "fr", "values": [
                                   {"label": "Accueil", "definition": "Tous sont les bienvenus."},
                                   {"label": "Soin", "definition": None}], "statements": []})
        return json.dumps({"has_values": True, "source_url": en.url, "heading": "Our Values",
                           "language": "en", "values": [
                               {"label": "Welcome", "definition": "All are welcome here."},
                               {"label": "Care", "definition": None}],
                           "statements": [{"kind": "mission", "described_as": None, "heading": "Our Mission",
                                           "text": "To end homelessness."}]})

    doc = build_published_profile("X", "https://x.org", fetch_pages=lambda q, h: [en],
                                  fetch_direct=site.get, complete=model, model="test-model")
    first = doc["values"]["items"][0]
    assert first["en"]["label"] == "Welcome" and first["en"]["source"] == "published"
    assert first["fr"] == {"label": "Accueil", "definition": "Tous sont les bienvenus.",
                           "source": "published", "url": fr.url}
    mission = doc["statements"][0]
    assert mission["en"]["source"] == "published"
    assert mission["fr"]["source"] == "machine" and mission["fr"]["model"] == "test-model"
    assert mission["fr"]["from"] == "en"


def test_prompt_line_markers_are_removed_from_statements():
    page = ValuesPage("https://x.org/", "Our Vision\nGood Food\nFor All")
    data = {"has_values": False, "statements": [{"kind": "vision", "heading": "Our Vision",
                                                  "text": "Good Food | For All"}]}
    assert finalize_extraction(data, [page]).statements[0]["text"] == "Good Food For All"


def test_bold_items_on_separate_lines_stay_separate():
    page = html_to_page("https://rohmi.ca/", "<ul><li><strong>Le respect.</strong></li></ul>"
                        "<div><strong>L’entraide</strong></div>")
    assert page.text.splitlines() == ["**Le respect.**", "**L’entraide**"]


def test_explanations_copied_as_labels_are_repaired():
    text = ("**Our Values**\nCulture of Curiosity\nEmbracing continuous learning and diverse perspectives to foster growth.\n"
            "Spirit of Collaboration\nBuilding strong relationships that welcome collective wisdom together.")
    page = ValuesPage("https://www.kidsability.ca/about-us/who-we-are/strategic-plan", text)
    data = {"has_values": True, "source_url": page.url, "values": [
        "Embracing continuous learning and diverse perspectives to foster growth",
        "Building strong relationships that welcome collective wisdom together"]}
    out = finalize_extraction(data, [page])
    assert out.items == ["Culture of Curiosity", "Spirit of Collaboration"]
    assert out.definitions[0].startswith("Embracing continuous learning")


def test_principle_sentences_are_not_relabelled():
    page = ValuesPage("https://impacttransform.org/about/",
                      "What We Stand For\nThe Principles that Guide Our Work.\n"
                      "Natural resources should benefit local communities and all genders equally.\n"
                      "Local communities know their contexts best and must lead the way.")
    data = {"has_values": True, "kind": "principles", "values": [
        "Natural resources should benefit local communities and all genders equally.",
        "Local communities know their contexts best and must lead the way."]}
    out = finalize_extraction(data, [page])
    assert out.items[1] == "Local communities know their contexts best and must lead the way"


def test_search_text_without_names_is_refetched_directly():
    url = "https://www.kidsability.ca/about-us/who-we-are/strategic-plan"
    descs = ["Embracing continuous learning and diverse perspectives to foster growth.",
             "Building strong relationships that welcome collective wisdom together."]
    searched = ValuesPage(url, "Our Values\n" + "\n".join(descs))
    direct = ValuesPage(url, "Our Values\nCulture of Curiosity\n" + descs[0] + "\nSpirit of Collaboration\n" + descs[1])

    def model(prompt, system):
        if "Culture of Curiosity" in prompt:
            return json.dumps({"has_values": True, "source_url": url, "values": [
                {"label": "Culture of Curiosity", "definition": descs[0]},
                {"label": "Spirit of Collaboration", "definition": descs[1]}]})
        return json.dumps({"has_values": True, "source_url": url, "values": descs})

    out = extract_published_values("KidsAbility", "https://www.kidsability.ca",
                                   fetch_pages=lambda q, h: [searched],
                                   fetch_direct=lambda u: direct if u == url else None, complete=model)
    assert out.items == ["Culture of Curiosity", "Spirit of Collaboration"]


def test_article_slug_does_not_rank_as_values_page():
    pages = [ValuesPage("https://taf.ca/five-principles-unlocking-potential-ontarios-green-bank/",
                        "Key Principles for Success\nX"),
             ValuesPage("https://taf.ca/about-us/", "Our Values\nX")]
    assert candidate_pages(pages, {"taf.ca"})[0].url == "https://taf.ca/about-us/"


def test_second_pass_refetches_search_pages_that_lost_a_list():
    url = "https://cwra.org/about/cwra-national-documents"
    # Long enough to skip the first-pass short-page refetch, but missing the list.
    searched = ValuesPage(url, "CWRA’s Values\nWater is essential for life and we believe in open decisions. "
                          + "Our members manage water across Canada. " * 15)
    assert len(searched.text) >= SHORT_PAGE_CHARS
    full = ValuesPage(url, searched.text + "\nOur Values\nStewardship – We are stewards.\n"
                      "Inclusivity – We honour diverse voices.\nConnection – We build bridges.")
    prompts = []

    def model(prompt, system):
        prompts.append(prompt)
        if "Stewardship" in prompt:
            return json.dumps({"has_values": True, "source_url": url,
                               "values": ["Stewardship", "Inclusivity", "Connection"]})
        return json.dumps({"has_values": True, "source_url": url, "values": ["Water is essential for life"]})

    out = extract_published_values("CWRA", "https://cwra.org", fetch_pages=lambda q, h: [searched],
                                   fetch_direct=lambda u: full if u == url else None, complete=model)
    assert out.items == ["Stewardship", "Inclusivity", "Connection"]
    assert "Stewardship" not in prompts[0]  # first pass saw only the search text
    assert any("Stewardship" in p for p in prompts[1:])  # second pass refetched the page


def test_values_in_prose_without_heading_are_rejected():
    page = ValuesPage("https://www.lea.ca/About-LEA/What-Makes-Us-Different",
                      "We value our freedom, our employees, and our strong relationships. "
                      "Our freedom is one of our founding principles.")
    data = {"has_values": True, "values": ["our freedom", "our employees", "our strong relationships"]}
    assert finalize_extraction(data, [page]).status == "absent"


def test_values_sentence_under_values_heading_is_kept():
    page = ValuesPage("https://www.batiment7.org/en/mission-values/",
                      "Values\nThe project channels values of social justice, autonomy, respect and democracy.")
    data = {"has_values": True, "values": ["social justice", "autonomy", "respect", "democracy"]}
    assert finalize_extraction(data, [page]).items == ["social justice", "autonomy", "respect", "democracy"]


def test_word_values_inside_a_sentence_is_not_a_heading():
    page = ValuesPage("https://www.lea.ca/About-LEA/What-Makes-Us-Different",
                      "We held true to our founding principles thanks to our leadership, approach, values, and goals.\n"
                      "We value our freedom, our employees, and our strong relationships.")
    data = {"has_values": True, "values": ["our freedom", "our employees", "our strong relationships"]}
    assert finalize_extraction(data, [page]).status == "absent"


@pytest.mark.parametrize("text, items", [
    ("**Equity, Responsibility, Respect, and Integrity** are now the values that guide our decision-making processes.",
     ["Equity", "Responsibility", "Respect", "Integrity"]),
    ("We work every day for families. Our core values are honesty, care and courage.",
     ["honesty", "care", "courage"]),
    ("Depuis 1985, nos valeurs sont l’entraide, le respect et la solidarité.",
     ["l’entraide", "le respect", "la solidarité"]),
])
def test_explicit_values_sentence_counts(text, items):
    page = ValuesPage("https://canadianmidwives.org/about-cam/", "CAM’s 5 Year Plan\n" + text)
    out = finalize_extraction({"has_values": True, "values": items}, [page])
    assert out.status == "extracted" and out.items == items


def test_mentioning_values_among_other_things_does_not_count():
    page = ValuesPage("https://x.org/about", "Thanks to our leadership, approach, values, and goals we grew. "
                      "We value honesty, care and courage.")
    out = finalize_extraction({"has_values": True, "values": ["honesty", "care", "courage"]}, [page])
    assert out.status == "absent"


def test_list_after_an_intro_line_counts():
    page = ValuesPage("http://www.dhyanacleaning.com/company-vision.html",
                      "With this vision in mind, we approach house cleaning with the following as guide:\n"
                      "We clean with humility\nWe clean with integrity\nWe clean with mastery")
    out = finalize_extraction({"has_values": True, "values": ["humility", "integrity", "mastery"]}, [page])
    assert out.items == ["humility", "integrity", "mastery"]


def test_annual_report_ranks_below_strategic_plan():
    pages = [ValuesPage("https://cusointernational.org/cuso-publications/annual-report-2021-22", "Our values\nX"),
             ValuesPage("https://cusointernational.org/strategic-plan-2023", "What We Believe In\nX")]
    assert candidate_pages(pages, {"cusointernational.org"})[0].url.endswith("strategic-plan-2023")


def test_values_sentence_in_agm_news_post_does_not_count():
    page = ValuesPage("https://www.mumaq.com/assemblee-generale-annuelle-2022",
                      "**Une résilience à toute épreuve**\nAudace, courage et résilience, telles sont les valeurs "
                      "que le MUMAQ a fièrement portées au cours des derniers mois.")
    out = finalize_extraction({"has_values": True, "values": ["Audace", "courage", "résilience"]}, [page])
    assert out.status == "absent"


def test_subunit_vision_and_mandate_pages_are_skipped():
    pages = [
        ValuesPage("https://www.kidsability.ca/kidsability-school/vision/", "Our Values | A | B"),
        ValuesPage("https://www.kidsability.ca/kidsability-school/mandate", "Our Values | A | B"),
        ValuesPage("https://www.kidsability.ca/vision/", "Our Values | A | B"),
    ]
    assert [p.url for p in candidate_pages(pages, {"kidsability.ca"})] == [
        "https://www.kidsability.ca/vision/",
    ]


def test_committee_page_is_a_subunit():
    pages = [ValuesPage("https://www.ltqhm.org/comites/comite-itinerance", "Valeurs:\nSolidarité\nTransparence")]
    assert candidate_pages(pages, {"ltqhm.org"}) == []


# ── review flags ───────────────────────────────────────────────────────────


def test_clear_titled_list_has_no_review_flags():
    out = finalize_extraction({"has_values": True, "source_url": PAGES[530]["url"],
                               "values": GOLD[530]["values_raw"]}, _pages(530))
    assert out.status == "extracted" and out.flags == []


def test_review_flags_for_uncertain_cases():
    from utils.org_values import FLAG_FROM_SENTENCE, FLAG_PHRASE_ITEMS, FLAG_REJECTED

    cam = ValuesPage("https://canadianmidwives.org/about-cam/",
                     "**Equity, Responsibility, Respect, and Integrity** are now the values that guide our decisions.")
    out = finalize_extraction({"has_values": True, "values": ["Equity", "Responsibility", "Respect", "Integrity"]}, [cam])
    assert FLAG_FROM_SENTENCE in out.flags and "Equity" in out.evidence

    dhyana = ValuesPage("http://www.dhyanacleaning.com/company-vision.html",
                        "We approach house cleaning with the following as guide:\n"
                        "We clean with humility\nWe clean with integrity\nWe clean with mastery")
    out = finalize_extraction({"has_values": True, "values": ["humility", "integrity", "mastery"]}, [dhyana])
    assert FLAG_PHRASE_ITEMS in out.flags

    lea = ValuesPage("https://www.lea.ca/x", "We value our freedom, our employees, and our strong relationships.")
    out = finalize_extraction({"has_values": True, "values": ["our freedom", "our employees"]}, [lea])
    assert out.status == "absent" and out.flags == [FLAG_REJECTED]


def test_values_heading_without_kept_list_is_flagged():
    from utils.org_values import FLAG_HEADING_NO_LIST

    page = ValuesPage("https://www.bachchildrenschorus.ca/services-1-1", "Strategic Plan\nVALUES\nMENTORSHIP\nGROWTH")
    out = finalize_extraction({"has_values": False, "values": []}, [page])
    assert out.status == "absent" and out.flags == [FLAG_HEADING_NO_LIST]
    assert "VALUES" in out.evidence


# ── review fixes: unsafe fetches, nothing fetched ─────────────────────────


def _mock_client(monkeypatch, routes):
    """Route requests to *routes*; returns the list of URLs the handler received."""
    import httpx

    seen: list[str] = []

    def handler(request):
        seen.append(str(request.url))
        status, headers, body = routes[str(request.url)]
        return httpx.Response(status, headers=headers, content=body)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setenv("ORG_VALUES_ALLOW_FETCH_IN_TESTS", "1")
    return seen


def test_direct_fetch_blocks_private_and_metadata_targets(monkeypatch):
    import utils.org_values as ov

    seen = _mock_client(monkeypatch, {})
    for url in ("http://127.0.0.1/about", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd"):
        assert ov.http_page_fetcher(url) is None
    assert seen == []  # blocked before any request went out


def test_direct_fetch_rechecks_every_redirect(monkeypatch):
    import utils.org_values as ov

    monkeypatch.setattr(ov, "_safe_public_url", lambda u: "169.254" not in u)
    seen = _mock_client(monkeypatch, {
        "https://org.example/": (302, {"location": "http://169.254.169.254/"}, b""),
        "https://ok.example/": (301, {"location": "/about"}, b""),
        "https://ok.example/about": (200, {"content-type": "text/html"}, b"<h2>Our values</h2><p>Respect</p>"),
    })
    assert ov.http_page_fetcher("https://org.example/") is None
    page = ov.http_page_fetcher("https://ok.example/")
    assert page.url == "https://ok.example/about" and "Respect" in page.text
    assert not any("169.254" in u for u in seen)  # the unsafe redirect target was never requested
    assert "https://ok.example/about" in seen  # the safe redirect was followed


def test_direct_fetch_caps_body_size(monkeypatch):
    import utils.org_values as ov

    monkeypatch.setattr(ov, "_safe_public_url", lambda u: True)
    monkeypatch.setattr(ov, "MAX_DIRECT_BYTES", 100)
    _mock_client(monkeypatch, {"https://big.example/": (200, {"content-type": "text/html"}, b"x" * 500)})
    assert ov.http_page_fetcher("https://big.example/") is None


def test_nothing_fetched_is_an_error_not_absent():
    out = extract_published_values("Org", "https://org.example", pages=[], fetch_direct=lambda u: None,
                                   complete=lambda prompt: "{}")
    assert out.status == "error" and out.reason == "no_employer_pages"


def test_direct_fetch_discards_a_body_that_outlasts_the_deadline(monkeypatch):
    import utils.org_values as ov

    monkeypatch.setattr(ov, "_safe_public_url", lambda u: True)
    _mock_client(monkeypatch, {"https://slow.example/": (200, {"content-type": "text/html"}, b"<p>Our values</p>")})
    clock = {"now": 0.0}

    def monotonic():
        clock["now"] += 20.0  # each check sees time pass; the body read crosses 30 s
        return clock["now"]

    monkeypatch.setattr(ov.time, "monotonic", monotonic)
    assert ov.http_page_fetcher("https://slow.example/") is None
    monkeypatch.setattr(ov.time, "monotonic", lambda: 0.0)  # control: finishes in time
    assert "Our values" in ov.http_page_fetcher("https://slow.example/").text


# ── The mission in the site's other language ────────────────────────────────


def _html(lang, body, alternate=None):
    link = f'<link rel="alternate" hreflang="{alternate[0]}" href="{alternate[1]}">' if alternate else ""
    return f'<html lang="{lang}"><head>{link}</head><body>{body}</body></html>'


_EN_ABOUT = _html("en", "<h2>Our Mission</h2><p>To plant trees in every neighbourhood of the city.</p>",
                  ("fr", "https://x.org/fr/a-propos"))
_FR_ABOUT = _html("fr", "<h2>Notre mission</h2><p>Planter des arbres dans chaque quartier de la ville.</p>",
                  ("en", "https://x.org/about"))


def _site(pages):
    from utils.org_values import html_to_page

    return lambda url: html_to_page(url, pages[url]) if url in pages else None


def _statement_model(prompt, system):
    if "Notre mission" in prompt:
        statement = {"kind": "mission", "heading": "Notre mission",
                     "text": "Planter des arbres dans chaque quartier de la ville."}
    else:
        statement = {"kind": "mission", "heading": "Our Mission",
                     "text": "To plant trees in every neighbourhood of the city."}
    return json.dumps({"has_values": False, "values": [], "statements": [statement]})


def _with_en_mission():
    from utils.org_values import ValuesExtraction

    return ValuesExtraction("absent", statements=[{
        "kind": "mission", "heading": "Our Mission", "url": "https://x.org/about",
        "text": "To plant trees in every neighbourhood of the city."}])


def test_the_mission_is_also_read_from_the_linked_french_page():
    from utils.org_values import add_other_language_mission

    result = _with_en_mission()
    add_other_language_mission(
        "X", result, complete=_statement_model,
        fetch_direct=_site({"https://x.org/about": _EN_ABOUT, "https://x.org/fr/a-propos": _FR_ABOUT}))

    assert [(s["lang"], s["text"]) for s in result.statements] == [
        ("en", "To plant trees in every neighbourhood of the city."),
        ("fr", "Planter des arbres dans chaque quartier de la ville."),
    ]
    assert result.statements[1]["url"] == "https://x.org/fr/a-propos"


def test_a_french_text_not_on_the_linked_page_is_not_kept():
    from utils.org_values import add_other_language_mission

    def invents(prompt, system):
        return json.dumps({"has_values": False, "values": [], "statements": [
            {"kind": "mission", "heading": "Notre mission", "text": "Verdir la ville pour tous."}]})

    result = _with_en_mission()
    add_other_language_mission(
        "X", result, complete=invents,
        fetch_direct=_site({"https://x.org/about": _EN_ABOUT, "https://x.org/fr/a-propos": _FR_ABOUT}))

    assert [s["lang"] for s in result.statements] == ["en"]


def test_no_language_link_means_one_language():
    from utils.org_values import add_other_language_mission

    calls = []
    result = _with_en_mission()
    add_other_language_mission(
        "X", result, complete=lambda p, s: calls.append(p) or "{}",
        fetch_direct=_site({"https://x.org/about": _html(
            "en", "<h2>Our Mission</h2><p>To plant trees in every neighbourhood of the city.</p>")}))

    assert [s["lang"] for s in result.statements] == ["en"]
    assert calls == []  # no model call without another-language page


def test_a_language_link_to_another_site_is_not_followed():
    from utils.org_values import add_other_language_mission

    fetched = []
    pages = {"https://x.org/about": _html(
        "en", "<h2>Our Mission</h2><p>To plant trees in every neighbourhood of the city.</p>",
        ("fr", "https://translate.example.com/x.org/about"))}

    def fetch(url):
        fetched.append(url)
        return _site(pages)(url)

    result = _with_en_mission()
    add_other_language_mission("X", result, complete=_statement_model, fetch_direct=fetch)

    assert fetched == ["https://x.org/about"]
    assert [s["lang"] for s in result.statements] == ["en"]


def test_no_mission_statement_means_no_fetch():
    from utils.org_values import ValuesExtraction, add_other_language_mission

    fetched = []
    result = ValuesExtraction("absent", statements=[{
        "kind": "vision", "heading": "Vision", "url": "https://x.org", "text": "A greener city."}])
    add_other_language_mission("X", result, complete=_statement_model,
                               fetch_direct=lambda u: fetched.append(u))

    assert fetched == []
    assert "lang" not in result.statements[0]


def test_a_french_mission_on_an_english_page_is_french():
    from utils.org_values import ValuesExtraction, add_other_language_mission

    text = ("Notre mission est d'offrir aux familles du quartier un milieu de vie "
            "chaleureux et des services adaptés à leurs besoins.")
    result = ValuesExtraction("absent", language="en", statements=[
        {"kind": "mission", "heading": "Mission", "url": "https://x.org/about", "text": text}])
    add_other_language_mission("X", result, complete=_statement_model, fetch_direct=lambda u: None)

    assert result.statements[0]["lang"] == "fr"


def test_discovery_follows_vision_and_mandate_links_only():
    from utils.org_values import _discovery_urls

    home = ValuesPage("https://ccira.example.ca", "Home", links=(
        "https://ccira.example.ca/vision/",
        "https://ccira.example.ca/notre-mandat/",
        "https://ccira.example.ca/divisions/",
        "https://ccira.example.ca/supervision-program/",
        "https://ccira.example.ca/television/",
    ))
    urls = _discovery_urls(home, ["https://ccira.example.ca"], {"ccira.example.ca"})
    assert "https://ccira.example.ca/vision/" in urls
    assert "https://ccira.example.ca/notre-mandat/" in urls
    assert not any(w in u for u in urls for w in ("divisions", "supervision", "television"))


# ── The mission when the values step found none ─────────────────────────────

_CC_MISSION = "To foster a strong working relationship with our Nations and ensure our ecosystems thrive."


def _cc_home(*paths):
    links = "".join(f'<a href="{p}">{p}</a>' for p in paths)
    return f'<html lang="en"><body><h1>CC</h1>{links}</body></html>'


_CC_VISION = _html("en", f"<h2>Our Mission</h2><p>{_CC_MISSION}</p><h2>Our Vision</h2><p>Healthy waters.</p>")


def _cc_model(prompt, system):
    return json.dumps({"has_values": False, "values": [], "statements": [
        {"kind": "mission", "heading": "Our Mission", "text": _CC_MISSION},
        {"kind": "vision", "heading": "Our Vision", "text": "Healthy waters."}]})


def _values_only():
    from utils.org_values import ValuesExtraction

    return ValuesExtraction("extracted", items=["Respect", "Balance"], source_url="https://cc.example.ca/about")


def _recording(pages):
    fetched = []

    def fetch(url):
        fetched.append(url)
        return _site(pages)(url)

    return fetch, fetched


def test_mission_is_read_from_the_vision_page_when_values_had_none():
    from utils.org_values import add_missing_mission

    fetch, fetched = _recording({
        "https://cc.example.ca": _cc_home("/vision/", "/fisheries/"),
        "https://cc.example.ca/vision/": _CC_VISION,
    })
    result = _values_only()
    add_missing_mission("CC", result, "https://cc.example.ca", fetch_direct=fetch, complete=_cc_model)

    assert fetched == ["https://cc.example.ca", "https://cc.example.ca/vision/"]
    assert [(s["kind"], s["text"], s["url"]) for s in result.statements] == [
        ("mission", _CC_MISSION, "https://cc.example.ca/vision/"),
        ("vision", "Healthy waters.", "https://cc.example.ca/vision/"),
    ]
    assert result.items == ["Respect", "Balance"]


def test_mission_page_is_shown_even_when_the_homepage_lists_values():
    from utils.org_values import add_missing_mission

    home = _html("en", "<h1>CC</h1><h2>Our Vision</h2><p>Healthy waters for all.</p>"
                       "<h2>Our Values</h2><p>Respect</p><p>Balance</p>"
                       '<a href="/vision/">Vision</a>')
    seen = []

    def model(prompt, system):
        seen.append(prompt)
        return _cc_model(prompt, system)

    result = _values_only()
    add_missing_mission("CC", result, "https://cc.example.ca", complete=model,
                        fetch_direct=_site({"https://cc.example.ca": home,
                                            "https://cc.example.ca/vision/": _CC_VISION}))

    assert "https://cc.example.ca/vision/" in seen[0]
    assert ("mission", _CC_MISSION) in [(s["kind"], s["text"]) for s in result.statements]


def test_mission_lookup_skipped_when_a_mission_is_known():
    from utils.org_values import add_missing_mission

    fetch, fetched = _recording({})
    result = _with_en_mission()
    add_missing_mission("X", result, "https://x.org", fetch_direct=fetch, complete=_cc_model)
    assert fetched == []


def test_mission_lookup_skipped_when_the_values_step_failed():
    from utils.org_values import ValuesExtraction, add_missing_mission

    fetch, fetched = _recording({})
    add_missing_mission("X", ValuesExtraction("error"), "https://x.org", fetch_direct=fetch, complete=_cc_model)
    assert fetched == []


def test_mission_not_on_the_page_is_not_kept():
    from utils.org_values import add_missing_mission

    def invents(prompt, system):
        return json.dumps({"has_values": False, "values": [], "statements": [
            {"kind": "mission", "heading": "Our Mission", "text": "To protect every river on the coast."}]})

    fetch, _ = _recording({
        "https://cc.example.ca": _cc_home("/vision/"),
        "https://cc.example.ca/vision/": _CC_VISION,
    })
    result = _values_only()
    add_missing_mission("CC", result, "https://cc.example.ca", fetch_direct=fetch, complete=invents)
    assert result.statements == []


def test_mission_lookup_stays_on_the_employers_site_and_caps_fetches():
    from utils.org_values import MAX_MISSION_FETCHES, add_missing_mission

    fetch, fetched = _recording({
        "https://cc.example.ca": _cc_home(
            "https://other.example.com/mission/", "/about/", "/a-propos/", "/vision/", "/mandat/", "/purpose/"),
    })
    add_missing_mission("CC", _values_only(), "https://cc.example.ca", fetch_direct=fetch, complete=_cc_model)

    assert fetched[0] == "https://cc.example.ca"
    assert len(fetched) == 1 + MAX_MISSION_FETCHES
    assert not any("other.example.com" in u for u in fetched)
    # mission/vision/mandate pages before about pages
    assert fetched[1:] == ["https://cc.example.ca/vision/", "https://cc.example.ca/mandat/",
                           "https://cc.example.ca/purpose/"]


# ---------------------------------------------------------------------------
# The employer's own other-language version of a text (not a translation)
# ---------------------------------------------------------------------------

_EFC_EN = ("Environment Funders Canada catalyzes funders to respond to environmental crises "
           "with ambitious and innovative solutions.")
_EFC_FR = ("Environnement Funders Canada incite les bailleurs de fonds à répondre aux crises "
           "environnementales par des solutions ambitieuses et novatrices.")


def _efc_site(alternates=(("fr", "https://environmentfunders.ca/fr/a-propos/"),), fr_text=_EFC_FR):
    from utils.org_values import ValuesPage

    pages = {
        "https://environmentfunders.ca/about/": ValuesPage(
            url="https://environmentfunders.ca/about/", text=f"What We Do\n{_EFC_EN}", lang="en",
            alternates=tuple(alternates)),
        "https://environmentfunders.ca/fr/a-propos/": ValuesPage(
            url="https://environmentfunders.ca/fr/a-propos/", text=f"Ce que nous faisons\n{fr_text}", lang="fr"),
    }
    return pages.get


def test_the_other_language_text_is_copied_from_the_linked_page():
    from utils.org_values import find_other_language_text

    found = find_other_language_text(
        "EFC", _EFC_EN, "https://environmentfunders.ca/about/", "fr",
        fetch_direct=_efc_site(), complete=lambda prompt, system: json.dumps({"text": _EFC_FR}))
    assert found == (_EFC_FR, "https://environmentfunders.ca/fr/a-propos/")


def test_a_translation_the_model_made_itself_is_not_kept():
    from utils.org_values import find_other_language_text

    made_up = "EFC pousse les bailleurs de fonds à agir face aux crises de l'environnement."
    found = find_other_language_text(
        "EFC", _EFC_EN, "https://environmentfunders.ca/about/", "fr",
        fetch_direct=_efc_site(), complete=lambda prompt, system: json.dumps({"text": made_up}))
    assert found is None


def test_no_language_link_means_no_lookup():
    from utils.org_values import find_other_language_text

    def never(prompt, system):
        raise AssertionError("the model should not be asked")

    assert find_other_language_text(
        "EFC", _EFC_EN, "https://environmentfunders.ca/about/", "fr",
        fetch_direct=_efc_site(alternates=()), complete=never) is None


def test_a_description_language_link_to_another_site_is_not_followed():
    from utils.org_values import find_other_language_text

    def never(prompt, system):
        raise AssertionError("the model should not be asked")

    assert find_other_language_text(
        "EFC", _EFC_EN, "https://environmentfunders.ca/about/", "fr",
        fetch_direct=_efc_site(alternates=(("fr", "https://translate.example.com/efc"),)),
        complete=never) is None


def test_we_value_on_its_own_line_heads_a_values_list_but_not_in_a_sentence():
    from utils.org_values import values_windows

    page = "Our Vision\nA healthy planet.\nWe Value\nHands-on learning and teaching\nDiversity in participation"
    assert any("Hands-on learning" in w for w in values_windows(page))
    assert values_windows("At our camp we value our freedom and our staff.") == []


def test_the_heading_terms_come_from_the_shared_list():
    from utils.org_values import (
        MISSION_KINDS,
        STATEMENT_KINDS,
        _statement_kind,
        values_term_kind,
    )

    assert MISSION_KINDS == ("mission", "purpose", "north_star", "mandate")
    assert "vision" in STATEMENT_KINDS and "vision" not in MISSION_KINDS
    assert _statement_kind("Our North Star") == "north_star"
    assert _statement_kind("Mission & Vision") == "vision"
    assert _statement_kind("Notre mandat") == "mandate"
    assert _statement_kind("Raison d’être") == "purpose"
    assert values_term_kind("Core Principles") == "principles"
    assert values_term_kind("Nos valeurs") == "values"
    assert values_term_kind("What We Stand For") == "values"


def test_described_as_is_the_employers_own_term():
    from utils.org_values import described_as

    assert described_as("Our Mission", "mission") is None
    assert described_as("Notre raison d’être", "mission") == "raison d’être"
    assert described_as("Our North Star", "mission") == "north star"
    assert described_as("Our Vision", "mission") is None
    assert described_as("What We Stand For", "values") == "what we stand for"
    assert described_as("Ce qui nous guide", "values") == "ce qui nous guide"
    assert described_as("Our Core Values", "values") is None
    assert described_as("Values we abide by", "values") is None
    assert described_as("Guiding Principles", "values") == "guiding principles"
    assert described_as("Des valeurs qui se vivent au quotidien", "values") is None
    assert described_as("Our Commitments", "values") == "commitments"
    assert described_as(None, "values") is None


def test_a_bold_we_value_heading_with_its_colon_is_a_heading():
    from utils.org_values import values_windows

    assert values_windows("**We Value:**\nHands-on learning\nDiversity in participation")


def test_a_north_star_does_not_stop_the_search_for_a_published_mission():
    from utils.org_values import add_missing_mission

    fetch, fetched = _recording({
        "https://cc.example.ca": _cc_home("/vision/"),
        "https://cc.example.ca/vision/": _CC_VISION,
    })
    result = _values_only()
    result.statements.append({"kind": "north_star", "heading": "Our North Star", "text": "Healthy rivers.",
                              "url": "https://cc.example.ca"})
    add_missing_mission("CC", result, "https://cc.example.ca", fetch_direct=fetch, complete=_cc_model)
    assert "https://cc.example.ca/vision/" in fetched
    assert [s["kind"] for s in result.statements] == ["north_star", "mission", "vision"]


def test_described_as_keeps_the_whole_synonym():
    from utils.org_values import described_as

    assert described_as("Our Core Principles", "values") == "core principles"
    assert described_as("Principles and Beliefs:", "values") == "principles and beliefs"
