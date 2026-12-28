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
    [group] = merge_job_offices.find_office_groups(jobs)
    assert [j["id"] for j in group.jobs][0] == "2"
    assert {j["id"] for j in group.jobs} == {"1", "2", "3", "4"}


def test_other_openings_in_one_city_are_not_merged():
    other = "Lead site inspections for highway projects across the region. " * 30
    assert merge_job_offices.find_office_groups([_job("1", "Vancouver", "BC"), _job("2", "Edmonton", "AB", other)]) == []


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
