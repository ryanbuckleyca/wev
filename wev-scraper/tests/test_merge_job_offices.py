"""scripts/merge_job_offices: one posting listed per city becomes one job with several places."""

from unittest.mock import MagicMock, patch

from scripts import merge_job_offices

DESC = "Design stormwater systems for municipal clients across western Canada. " * 30


def _job(jid, city, province, desc=DESC, title="Civil Engineer", summary=None):
    return {
        "id": jid, "organization_id": "o1", "organization": "PS Technologies", "job_title": title,
        "listing_url": f"https://ecoworks.eco.ca/jobs/{jid}-civil", "date_posted": "2026-12-01",
        "location": city or province, "municipality": city, "province": province,
        "description": desc, "summary": summary, "employment_type": "full_time",
    }


def test_one_posting_in_several_cities_is_one_group_best_row_first():
    jobs = [
        _job("1", "Vancouver", "BC"),
        _job("2", "Edmonton", "AB", summary="Read"),
        _job("3", "Surrey", "BC"),
        _job("4", None, "AB"),
        _job("5", "Edmonton", "AB", title="Project Manager"),
    ]
    [group], split = merge_job_offices.find_office_groups(jobs)
    assert [j["id"] for j in group.jobs][0] == "2"
    # "AB" alone isn't another place than Edmonton, AB, so row 4 stays apart.
    assert {j["id"] for j in group.jobs} == {"1", "2", "3"}
    assert len(split) == 1


def test_other_openings_in_one_city_are_not_merged():
    other = "Lead site inspections for highway projects across the region. " * 30
    assert merge_job_offices.find_office_groups([_job("1", "Vancouver", "BC"), _job("2", "Edmonton", "AB", other)]) == ([], [])


def test_a_group_with_one_conflicting_pair_is_split():
    """Full time ~ unknown ~ part time chains into one cluster, but isn't one posting."""
    jobs = [
        _job("1", "Vancouver", "BC"),
        {**_job("2", "Edmonton", "AB"), "employment_type": None},
        {**_job("3", "Calgary", "AB"), "employment_type": "part_time"},
    ]
    groups, split = merge_job_offices.find_office_groups(jobs)
    assert len(split) == 1
    for group in groups:
        types = {j["employment_type"] for j in group.jobs}
        assert not {"full_time", "part_time"} <= types


def test_merge_gives_the_kept_job_the_newest_date_and_latest_deadline():
    client = MagicMock()
    client.table.return_value.select.return_value.in_.return_value.execute.return_value.data = [
        {"id": "keep", "date_posted": "2026-12-01", "close_date": "2027-01-10"},
        {"id": "a", "date_posted": "2026-12-20", "close_date": None},
        {"id": "b", "date_posted": "2026-11-30", "close_date": "2027-02-01"},
    ]
    keep = {"id": "keep"}
    with patch.object(merge_job_offices, "supabase", client):
        merge_job_offices._carry_dates(keep, [{"id": "a"}, {"id": "b"}])
    client.table.return_value.update.assert_called_once_with(
        {"date_posted": "2026-12-20", "close_date": "2027-02-01"}
    )
    assert keep["date_posted"] == "2026-12-20"


def test_a_secondary_place_without_a_link_keeps_its_old_jobs_link():
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {"is_primary": False, "listing_url": None, "places": {"municipality": "Calgary", "province": "AB"}},
    ]
    with patch.object(merge_job_offices, "supabase", client):
        [place] = merge_job_offices._places({"id": "a", "listing_url": "https://ecoworks.eco.ca/jobs/a-civil"})
    assert place["listing_url"] == "https://ecoworks.eco.ca/jobs/a-civil"


def test_merge_adds_each_copys_places_then_removes_it():
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {"is_primary": True, "listing_url": None,
         "places": {"municipality": "Edmonton", "province": "AB", "lat": 53.5, "lng": -113.5,
                    "geocode_accuracy_type": "place"}},
        {"is_primary": False, "listing_url": "https://ecoworks.eco.ca/jobs/9-civil",
         "places": {"municipality": "Calgary", "province": "AB"}},
    ]
    copies = [{"id": "a", "listing_url": "https://ecoworks.eco.ca/jobs/a-civil"}, {"id": "b"}]
    with patch.object(merge_job_offices, "supabase", client), \
         patch.object(merge_job_offices, "_carry_dates"), \
         patch.object(merge_job_offices, "_remove", side_effect=[True, False]) as remove:
        removed = merge_job_offices.merge_offices({"id": "keep"}, copies)
    assert removed == ["a"]
    assert [c.args[0] for c in remove.call_args_list] == ["keep", "keep"]
    name, args = client.rpc.call_args_list[0].args
    assert name == "add_job_location"
    assert (args["p_job_id"], args["p_municipality"], args["p_province"]) == ("keep", "Edmonton", "AB")
    assert args["p_listing_url"] == "https://ecoworks.eco.ca/jobs/a-civil"
    assert client.rpc.call_args_list[1].args[1]["p_listing_url"] == "https://ecoworks.eco.ca/jobs/9-civil"


def test_groups_with_a_posting_on_a_skipped_site_are_left(capsys):
    jobs = [_job("1", "Vancouver", "BC"), {**_job("2", "Edmonton", "AB"), "listing_url": "https://workinnonprofits.ca/jobs/2"}]
    with patch.object(merge_job_offices, "fetch_all_rows", return_value=jobs), \
         patch.object(merge_job_offices, "merge_offices") as merge:
        assert merge_job_offices.main(["--apply", "--skip-host", "workinnonprofits.ca"]) == 0
    merge.assert_not_called()
    assert "Left for scripts.review_near_duplicate_jobs" in capsys.readouterr().out


def test_a_copy_with_no_place_to_move_is_left(capsys):
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    with patch.object(merge_job_offices, "supabase", client), \
         patch.object(merge_job_offices, "_carry_dates"), \
         patch.object(merge_job_offices, "_remove") as remove:
        placeless = []
        removed = merge_job_offices.merge_offices({"id": "keep"}, [{"id": "a", "location": "Toronto, ON"}], placeless)
    assert removed == []
    assert placeless == ["a"]
    remove.assert_not_called()
    assert "Toronto, ON" in capsys.readouterr().out


def test_a_later_copys_fallback_keeps_an_earlier_copys_office_link():
    """Copy a brings Toronto with its own link; copy b's Toronto (no link) must not replace it."""
    keep = {"id": "keep", "listing_url": "https://k"}
    places = {
        "keep": [],
        "a": [{"municipality": "Toronto", "province": "ON", "listing_url": "https://toronto-own", "fallback": False}],
        "b": [{"municipality": "Toronto", "province": "ON", "listing_url": "https://b-main", "fallback": True}],
    }
    client = MagicMock()
    with patch.object(merge_job_offices, "supabase", client), \
         patch.object(merge_job_offices, "_carry_dates"), \
         patch.object(merge_job_offices, "_places", side_effect=lambda job: places[job["id"]]), \
         patch.object(merge_job_offices, "_remove", return_value=True):
        merge_job_offices.merge_offices(keep, [{"id": "a"}, {"id": "b"}])
    links = [c.args[1]["p_listing_url"] for c in client.rpc.call_args_list]
    assert links == ["https://toronto-own", None]
