
from utils.url import (
    add_url_dedup_variants,
    get_listing_url_variant,
    listings_base_for_log,
    normalize_listing_url,
    short_listing_url_for_log,
)


def test_normalize_listing_url():
    assert normalize_listing_url(" http://test.com/ ") == "http://test.com"
    assert normalize_listing_url("http://test.com///") == "http://test.com"
    assert normalize_listing_url(None) == ""
    assert normalize_listing_url("") == ""


def test_listings_base_for_log():
    assert (
        listings_base_for_log("https://macommunaute.ca/emplois/?page=3")
        == "https://macommunaute.ca/emplois"
    )
    assert (
        listings_base_for_log("https://www.idealist.org/en/nonprofit-job")
        == "https://www.idealist.org/en/nonprofit-job"
    )
    assert (
        listings_base_for_log("https://ecoworks.eco.ca/jobs")
        == "https://ecoworks.eco.ca/jobs"
    )
    assert listings_base_for_log("") == "unknown site"
    assert listings_base_for_log(None) == "unknown site"


def test_short_listing_url_for_log():
    assert (
        short_listing_url_for_log(
            "https://macommunaute.ca/emplois/intervenant-e-psychosocial-e-contrat-1345263/"
        )
        == "/intervenant-e-psychosocial-e-contrat-1345263/"
    )
    assert (
        short_listing_url_for_log(
            "https://macommunaute.ca/emplois/animateur%c2%b7trice-communautaire-1346461/"
        )
        == "/animateur%c2%b7trice-communautaire-1346461/"
    )
    assert (
        short_listing_url_for_log(
            "https://www.idealist.org/en/nonprofit-job/"
            "c27b5defa6854a8fa5d6bfc7f0ad91e3-community-organizer-acorn-canada-brampton"
        )
        == "/c27b5defa6854a8fa5d6bfc7f0ad91e3-community-organizer-acorn-canada-brampton"
    )
    assert short_listing_url_for_log("/relative/path") == "/path"
    assert short_listing_url_for_log("") == "/"
    assert short_listing_url_for_log(None) == "/"
    # urlparse raises ValueError on bad IPv6 brackets; keep logging non-fatal.
    assert short_listing_url_for_log("http://[") == "/["
    assert short_listing_url_for_log("http://[/jobs/abc-123/") == "/abc-123/"

def test_add_url_dedup_variants():
    urls = set()
    add_url_dedup_variants("http://test.com", urls)
    assert "http://test.com" in urls
    assert "http://test.com/" in urls
    
    add_url_dedup_variants(None, urls)
    assert len(urls) == 2

def test_get_listing_url_variant():
    assert get_listing_url_variant("http://test.com") == "http://test.com/"
    assert get_listing_url_variant("http://test.com/") == "http://test.com"
    assert get_listing_url_variant("  ") == ""
    assert get_listing_url_variant(None) == ""
