"""Tests for re-normalizing saved jobs (utils.data_updater)."""

from unittest.mock import MagicMock

import utils.data_updater as du


def test_work_type_fields_always_agree():
    assert du._work_type_fields("office", "remote") == {"work_type": "remote", "is_remote": True}
    assert du._work_type_fields(None, "hybrid") == {"work_type": "hybrid", "is_remote": False}
    # A stored hybrid or remote value (e.g. from a job-board API) is kept.
    assert du._work_type_fields("hybrid", "remote") == {"work_type": "hybrid", "is_remote": False}
    assert du._work_type_fields("remote", "office") == {"work_type": "remote", "is_remote": True}


def test_update_jobs_data_writes_work_type_with_is_remote(monkeypatch):
    job = {"id": "j1", "job_title": "Analyst", "organization": "Org", "location": "Toronto, ON",
           "description": "This position is fully remote.", "listing_url": "https://x/1",
           "work_type": "office"}
    db = MagicMock()
    db.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[job])
    monkeypatch.setattr(du, "supabase", db)
    monkeypatch.setattr(du, "normalize_job_data", lambda j: {
        **{k: j.get(k) for k in ("job_title", "organization", "location", "date_posted", "close_date",
                                 "employment_type", "wage", "description")},
        "municipality": "Toronto", "province": "ON", "work_type": "remote", "is_remote": True,
        "seen_work_type": j.get("work_type"),
    })

    du.update_jobs_data(job_ids=["j1"])

    written = db.table.return_value.update.call_args.args[0]
    assert written["work_type"] == "remote" and written["is_remote"] is True
