"""Tests for the standalone Headcount Canada archive downloader."""

from __future__ import annotations

import gzip
import json
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts.download_headcount_canada import (
    BASELINE_FIRST_SEEN,
    EXPORT_INCLUDE,
    LIST_INCLUDE,
    HeadcountClient,
    backfill_full_records,
    baseline_jobs_path,
    collect_known_job_ids,
    download_canada_jobs,
    first_seen_window,
    is_full_headcount_record,
    iter_export_jobs,
    jobs_dir,
    jobs_missing_source_data,
    load_dropped_job_ids,
    load_incomplete_job_ids,
    load_state,
    merge_refreshed_jobs,
    normalize_baseline_archive,
    plan_refresh_windows,
    record_has_source_data,
    record_richness,
    refresh_missing_source_data,
    save_new_jobs,
    unusable_description_reason,
)


def _full_job(job_id: str, title: str = "Nurse") -> dict:
    return {
        "job_id": job_id,
        "title": {"state": "known", "value": title},
        "employer_name": {"state": "known", "value": "Clinic"},
        "job_first_seen_at": "2026-11-12T09:05:09.325Z",
        "postings": [{"posting_id": "p1"}],
        "company": {"name": "Clinic"},
        "description": {"state": "known", "value": "Support community programs."},
    }


def _write_jsonl_gz(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def _read_jsonl_gz(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def test_collect_known_job_ids_reads_zip_and_dedupes(tmp_path: Path):
    """Nov 30 province dumps can repeat a job_id; the cache stores it once."""
    zip_path = tmp_path / "headcount-labs-nov-30.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr(
            "November 30/on-all-jobs.jsonl.gz",
            gzip.compress(
                b'{"job_id":"11111111-1111-4111-8111-111111111111"}\n'
                b'{"job_id":"22222222-2222-4222-8222-222222222222"}\n'
            ),
        )
        archive.writestr(
            "November 30/qc-all-jobs.json",
            json.dumps(
                [
                    {"job_id": "22222222-2222-4222-8222-222222222222"},
                    {"job_id": "33333333-3333-4333-8333-333333333333"},
                ]
            ),
        )

    known = collect_known_job_ids(tmp_path)
    assert known == {
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
        "33333333-3333-4333-8333-333333333333",
    }
    cached = collect_known_job_ids(tmp_path)
    assert cached == known


def test_future_downloads_request_company_and_source_data():
    """Later pulls must ask Headcount for the posting metadata earlier dumps omitted."""
    assert EXPORT_INCLUDE == ["company", "source_data"]
    assert LIST_INCLUDE == "company,source_data"


def test_record_richness_prefers_source_data():
    """A refreshed copy with source_data should replace the earlier incomplete save."""
    bare = _full_job("11111111-1111-4111-8111-111111111111")
    rich = _full_job("11111111-1111-4111-8111-111111111111")
    rich["postings"] = [
        {"posting_id": "p1", "source_data": {"employment_type": "full_time"}}
    ]
    assert not record_has_source_data(bare)
    assert record_has_source_data(rich)
    assert record_richness(rich) > record_richness(bare)


def test_merge_refreshed_jobs_fills_missing_source_data(tmp_path: Path):
    """Known jobs stay in place, but a fuller Headcount copy replaces the old row."""
    jobs_dir = tmp_path / "headcount-canada" / "jobs"
    jobs_dir.mkdir(parents=True)
    job_id = "11111111-1111-4111-8111-111111111111"
    _write_jsonl_gz(jobs_dir / "old.jsonl.gz", [_full_job(job_id)])
    refreshed = _full_job(job_id)
    refreshed["postings"] = [
        {"posting_id": "p1", "source_data": {"employment_type": "Part Time"}}
    ]

    updated, seen = merge_refreshed_jobs(tmp_path, [refreshed])

    assert updated == 1
    assert seen == 1
    rows = _read_jsonl_gz(jobs_dir / "old.jsonl.gz")
    assert rows[0]["postings"][0]["source_data"]["employment_type"] == "Part Time"
    assert jobs_missing_source_data(tmp_path) == set()


def test_merge_refreshed_jobs_fills_source_data_when_richness_ties(tmp_path: Path):
    """Two postings, each with source_data on one side only: both end up filled."""
    jobs_dir = tmp_path / "headcount-canada" / "jobs"
    job_id = "11111111-1111-4111-8111-111111111111"
    archived = _full_job(job_id)
    archived["postings"] = [{"posting_id": "p1", "source_data": {"a": 1}}, {"posting_id": "p2"}]
    _write_jsonl_gz(jobs_dir / "old.jsonl.gz", [archived])
    refreshed = _full_job(job_id)
    refreshed["postings"] = [{"posting_id": "p1"}, {"posting_id": "p2", "source_data": {"b": 2}}]
    assert record_richness(refreshed) == record_richness(archived)

    updated, _ = merge_refreshed_jobs(tmp_path, [refreshed])

    assert updated == 1
    postings = _read_jsonl_gz(jobs_dir / "old.jsonl.gz")[0]["postings"]
    assert [p.get("source_data") for p in postings] == [{"a": 1}, {"b": 2}]


def test_merge_refreshed_jobs_keeps_archived_source_data_when_replaced(tmp_path: Path):
    """A richer refreshed copy still keeps source_data only the archived copy had."""
    jobs_dir = tmp_path / "headcount-canada" / "jobs"
    job_id = "11111111-1111-4111-8111-111111111111"
    archived = _full_job(job_id)
    archived["postings"] = [{"posting_id": "p1", "source_data": {"a": 1}}, {"posting_id": "p2"}]
    _write_jsonl_gz(jobs_dir / "old.jsonl.gz", [archived])
    refreshed = _full_job(job_id)
    refreshed["postings"] = [{"posting_id": "p1"}, {"posting_id": "p2", "source_data": {"b": 2}}]
    refreshed["extra"] = "richer"
    assert record_richness(refreshed) > record_richness(archived)

    merge_refreshed_jobs(tmp_path, [refreshed])

    row = _read_jsonl_gz(jobs_dir / "old.jsonl.gz")[0]
    assert row["extra"] == "richer"
    assert [p.get("source_data") for p in row["postings"]] == [{"a": 1}, {"b": 2}]


def test_known_ids_include_archive_files_written_after_the_cache(tmp_path: Path):
    """A pull that saved its file but not the ID cache is not saved again next time."""
    jobs_dir = tmp_path / "headcount-canada" / "jobs"
    first = "11111111-1111-4111-8111-111111111111"
    second = "22222222-2222-4222-8222-222222222222"
    _write_jsonl_gz(jobs_dir / "a.jsonl.gz", [_full_job(first)])
    assert collect_known_job_ids(tmp_path) == {first}
    _write_jsonl_gz(jobs_dir / "b.jsonl.gz", [_full_job(second)])

    assert collect_known_job_ids(tmp_path) == {first, second}


def test_refresh_windows_leave_no_gap_between_days():
    client = MagicMock()
    client.count_jobs.return_value = (1, 100)
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)

    windows = plan_refresh_windows(client, remaining=3, now=now)

    # Each window ends exactly where the next one starts.
    assert sorted((since, until) for since, until, _ in windows) == [
        ("2026-12-24T00:00:00Z", "2026-12-25T00:00:00Z"),
        ("2026-12-25T00:00:00Z", "2026-12-26T00:00:00Z"),
        ("2026-12-26T00:00:00Z", "2026-12-27T00:00:00Z"),
    ]


def test_merge_refreshed_jobs_keeps_usable_description(tmp_path: Path):
    """A refreshed copy whose description failed only adds source_data to the archived job."""
    jobs_dir = tmp_path / "headcount-canada" / "jobs"
    job_id = "11111111-1111-4111-8111-111111111111"
    _write_jsonl_gz(jobs_dir / "old.jsonl.gz", [_full_job(job_id)])
    refreshed = _full_job(job_id, "Renamed")
    refreshed["description"] = {"state": "extraction_failed"}
    refreshed["postings"] = [
        {"posting_id": "p1", "source_data": {"employment_type": "Part Time"}}
    ]

    updated, _seen = merge_refreshed_jobs(tmp_path, [refreshed])

    assert updated == 1
    rows = _read_jsonl_gz(jobs_dir / "old.jsonl.gz")
    assert rows[0]["description"] == {"state": "known", "value": "Support community programs."}
    assert rows[0]["title"]["value"] == "Nurse"
    assert rows[0]["postings"][0]["source_data"]["employment_type"] == "Part Time"


def test_refresh_does_not_move_the_pull_checkpoint(tmp_path: Path, monkeypatch):
    """A refresh covers only recent days, so the next normal pull still starts at the old checkpoint."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    job_id = "11111111-1111-4111-8111-111111111111"
    _write_jsonl_gz(tmp_path / "headcount-canada" / "jobs" / "old.jsonl.gz", [_full_job(job_id)])
    (tmp_path / "headcount-canada" / "state.json").write_text(
        json.dumps({"last_pull_started_at": "2026-12-20T00:00:00Z"}), encoding="utf-8"
    )
    refreshed = _full_job(job_id)
    refreshed["postings"] = [{"posting_id": "p1", "source_data": {"employment_type": "Full Time"}}]
    client = MagicMock()
    client.count_jobs.return_value = (1, 1)

    def fake_fetch(*, dest_dir, **_kwargs):
        target = dest_dir / "jobs-1.jsonl.gz"
        _write_jsonl_gz(target, [refreshed])
        return [target]

    client.fetch_jobs.side_effect = fake_fetch

    summary = refresh_missing_source_data(
        data_dir=tmp_path,
        client=client,
        known={job_id},
        dropped=set(),
        now=datetime(2026, 12, 27, tzinfo=timezone.utc),
    )

    assert summary["updated"] == 1
    state = json.loads((tmp_path / "headcount-canada" / "state.json").read_text())
    assert state["last_pull_started_at"] == "2026-12-20T00:00:00Z"
    assert first_seen_window(state) == ("2026-12-20T00:00:00Z", None)


def test_first_seen_window_starts_at_nov_30_then_last_run():
    """The first pull uses the Nov 30 baseline; later pulls start at the last run."""
    assert first_seen_window({}) == (BASELINE_FIRST_SEEN, None)
    since, until = first_seen_window({"last_pull_started_at": "2026-12-22T12:00:00Z"})
    assert since == "2026-12-22T12:00:00Z"
    assert until is None


def test_flattened_quebec_record_is_not_a_full_headcount_record():
    """Flattened Quebec dump rows are not stored as Headcount records."""
    assert not is_full_headcount_record(
        {
            "job_id": "b6d927ea-edcf-46f4-8ef6-ea213872dc75",
            "employer": "ArcelorMittal",
            "job_title": "Ingenieur",
            "description": "Role",
            "city": "Port-Cartier",
            "state": "QC",
            "country": "CA",
            "remote": False,
        }
    )
    assert is_full_headcount_record(_full_job("11111111-1111-4111-8111-111111111111"))


def test_normalize_writes_one_jsonl_gz_and_prefers_rich_records(tmp_path: Path):
    """Mixed Nov 30 dumps become one gzipped JSONL file of unique jobs."""
    zip_path = tmp_path / "headcount-labs-nov-30.zip"
    rich_id = "11111111-1111-4111-8111-111111111111"
    qc_only = "33333333-3333-4333-8333-333333333333"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr(
            "November 30/on-all-jobs.jsonl.gz",
            gzip.compress((json.dumps(_full_job(rich_id)) + "\n").encode("utf-8")),
        )
        archive.writestr(
            "November 30/nt-all-jobs.json",
            json.dumps(
                [
                    {
                        "job_id": "22222222-2222-4222-8222-222222222222",
                        "title": {"state": "known", "value": "Pilot"},
                        "employer_name": {"state": "known", "value": "North"},
                    }
                ]
            ),
        )
        archive.writestr(
            "November 30/qc-all-jobs.json",
            json.dumps(
                [
                    {
                        "job_id": rich_id,
                        "employer": "Clinic QC copy",
                        "job_title": "Nurse",
                        "city": "Montreal",
                        "state": "QC",
                        "country": "CA",
                        "remote": False,
                    },
                    {
                        "job_id": qc_only,
                        "employer": "ArcelorMittal",
                        "job_title": "Ingenieur",
                        "description": "Role",
                        "city": "Port-Cartier",
                        "state": "QC",
                        "country": "CA",
                        "remote": False,
                    },
                ]
            ),
        )

    out_path = normalize_baseline_archive(tmp_path)
    assert out_path == baseline_jobs_path(tmp_path)
    rows = _read_jsonl_gz(out_path)
    by_id = {row["job_id"]: row for row in rows}
    assert set(by_id) == {
        rich_id,
        "22222222-2222-4222-8222-222222222222",
        qc_only,
    }
    assert by_id[rich_id]["title"]["value"] == "Nurse"
    assert is_full_headcount_record(by_id[rich_id])
    assert by_id[qc_only]["job_title"] == "Ingenieur"
    assert collect_known_job_ids(tmp_path) == set(by_id)


def test_unusable_description_reason_flags_failed_omitted_and_unavailable():
    """Failed extracts, omitted source text, and UNAVAILABLE placeholders are unusable."""
    assert unusable_description_reason(
        {"description": {"state": "extraction_failed"}}
    ) == "extraction_failed"
    assert unusable_description_reason(
        {"description": {"state": "source_omitted"}}
    ) == "source_omitted"
    assert unusable_description_reason(
        {"description": {"state": "known", "value": "UNAVAILABLE"}}
    ) == "unavailable"
    assert unusable_description_reason(
        {"description": "A full posting with enough text to keep."}
    ) is None
    assert unusable_description_reason({"description": None}) == "no_description"
    assert unusable_description_reason({"job_title": "Nurse"}) == "no_description"


def test_save_new_jobs_drops_unusable_descriptions(tmp_path: Path):
    """Unusable Headcount descriptions are not written to the archive."""
    known: set[str] = set()
    dropped: set[str] = set()
    out_path = tmp_path / "new-jobs.jsonl.gz"
    failed = _full_job("11111111-1111-4111-8111-111111111111")
    failed["description"] = {"state": "extraction_failed"}
    unavailable = _full_job("22222222-2222-4222-8222-222222222222")
    unavailable["description"] = {"state": "known", "value": "UNAVAILABLE"}
    omitted = _full_job("44444444-4444-4444-8444-444444444444")
    omitted["description"] = {"state": "source_omitted"}
    missing = _full_job("55555555-5555-4555-8555-555555555555")
    missing["description"] = None
    kept_job = _full_job("33333333-3333-4333-8333-333333333333")
    kept_job["description"] = {"state": "known", "value": "Support community programs."}

    kept, skipped = save_new_jobs(
        [failed, unavailable, omitted, missing, kept_job],
        known=known,
        out_path=out_path,
        dropped=dropped,
    )

    assert kept == 1
    assert skipped == 4
    assert dropped == {
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
        "44444444-4444-4444-8444-444444444444",
        "55555555-5555-4555-8555-555555555555",
    }
    rows = _read_jsonl_gz(out_path)
    assert [row["job_id"] for row in rows] == ["33333333-3333-4333-8333-333333333333"]


def test_collect_known_job_ids_includes_dropped_ids(tmp_path: Path):
    """Dropped unusable jobs stay known so a later pull does not save them again."""
    jobs_dir = tmp_path / "headcount-canada" / "jobs"
    jobs_dir.mkdir(parents=True)
    kept_id = "11111111-1111-4111-8111-111111111111"
    dropped_id = "22222222-2222-4222-8222-222222222222"
    _write_jsonl_gz(jobs_dir / "jobs.jsonl.gz", [_full_job(kept_id)])
    (tmp_path / "headcount-canada" / "dropped-job-ids.txt").write_text(
        dropped_id + "\n", encoding="utf-8"
    )

    known = collect_known_job_ids(tmp_path)
    assert known == {kept_id, dropped_id}
    assert load_dropped_job_ids(tmp_path) == {dropped_id}


def test_save_new_jobs_skips_known_ids(tmp_path: Path):
    """Already archived job_ids are not written again."""
    known = {"11111111-1111-4111-8111-111111111111"}
    out_path = tmp_path / "new-jobs.jsonl.gz"
    kept, skipped = save_new_jobs(
        [
            _full_job("11111111-1111-4111-8111-111111111111", "Old"),
            _full_job("44444444-4444-4444-8444-444444444444", "New"),
            _full_job("44444444-4444-4444-8444-444444444444", "Dup"),
        ],
        known=known,
        out_path=out_path,
    )
    assert kept == 1
    assert skipped == 2
    rows = _read_jsonl_gz(out_path)
    assert [row["job_id"] for row in rows] == ["44444444-4444-4444-8444-444444444444"]


def test_save_new_jobs_leaves_no_partial_file_when_interrupted(tmp_path: Path):
    """An interrupted save must not leave a truncated jobs file under its real name."""
    out_path = tmp_path / "20261225T075143Z-qc-full.jsonl.gz"

    def records():
        yield _full_job("11111111-1111-4111-8111-111111111111")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        save_new_jobs(records(), known=set(), out_path=out_path)
    assert not out_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_export_parsing_fails_on_a_damaged_row(tmp_path: Path):
    """A damaged downloaded row fails the pull instead of being skipped silently."""
    from scripts.download_headcount_canada import iter_export_jobs

    path = tmp_path / "export.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps(_full_job("11111111-1111-4111-8111-111111111111")) + "\n")
        handle.write('{"job_id": "broken\n')
    with pytest.raises(ValueError, match="Damaged JSONL row"):
        list(iter_export_jobs([path]))


def test_new_archive_file_never_replaces_another(tmp_path: Path):
    """Two pulls in the same second each keep their own file."""
    from scripts.download_headcount_canada import _unused_path

    first = tmp_path / "20261225T075143Z-canada.jsonl.gz"
    first.write_text("a")
    second = _unused_path(first)
    assert second.name == "20261225T075143Z-canada-2.jsonl.gz"
    second.write_text("b")
    assert _unused_path(first).name == "20261225T075143Z-canada-3.jsonl.gz"


def test_api_key_is_sent_only_over_https(monkeypatch):
    """The bearer key never goes to an http:// URL, even on the API host."""
    from scripts import download_headcount_canada as dl

    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "test-key")
    monkeypatch.setenv("HEADCOUNTLABS_BASE_URL", "https://api.example.test")
    assert "Authorization" in dl.request_headers("https://api.example.test/jobs")
    assert "Authorization" not in dl.request_headers("http://api.example.test/jobs")
    with pytest.raises(RuntimeError, match="non-HTTPS"):
        HeadcountClient(session=MagicMock())._request("GET", "http://api.example.test/x")
    monkeypatch.setenv("HEADCOUNTLABS_BASE_URL", "http://api.example.test")
    with pytest.raises(RuntimeError, match="https"):
        dl.base_url()


def _response(status: int, payload: dict | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status
    response.ok = 200 <= status < 300
    response.json.return_value = payload or {}
    response.text = ""
    response.headers = {}
    response.iter_content.return_value = [b""]
    return response


_COMPLETED_EXPORT = {
    "export_id": "exp-1",
    "status": "completed",
    "files": [{"n": 1, "url": "https://files.example-storage.com/exp-1/jobs-1.jsonl.gz"}],
}


@pytest.mark.parametrize(
    ("responses", "message"),
    [
        ([_response(409)], "already has an export running"),
        ([_response(500)], "export create failed"),
        ([_response(201, _COMPLETED_EXPORT), _response(500)], "download failed"),
        (
            [_response(201, {"export_id": "exp-1", "status": "completed", "record_count": 1, "files": []})],
            "no files",
        ),
        (
            [_response(201, {"export_id": "exp-1", "status": "completed", "files": [{"n": 1}]})],
            "incomplete file entry",
        ),
        (
            [_response(201, {**_COMPLETED_EXPORT, "record_count": 1}), _response(200)],
            "promised 1 records but its files hold 0",
        ),
    ],
)
def test_fetch_jobs_raises_instead_of_listing_after_export_failure(
    tmp_path: Path, monkeypatch, responses, message
):
    """A running, failed, or charged export is retried next run, not listed again."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    session = MagicMock()
    session.request.side_effect = responses
    client = HeadcountClient(session=session)
    client.list_jobs = MagicMock()

    with pytest.raises(RuntimeError, match=message):
        client.fetch_jobs(first_seen_since=BASELINE_FIRST_SEEN, first_seen_until=None, dest_dir=tmp_path)
    client.list_jobs.assert_not_called()


@pytest.mark.parametrize("status", [403, 404])
def test_fetch_jobs_lists_when_export_is_unavailable(tmp_path: Path, monkeypatch, status):
    """Keys without export access fall back to list pagination."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    session = MagicMock()
    session.request.return_value = _response(status)
    client = HeadcountClient(session=session)
    client.list_jobs = MagicMock(return_value=[tmp_path / "jobs-list.jsonl.gz"])

    files = client.fetch_jobs(first_seen_since=BASELINE_FIRST_SEEN, first_seen_until=None, dest_dir=tmp_path)

    assert files == [tmp_path / "jobs-list.jsonl.gz"]
    client.list_jobs.assert_called_once()


def test_api_key_is_sent_only_to_the_api_host(monkeypatch):
    """Export file URLs can point at a storage host, which must not receive the key."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    monkeypatch.delenv("HEADCOUNTLABS_BASE_URL", raising=False)
    session = MagicMock()
    session.request.return_value = _response(200)
    client = HeadcountClient(session=session)

    client._request("GET", "/v1/jobs/count")
    assert session.request.call_args.kwargs["headers"]["Authorization"] == "Bearer jc_live_.test"
    client._request("GET", "https://files.example-storage.com/exp-1/jobs-1.jsonl.gz")
    assert "Authorization" not in session.request.call_args.kwargs["headers"]


def test_download_skips_export_when_count_is_zero(tmp_path: Path, monkeypatch):
    """A free count of zero must not spend records on an export."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    client = MagicMock()
    client.count_jobs.return_value = (0, 100000)

    summary = download_canada_jobs(
        data_dir=tmp_path,
        client=client,
        now=datetime(2026, 12, 25, tzinfo=timezone.utc),
    )

    assert summary["count"] == 0
    client.fetch_jobs.assert_not_called()
    state = json.loads((tmp_path / "headcount-canada" / "state.json").read_text())
    assert state["last_count"] == 0
    assert state["last_pull_started_at"] == "2026-12-25T00:00:00Z"


def test_download_refuses_when_count_exceeds_remaining(tmp_path: Path, monkeypatch):
    """Do not start an export that would exceed the monthly allowance."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    client = MagicMock()
    client.count_jobs.return_value = (500, 10)

    try:
        download_canada_jobs(data_dir=tmp_path, client=client)
        raised = False
    except RuntimeError as exc:
        raised = True
        assert "only 10 remain" in str(exc)
    assert raised
    client.fetch_jobs.assert_not_called()


def test_download_saves_only_unknown_jobs(tmp_path: Path, monkeypatch):
    """An export may repeat known jobs; only new job_ids are kept."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    known_id = "11111111-1111-4111-8111-111111111111"
    new_id = "55555555-5555-4555-8555-555555555555"
    (tmp_path / "seed.json").write_text(json.dumps([{"job_id": known_id}]), encoding="utf-8")

    raw_path = tmp_path.parent / f"{tmp_path.name}-export.jsonl.gz"
    _write_jsonl_gz(
        raw_path,
        [
            _full_job(known_id, "Already saved"),
            _full_job(new_id, "Brand new"),
        ],
    )

    client = MagicMock()
    client.count_jobs.return_value = (2, 99998)

    def fake_export(*, first_seen_since, first_seen_until, dest_dir, **_kwargs):
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / "jobs-1.jsonl.gz"
        target.write_bytes(raw_path.read_bytes())
        return [target]

    client.fetch_jobs.side_effect = fake_export

    summary = download_canada_jobs(
        data_dir=tmp_path,
        client=client,
        now=datetime(2026, 12, 25, 8, 0, tzinfo=timezone.utc),
    )

    assert summary["kept"] == 1
    assert summary["skipped_known"] == 1
    rows = _read_jsonl_gz(Path(summary["jobs_path"]))
    assert [row["job_id"] for row in rows] == [new_id]
    known = collect_known_job_ids(tmp_path)
    assert new_id in known
    client.fetch_jobs.assert_called_once()
    kwargs = client.fetch_jobs.call_args.kwargs
    assert kwargs["first_seen_since"] == BASELINE_FIRST_SEEN


def test_second_download_starts_at_previous_run(tmp_path: Path, monkeypatch):
    """A later run asks Headcount only for jobs first seen since the last run."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    client = MagicMock()
    client.count_jobs.return_value = (0, 100000)

    download_canada_jobs(
        data_dir=tmp_path,
        client=client,
        now=datetime(2026, 12, 25, 8, 0, tzinfo=timezone.utc),
    )
    download_canada_jobs(
        data_dir=tmp_path,
        client=client,
        now=datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc),
    )

    assert client.count_jobs.call_args_list[0].kwargs["first_seen_since"] == BASELINE_FIRST_SEEN
    assert client.count_jobs.call_args_list[1].kwargs["first_seen_since"] == "2026-12-25T08:00:00Z"
    client.fetch_jobs.assert_not_called()


def test_dry_run_counts_without_export(tmp_path: Path, monkeypatch):
    """Dry run reports the window and does not export or write state."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    client = MagicMock()
    client.count_jobs.return_value = (12, 100000)

    summary = download_canada_jobs(data_dir=tmp_path, dry_run=True, client=client)

    assert summary["dry_run"] is True
    assert summary["count"] == 12
    client.fetch_jobs.assert_not_called()
    assert not (tmp_path / "headcount-canada" / "state.json").exists()


def test_export_files_with_the_same_part_number_are_both_kept(tmp_path: Path, monkeypatch):
    """Two file entries that share an "n" are saved side by side, not one over the other."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    first_id = "11111111-1111-4111-8111-111111111111"
    second_id = "22222222-2222-4222-8222-222222222222"
    export = {
        "export_id": "exp-1",
        "status": "completed",
        "record_count": 2,
        "files": [
            {"n": 1, "url": "https://files.example-storage.com/exp-1/a.jsonl.gz"},
            {"n": 1, "url": "https://files.example-storage.com/exp-1/b.jsonl.gz"},
        ],
    }
    first = _response(200)
    first.iter_content.return_value = [gzip.compress((json.dumps(_full_job(first_id)) + "\n").encode())]
    second = _response(200)
    second.iter_content.return_value = [gzip.compress((json.dumps(_full_job(second_id)) + "\n").encode())]
    session = MagicMock()
    session.request.side_effect = [_response(201, export), first, second]
    client = HeadcountClient(session=session)

    files = client.export_jobs(first_seen_since=BASELINE_FIRST_SEEN, first_seen_until=None, dest_dir=tmp_path)

    assert len(set(files)) == 2
    saved = {row["job_id"] for path in files for row in _read_jsonl_gz(path)}
    assert saved == {first_id, second_id}


def test_fresh_archive_backfill_replaces_short_nov_30_copies(tmp_path: Path):
    """A rebuilt archive lists its short Nov 30 rows, and the backfill swaps in the full copies."""
    short_id = "33333333-3333-4333-8333-333333333333"
    full_id = "11111111-1111-4111-8111-111111111111"
    extra_id = "44444444-4444-4444-8444-444444444444"
    with zipfile.ZipFile(tmp_path / "headcount-labs-nov-30.zip", "w") as archive:
        archive.writestr(
            "November 30/qc-all-jobs.json",
            json.dumps(
                [
                    {"job_id": short_id, "job_title": "Ingenieur", "description": "Role", "state": "QC"},
                    _full_job(full_id),
                ]
            ),
        )
    normalize_baseline_archive(tmp_path)
    assert load_incomplete_job_ids(tmp_path) == {short_id}

    def fake_fetch(*, dest_dir, state, **_kwargs):
        if state != "QC":
            return []
        target = dest_dir / "jobs-1.jsonl.gz"
        _write_jsonl_gz(target, [_full_job(short_id, "Ingenieur"), _full_job(extra_id, "Brand new")])
        return [target]

    client = MagicMock()
    client.count_jobs.return_value = (2, 100000)
    client.fetch_jobs.side_effect = fake_fetch
    known = collect_known_job_ids(tmp_path)

    summary = backfill_full_records(data_dir=tmp_path, client=client, known=known)

    baseline = {row["job_id"]: row for row in _read_jsonl_gz(baseline_jobs_path(tmp_path))}
    assert is_full_headcount_record(baseline[short_id])
    assert baseline[short_id]["title"]["value"] == "Ingenieur"
    assert summary["kept"] == 1
    assert summary["remaining_incomplete"] == 0
    assert load_incomplete_job_ids(tmp_path) == set()
    assert extra_id in collect_known_job_ids(tmp_path)

    # Rebuilding the baseline brings the short copy back, so the backfill must run again.
    assert load_state(tmp_path).get("full_record_backfill_completed_at")
    baseline_jobs_path(tmp_path).unlink()
    normalize_baseline_archive(tmp_path)
    assert load_incomplete_job_ids(tmp_path) == {short_id}
    state = load_state(tmp_path)
    assert "full_record_backfill_completed_at" not in state
    assert "full_record_backfill_done" not in state

    # The first run's QC file predates the rebuild, so QC is fetched again.
    qc_files = list(jobs_dir(tmp_path).glob("*-qc-full.jsonl.gz"))
    assert qc_files
    for path in qc_files:
        os.utime(path, (1, 1))
    client.fetch_jobs.reset_mock()
    summary = backfill_full_records(data_dir=tmp_path, client=client, known=collect_known_job_ids(tmp_path))
    assert any(call.kwargs.get("state") == "QC" for call in client.fetch_jobs.call_args_list)
    baseline = {row["job_id"]: row for row in _read_jsonl_gz(baseline_jobs_path(tmp_path))}
    assert is_full_headcount_record(baseline[short_id])
    assert load_incomplete_job_ids(tmp_path) == set()


@pytest.mark.parametrize(
    "line",
    ['["not", "a", "job"]', '"just text"', '{"title": {"state": "known", "value": "No id"}}', '{"job_id": "  "}'],
)
def test_export_rows_that_are_not_jobs_fail_the_pull(tmp_path: Path, line):
    """A row that reads fine but is not a usable job stops the pull, like a damaged row."""
    path = tmp_path / "jobs-1.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps(_full_job("11111111-1111-4111-8111-111111111111")) + "\n")
        handle.write(line + "\n")

    with pytest.raises(ValueError):
        list(iter_export_jobs([path]))


def test_list_pagination_fails_on_a_row_that_is_not_a_job(tmp_path: Path, monkeypatch):
    """The list fallback refuses a page row that is not a job object instead of dropping it."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    session = MagicMock()
    session.request.return_value = _response(200, {"data": ["oops"], "next_cursor": None})
    client = HeadcountClient(session=session)

    with pytest.raises(RuntimeError, match="not a job"):
        client.list_jobs(first_seen_since=BASELINE_FIRST_SEEN, first_seen_until=None, dest_dir=tmp_path)


def test_failed_window_keeps_earlier_windows_and_resumes_after_them(tmp_path: Path, monkeypatch):
    """Windows saved before a failure stay saved, and the next pull starts where they ended."""
    monkeypatch.setenv("HEADCOUNTLABS_API_KEY", "jc_live_.test")
    first_id = "11111111-1111-4111-8111-111111111111"
    second_id = "22222222-2222-4222-8222-222222222222"
    windows = [
        (BASELINE_FIRST_SEEN, "2026-12-10T00:00:00Z", 1),
        ("2026-12-10T00:00:00Z", "2026-12-20T00:00:00Z", 1),
    ]
    monkeypatch.setattr(
        "scripts.download_headcount_canada.plan_export_windows", lambda *_a, **_k: list(windows)
    )
    calls: list[str] = []

    def fetch(*, first_seen_since, first_seen_until, dest_dir, **_kwargs):
        calls.append(first_seen_since)
        if first_seen_since == "2026-12-10T00:00:00Z" and len(calls) == 2:
            raise RuntimeError("Headcount export failed: boom")
        target = dest_dir / "jobs-1.jsonl.gz"
        job_id = first_id if first_seen_since == BASELINE_FIRST_SEEN else second_id
        _write_jsonl_gz(target, [_full_job(job_id)])
        return [target]

    client = MagicMock()
    client.count_jobs.return_value = (2, 100000)
    client.fetch_jobs.side_effect = fetch
    started = datetime(2026, 12, 25, 8, 0, tzinfo=timezone.utc)

    with pytest.raises(RuntimeError, match="boom"):
        download_canada_jobs(data_dir=tmp_path, client=client, now=started)

    assert first_id in collect_known_job_ids(tmp_path)
    assert load_state(tmp_path)["last_pull_started_at"] == "2026-12-10T00:00:00Z"
    assert "last_pull_completed_at" not in load_state(tmp_path)

    windows[:] = [("2026-12-10T00:00:00Z", "2026-12-20T00:00:00Z", 1)]
    summary = download_canada_jobs(data_dir=tmp_path, client=client, now=started)

    assert client.count_jobs.call_args_list[-1].kwargs["first_seen_since"] == "2026-12-10T00:00:00Z"
    assert calls == [BASELINE_FIRST_SEEN, "2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z"]
    assert summary["kept"] == 1
    assert load_state(tmp_path)["last_pull_started_at"] == "2026-12-25T08:00:00Z"


def test_backfill_does_not_fetch_a_finished_province_again_after_a_later_failure(tmp_path: Path):
    """QC's full copies all replace short rows (no new file); NT fails; the rerun skips QC."""
    short_id = "33333333-3333-4333-8333-333333333333"
    nt_id = "66666666-6666-4666-8666-666666666666"
    with zipfile.ZipFile(tmp_path / "headcount-labs-nov-30.zip", "w") as archive:
        archive.writestr(
            "November 30/qc-all-jobs.json",
            json.dumps([{"job_id": short_id, "job_title": "Ingenieur", "description": "Role", "state": "QC"}]),
        )
        archive.writestr(
            "November 30/nt-all-jobs.json",
            json.dumps([{"job_id": nt_id, "job_title": "Pilot", "description": "Fly", "state": "NT"}]),
        )
    normalize_baseline_archive(tmp_path)
    fetched: list[str] = []

    def fake_fetch(*, dest_dir, state, **_kwargs):
        fetched.append(state)
        if state == "NT":
            raise RuntimeError("Headcount export failed: boom")
        if state != "QC":
            return []
        target = dest_dir / "jobs-1.jsonl.gz"
        _write_jsonl_gz(target, [_full_job(short_id, "Ingenieur")])
        return [target]

    client = MagicMock()
    client.count_jobs.return_value = (1, 100000)
    client.fetch_jobs.side_effect = fake_fetch

    with pytest.raises(RuntimeError, match="boom"):
        backfill_full_records(data_dir=tmp_path, client=client, known=collect_known_job_ids(tmp_path))
    assert not list((tmp_path / "headcount-canada" / "jobs").glob("*-qc-full.jsonl.gz"))

    client.fetch_jobs.side_effect = lambda **kwargs: fetched.append(kwargs["state"]) or []
    backfill_full_records(data_dir=tmp_path, client=client, known=collect_known_job_ids(tmp_path))

    assert fetched == ["QC", "NT", "NT", "PE"]


@pytest.mark.parametrize("failing", ["write_incomplete_job_ids", "save_state"])
def test_interrupted_rebuild_is_finished_by_the_next_run(tmp_path: Path, monkeypatch, failing):
    """If saving the backfill notes fails, the rebuilt file is not left in place, so a retry rebuilds."""
    import scripts.download_headcount_canada as module

    short_id = "33333333-3333-4333-8333-333333333333"
    with zipfile.ZipFile(tmp_path / "headcount-labs-nov-30.zip", "w") as archive:
        archive.writestr(
            "November 30/qc-all-jobs.json",
            json.dumps([{"job_id": short_id, "job_title": "Ingenieur", "description": "Role", "state": "QC"}]),
        )
    module.save_state(tmp_path, {"full_record_backfill_completed_at": "2026-12-25T08:00:00Z"})
    real = getattr(module, failing)

    def fail_once(*_args, **_kwargs):
        monkeypatch.setattr(module, failing, real)
        raise OSError("disk full")

    monkeypatch.setattr(module, failing, fail_once)

    with pytest.raises(OSError, match="disk full"):
        normalize_baseline_archive(tmp_path)
    assert not baseline_jobs_path(tmp_path).exists()
    assert not list(baseline_jobs_path(tmp_path).parent.glob("*.tmp"))

    normalize_baseline_archive(tmp_path)
    assert load_incomplete_job_ids(tmp_path) == {short_id}
    assert "full_record_backfill_completed_at" not in load_state(tmp_path)

    client = MagicMock()
    client.count_jobs.return_value = (0, 100000)
    backfill_full_records(data_dir=tmp_path, client=client, known=collect_known_job_ids(tmp_path))
    assert [call.kwargs["state"] for call in client.count_jobs.call_args_list] == ["QC", "NT", "PE"]
