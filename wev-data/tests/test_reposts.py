from reposts import drop_reposts


def _job(day, city="Edmonton", pay=2649, title="Child/Youth Care Worker"):
    return {"organization_id": "o1", "job_title": title, "municipality": city,
            "unit_text": "HOUR", "min_value": pay, "max_value": None, "date_posted": f"2026-{day}"}


def test_a_reposted_ad_counts_once_as_its_newest_copy():
    jobs = [_job("09-04"), _job("12-01"), _job("10-05")]
    assert drop_reposts(jobs) == [jobs[1]]


def test_another_city_pay_or_title_is_a_separate_job():
    jobs = [_job("09-04"), _job("09-04", city="Wetaskiwin"), _job("09-04", pay=2800),
            _job("09-04", title="Support Worker")]
    assert drop_reposts(jobs) == jobs


def test_by_sse_counts_each_group_once_without_merging_across_them():
    sse_old, sse_new = {**_job("09-04"), "is_sse": True}, {**_job("12-01"), "is_sse": True}
    not_sse = {**_job("10-05"), "is_sse": False}
    unknown_old, unknown_new = {**_job("09-01"), "is_sse": None}, {**_job("11-01"), "is_sse": None}
    jobs = [sse_old, not_sse, sse_new, unknown_old, unknown_new]
    assert drop_reposts(jobs, by_sse=True) == [not_sse, sse_new, unknown_new]
