"""Tests for re-normalizing saved jobs (utils.data_updater)."""

from unittest.mock import MagicMock

import utils.data_updater as du


def test_work_type_fields_keeps_a_given_hybrid_or_remote():
    assert du._work_type_fields("office", "remote") == {"work_type": "remote"}
    assert du._work_type_fields(None, "hybrid") == {"work_type": "hybrid"}
    # A stored hybrid or remote value (e.g. from a job-board API) is kept.
    assert du._work_type_fields("hybrid", "remote") == {"work_type": "hybrid"}
    assert du._work_type_fields("remote", "office") == {"work_type": "remote"}


def test_update_jobs_data_writes_the_new_work_type(monkeypatch):
    job = {"id": "j1", "job_title": "Analyst", "organization": "Org", "location": "Toronto, ON",
           "description": "This position is fully remote.", "listing_url": "https://x/1",
           "work_type": "office"}
    db = MagicMock()
    db.table.return_value.select.return_value.in_.return_value.order.return_value.range.return_value.execute.return_value = MagicMock(data=[job])
    monkeypatch.setattr(du, "supabase", db)
    monkeypatch.setattr(du, "normalize_job_data", lambda j: {
        **{k: j.get(k) for k in ("job_title", "organization", "location", "date_posted", "close_date",
                                 "employment_type", "wage", "description")},
        "municipality": "Toronto", "province": "ON", "work_type": "remote",
        "seen_work_type": j.get("work_type"),
    })

    du.update_jobs_data(job_ids=["j1"])

    written = db.table.return_value.update.call_args.args[0]
    assert written["work_type"] == "remote" and "is_remote" not in written


def test_default_selection_skips_remote_jobs(monkeypatch):
    db = MagicMock()
    q = db.table.return_value.select.return_value
    q.is_.return_value.is_.return_value.neq.return_value.order.return_value.range.return_value.execute.return_value = MagicMock(data=[])
    monkeypatch.setattr(du, "supabase", db)

    du.update_jobs_data()

    q.is_.return_value.is_.return_value.neq.assert_called_once_with("work_type", "remote")


def test_reads_every_page_of_jobs_not_just_the_first(monkeypatch):
    """More than one page of matching jobs: all of them are normalized."""
    rows = [{"id": f"j{i:05d}", "job_title": "T", "organization": "O", "location": "L",
             "listing_url": "u", "work_type": "office"} for i in range(du.PAGE_SIZE + 5)]
    ranges = []

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def range(self, start, end):
            ranges.append((start, end))
            self._page = rows[start:end + 1]
            return self

        def execute(self):
            return MagicMock(data=self._page)

    db = MagicMock()
    db.table.return_value.select.side_effect = lambda *a, **k: Query()
    monkeypatch.setattr(du, "supabase", db)
    monkeypatch.setattr(du, "normalize_job_data", lambda j: None)  # count as skipped

    result = du.update_jobs_data(force_update=True)

    assert result["skipped"] == len(rows)
    assert ranges == [(0, du.PAGE_SIZE - 1), (du.PAGE_SIZE, 2 * du.PAGE_SIZE - 1)]
