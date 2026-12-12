"""Tests for utils.normalize.normalize_job_data location handling."""

from utils.normalize import normalize_job_data, normalize_organization


def test_normalize_organization_strips_hiring_count_suffix():
    assert (
        normalize_organization("Grand River Conservation Authority (2 positions)")
        == "Grand River Conservation Authority"
    )
    assert normalize_organization("Org (1 position)") == "Org"
    assert normalize_organization("Org (2 postes)") == "Org"


def test_normalize_organization_strips_apply_link_suffix():
    assert normalize_organization("Clean Energy Canada | Apply") == "Clean Energy Canada"
    assert normalize_organization("veritree | Apply") == "veritree"


def test_normalize_organization_strips_linktree_suffix():
    assert (
        normalize_organization("The Kindness and Smile Zone | Linktree")
        == "The Kindness and Smile Zone"
    )


def _no_geocode(monkeypatch):
    # Force the reuse-existing path so no Geocodio/network call happens.
    monkeypatch.delenv("SHOULD_GEOCODE", raising=False)
    monkeypatch.delenv("SHOULD_RE_GEOCODE", raising=False)


def test_normalize_job_data_collapses_repeated_location_tokens(monkeypatch):
    _no_geocode(monkeypatch)
    result = normalize_job_data(
        {
            "job_title": "Program Manager",
            "organization": "Mabelle Arts",
            "location": "EtobicokeEtobicokeEtobicokeEtobicoke",
            "municipality": "Etobicoke",
            "province": "ON",
        }
    )
    assert result["location"] == "Etobicoke"


def test_normalize_job_data_preserves_clean_location(monkeypatch):
    _no_geocode(monkeypatch)
    result = normalize_job_data(
        {
            "job_title": "Coordinator",
            "organization": "Some Org",
            "location": "Toronto, ON",
            "municipality": "Toronto",
            "province": "ON",
        }
    )
    assert result["location"] == "Toronto, ON"


def test_normalize_job_data_blank_location_stays_none(monkeypatch):
    _no_geocode(monkeypatch)
    result = normalize_job_data(
        {
            "job_title": "Coordinator",
            "organization": "Some Org",
            "location": "   ",
        }
    )
    assert result["location"] is None


def test_normalize_job_data_nests_source_dump_under_extra(monkeypatch):
    """Cover normalize job data nests source dump under extra."""
    _no_geocode(monkeypatch)
    dump = {"job_id": "abc", "via": "LinkedIn", "description": "full body"}
    result = normalize_job_data(
        {
            "job_title": "Coordinator",
            "organization": "Some Org",
            "location": "Toronto, ON",
            "municipality": "Toronto",
            "province": "ON",
            "listing_url": "https://example.com/jobs/1",
            "description": "full body",
            "source_dump": dump,
        }
    )
    assert result["extra"] == {"source_dump": dump}


def test_normalize_job_data_omits_non_dict_source_dump(monkeypatch):
    """Cover normalize job data omits non dict source dump."""
    _no_geocode(monkeypatch)
    result = normalize_job_data(
        {
            "job_title": "Coordinator",
            "organization": "Some Org",
            "location": "Toronto, ON",
            "municipality": "Toronto",
            "province": "ON",
            "source_dump": "not-a-dict",
        }
    )
    assert "extra" not in result


def test_normalize_job_data_uses_dict_extra_when_source_dump_invalid(monkeypatch):
    """Dict ``extra`` is kept when ``source_dump`` is not a dict."""
    _no_geocode(monkeypatch)
    extra = {"note": "prebuilt"}
    result = normalize_job_data(
        {
            "job_title": "Coordinator",
            "organization": "Some Org",
            "location": "Toronto, ON",
            "municipality": "Toronto",
            "province": "ON",
            "source_dump": "not-a-dict",
            "extra": extra,
        }
    )
    assert result["extra"] == extra


def test_normalize_job_data_source_dump_dict_wins_over_extra(monkeypatch):
    """Dict ``source_dump`` takes precedence when both keys are dicts."""
    _no_geocode(monkeypatch)
    dump = {"job_id": "from-dump"}
    result = normalize_job_data(
        {
            "job_title": "Coordinator",
            "organization": "Some Org",
            "location": "Toronto, ON",
            "municipality": "Toronto",
            "province": "ON",
            "source_dump": dump,
            "extra": {"note": "should-lose"},
        }
    )
    assert result["extra"] == {"source_dump": dump}


def test_normalize_job_data_returns_none_for_us_only_location(monkeypatch):
    _no_geocode(monkeypatch)
    result = normalize_job_data(
        {
            "job_title": "Installer",
            "organization": "US Co",
            "location": "Boston, Massachusetts, United States",
            "listing_url": "https://example.com/us-job",
        }
    )
    assert result is None


def test_normalize_job_data_keeps_canada_us_hybrid_remote(monkeypatch):
    _no_geocode(monkeypatch)
    result = normalize_job_data(
        {
            "job_title": "Account Executive",
            "organization": "Recycle Coach",
            "location": "Remote | Western USA or Western Canada strongly preferred",
            "listing_url": "https://example.com/hybrid",
        }
    )
    assert result is not None
    assert "Canada" in result["location"]


def test_normalize_job_data_reads_work_type_from_posting_text(monkeypatch):
    _no_geocode(monkeypatch)
    base = {
        "job_title": "Community Support Worker",
        "organization": "NABORS",
        "location": "192 Spadina Ave, Toronto, ON",
        "listing_url": "https://example.com/nabors",
    }
    hybrid = normalize_job_data({**base, "description": "This will be a hybrid support position."})
    assert hybrid["work_type"] == "hybrid" and hybrid["is_remote"] is False
    remote = normalize_job_data({**base, "description": "This position is fully remote."})
    assert remote["work_type"] == "remote" and remote["is_remote"] is True
    office = normalize_job_data({**base, "description": "Weekly programs at our Toronto centre."})
    assert office["work_type"] == "office"


def test_normalize_job_data_keeps_a_given_work_type(monkeypatch):
    _no_geocode(monkeypatch)
    result = normalize_job_data({
        "job_title": "Analyst",
        "organization": "Org",
        "location": "Toronto, ON",
        "listing_url": "https://example.com/a",
        "work_type": "office",
        "description": "This position is fully remote.",
    })
    assert result["work_type"] == "office"
