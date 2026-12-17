"""save_job: the same ad reposted under a new listing id refreshes the row we have."""

from unittest.mock import MagicMock, patch

from utils import db

DESC = "We are hiring a child and youth care worker to support young people in our group homes. " * 3


def _job(url="https://board.example/jobs/113372", day="2026-12-01", desc=DESC, wage="$26.49/hour", city="Edmonton"):
    return {
        "organization": "MpowR", "job_title": "Child/Youth Care Worker", "listing_url": url,
        "location": f"{city}, AB", "municipality": city, "province": "AB", "description": desc,
        "employment_type": "full_time", "wage": wage, "date_posted": day,
    }


def _row(url="https://board.example/jobs/112374", day="2026-09-04", desc=DESC, pay=2649, city="Edmonton"):
    return {
        "id": "old", "job_title": "Child/Youth Care Worker", "listing_url": url, "date_posted": day,
        "description": desc, "employment_type": "full_time", "municipality": city, "province": "AB",
        "location": f"{city}, AB", "unit_text": "HOUR", "min_value": pay, "max_value": None,
        "source_id": "winp",
    }


def _client(rows):
    client = MagicMock()
    query = MagicMock()
    for name in ("select", "eq", "order", "limit", "lt"):
        getattr(query, name).return_value = query
    query.execute.return_value = MagicMock(data=rows)
    client.table.return_value = query
    return client


def test_the_same_ad_at_any_date_is_a_repost():
    with patch.object(db, "supabase", _client([_row()])):
        assert db._find_repost_of(_job(), organization_id="o1", source_id="winp")["id"] == "old"


def test_a_changed_pay_description_or_city_is_not_a_repost():
    for row in (_row(pay=2800), _row(desc=DESC + " New: evening shifts."), _row(city="Wetaskiwin")):
        with patch.object(db, "supabase", _client([row])):
            assert db._find_repost_of(_job(), organization_id="o1", source_id="winp") is None


def test_the_same_ad_on_another_board_is_not_a_repost():
    with patch.object(db, "supabase", _client([_row()])):
        assert db._find_repost_of(_job(), organization_id="o1", source_id="charityvillage") is None


def test_the_same_link_is_not_a_repost():
    with patch.object(db, "supabase", _client([_row(url="https://board.example/jobs/113372")])):
        assert db._find_repost_of(_job(), organization_id="o1", source_id="winp") is None


def test_refresh_moves_link_and_date_forward_only():
    client = _client([])
    with patch.object(db, "supabase", client):
        assert db._refresh_repost(_row(), _job()) == {"listing_url": "https://board.example/jobs/113372", "date_posted": "2026-12-01"}
        assert db._refresh_repost(_row(day="2026-12-05"), _job()) is None


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
def test_save_job_refreshes_instead_of_inserting(_find, _env):
    client = _client([])
    with patch.object(db, "supabase", client), patch.object(db, "_find_repost_of", return_value=_row()), \
         patch("utils.job_quality.review_hold_reason", return_value=None), \
         patch("utils.job_quality.insert_completeness_issues", return_value=[]):
        assert db.save_job(_job(), "source-1") == ("reposted", None)
    client.table.return_value.insert.assert_not_called()
    client.table.return_value.update.assert_called_once_with({"listing_url": "https://board.example/jobs/113372", "date_posted": "2026-12-01"})
