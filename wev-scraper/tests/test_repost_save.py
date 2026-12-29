"""save_job: the same job under another link updates the one row we have."""

from unittest.mock import MagicMock, patch

from utils import db

DESC = "We are hiring a child and youth care worker to support young people in our group homes. " * 3
NEW_URL = "https://board.example/jobs/113372"


def _job(url=NEW_URL, day="2026-12-01", desc=DESC, wage="$26.49/hour", city="Edmonton"):
    return {
        "organization": "MpowR", "job_title": "Child/Youth Care Worker", "listing_url": url,
        "location": f"{city}, AB", "municipality": city, "province": "AB", "description": desc,
        "employment_type": "full_time", "wage": wage, "date_posted": day,
    }


def _row(url="https://board.example/jobs/112374", day="2026-11-04", desc=DESC, pay=2649, city="Edmonton"):
    return {
        "id": "old", "job_title": "Child/Youth Care Worker", "listing_url": url, "date_posted": day,
        "description": desc, "employment_type": "full_time", "municipality": city, "province": "AB",
        "location": f"{city}, AB", "unit_text": "HOUR", "min_value": pay, "max_value": None,
        "source_id": "winp", "posting_rounds": 1,
    }


def _client(rows):
    client = MagicMock()
    query = MagicMock()
    for name in ("select", "eq", "order", "limit", "lt", "upsert", "update", "is_"):
        getattr(query, name).return_value = query
    query.execute.return_value = MagicMock(data=rows)
    client.table.return_value = query
    return client


def _find(row):
    with patch.object(db, "supabase", _client([row])):
        return db._find_same_job(_job(), organization_id="o1")


def test_the_same_ad_on_any_board_is_the_same_job():
    row, changed = _find(_row())
    assert row["id"] == "old" and changed is False
    assert _find({**_row(), "source_id": "charityvillage"})[0]["id"] == "old"


def test_edited_text_is_the_same_job_with_changed_text():
    row, changed = _find(_row(desc=DESC + " New: evening shifts."))
    assert row["id"] == "old" and changed is True


def test_uncertain_matches_are_not_the_same_job():
    other_text = "Our finance team needs a bookkeeper for payroll, invoicing and month-end close. " * 3
    for row in (_row(pay=2800), _row(city="Wetaskiwin"), _row(desc=other_text), _row(url=NEW_URL)):
        assert _find(row) == (None, False)


def test_without_cities_another_province_is_another_job():
    no_city = {"location": None, "municipality": None}
    with patch.object(db, "supabase", _client([{**_row(), **no_city, "province": "ON"}])):
        assert db._find_same_job({**_job(), **no_city}, organization_id="o1") == (None, False)
    with patch.object(db, "supabase", _client([{**_row(), **no_city}])):
        assert db._find_same_job({**_job(), **no_city}, organization_id="o1")[0]["id"] == "old"


def _merged(city="Vancouver", province="BC", **extra):
    """A Vancouver job with an Edmonton office merged into it (job_locations)."""
    return {**_row(city=city, **extra), "province": province, "location": f"{city}, {province}",
            "location_municipalities": [city, "Edmonton"], "location_provinces": [province, "AB"]}


def test_a_repost_at_an_extra_office_is_the_same_job():
    """Weeks after Edmonton was merged into a Vancouver job, Edmonton posts again."""
    row, changed = _find(_merged(day="2026-09-01"))
    assert row["id"] == "old" and changed is False
    assert row["at_extra_office"] == {"municipality": "Edmonton", "province": "AB"}


def test_the_main_place_is_not_marked_as_an_extra_office():
    row, _ = _find({**_row(), "location_municipalities": ["Edmonton", "Calgary"], "location_provinces": ["AB", "AB"]})
    assert row["id"] == "old" and "at_extra_office" not in row


def test_a_city_that_is_none_of_the_jobs_places_is_another_job():
    assert _find({**_merged(), "location_municipalities": ["Vancouver", "Calgary"]}) == (None, False)


def test_a_city_less_main_place_is_not_taken_for_an_extra_office():
    """A Vancouver job whose list starts with its main place: a posting with no
    city in BC is not matched through that first entry."""
    no_city = {"location": None, "municipality": None, "province": "BC"}
    row = {**_merged(), "location_municipalities": ["Vancouver"], "location_provinces": ["BC"]}
    with patch.object(db, "supabase", _client([row])):
        assert db._find_same_job({**_job(), **no_city}, organization_id="o1") == (None, False)


def _update(existing, job, *, text_changed=False):
    client = _client([{"id": existing["id"]}])
    with patch.object(db, "supabase", client):
        return db._update_same_job(existing, job, "board-2", text_changed=text_changed), client


def test_update_moves_link_board_and_date_forward_only():
    update, _ = _update(_row(), _job())
    assert update == {"listing_url": NEW_URL, "source_id": "board-2", "date_posted": "2026-12-01"}
    update, client = _update(_row(day="2026-12-05"), _job())
    assert update is None
    client.table.return_value.update.assert_not_called()
    # The older link is still recorded as a sighting of the job.
    client.table.assert_called_with("job_sightings")
    assert client.table.return_value.upsert.call_args.args[0]["job_id"] == "old"


def test_update_moves_the_close_date_later_only():
    stored = {**_row(), "close_date": "2026-12-20"}
    assert "close_date" not in _update(stored, {**_job(), "close_date": "2026-12-10"})[0]
    assert _update(stored, {**_job(), "close_date": "2026-12-31"})[0]["close_date"] == "2026-12-31"
    assert _update(_row(), {**_job(), "close_date": "2026-12-10"})[0]["close_date"] == "2026-12-10"


def test_back_after_more_than_60_days_is_a_new_hiring_round():
    assert "posting_rounds" not in _update(_row(day="2026-10-15"), _job())[0]
    assert _update(_row(day="2026-09-04"), _job())[0]["posting_rounds"] == 2


def test_changed_text_replaces_the_description_and_is_read_again():
    job = _job(desc=DESC + " New: evening shifts.")
    update = _update(_row(), job, text_changed=True)[0]
    assert update["description"] == job["description"]
    assert all(update[c] is None for c in ("summary", "skills_raw", "skills", "language_required"))
    # jobs.language is NOT NULL; the summary pass reads it again.
    assert "language" not in update


def _save(same, changed=False):
    client = _client([{"id": "old"}])
    with patch.object(db, "supabase", client), \
         patch.object(db, "_find_same_job", return_value=(same, changed)), \
         patch.object(db, "_find_confident_near_duplicate", return_value=None), \
         patch.object(db, "_link_seen", return_value=None), \
         patch("utils.job_quality.review_hold_reason", return_value=None), \
         patch("utils.job_quality.insert_completeness_issues", return_value=[]):
        return db.save_job(_job(), "board-2"), client


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
def test_save_job_updates_instead_of_inserting(_find_existing, _env):
    result, client = _save(_row())
    assert result == ("reposted", None)
    client.table.return_value.insert.assert_not_called()
    result, client = _save(_row(), changed=True)
    # Changed text: returned as updated so the scrape run reads it again.
    assert result == ("updated", "old")
    client.table.return_value.insert.assert_not_called()


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
def test_a_link_seen_before_is_skipped(_find_existing, _env):
    with patch.object(db, "supabase", _client([])), \
         patch.object(db, "_link_seen", return_value={"job_id": "old"}):
        assert db.save_job(_job(), "board-2") == ("skipped", None)


def test_update_raises_when_the_row_moved_meanwhile():
    # Another scrape saved a newer posting (or removed the row): nothing matched.
    client = _client([])
    with patch.object(db, "supabase", client):
        try:
            db._update_same_job(_row(), _job(), "board-2", text_changed=False)
        except db._RowMoved:
            pass
        else:
            raise AssertionError("expected _RowMoved")
    client.table.return_value.update.return_value.eq.assert_any_call("date_posted", "2026-11-04")


@patch("utils.db.is_truthy_env", return_value=False)
@patch("utils.db._find_existing_job", return_value=None)
def test_save_job_reports_an_error_when_the_row_moved(_find_existing, _env):
    with patch.object(db, "supabase", _client([])), \
         patch.object(db, "_find_same_job", return_value=(_row(), False)), \
         patch.object(db, "_update_same_job", side_effect=db._RowMoved("old")), \
         patch.object(db, "_link_seen", return_value=None), \
         patch("utils.job_quality.review_hold_reason", return_value=None), \
         patch("utils.job_quality.insert_completeness_issues", return_value=[]):
        assert db.save_job(_job(), "board-2") == ("error", None)


def test_a_guessed_salary_matches_whether_held_or_confirmed():
    """"$78-$80,000" is held (no figures) until confirmed: both are the same job."""
    guess = "$78-$80,000"
    held = {**_row(), "unit_text": None, "min_value": None, "wage": guess}
    confirmed = {**_row(), "unit_text": "YEAR", "min_value": 7_800_000, "max_value": 8_000_000, "wage": guess}
    for row in (held, confirmed):
        with patch.object(db, "supabase", _client([row])):
            assert db._find_same_job(_job(wage=guess), organization_id="o1")[0]["id"] == "old"


def test_two_different_held_salaries_are_not_the_same_pay():
    held = {**_row(), "unit_text": None, "min_value": None, "wage": "$78-$80,000"}
    with patch.object(db, "supabase", _client([held])):
        assert db._find_same_job(_job(wage="$90-$95,000"), organization_id="o1") == (None, False)


def test_a_salary_a_person_corrected_matches_on_its_wage_text():
    corrected = {**_row(), "unit_text": "YEAR", "min_value": 7_900_000, "max_value": 8_000_000,
                 "wage": "$78-$80,000"}
    with patch.object(db, "supabase", _client([corrected])):
        assert db._find_same_job(_job(wage="$78-$80,000"), organization_id="o1")[0]["id"] == "old"
