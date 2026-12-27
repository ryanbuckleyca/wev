"""Tests for the standalone Headcount Canada archive downloader."""

from __future__ import annotations

import gzip
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

from scripts.download_headcount_canada import (
    BASELINE_FIRST_SEEN,
    EXPORT_INCLUDE,
    LIST_INCLUDE,
    baseline_jobs_path,
    collect_known_job_ids,
    download_canada_jobs,
    first_seen_window,
    is_full_headcount_record,
    jobs_missing_source_data,
    load_dropped_job_ids,
    merge_refreshed_jobs,
    normalize_baseline_archive,
    record_has_source_data,
    record_richness,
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
