"""Tests for near-duplicate job detection."""

from utils.job_near_dupes import (
    cluster_near_duplicate_jobs,
    is_confident_duplicate_pair,
    is_near_duplicate_pair,
    is_other_office_pair,
    job_quality_score,
    normalize_job_title_tokens,
    title_jaccard,
    titles_same_role,
)


def test_baby_ghosts_titles_match_after_normalize():
    a = "Volunteer Board Director"
    b = "Board of Directors (volunteer)"
    assert normalize_job_title_tokens(a) == {"volunteer", "board", "director"}
    assert normalize_job_title_tokens(b) == {"volunteer", "board", "director"}
    assert title_jaccard(a, b) == 1.0


def test_distinct_board_roles_do_not_match_on_title_alone():
    assert title_jaccard("Board Treasurer", "Board Secretary") < 0.7
    assert not titles_same_role("Board Treasurer", "Board Secretary")


def test_campaign_sibling_roles_are_not_near_dupes():
    """Shared program prefix must not glue distinct Lead roles together."""
    left = {
        "job_title": "Face Off Against Hunger Fundraising Lead",
        "listing_url": "https://a.example/1",
        "date_posted": "2026-08-01",
        "description": "x" * 100,
    }
    right = {
        "job_title": "Face Off Against Hunger Volunteer Lead",
        "listing_url": "https://b.example/2",
        "date_posted": "2026-08-02",
        "description": "y" * 100,
    }
    assert not is_near_duplicate_pair(left, right)


def test_instructor_specialties_are_not_near_dupes():
    left = {
        "job_title": "Specialized Program Instructor, RCC – Drama (Burlington Student Theatre)",
        "listing_url": "https://a.example/1",
        "date_posted": "2026-08-01",
        "description": "x" * 100,
    }
    right = {
        "job_title": "Specialized Program Instructor, RCC – Dance & Choreography (Burlington Student Theatre)",
        "listing_url": "https://b.example/2",
        "date_posted": "2026-08-02",
        "description": "y" * 100,
    }
    assert not is_near_duplicate_pair(left, right)


def test_coordinator_new_suffix_matches():
    assert titles_same_role("Environmental Coordinator", "Environmental CoordinatorNew")
    left = {
        "job_title": "Environmental CoordinatorNew",
        "listing_url": "https://a.example/1",
        "date_posted": "2026-08-01",
        "description": "x" * 100,
    }
    right = {
        "job_title": "Environmental Coordinator",
        "listing_url": "https://b.example/2",
        "date_posted": "2026-08-02",
        "description": "y" * 100,
    }
    assert is_near_duplicate_pair(left, right)


def test_near_dupe_pair_baby_ghosts():
    left = {
        "job_title": "Volunteer Board Director",
        "listing_url": "https://workinculture.ca/jobs/a",
        "date_posted": "2026-08-29",
        "description": "x" * 100,
    }
    right = {
        "job_title": "Board of Directors (volunteer)",
        "listing_url": "https://www.charityvillage.com/job/b",
        "date_posted": "2026-08-31",
        "description": "y" * 100,  # dissimilar body — still a dupe via title
    }
    assert is_near_duplicate_pair(left, right)


def test_same_url_not_near_dupe():
    job = {
        "job_title": "Coordinator",
        "listing_url": "https://example.com/job/1",
        "date_posted": "2026-08-01",
        "description": "x" * 100,
    }
    assert not is_near_duplicate_pair(job, dict(job))


def test_different_orgs_not_clustered_together():
    jobs = [
        {
            "id": "1",
            "organization_id": 1,
            "organization": "Acme",
            "job_title": "Volunteer Board Director",
            "listing_url": "https://a.example/1",
            "date_posted": "2026-08-29",
            "description": "x" * 100,
            "scraped_at": "2026-08-29T00:00:00Z",
        },
        {
            "id": "2",
            "organization_id": 2,
            "organization": "Other",
            "job_title": "Board of Directors (volunteer)",
            "listing_url": "https://b.example/2",
            "date_posted": "2026-08-31",
            "description": "y" * 100,
            "scraped_at": "2026-08-31T00:00:00Z",
        },
    ]
    assert cluster_near_duplicate_jobs(jobs) == []


def test_multi_office_same_body_still_matches():
    body = ("Company Description. " + ("tailings management Canada " * 20)).strip()
    left = {
        "job_title": "Geotechnical Engineer",
        "listing_url": "https://ecoworks.eco.ca/jobs/568244523",
        "date_posted": "2026-07-30",
        "municipality": "Markham",
        "location": "Markham, Ontario, Canada",
        "description": body,
    }
    right = {
        "job_title": "Geotechnical Engineer",
        "listing_url": "https://ecoworks.eco.ca/jobs/568244522",
        "date_posted": "2026-07-30",
        "municipality": "Mississauga",
        "location": "Mississauga, Ontario, Canada",
        "description": body,
    }
    assert is_near_duplicate_pair(left, right)


def test_same_title_different_city_and_body_does_not_match():
    left = {
        "job_title": "Geotechnical Engineer",
        "listing_url": "https://ecoworks.eco.ca/jobs/568244523",
        "date_posted": "2026-07-30",
        "municipality": "Markham",
        "location": "Markham, Ontario, Canada",
        "description": ("tailings design regulatory compliance " * 30),
    }
    right = {
        "job_title": "Geotechnical Engineer",
        "listing_url": "https://ecoworks.eco.ca/jobs/465393803",
        "date_posted": "2026-08-17",
        "municipality": None,
        "location": "Quinte West, Ontario, Canada",
        "description": ("rock mechanics underground mining investigations " * 30),
    }
    assert not is_near_duplicate_pair(left, right)


def test_aecom_style_cluster_splits_third_role():
    body = ("Company Description. " + ("tailings management Canada " * 20)).strip()
    other = ("rock mechanics underground " * 40).strip()
    jobs = [
        {
            "id": "1",
            "organization_id": 1314,
            "organization": "AECOM",
            "job_title": "Geotechnical Engineer",
            "listing_url": "https://ecoworks.eco.ca/jobs/a",
            "date_posted": "2026-07-30",
            "municipality": "Markham",
            "location": "Markham, Ontario, Canada",
            "description": body,
            "scraped_at": "2026-08-02T00:00:00Z",
            "values": ["a"],
            "summary": "s",
        },
        {
            "id": "2",
            "organization_id": 1314,
            "organization": "AECOM",
            "job_title": "Geotechnical Engineer",
            "listing_url": "https://ecoworks.eco.ca/jobs/b",
            "date_posted": "2026-07-30",
            "municipality": "Mississauga",
            "location": "Mississauga, Ontario, Canada",
            "description": body,
            "scraped_at": "2026-08-02T00:00:00Z",
        },
        {
            "id": "3",
            "organization_id": 1314,
            "organization": "AECOM",
            "job_title": "Geotechnical Engineer",
            "listing_url": "https://ecoworks.eco.ca/jobs/c",
            "date_posted": "2026-08-17",
            "location": "Quinte West, Ontario, Canada",
            "description": other,
            "scraped_at": "2026-08-19T00:00:00Z",
        },
    ]
    clusters = cluster_near_duplicate_jobs(jobs)
    assert len(clusters) == 1
    assert {j["id"] for j in clusters[0].jobs} == {"1", "2"}


def test_cluster_same_org():
    jobs = [
        {
            "id": "1",
            "organization_id": 1751,
            "organization": "Baby Ghosts",
            "job_title": "Volunteer Board Director",
            "listing_url": "https://workinculture.ca/jobs/a",
            "date_posted": "2026-08-29",
            "description": "x" * 100,
            "values": ["a"],
            "summary": "s",
            "scraped_at": "2026-08-29T00:00:00Z",
        },
        {
            "id": "2",
            "organization_id": 1751,
            "organization": "Baby Ghosts",
            "job_title": "Board of Directors (volunteer)",
            "listing_url": "https://www.charityvillage.com/job/b",
            "date_posted": "2026-08-31",
            "description": "y" * 100,
            "scraped_at": "2026-08-31T00:00:00Z",
        },
    ]
    clusters = cluster_near_duplicate_jobs(jobs)
    assert len(clusters) == 1
    assert len(clusters[0].jobs) == 2
    assert clusters[0].jobs[0]["id"] == "1"


def test_confident_dupe_requires_near_identical_body():
    """Title-only near-dupes stay review-only; auto-skip needs shared body."""
    left = {
        "job_title": "Project Manager - Renewable Energy",
        "listing_url": "https://ecoworks.eco.ca/jobs/111-project-manager",
        "date_posted": "2026-07-30",
        "municipality": "Oshawa",
        "description": "x" * 100,
    }
    right = {
        "job_title": "Project Manager - Renewable Energy",
        "listing_url": "https://ecoworks.eco.ca/jobs/222-project-manager",
        "date_posted": "2026-07-30",
        "municipality": "Oshawa",
        "description": "y" * 100,
    }
    assert is_near_duplicate_pair(left, right)
    assert not is_confident_duplicate_pair(left, right)


def test_confident_dupe_rejects_same_body_different_city():
    """Cover confident dupe rejects same body different city."""
    body = ("Community support worker duties include case management " * 25).strip()
    left = {
        "job_title": "Community Support Worker",
        "listing_url": "https://indeed.com/viewjob?jk=aaa",
        "date_posted": "2026-11-01",
        "municipality": "Toronto",
        "description": body,
    }
    right = {
        "job_title": "Community Support Worker",
        "listing_url": "https://ca.linkedin.com/jobs/view/111",
        "date_posted": "2026-11-01",
        "municipality": "Ottawa",
        "description": body,
    }
    assert not is_confident_duplicate_pair(left, right)


def _moderate_cross_source_bodies() -> tuple[str, str]:
    """Shared-prefix rewrite that lands in the 0.70–0.89 confident band."""
    paras = [
        "Our Toronto clinic provides community mental health services to adults.",
        "The Registered Social Worker completes assessments and develops care plans.",
        "You will collaborate with nurses, physicians, and peer support workers.",
        "Caseload includes clients with complex needs across the downtown catchment.",
        "Documentation must meet college standards and program quality frameworks.",
        "This is a permanent full-time role with evening clinic coverage twice monthly.",
        "Candidates require registration with the Ontario College of Social Workers.",
        "We offer supervision, professional development funds, and extended benefits.",
    ]
    body = " ".join(paras * 3)
    cut = int(len(body) * 0.80)
    rewritten = body[:cut] + (
        " Evening shifts rotate among the clinical team each month. "
        "Applicants need active OCSWSSW membership and two years experience. "
        "Compensation includes benefits, supervision, and a learning stipend."
    )
    return body, rewritten


def test_confident_dupe_cross_source_same_city_moderate_similarity():
    """Indeed vs Google rewrite of the same Toronto opening (~0.70–0.89 body)."""
    from utils.job_near_dupes import description_ratio

    body, rewritten = _moderate_cross_source_bodies()
    left = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://ca.indeed.com/viewjob?jk=abc123",
        "date_posted": "2026-11-01",
        "municipality": "Toronto",
        "province": "ON",
        "description": body,
    }
    right = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://www.glassdoor.ca/job-listing/jv?jl=999",
        "date_posted": "2026-11-02",
        "municipality": "Toronto",
        "province": "ON",
        "description": rewritten,
    }
    ratio = description_ratio(left["description"], right["description"])
    assert 0.70 <= ratio < 0.90
    assert is_confident_duplicate_pair(left, right)


def test_confident_dupe_same_board_moderate_similarity_stays_review_only():
    """0.70–0.89 body on the same board must not auto-skip distinct openings."""
    from utils.job_near_dupes import description_ratio

    body, rewritten = _moderate_cross_source_bodies()
    left = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://ca.indeed.com/viewjob?jk=abc123",
        "date_posted": "2026-11-01",
        "municipality": "Toronto",
        "description": body,
        "source_id": "src-a",
    }
    right = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://ca.indeed.com/viewjob?jk=def456",
        "date_posted": "2026-11-02",
        "municipality": "Toronto",
        "description": rewritten,
        "source_id": "src-a",
    }
    ratio = description_ratio(left["description"], right["description"])
    assert 0.70 <= ratio < 0.90
    assert not is_confident_duplicate_pair(left, right)


def test_confident_dupe_cross_source_same_host_via_source_id():
    """Different source_id + same host still counts as cross-source at 0.70–0.89."""
    from utils.job_near_dupes import description_ratio

    body, rewritten = _moderate_cross_source_bodies()
    left = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://www.linkedin.com/jobs/view/111",
        "date_posted": "2026-11-01",
        "municipality": "Toronto",
        "province": "ON",
        "description": body,
        "source_id": "serpapi-uuid",
    }
    right = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://www.linkedin.com/jobs/view/222",
        "date_posted": "2026-11-02",
        "municipality": "Toronto",
        "province": "ON",
        "description": rewritten,
        "source_id": "theirstack-uuid",
    }
    ratio = description_ratio(left["description"], right["description"])
    assert 0.70 <= ratio < 0.90
    assert is_confident_duplicate_pair(left, right)


def test_same_source_id_known_board_hosts_is_cross_source():
    """Same aggregator source_id + distinct known boards (Indeed vs LinkedIn)."""
    from utils.job_near_dupes import description_ratio, is_cross_source_pair

    body, rewritten = _moderate_cross_source_bodies()
    left = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://ca.indeed.com/viewjob?jk=abc123",
        "date_posted": "2026-11-01",
        "municipality": "Toronto",
        "province": "ON",
        "description": body,
        "source_id": "aggregator",
    }
    right = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://www.linkedin.com/jobs/view/999",
        "date_posted": "2026-11-02",
        "municipality": "Toronto",
        "province": "ON",
        "description": rewritten,
        "source_id": "aggregator",
    }
    assert is_cross_source_pair(left, right)
    ratio = description_ratio(left["description"], right["description"])
    assert 0.70 <= ratio < 0.90
    assert is_confident_duplicate_pair(left, right)


def test_same_source_id_unknown_apply_hosts_is_not_cross_source():
    """Same source_id with ATS/apply hosts alone is not conclusive cross-board."""
    from utils.job_near_dupes import is_cross_source_pair

    left = {
        "listing_url": "https://boards.greenhouse.io/example/jobs/1",
        "source_id": "aggregator",
    }
    right = {
        "listing_url": "https://jobs.lever.co/example/abc",
        "source_id": "aggregator",
    }
    assert not is_cross_source_pair(left, right)


def test_cross_source_uses_hosts_when_source_id_missing():
    """Aggregator rows without source_id still use listing-host board evidence."""
    from utils.job_near_dupes import is_cross_source_pair

    left = {"listing_url": "https://ca.indeed.com/viewjob?jk=abc123"}
    right = {"listing_url": "https://www.glassdoor.ca/job-listing/jv?jl=999"}
    assert is_cross_source_pair(left, right)
    assert not is_cross_source_pair(
        {"listing_url": "https://www.indeed.com/viewjob?jk=1"},
        {"listing_url": "https://ca.indeed.com/viewjob?jk=2"},
    )


def test_job_city_key_skips_non_geocodeable_locations():
    """Cover job city key skips non geocodeable locations."""
    from utils.job_near_dupes import job_city_key

    assert job_city_key({"municipality": "Remote"}) is None
    assert job_city_key({"municipality": "Ontario"}) is None
    assert job_city_key({"location": "Canada"}) is None
    assert job_city_key({"location": "Remote, Canada"}) is None
    assert job_city_key({"municipality": "Toronto"}) == "toronto"
    assert job_city_key({"location": "Toronto, ON, Canada"}) == "toronto"


def test_cities_same_requires_matching_province_when_both_set():
    """Same city name in different provinces is not cities_same."""
    from utils.job_near_dupes import cities_same

    assert cities_same(
        {"municipality": "London", "province": "ON"},
        {"municipality": "London", "province": "ON"},
    )
    assert not cities_same(
        {"municipality": "London", "province": "ON"},
        {"municipality": "London", "province": "QC"},
    )


def test_listing_host_collapses_indeed_regional_subdomains():
    """ca.indeed.com / indeed.ca and www.indeed.com compare as one board host."""
    from utils.job_near_dupes import _listing_host

    assert _listing_host("https://www.indeed.com/viewjob?jk=1") == "indeed.com"
    assert _listing_host("https://ca.indeed.com/viewjob?jk=1") == "indeed.com"
    assert _listing_host("https://www.indeed.ca/viewjob?jk=1") == "indeed.com"
    assert _listing_host("https://ca.linkedin.com/jobs/view/1") == "linkedin.com"
    assert _listing_host("https://www.glassdoor.ca/job-listing/jv?jl=1") == "glassdoor.com"
    assert _listing_host("https://boards.greenhouse.io/x/jobs/1") == "boards.greenhouse.io"


def test_confident_dupe_rejects_same_city_name_different_province():
    """London ON vs London QC with near-identical bodies must not auto-skip."""
    body = (
        "Registered social worker providing community mental health support, "
        "case management, crisis intervention, and care coordination with "
        "local agencies and interdisciplinary clinical partners. "
    ) * 8
    left = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://ca.indeed.com/viewjob?jk=london-on",
        "date_posted": "2026-11-01",
        "municipality": "London",
        "province": "ON",
        "description": body,
    }
    right = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://www.glassdoor.ca/job-listing/jv?jl=london-qc",
        "date_posted": "2026-11-02",
        "municipality": "London",
        "province": "QC",
        "description": body,
    }
    assert not is_confident_duplicate_pair(left, right)


def test_confident_dupe_cross_source_needs_city_match():
    """Moderate similarity without a shared city stays review-only."""
    body, rewritten = _moderate_cross_source_bodies()
    left = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://ca.indeed.com/viewjob?jk=abc123",
        "date_posted": "2026-11-01",
        "description": body,
    }
    right = {
        "job_title": "Registered Social Worker",
        "listing_url": "https://www.glassdoor.ca/job-listing/jv?jl=999",
        "date_posted": "2026-11-02",
        "description": rewritten,
    }
    assert not is_confident_duplicate_pair(left, right)


def test_confident_dupe_eco_canada_multi_id_clone():
    body = (
        "Position Title: Project Manager - Renewable Energy "
        "Job Posting Deadline for Internal Candidates: August 5, 2026 "
        "Employment Status: 12 - 18 month contract leading solar photovoltaic "
        "installation planning and community health centre sustainability work. "
    ) * 3
    left = {
        "job_title": "Project Manager - Renewable Energy",
        "listing_url": "https://ecoworks.eco.ca/jobs/568444118-project-manager-renewable-energy",
        "date_posted": "2026-07-30",
        "municipality": "Oshawa",
        "description": body,
    }
    right = {
        "job_title": "Project Manager - Renewable Energy",
        "listing_url": "https://ecoworks.eco.ca/jobs/568444116-project-manager-renewable-energy",
        "date_posted": "2026-07-30",
        "municipality": "Oshawa",
        "description": body.replace(" - ", " – "),  # dash variant, same after normalize? keep identical
    }
    # Force exact same body for ratio/equality path
    right["description"] = body
    assert is_confident_duplicate_pair(left, right)


def test_confident_dupe_normalized_equality_ignores_html_and_whitespace():
    body = ("Renewable energy project manager duties include planning " * 20).strip()
    left = {
        "job_title": "Project Manager - Renewable Energy",
        "listing_url": "https://ecoworks.eco.ca/jobs/1",
        "date_posted": "2026-07-30",
        "description": body,
    }
    right = {
        "job_title": "Project Manager - Renewable Energy",
        "listing_url": "https://ecoworks.eco.ca/jobs/2",
        "date_posted": "2026-07-30",
        "description": f"<p>{body}</p>",
    }
    assert is_confident_duplicate_pair(left, right)


def test_confident_dupe_does_not_match_on_shared_boilerplate_only():
    """Distinct reqs that share a long employer intro must not auto-skip."""
    boilerplate = ("Company Description. AECOM is a global " * 40).strip()
    left = {
        "job_title": "Geotechnical Engineer",
        "listing_url": "https://ecoworks.eco.ca/jobs/a",
        "date_posted": "2026-07-30",
        "description": boilerplate + " " + ("tailings design regulatory " * 40),
    }
    right = {
        "job_title": "Geotechnical Engineer",
        "listing_url": "https://ecoworks.eco.ca/jobs/b",
        "date_posted": "2026-07-30",
        "description": boilerplate + " " + ("rock mechanics underground " * 40),
    }
    assert not is_confident_duplicate_pair(left, right)


def test_confident_dupe_complete_vs_empty_description():
    """Same CharityVillage listing id → clone even when one body is empty."""
    body = ("Director Digital Fundraising leads annual giving programs " * 20).strip()
    left = {
        "job_title": "Director, Digital Fundraising",
        "listing_url": "https://www.charityvillage.com/job/director-digital-fundraising-324389",
        "date_posted": "2026-07-10",
        "municipality": "Vancouver",
        "description": body,
    }
    right = {
        "job_title": "Director, Digital Fundraising",
        "listing_url": (
            "https://www.charityvillage.com/jobs?geo_location=Montréal%2C+QC"
            "&jobId=324389"
        ),
        "date_posted": "2026-07-10",
        "municipality": "Vancouver",
        "description": "",
    }
    assert is_confident_duplicate_pair(left, right)
    assert job_quality_score(left) > job_quality_score(right)


def test_confident_dupe_rejects_empty_shell_without_board_id():
    """Same title + empty shell at one employer must not auto-skip without board id."""
    body = ("Director Digital Fundraising leads annual giving programs " * 20).strip()
    left = {
        "job_title": "Director, Digital Fundraising",
        "listing_url": "https://example.com/jobs/full-role-a",
        "date_posted": "2026-07-10",
        "municipality": "Vancouver",
        "description": body,
    }
    right = {
        "job_title": "Director, Digital Fundraising",
        "listing_url": "https://example.com/jobs/shell-role-b",
        "date_posted": "2026-07-10",
        "municipality": "Vancouver",
        "description": "",
    }
    assert not is_confident_duplicate_pair(left, right)


def test_confident_dupe_rejects_hour_conflict_despite_similar_body():
    shared = ("Community intervention centre de jour evening shifts " * 30).strip()
    left = {
        "job_title": "Intervenant Centre de Jour",
        "listing_url": "https://example.com/a",
        "date_posted": "2026-09-14",
        "municipality": "Montreal",
        "description": shared + " 35h plein",
        "employment_type": "full-time",
    }
    right = {
        "job_title": "Intervenant Centre de Jour",
        "listing_url": "https://example.com/b",
        "date_posted": "2026-09-15",
        "municipality": "Montreal",
        "description": shared + " 21h partiel",
        "employment_type": "part-time",
    }
    assert not is_confident_duplicate_pair(left, right)


def test_board_listing_id_from_canonical_and_search_urls():
    from utils.job_near_dupes import board_listing_id

    assert (
        board_listing_id(
            "https://www.charityvillage.com/job/director-digital-fundraising-324389"
        )
        == "324389"
    )
    assert (
        board_listing_id(
            "https://www.charityvillage.com/jobs?locality=Montréal&jobId=324389"
        )
        == "324389"
    )



def test_keeper_ignores_legacy_job_values():
    """A job's values are its employer's: an older row holding legacy job values
    must not win over a newer row with a summary."""
    from scripts.cleanup_job_duplicates import _row_quality_score
    from utils.job_near_dupes import job_quality_score

    desc = "Coordinate community programs and volunteers. " * 20
    older = {"values": ["Community"], "summary": "", "description": desc, "scraped_at": "2026-01-01"}
    newer = {"values": [], "summary": "Runs programs.", "description": desc, "scraped_at": "2026-06-01"}
    assert job_quality_score(newer) > job_quality_score(older)
    assert _row_quality_score(newer) > _row_quality_score(older)


def _office(city, province, url, body=None, title="Civil Engineer"):
    return {
        "job_title": title,
        "listing_url": url,
        "date_posted": "2026-11-01",
        "municipality": city,
        "province": province,
        "description": body or ("Design stormwater systems for municipal clients. " * 30).strip(),
    }


def test_same_posting_in_another_city_is_another_office():
    vancouver = _office("Vancouver", "BC", "https://ecoworks.eco.ca/jobs/101-civil")
    edmonton = _office("Edmonton", "AB", "https://ecoworks.eco.ca/jobs/102-civil")
    assert is_other_office_pair(vancouver, edmonton)
    assert not is_confident_duplicate_pair(vancouver, edmonton)


def test_a_province_wide_listing_is_another_office():
    vancouver = _office("Vancouver", "BC", "https://ecoworks.eco.ca/jobs/101-civil")
    alberta = _office(None, "AB", "https://ecoworks.eco.ca/jobs/103-civil")
    assert is_other_office_pair(vancouver, alberta)


def test_same_city_or_province_only_is_not_another_office():
    vancouver = _office("Vancouver", "BC", "https://ecoworks.eco.ca/jobs/101-civil")
    assert not is_other_office_pair(vancouver, _office("Vancouver", "BC", "https://ecoworks.eco.ca/jobs/104-civil"))
    assert not is_other_office_pair(vancouver, _office(None, "BC", "https://ecoworks.eco.ca/jobs/105-civil"))


def test_another_city_with_other_text_is_another_opening():
    vancouver = _office("Vancouver", "BC", "https://ecoworks.eco.ca/jobs/101-civil")
    other = _office(
        "Edmonton", "AB", "https://ecoworks.eco.ca/jobs/106-civil",
        body=("Lead site inspections for highway projects across the region. " * 30).strip(),
    )
    assert not is_other_office_pair(vancouver, other)


def test_another_office_needs_the_same_role():
    vancouver = _office("Vancouver", "BC", "https://ecoworks.eco.ca/jobs/101-civil")
    manager = _office("Edmonton", "AB", "https://ecoworks.eco.ca/jobs/107-pm", title="Project Manager")
    assert not is_other_office_pair(vancouver, manager)


def test_a_row_naming_only_its_province_is_not_another_office():
    toronto = _office("Toronto", "ON", "https://jobs.jobvite.com/von/job/a")
    ontario = {**_office(None, "ON", "https://jobs.jobvite.com/von/job/b"), "location": "Ontario, Canada"}
    assert not is_other_office_pair(toronto, ontario)


def test_the_same_board_listing_in_two_places_is_one_posting_not_two_offices():
    """One listing id on a board is one posting, even if its copies show other places."""
    from utils.job_near_dupes import board_listing_id

    a = _office("Vancouver", "BC", "https://www.charityvillage.com/job/civil-engineer-324389")
    b = _office("Edmonton", "AB", "https://www.charityvillage.com/jobs?locality=Edmonton&jobId=324389")
    assert board_listing_id(a["listing_url"]) == board_listing_id(b["listing_url"]) == "324389"
    assert not is_other_office_pair(a, b)


def test_the_same_listing_number_on_two_boards_can_still_be_two_offices():
    """Two boards can give different postings the same number: the place and text checks decide."""
    from utils.job_near_dupes import board_listing_id

    a = _office("Vancouver", "BC", "https://www.charityvillage.com/job/civil-engineer-324389")
    b = _office("Edmonton", "AB", "https://jobs.example.org/careers?jobId=324389")
    assert board_listing_id(a["listing_url"]) == board_listing_id(b["listing_url"])
    assert is_other_office_pair(a, b)
