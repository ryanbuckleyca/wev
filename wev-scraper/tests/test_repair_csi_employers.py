"""Repairing CSI jobs that were given another card's employer (scripts/repair_csi_employers.py)."""

from scripts.repair_csi_employers import compare, named_in_text, url_key

NABORS = {"id": 1, "name": "NABORS", "alternative_names": ["North American Baptist Outreach"]}
SHORESH = {"id": 2, "name": "Shoresh Jewish Environmental Programs", "alternative_names": []}
ORGS = {1: NABORS, 2: SHORESH}


def _job(job_id, url, org_id, description="We are hiring."):
    return {
        "id": job_id,
        "job_title": "Coordinator",
        "listing_url": url,
        "organization_id": org_id,
        "description": description,
    }


def test_url_key_ignores_scheme_www_and_end_slash():
    assert url_key("https://www.socialinnovation.org/jobs/a/") == url_key("http://socialinnovation.org/jobs/a")
    assert url_key("https://socialinnovation.org/jobs/a?ref=x#top") == "socialinnovation.org/jobs/a"


def test_named_in_text_matches_whole_names_and_other_names():
    assert named_in_text(SHORESH, "<p>Join Shoresh Jewish Environmental Programs!</p>")
    assert named_in_text(NABORS, "north american baptist outreach is hiring")
    assert not named_in_text(NABORS, "The neighbours of Toronto")  # 'nabors' not a whole word here
    assert not named_in_text(None, "anything") and not named_in_text(NABORS, None)


def test_compare_sorts_right_relink_and_unlisted():
    jobs = [
        _job("a", "https://socialinnovation.org/jobs/a/", 1),  # card agrees
        _job("b", "https://socialinnovation.org/jobs/b/", 2),  # card names NABORS
        _job("c", "https://socialinnovation.org/jobs/c/", 2, "Shoresh Jewish Environmental Programs seeks..."),
        _job("d", "https://socialinnovation.org/jobs/d/", 2),  # card without "Hosted by"
    ]
    cards = {
        url_key("https://socialinnovation.org/jobs/a"): {"organization": "NABORS"},
        url_key("https://socialinnovation.org/jobs/b"): {"organization": "  NABORS "},
        url_key("https://socialinnovation.org/jobs/d"): {},
    }
    result = compare(jobs, cards, ORGS)
    assert [r["job"]["id"] for r in result["right"]] == ["a"]
    assert [(r["job"]["id"], r["host"]) for r in result["relink"]] == [("b", "NABORS")]
    unlisted = {r["job"]["id"]: r for r in result["unlisted"]}
    assert unlisted["c"]["named"] is True
    assert unlisted["d"].get("no_host") is True


def test_a_job_with_no_stored_employer_is_relinked():
    result = compare([_job("e", "https://socialinnovation.org/jobs/e", None)],
                     {url_key("https://socialinnovation.org/jobs/e"): {"organization": "NABORS"}}, ORGS)
    assert [r["job"]["id"] for r in result["relink"]] == ["e"]
