#!/usr/bin/env python
"""Download new Canada jobs from Headcount Labs into wev-data/trad-jobs-data.

This is a local archive pull, not a database scrape. Job files are gzipped
JSONL, one job object per line. New API pulls store the full Headcount
record, including company and posting source_data. Older Nov 30 dump rows
are kept even when that dump saved a reduced schema.

The first pull asks for Canada jobs first seen since Nov 30. After a
successful run, the next pull starts at that run's start time. A big pull
is split into windows, each saved as it lands; if a later window fails, the
next pull starts where the last saved window ended. Jobs whose
job_id is already on disk are not saved again. Jobs with no description,
or whose description is ``extraction_failed``, ``source_omitted``, or
``UNAVAILABLE``, are dropped and not saved. If Headcount reports no jobs
in the window, the export is skipped.

Run independently, from the repository root:

    npm run download:headcount-canada
    npm run download:headcount-canada -- --dry-run
    npm run download:headcount-canada -- --normalize-only
    npm run download:headcount-canada -- --refresh-missing-source-data

A full ``npm run scrape:local`` (no ``--source`` or ``--apis``) also calls
this command when HEADCOUNTLABS_API_KEY is set. Remove that call from
``scrape.py`` when the archive pull is no longer needed.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import re
import sys
import tempfile
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator
from urllib.parse import urlencode, urlsplit

import requests

SCRAPER_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRAPER_ROOT.parent
if str(SCRAPER_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRAPER_ROOT))

from settings import ensure_env_loaded  # noqa: E402
from utils.constants import BROWSER_USER_AGENT  # noqa: E402
from utils.log import scraper_log as _log  # noqa: E402

DEFAULT_BASE_URL = "https://api.headcountlabs.com"
DEFAULT_DATA_DIR = REPO_ROOT / "wev-data" / "trad-jobs-data"
ARCHIVE_DIRNAME = "headcount-canada"
JOBS_DIRNAME = "jobs"
BASELINE_JOBS_NAME = "2026-11-30-canada.jsonl.gz"
BASELINE_ZIP_NAME = "headcount-labs-nov-30.zip"
BASELINE_FIRST_SEEN = "2026-11-30T00:00:00Z"
BASELINE_FIRST_SEEN_UNTIL = "2026-11-30T00:00:00Z"
INCOMPLETE_IDS_NAME = "incomplete-job-ids.txt"
DROPPED_IDS_NAME = "dropped-job-ids.txt"
BACKFILL_STATES = ("QC", "NT", "PE")
EXPORT_MAX_RECORDS = 100_000
# company adds the linked employer record; source_data adds employment_type
# and the other allowlisted posting metadata the Dec 25 pulls left out.
EXPORT_INCLUDE = ["company", "source_data"]
LIST_INCLUDE = "company,source_data"
POLL_SECONDS = 10
EXPORT_TIMEOUT_SECONDS = 45 * 60
REQUEST_TIMEOUT = 90
JOB_ID_RE = re.compile(r'"job_id"\s*:\s*"([0-9a-fA-F-]{36})"')
JOB_FILE_SUFFIXES = (".json", ".jsonl", ".jsonl.gz", ".zip")


def utc_now() -> datetime:
    """Return the current UTC time."""
    return datetime.now(timezone.utc)


def isoformat_z(value: datetime) -> str:
    """Format a datetime as an RFC 3339 UTC timestamp."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    """Parse an RFC 3339 timestamp, accepting a trailing Z."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def archive_dir(data_dir: Path) -> Path:
    """Return the Headcount Canada archive directory."""
    return data_dir / ARCHIVE_DIRNAME


def jobs_dir(data_dir: Path) -> Path:
    """Return the directory of canonical gzipped JSONL job files."""
    return archive_dir(data_dir) / JOBS_DIRNAME


def baseline_jobs_path(data_dir: Path) -> Path:
    """Return the normalized Nov 30 Canada jobs file."""
    return jobs_dir(data_dir) / BASELINE_JOBS_NAME


def known_ids_path(data_dir: Path) -> Path:
    """Return the cached known job_id list path."""
    return archive_dir(data_dir) / "known-job-ids.txt"


def _count_rows(path: Path) -> int:
    """Count non-blank lines in a gzipped JSONL file."""
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return sum(1 for line in handle if line.strip())


def incomplete_ids_path(data_dir: Path) -> Path:
    """Return the list of job_ids that still lack a full Headcount record."""
    return archive_dir(data_dir) / INCOMPLETE_IDS_NAME


def dropped_ids_path(data_dir: Path) -> Path:
    """Return the list of job_ids dropped for unusable descriptions."""
    return archive_dir(data_dir) / DROPPED_IDS_NAME


def state_path(data_dir: Path) -> Path:
    """Return the archive state path."""
    return archive_dir(data_dir) / "state.json"


def load_state(data_dir: Path) -> dict[str, Any]:
    """Load archive state, or an empty dict when none exists."""
    path = state_path(data_dir)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _tmp_path(path: Path) -> Path:
    """Return a sibling temp path, unique to this writer, used before replace()."""
    return path.with_name(f"{path.name}.{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp")


def _unused_path(path: Path) -> Path:
    """Return path, or path with -2, -3… added, so a new archive file never replaces another."""
    if not path.exists():
        return path
    stem, suffixes = path.name.split(".", 1)
    index = 2
    while True:
        candidate = path.with_name(f"{stem}-{index}.{suffixes}")
        if not candidate.exists():
            return candidate
        index += 1


def write_text_atomic(path: Path, text: str) -> None:
    """Write text to a temp file, then move it over path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = _tmp_path(path)
    tmp_path.write_text(text, encoding="utf-8")
    tmp_path.replace(path)


def save_state(data_dir: Path, state: dict[str, Any]) -> None:
    """Write archive state."""
    write_text_atomic(state_path(data_dir), json.dumps(state, indent=2) + "\n")


def _job_ids_from_text(text: str) -> set[str]:
    """Extract Headcount job_id values from JSON or JSONL text."""
    return set(JOB_ID_RE.findall(text))


def _read_bytes_as_text(raw: bytes, *, gzipped: bool) -> str:
    """Decode JSON bytes, gunzipping when needed."""
    if gzipped:
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def is_flattened_job(record: dict[str, Any]) -> bool:
    """Return True for the reduced Nov 30 Quebec dump schema."""
    return "job_title" in record and "title" not in record


def is_full_headcount_record(record: dict[str, Any]) -> bool:
    """Return True when a job object is a complete Headcount record."""
    if is_flattened_job(record):
        return False
    if not str(record.get("job_id") or "").strip():
        return False
    if not record.get("job_first_seen_at"):
        return False
    if not isinstance(record.get("postings"), list):
        return False
    return isinstance(record.get("title"), dict)


def record_has_source_data(record: dict[str, Any]) -> bool:
    """Return True when any posting kept Headcount source_data."""
    for posting in record.get("postings") or []:
        if isinstance(posting, dict) and posting.get("source_data"):
            return True
    return False


def record_richness(record: dict[str, Any]) -> int:
    """Score a job record so dedupe keeps the fullest copy."""
    if not str(record.get("job_id") or "").strip():
        return 0
    if is_full_headcount_record(record):
        score = 20 + len(record)
        if record.get("company"):
            score += 3
        if record_has_source_data(record):
            score += 5
        return score
    if is_flattened_job(record):
        return 1 + len(record)
    return 10 + len(record)


def iter_json_array(text_fp: io.TextIOBase) -> Iterator[Any]:
    """Yield values from a JSON array stream without loading the whole file."""
    decoder = json.JSONDecoder()
    buf = ""
    started = False
    while True:
        if not started:
            while True:
                buf = buf.lstrip()
                if buf:
                    break
                chunk = text_fp.read(1 << 16)
                if not chunk:
                    raise ValueError("JSON array is empty or truncated")
                buf += chunk
            if buf[0] != "[":
                raise ValueError("Expected a JSON array")
            buf = buf[1:]
            started = True

        while True:
            buf = buf.lstrip()
            if buf.startswith(","):
                buf = buf[1:]
                continue
            if buf.startswith("]"):
                return
            if buf:
                try:
                    value, index = decoder.raw_decode(buf)
                except json.JSONDecodeError:
                    chunk = text_fp.read(1 << 16)
                    if not chunk:
                        raise
                    buf += chunk
                    continue
                yield value
                buf = buf[index:]
                break
            chunk = text_fp.read(1 << 16)
            if not chunk:
                raise ValueError("JSON array ended before closing ']'")
            buf += chunk


def iter_jobs_from_text_stream(
    text_fp: io.TextIOBase, *, json_array: bool, strict: bool = False
) -> Iterator[dict[str, Any]]:
    """Yield job objects from a JSON array or JSONL text stream.

    strict raises on a damaged JSONL row instead of skipping it; downloaded
    exports use it so a pull never moves its checkpoint past a lost job.
    """
    if json_array:
        for item in iter_json_array(text_fp):
            if isinstance(item, dict):
                yield item
            elif strict:
                raise ValueError("Export array holds a value that is not a job object")
        return
    for line in text_fp:
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line, strict=False)
        except json.JSONDecodeError as exc:
            if strict:
                raise ValueError(f"Damaged JSONL row in export: {exc}") from exc
            continue
        if isinstance(record, dict):
            yield record
        elif strict:
            raise ValueError(f"Export row is not a job object: {line[:80]}")


def _is_json_array_name(name: str) -> bool:
    """Return True when a dump file is a .json array rather than JSONL."""
    lower = name.lower()
    return lower.endswith(".json") and not lower.endswith(".jsonl")


def iter_jobs_from_binary(
    raw_fp: Any, *, name: str, strict: bool = False
) -> Iterator[dict[str, Any]]:
    """Yield job objects from one dump file handle."""
    lower = name.lower()
    gzipped = lower.endswith(".gz")
    payload = gzip.GzipFile(fileobj=raw_fp) if gzipped else raw_fp
    text_fp = io.TextIOWrapper(payload, encoding="utf-8", errors="replace")
    try:
        yield from iter_jobs_from_text_stream(
            text_fp,
            json_array=_is_json_array_name(lower[:-3] if gzipped else lower),
            strict=strict,
        )
    finally:
        text_fp.detach()


def iter_jobs_from_path(path: Path, *, strict: bool = False) -> Iterator[dict[str, Any]]:
    """Yield job objects from a dump file or zip archive."""
    name = path.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            for member in archive.namelist():
                lower = member.lower()
                if not lower.endswith((".json", ".jsonl", ".jsonl.gz")):
                    continue
                with archive.open(member) as handle:
                    yield from iter_jobs_from_binary(handle, name=member, strict=strict)
        return
    with path.open("rb") as handle:
        yield from iter_jobs_from_binary(handle, name=path.name, strict=strict)


def iter_baseline_sources(data_dir: Path) -> Iterator[Path]:
    """Yield original Nov 30 dump files that should be normalized."""
    zip_path = data_dir / BASELINE_ZIP_NAME
    if zip_path.exists():
        yield zip_path
    extracted = data_dir / "November 30"
    if extracted.is_dir():
        for path in sorted(extracted.rglob("*")):
            if path.is_file() and path.name.lower().endswith((".json", ".jsonl", ".jsonl.gz")):
                yield path


def write_incomplete_job_ids(data_dir: Path, incomplete: set[str]) -> None:
    """Persist job_ids that still need a full Headcount record."""
    write_text_atomic(
        incomplete_ids_path(data_dir), "".join(f"{job_id}\n" for job_id in sorted(incomplete))
    )


def load_incomplete_job_ids(data_dir: Path) -> set[str]:
    """Load job_ids that still lack a full Headcount record."""
    path = incomplete_ids_path(data_dir)
    if not path.exists():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def load_dropped_job_ids(data_dir: Path) -> set[str]:
    """Load job_ids dropped because the description cannot be used."""
    path = dropped_ids_path(data_dir)
    if not path.exists():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def write_dropped_job_ids(data_dir: Path, dropped: set[str]) -> None:
    """Persist job_ids dropped for unusable descriptions."""
    write_text_atomic(
        dropped_ids_path(data_dir), "".join(f"{job_id}\n" for job_id in sorted(dropped))
    )


def _description_value(record: dict[str, Any]) -> str:
    """Return the plain description text from a Headcount or flattened row."""
    raw = record.get("description")
    if isinstance(raw, dict) and "state" in raw:
        if raw.get("state") in {"known", "derived"}:
            value = raw.get("value")
            return value if isinstance(value, str) else ("" if value is None else str(value))
        return ""
    if isinstance(raw, str):
        return raw
    return "" if raw is None else str(raw)


def unusable_description_reason(record: dict[str, Any]) -> str | None:
    """Return why a job description cannot be used, or None when it can."""
    raw = record.get("description")
    if isinstance(raw, dict) and raw.get("state") == "extraction_failed":
        return "extraction_failed"
    if isinstance(raw, dict) and raw.get("state") == "source_omitted":
        return "source_omitted"
    text = " ".join(_description_value(record).split())
    if text.upper() == "UNAVAILABLE":
        return "unavailable"
    if not text:
        return "no_description"
    return None


def baseline_needs_rebuild(data_dir: Path) -> bool:
    """Return True when the canonical Nov 30 file is missing."""
    return not baseline_jobs_path(data_dir).exists()


def normalize_baseline_archive(data_dir: Path) -> Path | None:
    """Rewrite the Nov 30 dump as one deduped Canada jsonl.gz file.

    Every unique job_id is kept. When the same job appears more than once,
    the fullest available copy is stored.
    """
    out_path = baseline_jobs_path(data_dir)
    if out_path.exists() and not baseline_needs_rebuild(data_dir):
        return out_path

    sources = list(iter_baseline_sources(data_dir))
    if not sources:
        return out_path if out_path.exists() else None

    _log("Normalizing Nov 30 Headcount dump into gzipped JSONL...")
    winners: dict[str, tuple[int, int]] = {}
    sequence = 0
    for source in sources:
        for record in iter_jobs_from_path(source):
            job_id = str(record.get("job_id") or "").strip().lower()
            score = record_richness(record)
            if job_id and score:
                previous = winners.get(job_id)
                if previous is None or score > previous[0]:
                    winners[job_id] = (score, sequence)
            sequence += 1

    jobs_dir(data_dir).mkdir(parents=True, exist_ok=True)
    tmp_path = _tmp_path(out_path)
    written: set[str] = set()
    incomplete: set[str] = set()
    sequence = 0
    with gzip.open(tmp_path, "wt", encoding="utf-8") as handle:
        for source in sources:
            for record in iter_jobs_from_path(source):
                job_id = str(record.get("job_id") or "").strip().lower()
                if not job_id or job_id in written:
                    sequence += 1
                    continue
                winner = winners.get(job_id)
                if winner is None or winner[1] != sequence:
                    sequence += 1
                    continue
                stored = dict(record)
                stored["job_id"] = job_id
                handle.write(json.dumps(stored, ensure_ascii=False) + "\n")
                written.add(job_id)
                if not is_full_headcount_record(stored):
                    incomplete.add(job_id)
                sequence += 1
    # Save the backfill's notes before the new file goes in place: if a save
    # fails, the file stays missing and the next run rebuilds from scratch.
    try:
        # The full-record backfill reads this list to fetch the short copies again in full.
        write_incomplete_job_ids(data_dir, incomplete)
        # The rebuilt file holds the short copies again, so the backfill runs again.
        state = load_state(data_dir)
        backfill_keys = ("full_record_backfill_completed_at", "full_record_backfill_done")
        if any(key in state for key in backfill_keys):
            for key in backfill_keys:
                state.pop(key, None)
            save_state(data_dir, state)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    tmp_path.replace(out_path)
    known = set()
    if known_ids_path(data_dir).exists():
        known = {
            line.strip()
            for line in known_ids_path(data_dir).read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
    known.update(written)
    write_known_job_ids(data_dir, known)
    _log(f"Wrote {len(written)} unique Nov 30 jobs to {out_path}")
    return out_path


def iter_canonical_job_files(data_dir: Path) -> Iterator[Path]:
    """Yield canonical gzipped JSONL job files."""
    directory = jobs_dir(data_dir)
    if not directory.exists():
        return
    for path in sorted(directory.glob("*.jsonl.gz")):
        if path.is_file():
            yield path


def iter_job_source_files(data_dir: Path) -> Iterable[Path]:
    """Yield local Headcount dump files that may contain job_id values."""
    if not data_dir.exists():
        return
    for path in sorted(data_dir.rglob("*")):
        if not path.is_file():
            continue
        name = path.name.lower()
        if name.endswith(JOB_FILE_SUFFIXES):
            yield path


def collect_known_job_ids(data_dir: Path) -> set[str]:
    """Load known job_ids from the cache, or rebuild it from local dumps."""
    dropped = load_dropped_job_ids(data_dir)
    cache = known_ids_path(data_dir)
    if cache.exists():
        known = {line.strip() for line in cache.read_text(encoding="utf-8").splitlines() if line.strip()}
        # An archive file written after the cache (a pull that stopped before
        # updating it) still counts, so the next pull doesn't save those jobs again.
        cached_at = cache.stat().st_mtime
        newer: set[str] = set()
        for path in iter_canonical_job_files(data_dir):
            if path.stat().st_mtime >= cached_at:
                newer.update(job_ids_from_path(path))
        if newer - known:
            known.update(newer)
            write_known_job_ids(data_dir, known)
        known.update(dropped)
        return known

    known: set[str] = set()
    canonical = list(iter_canonical_job_files(data_dir))
    sources = canonical or list(iter_job_source_files(data_dir))
    for path in sources:
        known.update(job_ids_from_path(path))
    known.update(dropped)
    write_known_job_ids(data_dir, known)
    return known


def job_ids_from_path(path: Path) -> set[str]:
    """Extract job_ids from one dump file or zip archive."""
    name = path.name.lower()
    if name.endswith(".zip"):
        found: set[str] = set()
        with zipfile.ZipFile(path) as archive:
            for member in archive.namelist():
                lower = member.lower()
                if not lower.endswith((".json", ".jsonl", ".jsonl.gz")):
                    continue
                raw = archive.read(member)
                found.update(
                    _job_ids_from_text(
                        _read_bytes_as_text(raw, gzipped=lower.endswith(".gz"))
                    )
                )
        return found
    raw = path.read_bytes()
    return _job_ids_from_text(_read_bytes_as_text(raw, gzipped=name.endswith(".gz")))


def write_known_job_ids(data_dir: Path, known: set[str]) -> None:
    """Persist the known job_id cache."""
    write_text_atomic(known_ids_path(data_dir), "".join(f"{job_id}\n" for job_id in sorted(known)))


def first_seen_window(state: dict[str, Any]) -> tuple[str, str | None]:
    """Return the first_seen_since value for the next pull.

    The first pull starts at the Nov 30 baseline. Later pulls start at the
    previous successful run, so Headcount is asked only for jobs first seen
    since then. Local job_id checks drop anything already saved.
    """
    last_started = state.get("last_pull_started_at")
    if not last_started:
        return BASELINE_FIRST_SEEN, None
    return str(last_started), None


def api_key() -> str:
    """Return the Headcount API key or raise when unset."""
    key = (os.environ.get("HEADCOUNTLABS_API_KEY") or "").strip()
    if not key:
        raise RuntimeError(
            "HEADCOUNTLABS_API_KEY is not set. Create a key at "
            "https://api.headcountlabs.com/data/keys and add it to .env."
        )
    return key


def base_url() -> str:
    """Return the Headcount API base URL, which must use HTTPS."""
    url = (os.environ.get("HEADCOUNTLABS_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    if urlsplit(url).scheme != "https":
        raise RuntimeError(f"HEADCOUNTLABS_BASE_URL must start with https:// (got {url!r}).")
    return url


def request_headers(url: str) -> dict[str, str]:
    """Request headers, with bearer auth only for the Headcount API host."""
    headers = {
        "User-Agent": BROWSER_USER_AGENT,
        "Accept": "application/json",
    }
    target = urlsplit(url)
    if target.scheme == "https" and target.netloc == urlsplit(base_url()).netloc:
        headers["Authorization"] = f"Bearer {api_key()}"
    return headers


def _records_remaining(headers: Any) -> int | None:
    """Read the remaining monthly record allowance from response headers."""
    raw = headers.get("X-Data-Records-Remaining") or headers.get("x-data-records-remaining")
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


class ExportUnavailableError(RuntimeError):
    """The export endpoint refused the request, so list pagination is used instead."""


class HeadcountClient:
    """Tiny Headcount Labs client for counts and bulk exports."""

    def __init__(self, session: requests.Session | None = None):
        """Create a client, optionally with an injected session for tests."""
        self.session = session or requests.Session()

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        """Send one API request, retrying 429/503 with bounded backoff."""
        url = path if path.startswith("http") else f"{base_url()}{path}"
        if urlsplit(url).scheme != "https":
            raise RuntimeError(f"Refusing a non-HTTPS Headcount URL: {url}")
        headers = request_headers(url)
        last_error: Exception | None = None
        for attempt in range(1, 5):
            try:
                response = self.session.request(
                    method,
                    url,
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                    **kwargs,
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt >= 4:
                    break
                time.sleep(min(8.0, 0.5 * (2 ** (attempt - 1))))
                continue
            if response.status_code in (429, 502, 503, 504) and attempt < 4:
                wait = response.headers.get("Retry-After")
                try:
                    delay = min(120.0, float(wait)) if wait else min(8.0, 0.5 * (2 ** (attempt - 1)))
                except ValueError:
                    delay = min(8.0, 0.5 * (2 ** (attempt - 1)))
                time.sleep(delay)
                continue
            return response
        raise RuntimeError(f"Headcount request failed: {last_error}")

    def count_jobs(
        self,
        *,
        first_seen_since: str | None = None,
        first_seen_until: str | None = None,
        state: str | None = None,
    ) -> tuple[int, int | None]:
        """Count Canada jobs in the first-seen window. Counts cost no records."""
        params: dict[str, str] = {"country": "CA"}
        if first_seen_since:
            params["first_seen_since"] = first_seen_since
        if first_seen_until:
            params["first_seen_until"] = first_seen_until
        if state:
            params["state"] = state
        response = self._request("GET", f"/v1/jobs/count?{urlencode(params)}")
        if not response.ok:
            raise RuntimeError(f"Headcount count failed: {response.status_code} {response.text}")
        payload = response.json()
        count = int(payload.get("count") or 0)
        return count, _records_remaining(response.headers)

    def export_jobs(
        self,
        *,
        first_seen_since: str | None,
        first_seen_until: str | None,
        dest_dir: Path,
        state: str | None = None,
    ) -> list[Path]:
        """Create, wait for, and download one full-record Canada export."""
        body: dict[str, Any] = {
            "country": "CA",
            "include": list(EXPORT_INCLUDE),
            "max_records": EXPORT_MAX_RECORDS,
        }
        if first_seen_since:
            body["first_seen_since"] = first_seen_since
        if first_seen_until:
            body["first_seen_until"] = first_seen_until
        if state:
            body["state"] = state
        job: dict[str, Any] = {}
        export_id = None
        last_error = "unknown"
        for attempt in range(1, 4):
            created = self._request("POST", "/v1/jobs/exports", json=body)
            if created.status_code == 409:
                raise RuntimeError(
                    "Headcount already has an export running. Wait for it to finish, then retry."
                )
            if created.status_code in (403, 404):
                raise ExportUnavailableError(
                    f"Headcount export create failed: {created.status_code} {created.text}"
                )
            if not created.ok:
                raise RuntimeError(
                    f"Headcount export create failed: {created.status_code} {created.text}"
                )
            job = created.json()
            export_id = job.get("export_id")
            if not export_id:
                raise RuntimeError(f"Headcount export create returned no export_id: {job}")

            started = time.monotonic()
            while job.get("status") in {"queued", "running"}:
                if time.monotonic() - started > EXPORT_TIMEOUT_SECONDS:
                    raise RuntimeError(f"Headcount export {export_id} timed out")
                _log(
                    f"Headcount export {export_id}: {job.get('status')} "
                    f"({job.get('record_count', 'pending')} records)"
                )
                time.sleep(POLL_SECONDS)
                polled = self._request("GET", f"/v1/jobs/exports/{export_id}")
                if not polled.ok:
                    raise RuntimeError(
                        f"Headcount export poll failed: {polled.status_code} {polled.text}"
                    )
                job = polled.json()

            if job.get("status") == "completed":
                break
            last_error = str(job.get("error") or job.get("status"))
            _log(f"Headcount export {export_id} failed ({last_error}); retry {attempt}/3")
        else:
            raise RuntimeError(f"Headcount export failed: {last_error}")

        dest_dir.mkdir(parents=True, exist_ok=True)
        files: list[Path] = []
        parts = job.get("files") or []
        if not parts and int(job.get("record_count") or 0) > 0:
            # Saving nothing here would still move the checkpoint past these jobs.
            raise RuntimeError(
                f"Headcount export {export_id} lists {job.get('record_count')} records but no files"
            )
        for position, item in enumerate(parts, start=1):
            url = item.get("url")
            number = item.get("n")
            if not url or number is None:
                raise RuntimeError(f"Headcount export {export_id} has an incomplete file entry: {item}")
            # Named by position, not by "n": two entries with the same n must not overwrite each other.
            out_path = dest_dir / f"jobs-{position}.jsonl.gz"
            download = self._request("GET", url, stream=True)
            if not download.ok:
                raise RuntimeError(
                    f"Headcount export download failed: {download.status_code} {download.text}"
                )
            with out_path.open("wb") as handle:
                for chunk in download.iter_content(1 << 20):
                    if chunk:
                        handle.write(chunk)
            files.append(out_path)
        expected = int(job.get("record_count") or 0)
        rows = sum(_count_rows(path) for path in files)
        if rows < expected:
            # An empty or cut-short file would still move the checkpoint past these jobs.
            raise RuntimeError(
                f"Headcount export {export_id} promised {expected} records but its files hold {rows}"
            )
        return files

    def list_jobs(
        self,
        *,
        first_seen_since: str | None,
        first_seen_until: str | None,
        dest_dir: Path,
        state: str | None = None,
    ) -> list[Path]:
        """Page through GET /v1/jobs and write full records when export is unavailable."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        out_path = dest_dir / "jobs-list.jsonl.gz"
        params: dict[str, str] = {
            "country": "CA",
            "include": LIST_INCLUDE,
            "limit": "250",
        }
        if first_seen_since:
            params["first_seen_since"] = first_seen_since
        if first_seen_until:
            params["first_seen_until"] = first_seen_until
        if state:
            params["state"] = state

        written = 0
        cursor = None
        with gzip.open(out_path, "wt", encoding="utf-8") as handle:
            while True:
                page_params = dict(params)
                if cursor:
                    page_params["cursor"] = cursor
                response = self._request("GET", f"/v1/jobs?{urlencode(page_params)}")
                if not response.ok:
                    raise RuntimeError(
                        f"Headcount list failed: {response.status_code} {response.text}"
                    )
                payload = response.json()
                rows = payload.get("data") or []
                for record in rows:
                    if not isinstance(record, dict):
                        raise RuntimeError(f"Headcount list returned a row that is not a job: {record!r}")
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                    written += 1
                cursor = payload.get("next_cursor")
                _log(f"Listed {written} Headcount jobs so far")
                if not cursor:
                    break
                time.sleep(1.0)
        return [out_path]

    def fetch_jobs(
        self,
        *,
        first_seen_since: str | None,
        first_seen_until: str | None,
        dest_dir: Path,
        state: str | None = None,
    ) -> list[Path]:
        """Export full job records, listing them instead when exports are unavailable.

        Other export failures raise: the export may still finish and be charged,
        so listing the same window could spend the allowance twice.
        """
        try:
            return self.export_jobs(
                first_seen_since=first_seen_since,
                first_seen_until=first_seen_until,
                dest_dir=dest_dir,
                state=state,
            )
        except ExportUnavailableError as exc:
            _log(f"Headcount export unavailable ({exc}); listing full records instead")
            return self.list_jobs(
                first_seen_since=first_seen_since,
                first_seen_until=first_seen_until,
                dest_dir=dest_dir,
                state=state,
            )


def iter_export_jobs(paths: Iterable[Path]) -> Iterable[dict[str, Any]]:
    """Yield job objects from downloaded export JSONL files.

    A row that is not a job, or has no job_id, fails the pull like a damaged
    row: skipping it would move the checkpoint past a job never saved.
    """
    for path in paths:
        for record in iter_jobs_from_path(path, strict=True):
            if not str(record.get("job_id") or "").strip():
                raise ValueError(f"Export row in {path.name} has no job_id")
            yield record


def save_new_jobs(
    records: Iterable[dict[str, Any]],
    *,
    known: set[str],
    out_path: Path,
    dropped: set[str] | None = None,
) -> tuple[int, int]:
    """Write jobs whose job_id is not already known. Return (kept, skipped)."""
    kept = 0
    skipped = 0
    dropped_ids = dropped if dropped is not None else set()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = _tmp_path(out_path)
    try:
        with gzip.open(tmp_path, "wt", encoding="utf-8") as handle:
            seen_this_pull: set[str] = set()
            for record in records:
                job_id = str(record.get("job_id") or "").strip().lower()
                if not job_id or job_id in known or job_id in seen_this_pull:
                    skipped += 1
                    continue
                if unusable_description_reason(record):
                    skipped += 1
                    known.add(job_id)
                    dropped_ids.add(job_id)
                    seen_this_pull.add(job_id)
                    continue
                stored = dict(record)
                stored["job_id"] = job_id
                handle.write(json.dumps(stored, ensure_ascii=False) + "\n")
                seen_this_pull.add(job_id)
                known.add(job_id)
                kept += 1
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    if kept == 0:
        tmp_path.unlink(missing_ok=True)
    else:
        tmp_path.replace(out_path)
    return kept, skipped


def copy_missing_source_data(record: dict[str, Any], refreshed: dict[str, Any]) -> bool:
    """Copy posting source_data from a refreshed copy by posting_id. Return True if any."""
    source_data = {
        posting.get("posting_id"): posting["source_data"]
        for posting in refreshed.get("postings") or []
        if isinstance(posting, dict) and posting.get("posting_id") and posting.get("source_data")
    }
    copied = False
    for posting in record.get("postings") or []:
        if not isinstance(posting, dict) or posting.get("source_data"):
            continue
        value = source_data.get(posting.get("posting_id"))
        if value:
            posting["source_data"] = value
            copied = True
    return copied


def merge_refreshed_jobs(
    data_dir: Path,
    records: Iterable[dict[str, Any]],
) -> tuple[int, int]:
    """Replace archived jobs with a fuller refreshed copy. Return (updated, seen).

    A refreshed copy whose description is no longer usable never replaces a
    usable one; only its posting source_data is copied over.
    """
    refreshed: dict[str, dict[str, Any]] = {}
    for record in records:
        job_id = str(record.get("job_id") or "").strip().lower()
        if not job_id:
            continue
        stored = dict(record)
        stored["job_id"] = job_id
        previous = refreshed.get(job_id)
        if previous is None or record_richness(stored) >= record_richness(previous):
            if previous is not None:
                copy_missing_source_data(stored, previous)
            refreshed[job_id] = stored
        else:
            copy_missing_source_data(previous, stored)

    updated = 0
    for path in iter_canonical_job_files(data_dir):
        rows = list(iter_jobs_from_path(path))
        changed = False
        rewritten: list[dict[str, Any]] = []
        for record in rows:
            job_id = str(record.get("job_id") or "").strip().lower()
            replacement = refreshed.get(job_id)
            if replacement is None:
                rewritten.append(record)
            elif unusable_description_reason(replacement) and not unusable_description_reason(
                record
            ):
                if copy_missing_source_data(record, replacement):
                    updated += 1
                    changed = True
                rewritten.append(record)
            elif record_richness(replacement) > record_richness(record):
                # Keep source_data that only the archived copy has.
                copy_missing_source_data(replacement, record)
                rewritten.append(replacement)
                updated += 1
                changed = True
            else:
                # Not richer overall, but it may still fill in missing source_data.
                if copy_missing_source_data(record, replacement):
                    updated += 1
                    changed = True
                rewritten.append(record)
        if not changed:
            continue
        tmp_path = _tmp_path(path)
        with gzip.open(tmp_path, "wt", encoding="utf-8") as handle:
            for record in rewritten:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        tmp_path.replace(path)
    return updated, len(refreshed)


def jobs_missing_source_data(data_dir: Path) -> set[str]:
    """Return archived job_ids whose stored record has no posting source_data."""
    missing: set[str] = set()
    for path in iter_canonical_job_files(data_dir):
        for record in iter_jobs_from_path(path):
            job_id = str(record.get("job_id") or "").strip().lower()
            if job_id and not record_has_source_data(record):
                missing.add(job_id)
    return missing


def plan_refresh_windows(
    client: HeadcountClient,
    *,
    remaining: int | None,
    now: datetime | None = None,
) -> list[tuple[str, str | None, int]]:
    """Plan currently open Canada windows that fit in the remaining allowance.

    Recent first-seen windows are preferred, because those jobs are the ones
    most likely to still be open and missing source_data from the Dec 25 pulls.
    """
    end = now or utc_now()
    windows: list[tuple[str, str | None, int]] = []
    cursor_end = end
    leftover = remaining
    # Walk backward one UTC day at a time, then stop when the next day no longer fits.
    for _ in range(60):
        start = cursor_end - timedelta(days=1)
        since = isoformat_z(start)
        # Windows share their boundary instant rather than leave a gap: a job
        # first seen exactly then may be fetched twice, and the merge keeps one.
        until = isoformat_z(cursor_end)
        count, window_remaining = client.count_jobs(
            first_seen_since=since,
            first_seen_until=until,
        )
        if leftover is None:
            leftover = window_remaining
        if count == 0:
            cursor_end = start
            continue
        if leftover is not None and count > leftover:
            break
        windows.append((since, until, count))
        if leftover is not None:
            leftover -= count
            if leftover <= 0:
                break
        cursor_end = start
    windows.reverse()
    return windows


def refresh_missing_source_data(
    *,
    data_dir: Path,
    client: HeadcountClient,
    known: set[str],
    dropped: set[str] | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Re-fetch currently open jobs and merge source_data into archived records.

    The refresh may cover only the most recent days, so it does not move the
    normal pull's last_pull_started_at checkpoint.
    """
    missing_before = jobs_missing_source_data(data_dir)
    count, remaining = client.count_jobs()
    _log(f"Headcount currently open Canada jobs: {count}")
    if remaining is not None:
        _log(f"Headcount records remaining this month: {remaining}")
    windows = plan_refresh_windows(client, remaining=remaining, now=now)
    planned_total = sum(item[2] for item in windows)
    summary: dict[str, Any] = {
        "missing_source_data_before": len(missing_before),
        "planned_records": planned_total,
        "remaining_before": remaining,
        "updated": 0,
        "kept_new": 0,
        "dry_run": dry_run,
        "windows": [
            {"first_seen_since": since, "first_seen_until": until, "count": window_count}
            for since, until, window_count in windows
        ],
    }
    _log(
        f"{len(missing_before)} archived jobs are missing source_data; "
        f"refresh plan covers {planned_total} currently open jobs"
    )
    if dry_run or not windows:
        summary["missing_source_data_after"] = len(missing_before)
        return summary

    dropped_ids = dropped if dropped is not None else load_dropped_job_ids(data_dir)
    stamp = (now or utc_now()).strftime("%Y%m%dT%H%M%SZ")
    new_path = _unused_path(jobs_dir(data_dir) / f"{stamp}-canada-source-data.jsonl.gz")
    updated_total = 0
    kept_total = 0
    with tempfile.TemporaryDirectory(prefix="headcount-canada-refresh-") as tmp:
        raw_dir = Path(tmp)
        files: list[Path] = []
        for index, (window_since, window_until, window_count) in enumerate(windows, start=1):
            _log(
                f"Refresh window {index}/{len(windows)}: {window_count} jobs "
                f"from {window_since} until {window_until}"
            )
            files.extend(
                client.fetch_jobs(
                    first_seen_since=window_since,
                    first_seen_until=window_until,
                    dest_dir=raw_dir / f"window-{index}",
                )
            )
        refreshed = list(iter_export_jobs(files))
        updated_total, _seen = merge_refreshed_jobs(data_dir, refreshed)
        kept_total, _skipped = save_new_jobs(
            refreshed,
            known=known,
            out_path=new_path,
            dropped=dropped_ids,
        )
    write_known_job_ids(data_dir, known)
    write_dropped_job_ids(data_dir, dropped_ids)
    missing_after = jobs_missing_source_data(data_dir)
    state = load_state(data_dir)
    state.update(
        {
            "source_data_refresh_completed_at": isoformat_z(utc_now()),
            "source_data_refresh_updated": updated_total,
            "source_data_refresh_kept_new": kept_total,
            "missing_source_data_count": len(missing_after),
            "known_job_count": len(known - dropped_ids),
            "dropped_job_count": len(dropped_ids),
        }
    )
    save_state(data_dir, state)
    summary.update(
        {
            "updated": updated_total,
            "kept_new": kept_total,
            "missing_source_data_after": len(missing_after),
            "jobs_path": str(new_path) if kept_total else None,
        }
    )
    _log(
        f"Updated {updated_total} archived jobs with refreshed Headcount records; "
        f"saved {kept_total} new jobs; {len(missing_after)} still missing source_data"
    )
    return summary


def plan_export_windows(
    client: HeadcountClient,
    *,
    first_seen_since: str,
    first_seen_until: str | None,
    remaining: int | None,
) -> list[tuple[str, str | None, int]]:
    """Return export windows that each fit in one Headcount export.

    Counts are free, so an oversized window is split in half and recounted
    until every slice is at most 100,000 jobs.
    """
    count, window_remaining = client.count_jobs(
        first_seen_since=first_seen_since,
        first_seen_until=first_seen_until,
    )
    if remaining is None:
        remaining = window_remaining
    if count == 0:
        return []
    if remaining is not None and count > remaining:
        raise RuntimeError(
            f"This pull needs {count} records, but only {remaining} remain "
            "in the monthly Headcount allowance. Wait for the reset or narrow the window."
        )
    if count <= EXPORT_MAX_RECORDS:
        return [(first_seen_since, first_seen_until, count)]

    start = parse_iso(first_seen_since)
    end = parse_iso(first_seen_until) if first_seen_until else utc_now()
    if end - start <= timedelta(hours=1):
        raise RuntimeError(
            f"Canada jobs first seen between {first_seen_since} and "
            f"{isoformat_z(end)} still exceed the {EXPORT_MAX_RECORDS} export cap."
        )
    mid = start + (end - start) / 2
    left = plan_export_windows(
        client,
        first_seen_since=first_seen_since,
        first_seen_until=isoformat_z(mid),
        remaining=remaining,
    )
    right = plan_export_windows(
        client,
        first_seen_since=isoformat_z(mid),
        first_seen_until=isoformat_z(end),
        remaining=remaining,
    )
    planned = left + right
    planned_total = sum(item[2] for item in planned)
    if remaining is not None and planned_total > remaining:
        raise RuntimeError(
            f"This pull needs {planned_total} records, but only {remaining} remain "
            "in the monthly Headcount allowance. Wait for the reset or narrow the window."
        )
    return planned


def incomplete_job_ids_in_archive(data_dir: Path, candidates: set[str]) -> set[str]:
    """Return the candidate job_ids whose archived copy is still not a full record."""
    if not candidates:
        return set()
    still: set[str] = set()
    for path in iter_canonical_job_files(data_dir):
        for record in iter_jobs_from_path(path):
            job_id = str(record.get("job_id") or "").strip().lower()
            if job_id in candidates and not is_full_headcount_record(record):
                still.add(job_id)
    return still


def backfill_full_records(
    *,
    data_dir: Path,
    client: HeadcountClient,
    known: set[str],
    dropped: set[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Fetch full Headcount records for Nov 30 jobs that were stored incomplete."""
    incomplete = load_incomplete_job_ids(data_dir)
    dropped_ids = dropped if dropped is not None else load_dropped_job_ids(data_dir)
    state = load_state(data_dir)
    summary = {
        "incomplete_before": len(incomplete),
        "kept": 0,
        "remaining_incomplete": len(incomplete),
    }
    if not incomplete or state.get("full_record_backfill_completed_at"):
        return summary

    _log(f"Fetching full Headcount records for {len(incomplete)} incomplete Nov 30 jobs...")
    kept_total = 0
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    for province in BACKFILL_STATES:
        if province in state.get("full_record_backfill_done", []):
            _log(f"Skipping {province} full-record backfill; it already finished")
            continue
        # A file from a run that stopped before recording the province. One
        # older than the baseline predates a rebuild, which brought the short
        # copies back, so the province is fetched again.
        baseline = baseline_jobs_path(data_dir)
        baseline_mtime = baseline.stat().st_mtime if baseline.exists() else 0
        existing = sorted(
            path
            for path in jobs_dir(data_dir).glob(f"*-{province.lower()}-full.jsonl.gz")
            if path.stat().st_mtime >= baseline_mtime
        )
        if existing:
            _log(f"Skipping {province} full-record backfill; {existing[-1].name} already exists")
            continue
        count, remaining = client.count_jobs(
            first_seen_until=BASELINE_FIRST_SEEN_UNTIL,
            state=province,
        )
        _log(f"Headcount count: {count} current {province} jobs first seen by Nov 30")
        if remaining is not None:
            _log(f"Headcount records remaining this month: {remaining}")
        if count == 0:
            continue
        if remaining is not None and count > remaining:
            raise RuntimeError(
                f"Full-record backfill for {province} needs {count} records, "
                f"but only {remaining} remain in the monthly Headcount allowance."
            )
        if dry_run:
            continue
        jobs_path = jobs_dir(data_dir) / f"{stamp}-{province.lower()}-full.jsonl.gz"
        with tempfile.TemporaryDirectory(prefix="headcount-canada-backfill-") as tmp:
            files = client.fetch_jobs(
                first_seen_since=None,
                first_seen_until=BASELINE_FIRST_SEEN_UNTIL,
                dest_dir=Path(tmp),
                state=province,
            )
            # The short copies are already known, so save_new_jobs skips them:
            # put the full copy in their place first. The export is read from
            # disk twice rather than held in memory.
            replaced, _seen = merge_refreshed_jobs(data_dir, iter_export_jobs(files))
            kept, skipped = save_new_jobs(
                iter_export_jobs(files),
                known=known,
                out_path=jobs_path,
                dropped=dropped_ids,
            )
        write_known_job_ids(data_dir, known)
        write_dropped_job_ids(data_dir, dropped_ids)
        remaining_incomplete = incomplete_job_ids_in_archive(data_dir, incomplete)
        write_incomplete_job_ids(data_dir, remaining_incomplete)
        # A province whose jobs all replaced short copies writes no file, so
        # record it here: a later failure must not make it be fetched again.
        state.setdefault("full_record_backfill_done", []).append(province)
        save_state(data_dir, state)
        kept_total += kept
        _log(
            f"Saved {kept} full {province} records and updated {replaced} archived copies "
            f"({skipped} skipped)"
        )

    if dry_run:
        summary["kept"] = 0
        return summary

    write_known_job_ids(data_dir, known)
    write_dropped_job_ids(data_dir, dropped_ids)
    remaining_incomplete = incomplete_job_ids_in_archive(data_dir, incomplete)
    write_incomplete_job_ids(data_dir, remaining_incomplete)
    state.update(
        {
            "full_record_backfill_completed_at": isoformat_z(utc_now()),
            "full_record_backfill_kept": kept_total,
            "incomplete_job_count": len(remaining_incomplete),
            "known_job_count": len(known - dropped_ids),
            "dropped_job_count": len(dropped_ids),
        }
    )
    save_state(data_dir, state)
    summary.update({"kept": kept_total, "remaining_incomplete": len(remaining_incomplete)})
    _log(
        f"Full-record backfill saved {kept_total} jobs; "
        f"{len(remaining_incomplete)} Nov 30 job_ids are no longer available in full"
    )
    return summary


def download_canada_jobs(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    dry_run: bool = False,
    normalize_only: bool = False,
    client: HeadcountClient | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Download new Canada jobs into the local archive. Return a run summary."""
    data_dir.mkdir(parents=True, exist_ok=True)
    archive_dir(data_dir).mkdir(parents=True, exist_ok=True)
    normalize_baseline_archive(data_dir)

    known = collect_known_job_ids(data_dir)
    dropped = load_dropped_job_ids(data_dir)
    if normalize_only:
        summary = {
            "normalize_only": True,
            "known_job_count": len(known),
            "baseline_jobs": str(baseline_jobs_path(data_dir))
            if baseline_jobs_path(data_dir).exists()
            else None,
        }
        _log(f"Known Headcount job_ids: {len(known)}")
        return summary

    ensure_env_loaded()
    started = now or utc_now()
    state = load_state(data_dir)
    first_seen_since, first_seen_until = first_seen_window(state)
    client = client or HeadcountClient()
    backfill_full_records(
        data_dir=data_dir,
        client=client,
        known=known,
        dropped=dropped,
        dry_run=dry_run,
    )
    known = collect_known_job_ids(data_dir)
    dropped = load_dropped_job_ids(data_dir)
    state = load_state(data_dir)

    _log(f"Known Headcount job_ids: {len(known)}")
    _log(
        "Counting Canada jobs first seen since "
        f"{first_seen_since}"
        + (f" until {first_seen_until}" if first_seen_until else "")
    )
    count, remaining = client.count_jobs(
        first_seen_since=first_seen_since,
        first_seen_until=first_seen_until,
    )
    _log(f"Headcount count: {count} Canada jobs in this window")
    if remaining is not None:
        _log(f"Headcount records remaining this month: {remaining}")

    summary: dict[str, Any] = {
        "first_seen_since": first_seen_since,
        "first_seen_until": first_seen_until,
        "count": count,
        "remaining_before": remaining,
        "kept": 0,
        "skipped_known": 0,
        "dry_run": dry_run,
        "jobs_path": None,
    }

    if count == 0:
        _log("No new Canada jobs in this window; skipping export.")
        if not dry_run:
            state.update(
                {
                    "last_pull_started_at": isoformat_z(started),
                    "last_pull_completed_at": isoformat_z(utc_now()),
                    "last_count": 0,
                    "known_job_count": len(known - dropped),
                    "dropped_job_count": len(dropped),
                }
            )
            save_state(data_dir, state)
        return summary

    windows = plan_export_windows(
        client,
        first_seen_since=first_seen_since,
        first_seen_until=first_seen_until,
        remaining=remaining,
    )
    planned_total = sum(item[2] for item in windows)
    if planned_total != count:
        _log(f"Split export plan covers {planned_total} jobs across {len(windows)} window(s)")

    if dry_run:
        _log("Dry run: count only, no export.")
        return summary

    pull_stamp = started.strftime("%Y%m%dT%H%M%SZ")
    _log(f"Exporting {planned_total} Canada jobs since {first_seen_since}")
    kept = 0
    skipped = 0
    saved_paths: list[str] = []
    for index, (window_since, window_until, window_count) in enumerate(windows, start=1):
        _log(
            f"Export window {index}/{len(windows)}: {window_count} jobs "
            f"from {window_since}"
            + (f" until {window_until}" if window_until else "")
        )
        name = f"{pull_stamp}-canada.jsonl.gz" if len(windows) == 1 else (
            f"{pull_stamp}-canada-part{index}.jsonl.gz"
        )
        jobs_path = _unused_path(jobs_dir(data_dir) / name)
        with tempfile.TemporaryDirectory(prefix="headcount-canada-") as tmp:
            files = client.fetch_jobs(
                first_seen_since=window_since,
                first_seen_until=window_until,
                dest_dir=Path(tmp),
            )
            window_kept, window_skipped = save_new_jobs(
                iter_export_jobs(files),
                known=known,
                out_path=jobs_path,
                dropped=dropped,
            )
        kept += window_kept
        skipped += window_skipped
        if window_kept:
            saved_paths.append(str(jobs_path))
        write_known_job_ids(data_dir, known)
        write_dropped_job_ids(data_dir, dropped)
        if index < len(windows) and window_until:
            # Saved, so move the checkpoint: if a later window fails, the next
            # run starts here instead of paying for this window again.
            checkpoint = min(parse_iso(window_until), started)
            state["last_pull_started_at"] = isoformat_z(checkpoint)
            save_state(data_dir, state)
    state.update(
        {
            "last_pull_started_at": isoformat_z(started),
            "last_pull_completed_at": isoformat_z(utc_now()),
            "last_count": count,
            "last_kept": kept,
            "known_job_count": len(known - dropped),
            "dropped_job_count": len(dropped),
        }
    )
    save_state(data_dir, state)
    summary.update(
        {
            "kept": kept,
            "skipped_known": skipped,
            # The newest file; jobs_paths lists one per export window that saved jobs.
            "jobs_path": saved_paths[-1] if saved_paths else None,
            "jobs_paths": saved_paths,
        }
    )
    _log(f"Saved {kept} new Canada jobs ({skipped} already known)")
    return summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI flags for the standalone downloader."""
    parser = argparse.ArgumentParser(
        description="Download new Canada Headcount Labs jobs into wev-data/trad-jobs-data."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count the next window and exit without exporting.",
    )
    parser.add_argument(
        "--normalize-only",
        action="store_true",
        help="Rewrite local Nov 30 dumps into gzipped JSONL and exit.",
    )
    parser.add_argument(
        "--refresh-missing-source-data",
        action="store_true",
        help="Re-fetch currently open jobs and merge source_data into archived records.",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="Local archive directory (default: wev-data/trad-jobs-data).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Return a process exit code."""
    args = parse_args(argv)
    try:
        if args.refresh_missing_source_data:
            data_dir = args.data_dir
            data_dir.mkdir(parents=True, exist_ok=True)
            archive_dir(data_dir).mkdir(parents=True, exist_ok=True)
            normalize_baseline_archive(data_dir)
            ensure_env_loaded()
            refresh_missing_source_data(
                data_dir=data_dir,
                client=HeadcountClient(),
                known=collect_known_job_ids(data_dir),
                dropped=load_dropped_job_ids(data_dir),
                dry_run=args.dry_run,
            )
        else:
            download_canada_jobs(
                data_dir=args.data_dir,
                dry_run=args.dry_run,
                normalize_only=args.normalize_only,
            )
    except Exception as exc:
        _log(f"❌ Headcount Canada download failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
