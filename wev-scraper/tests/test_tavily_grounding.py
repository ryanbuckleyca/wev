"""Tests for shared Tavily evidence helpers."""

from unittest.mock import MagicMock, patch

from llm.tavily_grounding import (
    entity_require_terms,
    fetch_tavily_context,
    inject_grounding_evidence,
    trim_evidence,
    truncate_keep_ends,
)


def test_prefer_hosts_only_does_not_set_include_domains():
    """prefer_hosts ranks results but must not hard-filter via include_domains."""
    mock_client = MagicMock()
    mock_client.search.return_value = {
        "results": [
            {
                "title": "Other Org",
                "url": "https://other.org/about",
                "content": "Unrelated co-op mission statement",
            },
            {
                "title": "Park People",
                "url": "https://parkpeople.ca/mission",
                "content": "Park People builds healthy parks",
            },
        ]
    }

    with patch("llm.tavily_grounding.is_tavily_available", return_value=True), \
         patch("llm.tavily_grounding._client", return_value=mock_client), \
         patch.dict("os.environ", {"TAVILY_TIMEOUT_SEC": "30"}, clear=False):
        text = fetch_tavily_context(
            "Park People Toronto mission",
            prefer_hosts=["parkpeople.ca"],
            max_chars=10_000,  # larger than fixture; avoid TAVILY_MAX_CHARS dependency
        )

    assert mock_client.search.called
    api_kwargs = mock_client.search.call_args.kwargs
    assert "include_domains" not in api_kwargs
    assert "timeout" in api_kwargs
    assert api_kwargs["timeout"] == 30.0
    # Preferred host ranked ahead of noise
    assert "parkpeople.ca" in text
    assert text.index("parkpeople.ca") < text.index("other.org")


def test_fetch_tavily_retries_on_timeout_then_fails_soft():
    """Hung/failed search retries then returns '' so SSE can continue."""
    mock_client = MagicMock()
    mock_client.search.side_effect = TimeoutError("timed out")

    with patch("llm.tavily_grounding.is_tavily_available", return_value=True), \
         patch("llm.tavily_grounding._client", return_value=mock_client), \
         patch("llm.tavily_grounding.time.sleep") as mock_sleep, \
         patch.dict("os.environ", {"TAVILY_MAX_RETRIES": "2", "TAVILY_TIMEOUT_SEC": "15"}, clear=False):
        text = fetch_tavily_context("Park People mission")

    assert text == ""
    assert mock_client.search.call_count == 3  # 1 + 2 retries
    assert mock_sleep.call_count == 2
    assert mock_client.search.call_args.kwargs.get("timeout") == 15.0


def test_fetch_tavily_succeeds_after_retry():
    mock_client = MagicMock()
    mock_client.search.side_effect = [
        TimeoutError("timed out"),
        {
            "results": [
                {
                    "title": "Park People",
                    "url": "https://parkpeople.ca",
                    "content": "Park People builds healthy parks",
                }
            ]
        },
    ]

    with patch("llm.tavily_grounding.is_tavily_available", return_value=True), \
         patch("llm.tavily_grounding._client", return_value=mock_client), \
         patch("llm.tavily_grounding.time.sleep"), \
         patch.dict("os.environ", {"TAVILY_MAX_RETRIES": "2"}, clear=False):
        text = fetch_tavily_context("Park People", max_chars=10_000)

    assert "Park People builds healthy parks" in text
    assert mock_client.search.call_count == 2


def test_inject_grounding_evidence_marks_search_as_secondary():
    out = inject_grounding_evidence("PROMPT BODY", "snippet about org")
    assert out.startswith("SUPPORTING WEB EVIDENCE")
    assert "Interpretive fields" in out
    assert "SOURCE DESCRIPTION" in out
    assert "snippet about org" in out
    assert out.endswith("PROMPT BODY")


def test_inject_grounding_evidence_skips_blank():
    assert inject_grounding_evidence("PROMPT", "  ") == "PROMPT"
    assert inject_grounding_evidence("PROMPT", "") == "PROMPT"


def test_trim_evidence_respects_budget():
    long = "word " * 500
    trimmed = trim_evidence(long, max_chars=40)
    assert len(trimmed) <= 41  # ellipsis
    assert trimmed.endswith("…")


def test_entity_require_terms_skips_stopwords():
    terms = entity_require_terms("Goparity Canada Inc")
    assert "goparity" in terms
    assert "canada" not in terms
    assert "inc" not in terms


def test_truncate_keep_ends_preserves_tail_json():
    head = "RULES " * 200
    tail = '{"is_sse": true, "sse_rating": "strong_yes"}'
    full = head + "MIDDLE NOISE " * 400 + tail
    out = truncate_keep_ends(full, max_chars=800, head_ratio=0.2)
    assert len(out) <= 800
    assert "RULES" in out
    assert '"sse_rating"' in out
    assert "truncated" in out.lower()


def test_org_assessment_prompt_keeps_description_out_of_interpretive_fields():
    from utils.organization_assessment import _build_assessment_prompt

    prompt = _build_assessment_prompt(
        "Park People",
        "Toronto",
        "ON",
        job_title="Coordinator",
        description="listing should be identity only",
        existing_description="Stored org blurb about parks.",
        listing_notes="listing should be identity only",
    )
    assert "SOURCE DESCRIPTION vs INTERPRETIVE FIELDS" in prompt
    assert "NEVER use SOURCE DESCRIPTION" in prompt
    assert "Stored org blurb about parks." in prompt
    assert "listing should be identity only" in prompt
    assert "not for interpretive fields" in prompt


def test_org_prompt_keeps_entity_after_local_truncate():
    from utils.organization_assessment import _build_assessment_prompt
    from utils.sse_prompts import ORG_TYPE_RULES_RECAP

    prompt = _build_assessment_prompt(
        "Park People",
        "Toronto",
        "ON",
        "Coordinator",
        "park notes",
        known_website="https://parkpeople.ca",
    )
    header = prompt.find("ORGANIZATION DATA:")
    assert header != -1
    assert prompt.find("ORGANIZATION DATA:", header + 1) == -1
    # Entity + JSON schema sit at the end so head+tail truncation keeps both
    # (Ollama default budget and the 8k stress case). Compare the standalone
    # header, not the later "ORGANIZATION DATA" wording in the evaluation line.
    assert header > prompt.find("ALLOWED VALUES")
    assert prompt.rfind('"canonical_name"') > header
    for budget in (8000, 10000):
        truncated = truncate_keep_ends(prompt, max_chars=budget)
        assert len(truncated) <= budget
        assert "Park People" in truncated
        assert "Name the organization uses for itself" in truncated
        assert "parkpeople.ca" in truncated.lower()
        # Governance subtype schema and the rules recap travel together.
        assert '"governance_subtype_code"' in truncated
        assert ORG_TYPE_RULES_RECAP in truncated
        # Leaf codes ride in the recap so they survive mid-prompt taxonomy truncation.
        assert "GOV_1_1_WORKER_COOP" in truncated


def test_org_prompt_keeps_type_recap_with_capped_notes_after_truncate():
    from utils.organization_assessment import _PROMPT_DESC_MAX_CHARS, _build_assessment_prompt
    from utils.sse_prompts import ORG_TYPE_RULES_RECAP

    prompt = _build_assessment_prompt(
        "Park People",
        "Toronto",
        "ON",
        "Coordinator",
        "n" * _PROMPT_DESC_MAX_CHARS,
        known_website="https://parkpeople.ca",
        existing_description="s" * _PROMPT_DESC_MAX_CHARS,
        listing_notes="n" * _PROMPT_DESC_MAX_CHARS,
    )
    for budget in (8000, 10000):
        truncated = truncate_keep_ends(prompt, max_chars=budget)
        assert ORG_TYPE_RULES_RECAP in truncated
        assert '"governance_subtype_code"' in truncated
        assert '"canonical_name"' in truncated
        assert "GOV_4_1_MEMBER_NPO" in truncated


def _search_results(n: int, content_len: int = 100) -> dict:
    return {"results": [
        {"title": f"Page {i}", "url": f"https://site{i}.org/p", "content": ("word " * content_len)[: content_len]}
        for i in range(n)
    ]}


def test_sources_out_lists_each_snippet_the_model_reads_in_order():
    mock_client = MagicMock()
    mock_client.search.return_value = {"results": [
        {"title": "Other", "url": "https://other.org/a", "content": "noise"},
        {"title": "Park People", "url": "https://parkpeople.ca/m", "content": "parks"},
        {"title": "Empty", "url": "https://empty.org", "content": ""},
    ]}
    sources: list[dict] = []
    with patch("llm.tavily_grounding.is_tavily_available", return_value=True), \
         patch("llm.tavily_grounding._client", return_value=mock_client):
        fetch_tavily_context("Park People", prefer_hosts=["parkpeople.ca"],
                             max_chars=10_000, sources_out=sources)

    assert sources == [
        {"url": "https://parkpeople.ca/m", "title": "Park People", "preferred": True},
        {"url": "https://other.org/a", "title": "Other", "preferred": False},
    ]


def test_sources_out_leaves_out_snippets_cut_by_the_length_cap():
    mock_client = MagicMock()
    mock_client.search.return_value = _search_results(5, content_len=100)
    sources: list[dict] = []
    with patch("llm.tavily_grounding.is_tavily_available", return_value=True), \
         patch("llm.tavily_grounding._client", return_value=mock_client):
        text = fetch_tavily_context("q", max_chars=250, sources_out=sources)

    # Each block is ~130 chars, so only the first two start inside 250 chars.
    assert [s["url"] for s in sources] == ["https://site0.org/p", "https://site1.org/p"]
    assert all(s["url"] in text for s in sources)


def _fetch(results, **kwargs):
    """fetch_tavily_context over a mocked client; returns (text, sources, client)."""
    mock_client = MagicMock()
    if isinstance(results, list):
        mock_client.search.side_effect = results
    else:
        mock_client.search.return_value = results
    sources: list[dict] = []
    with patch("llm.tavily_grounding.is_tavily_available", return_value=True), \
         patch("llm.tavily_grounding._client", return_value=mock_client), \
         patch("llm.tavily_grounding.time.sleep"):
        text = fetch_tavily_context("q", max_chars=100_000, sources_out=sources, **kwargs)
    return text, sources, mock_client


def _hit(url, content="words", title="t"):
    return {"title": title, "url": url, "content": content}


def test_a_long_snippet_is_shortened_so_it_cannot_fill_the_evidence():
    long = "word " * 1000
    text, _, _ = _fetch({"results": [
        _hit("https://facebook.com/post", long),
        _hit("https://parkpeople.ca/about", long),
    ]}, prefer_hosts=["parkpeople.ca"])

    own, other = text.split("\n\n")
    # The employer's own page keeps more (it is where a mission is stated).
    assert 1500 < len(own) < 2000
    assert 800 < len(other) < 1000
    assert other.endswith("…")


def test_a_title_that_is_a_whole_post_becomes_one_short_line():
    _, sources, _ = _fetch({"results": [
        _hit("https://facebook.com/post", title="Since 1956,\nIDS has " + "x " * 200),
    ]})

    assert "\n" not in sources[0]["title"]
    assert len(sources[0]["title"]) <= 120


def test_one_site_supplies_at_most_two_results_and_the_employer_four():
    results = {"results": [
        *[_hit(f"https://facebook.com/p{i}") for i in range(4)],
        *[_hit(f"https://parkpeople.ca/p{i}") for i in range(6)],
        _hit("https://211.ca/listing"),
    ]}
    _, sources, _ = _fetch(results, prefer_hosts=["parkpeople.ca"])

    hosts = [s["url"].split("/")[2] for s in sources]
    assert hosts.count("parkpeople.ca") == 4
    assert hosts.count("facebook.com") == 2
    assert hosts.count("211.ca") == 1


def test_tavilys_own_generated_profiles_are_not_sources():
    text, sources, _ = _fetch({"results": [
        _hit("https://tavily.com/knowledge/company/abc", "Company type: Nonprofit"),
        _hit("https://ccira.ca/about", "CCIRA supports Nations"),
    ]})

    assert [s["url"] for s in sources] == ["https://ccira.ca/about"]
    assert "Company type" not in text


def test_without_any_employer_page_it_searches_the_employer_site_once_more():
    open_search = {"results": [_hit("https://facebook.com/ids", "IDS posts")]}
    own_site = {"results": [_hit("https://idsbc.org/about", "Our Mission: we help")]}
    text, sources, client = _fetch([open_search, own_site], prefer_hosts=["idsbc.org"])

    assert client.search.call_count == 2
    assert client.search.call_args_list[1].kwargs["include_domains"] == ["idsbc.org"]
    assert "include_domains" not in client.search.call_args_list[0].kwargs
    # The employer's own page is read first.
    assert [s["url"] for s in sources] == ["https://idsbc.org/about", "https://facebook.com/ids"]
    assert sources[0]["preferred"] is True
    assert text.index("Our Mission") < text.index("IDS posts")


def test_no_second_search_when_the_employer_site_is_already_found():
    _, _, client = _fetch({"results": [
        _hit("https://www.idsbc.org/about"),
        _hit("https://facebook.com/ids"),
    ]}, prefer_hosts=["idsbc.org"])

    assert client.search.call_count == 1


def test_no_second_search_without_a_known_employer_site():
    _, _, client = _fetch({"results": [_hit("https://facebook.com/ids")]})

    assert client.search.call_count == 1


def test_a_failed_employer_site_search_keeps_the_open_search_results():
    open_search = {"results": [_hit("https://facebook.com/ids", "IDS posts")]}
    failures = [TimeoutError("timed out")] * 3
    text, sources, client = _fetch([open_search, *failures], prefer_hosts=["idsbc.org"])

    assert client.search.call_count == 4  # open search + 3 tries within the site
    assert [s["url"] for s in sources] == ["https://facebook.com/ids"]
    assert "IDS posts" in text


def test_a_snippet_with_no_spaces_still_fits_its_cap():
    from llm.tavily_grounding import _shorten

    assert len(_shorten("x" * 1000, 900)) == 900
    assert _shorten("x" * 1000, 900).endswith("…")
    assert len(_shorten("word " * 300, 900)) <= 900
