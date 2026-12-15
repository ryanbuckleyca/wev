"""Backfill paging and review-script safeguards for org published values (no network, no DB)."""

from __future__ import annotations

import builtins

import scripts.backfill_org_published_values as backfill
import scripts.review_org_values as review
from utils.org_values import ValuesExtraction


class _Query:
    def __init__(self, rows):
        self.rows, self.after, self.size = rows, 0, None

    def select(self, *_):
        return self

    def __getattr__(self, name):  # not_, is_, in_, order: no-ops for this fake
        return lambda *a, **k: self

    @property
    def not_(self):
        return self

    def gt(self, _col, value):
        self.after = value
        return self

    def limit(self, size):
        self.size = size
        return self

    def execute(self):
        data = [r for r in self.rows if r["id"] > self.after][: self.size]
        return type("R", (), {"data": data})()


def test_backfill_pages_past_the_first_response(monkeypatch):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 1201)]
    monkeypatch.setattr(backfill, "PAGE_SIZE", 500)
    monkeypatch.setattr(backfill, "supabase", type("S", (), {"table": lambda self, _: _Query(rows)})())
    assert len(backfill.fetch_rows(None, None, False)) == 1200
    got = backfill.fetch_rows(None, 700, True, after_id=400)
    assert len(got) == 700 and got[0]["id"] == 401 and got[-1]["id"] == 1100


def _answers(monkeypatch, *answers):
    it = iter(answers)
    monkeypatch.setattr(builtins, "input", lambda *_: next(it))


class _Args:
    dry_run = True
    target = "local"

    def __init__(self):
        self.unwritten = []


def test_accepting_a_list_without_source_asks_for_an_employer_page(monkeypatch, tmp_path):
    row = {"id": 7, "name": "Org", "website": "https://org.example"}
    ex = ValuesExtraction("absent", dropped=["Respect", "Equity"], flags=["model_list_rejected"])
    writes = []
    monkeypatch.setattr(review, "write", lambda r, e, items, dry, src=None: writes.append((items, src)) or "written")
    # a → off-site URL rejected → employer URL accepted → confirm
    _answers(monkeypatch, "a", "https://elsewhere.example/values", "https://org.example/about", "y")
    assert review.review_one(row, ex, _Args(), tmp_path / "d.jsonl") is True
    assert writes == [(["Respect", "Equity"], "https://org.example/about")]


def test_dry_run_decisions_are_not_recorded(monkeypatch, tmp_path):
    monkeypatch.setattr(review, "update_for", lambda ex: {"values_raw": ex.items})
    row = {"id": 7, "name": "Org", "website": "https://org.example"}
    ex = ValuesExtraction("extracted", items=["Respect"], source_url="https://org.example/about")
    path = tmp_path / "d.jsonl"
    _answers(monkeypatch, "a", "y")
    assert review.review_one(row, ex, _Args(), path) is True
    assert not path.exists()


def test_decisions_are_kept_per_database():
    assert review.default_decisions("local") != review.default_decisions("prod")


class _UpdateQuery:
    def __init__(self, store, update):
        self.store, self.update, self.filters = store, update, []

    def eq(self, col, value):
        if col == "values_raw":  # filter value arrives as a Postgres array literal
            self.filters.append(lambda r: r[col] is not None and backfill.pg_text_array(r[col]) == value)
        else:
            self.filters.append(lambda r: r.get(col) == value)
        return self

    def is_(self, col, _null):
        self.filters.append(lambda r: r.get(col) is None)
        return self

    def execute(self):
        hit = [r for r in self.store if all(f(r) for f in self.filters)]
        for r in hit:
            r.update(self.update)
        return type("R", (), {"data": hit})()


def test_backfill_never_overwrites_a_row_checked_meanwhile(monkeypatch):
    store = [{"id": 1, "values_raw": ["Respect"], "values_source_url": "https://x.org/about"},
             {"id": 2, "values_raw": None, "values_source_url": None}]
    table = type("T", (), {"update": lambda self, u: _UpdateQuery(store, u)})()
    monkeypatch.setattr(backfill, "supabase", type("S", (), {"table": lambda self, _: table})())
    # Both rows were read as unchecked; row 1 was approved by a reviewer since.
    assert backfill.write_update({"id": 1, "values_raw": None, "values_source_url": None}, {"values_raw": []}) is False
    assert store[0]["values_raw"] == ["Respect"]
    assert backfill.write_update({"id": 2, "values_raw": None, "values_source_url": None}, {"values_raw": []}) is True
    # A --recheck row is rewritten only while it still holds the list that was read.
    assert backfill.write_update({"id": 1, "values_raw": ["Old"], "values_source_url": "https://x.org/about"},
                                 {"values_raw": []}) is False
    assert store[0]["values_raw"] == ["Respect"]
    # Same list, but a reviewer corrected the source page meanwhile: keep it.
    assert backfill.write_update({"id": 1, "values_raw": ["Respect"], "values_source_url": "https://x.org/old"},
                                 {"values_raw": ["Equity"]}) is False
    assert backfill.write_update({"id": 1, "values_raw": ["Respect"], "values_source_url": "https://x.org/about"},
                                 {"values_raw": ["Equity"]}) is True


def test_backfill_never_writes_values_after_the_website_changed(monkeypatch):
    store = [{"id": 1, "website": "https://new.example", "values_raw": None, "values_source_url": None}]
    table = type("T", (), {"update": lambda self, u: _UpdateQuery(store, u)})()
    monkeypatch.setattr(backfill, "supabase", type("S", (), {"table": lambda self, _: table})())
    # Read (and extracted) with the old website; the site was corrected since.
    read = {"id": 1, "website": "https://old.example", "values_raw": None, "values_source_url": None}
    assert backfill.write_update(read, {"values_raw": ["Respect"]}) is False
    assert store[0]["values_raw"] is None
    assert backfill.write_update({**read, "website": "https://new.example"}, {"values_raw": ["Respect"]}) is True


def _paged(rows, calls):
    def fetch(ids, limit, recheck, after_id=0):
        calls.append(after_id)
        return [r for r in rows if r["id"] > after_id][:limit]
    return fetch


def _first(n, gen):
    from itertools import islice
    return [r["id"] for r in islice(gen, n)]


def test_review_candidates_skip_decided_orgs(monkeypatch):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org"} for i in range(1, 11)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    assert _first(3, review.candidate_rows(None, True, decided={1, 2, 3, 4})) == [5, 6, 7]
    assert _first(2, review.candidate_rows(None, True, decided=set(), after_id=8)) == [9, 10]


def test_review_reads_only_the_pages_it_needs(monkeypatch):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org"} for i in range(1, 1001)]
    calls = []
    monkeypatch.setattr(review, "REVIEW_PAGE_SIZE", 100)
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, calls))
    # The whole first page is decided: rows come from the second page, then reading stops.
    assert _first(5, review.candidate_rows(None, False, decided=set(range(1, 101)))) == [101, 102, 103, 104, 105]
    assert calls == [0, 100]


def test_review_limit_counts_shown_orgs_not_skipped_clear_ones(monkeypatch, tmp_path, capsys):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 31)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    # The first 20 are clear; only 21+ are flagged and need a person.
    monkeypatch.setattr(review, "extract_published_values", lambda name, website: ValuesExtraction(
        "extracted", items=["Respect"], flags=[] if int(name[1:]) <= 20 else ["sentence"]))
    seen = []
    monkeypatch.setattr(review, "review_one", lambda row, *a: seen.append(row["id"]) or True)
    monkeypatch.setattr("sys.argv", ["review_org_values", "--limit", "2", "--decisions", str(tmp_path / "d.jsonl")])
    review.main()
    assert seen == [21, 22]
    assert "--after-id 22" in capsys.readouterr().out
    seen.clear()
    monkeypatch.setattr("sys.argv", ["review_org_values", "--limit", "0", "--decisions", str(tmp_path / "d.jsonl")])
    review.main()
    assert seen == []


def test_edit_can_correct_only_the_source_page(monkeypatch, tmp_path):
    row = {"id": 7, "name": "Org", "website": "https://org.example"}
    ex = ValuesExtraction("extracted", items=["Respect", "Equity"], source_url="https://org.example/careers")
    writes = []
    monkeypatch.setattr(review, "write", lambda r, e, items, dry, src=None: writes.append((items, src)) or "written")
    # e → Enter keeps the list → off-site URL rejected → employer page → confirm
    _answers(monkeypatch, "e", "", "https://elsewhere.example/v", "https://org.example/about", "y")
    assert review.review_one(row, ex, _Args(), tmp_path / "d.jsonl") is True
    assert writes == [(["Respect", "Equity"], "https://org.example/about")]


def test_edit_keeps_the_current_source_on_enter(monkeypatch, tmp_path):
    row = {"id": 7, "name": "Org", "website": "https://org.example"}
    ex = ValuesExtraction("extracted", items=["Respect"], source_url="https://org.example/about")
    writes = []
    monkeypatch.setattr(review, "write", lambda r, e, items, dry, src=None: writes.append((items, src)) or "written")
    _answers(monkeypatch, "e", "Respect | Equity", "", "y")
    assert review.review_one(row, ex, _Args(), tmp_path / "d.jsonl") is True
    assert writes == [(["Respect", "Equity"], "https://org.example/about")]


def test_shortened_prod_flag_is_rejected(monkeypatch, capsys):
    import pytest

    monkeypatch.setattr("sys.argv", ["review_org_values", "--pro"])
    with pytest.raises(SystemExit):
        review.main()
    assert "unrecognized arguments: --pro" in capsys.readouterr().err


def test_review_write_skips_rows_checked_meanwhile(monkeypatch):
    monkeypatch.setattr(review, "update_for", lambda ex: {"values_raw": ex.items})
    monkeypatch.setattr(review, "write_update", lambda row, update: False)
    row = {"id": 7, "name": "Org", "website": "https://org.example", "values_raw": None}
    ex = ValuesExtraction("extracted", items=["Respect"], source_url="https://org.example/about")
    assert review.write(row, ex, ["Respect"], dry_run=False) == "changed"


def test_review_display_strips_terminal_control_codes(capsys):
    row = {"id": 7, "name": "Org\x1b[2J", "website": "https://org.example"}
    ex = ValuesExtraction("extracted", items=["Respect\x1b]0;x\x07"], source_url="https://org.example/about",
                          evidence="Our values: Respect \x1b[2J\x1b[H fake prompt")
    review.show(1, 1, row, ex)
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out
    assert "Respect" in out and "fake prompt" in out


def test_pg_text_array_quotes_commas_and_quotes():
    assert backfill.pg_text_array([]) == "{}"
    assert backfill.pg_text_array(['Respect, dignity', 'say "yes"', "a\\b"]) == \
        '{"Respect, dignity","say \\"yes\\"","a\\\\b"}'


def test_write_clear_is_recorded_as_a_decision(monkeypatch, tmp_path):
    rows = [{"id": 3, "name": "Org", "website": "https://org.example", "values_raw": None}]
    ex = ValuesExtraction("extracted", items=["Respect"], source_url="https://org.example/about")
    monkeypatch.setattr(review, "fetch_rows", lambda ids, limit, recheck, after_id=0: [r for r in rows if r["id"] > after_id])
    monkeypatch.setattr(review, "extract_published_values", lambda *a, **k: ex)
    monkeypatch.setattr(review, "write", lambda *a, **k: "written")
    path = tmp_path / "d.jsonl"
    monkeypatch.setattr("sys.argv", ["review_org_values", "--write-clear", "--decisions", str(path)])
    review.main()
    import json
    entry = json.loads(path.read_text())
    assert entry["decision"] == "auto_clear" and entry["items"] == ["Respect"]
    assert entry["source_url"] == "https://org.example/about"


def test_inherited_prod_flag_never_selects_production(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    code = ("import os, sys; sys.argv = ['backfill']; "
            "import scripts.backfill_org_published_values as b; "
            "print(b.DB_TARGET, os.environ['USE_PROD_DB'])")
    env = {**os.environ, "USE_PROD_DB": "1", "SUPABASE_URL": "http://127.0.0.1:1", "SUPABASE_SECRET_KEY": "x"}
    env.pop("PYTEST_CURRENT_TEST", None)
    out = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True)
    assert out.stdout.split()[-2:] == ["local", "0"], out.stderr[-500:]


def test_backfill_reports_mapping_outage_and_fails(monkeypatch, tmp_path, capsys):
    rows = [{"id": 1, "name": "Org", "website": "https://org.example", "values_raw": None, "values_source_url": None}]
    monkeypatch.setattr(backfill, "fetch_rows", lambda *a, **k: rows)
    monkeypatch.setattr(backfill, "extract_published_values",
                        lambda *a, **k: ValuesExtraction("extracted", items=["Respect", "Equity"],
                                                         source_url="https://org.example/about"))
    monkeypatch.setattr(backfill, "update_for", lambda ex: None)
    monkeypatch.setattr("sys.argv", ["backfill", "--report", str(tmp_path / "r.json")])
    assert backfill.main() == 1
    out = capsys.readouterr().out
    assert "mapping_failed" in out and "'mapping_failed': 1" in out and "'extracted': 0" in out


def _run_backfill(monkeypatch, tmp_path, ex, *flags):
    rows = [{"id": 1, "name": "Org", "website": "https://org.example", "values_raw": None, "values_source_url": None}]
    monkeypatch.setattr(backfill, "fetch_rows", lambda *a, **k: rows)
    monkeypatch.setattr(backfill, "extract_published_values", lambda *a, **k: ex)
    monkeypatch.setattr(backfill, "write_update", lambda row, update: True)
    monkeypatch.setattr("sys.argv", ["backfill", "--report", str(tmp_path / "r.json"), *flags])
    return backfill.main()


def test_backfill_write_run_fails_on_extraction_errors(monkeypatch, tmp_path, capsys):
    ex = ValuesExtraction("error", reason="page_fetch_error")
    assert _run_backfill(monkeypatch, tmp_path, ex) == 1
    assert "extraction errors" in capsys.readouterr().out
    # The report is still written, and a dry run stays a preview (exit 0).
    assert (tmp_path / "r.json").exists()
    assert _run_backfill(monkeypatch, tmp_path, ex, "--dry-run") == 0


def test_backfill_clean_write_run_succeeds(monkeypatch, tmp_path):
    ex = ValuesExtraction("absent", reason="no_values_published")
    monkeypatch.setattr(backfill, "update_for", lambda ex: {"values_raw": []})
    assert _run_backfill(monkeypatch, tmp_path, ex) == 0


def test_review_open_only_hands_public_web_urls_to_the_browser(monkeypatch):
    monkeypatch.setattr(review, "_safe_public_url", lambda url: url.startswith(("http://", "https://"))
                        and "localhost" not in url)
    assert review.openable_url("https://org.example/about") == "https://org.example/about"
    assert review.openable_url("org.example") == "https://org.example"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "vscode://x", "http://localhost:8000", "", None):
        assert review.openable_url(bad) is None, bad

    opened = []
    monkeypatch.setattr(review.webbrowser, "open", opened.append)
    keys = iter(["o", "s"])
    monkeypatch.setattr(builtins, "input", lambda *_: next(keys))
    row = {"id": 1, "name": "Org", "website": "file:///etc/passwd"}
    assert review.review_one(row, ValuesExtraction("absent"), None, None) is True
    assert opened == []


def test_write_clear_records_empty_result_as_no_values(monkeypatch, tmp_path):
    import json

    rows = [{"id": 4, "name": "Org", "website": "https://org.example", "values_raw": None}]
    ex = ValuesExtraction("absent", reason="no_values_published")
    monkeypatch.setattr(review, "fetch_rows", lambda ids, limit, recheck, after_id=0: [r for r in rows if r["id"] > after_id])
    monkeypatch.setattr(review, "extract_published_values", lambda *a, **k: ex)
    monkeypatch.setattr(review, "write", lambda *a, **k: "written")
    path = tmp_path / "d.jsonl"
    monkeypatch.setattr("sys.argv", ["review_org_values", "--write-clear", "--decisions", str(path)])
    review.main()
    entry = json.loads(path.read_text())
    assert entry["decision"] == "no_values" and entry["items"] == [] and entry["source_url"] is None


def _review_cohort(monkeypatch, flagged_from):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 31)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    checked = []

    def extract(name, website):
        checked.append(int(name[1:]))
        return ValuesExtraction("extracted", items=["Respect"],
                                flags=[] if int(name[1:]) < flagged_from else ["sentence"])

    monkeypatch.setattr(review, "extract_published_values", extract)
    return checked


def test_dry_run_write_clear_previews_count_toward_the_limit(monkeypatch, tmp_path):
    checked = _review_cohort(monkeypatch, flagged_from=99)  # all clear
    monkeypatch.setattr(review, "update_for", lambda ex: {"values_raw": ex.items})
    monkeypatch.setattr("sys.argv", ["review_org_values", "--write-clear", "--dry-run", "--limit", "3",
                                     "--decisions", str(tmp_path / "d.jsonl")])
    review.main()
    assert checked == [1, 2, 3]
    assert not (tmp_path / "d.jsonl").exists()  # dry runs record nothing


def test_quitting_resumes_at_the_undecided_org(monkeypatch, tmp_path, capsys):
    _review_cohort(monkeypatch, flagged_from=5)
    answers = iter([True, False])  # decide org 5, quit on org 6
    monkeypatch.setattr(review, "review_one", lambda *a: next(answers))
    monkeypatch.setattr("sys.argv", ["review_org_values", "--decisions", str(tmp_path / "d.jsonl")])
    review.main()
    out = capsys.readouterr().out
    assert "--after-id 5" in out and "--after-id 6" not in out


def test_review_stops_and_fails_after_repeated_extraction_errors(monkeypatch, tmp_path, capsys):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 31)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    checked = []
    monkeypatch.setattr(review, "extract_published_values",
                        lambda name, website: checked.append(name) or ValuesExtraction("error", reason="llm_error"))
    monkeypatch.setattr("sys.argv", ["review_org_values", "--limit", "20", "--decisions", str(tmp_path / "d.jsonl")])
    assert review.main() == 1
    assert len(checked) == review.MAX_CONSECUTIVE_ERRORS
    out = capsys.readouterr().out
    assert "stopping" in out and "--after-id" not in out


def test_review_error_streak_resets_after_a_success(monkeypatch, tmp_path):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 11)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    monkeypatch.setattr(review, "MAX_CONSECUTIVE_ERRORS", 3)
    checked = []

    # Errors on every org except 3, 6 and 9: never three in a row, so no early stop.
    def extract(name, website):
        checked.append(name)
        ok = int(name[1:]) in (3, 6, 9)
        return ValuesExtraction("absent") if ok else ValuesExtraction("error", reason="llm_error")

    monkeypatch.setattr(review, "extract_published_values", extract)
    monkeypatch.setattr("sys.argv", ["review_org_values", "--decisions", str(tmp_path / "d.jsonl")])
    assert review.main() == 1  # still a failure: the errored orgs were left undone
    assert len(checked) == 10


def test_review_names_errored_orgs_that_the_resume_cursor_passes(monkeypatch, tmp_path, capsys):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 6)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    monkeypatch.setattr(review, "extract_published_values", lambda name, website: ValuesExtraction(
        "error", reason="llm_error") if name in ("o2", "o4") else ValuesExtraction("absent"))
    monkeypatch.setattr("sys.argv", ["review_org_values", "--decisions", str(tmp_path / "d.jsonl")])
    assert review.main() == 1  # errored orgs leave work undone
    out = capsys.readouterr().out
    assert "--after-id 5" in out and "retry them with --ids 2,4" in out


def test_review_fails_when_write_clear_mapping_is_down(monkeypatch, tmp_path, capsys):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 4)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    monkeypatch.setattr(review, "extract_published_values", lambda *a: ValuesExtraction("extracted", items=["Respect"]))
    monkeypatch.setattr(review, "update_for", lambda ex: None)  # Knowdell mapping unavailable
    path = tmp_path / "d.jsonl"
    monkeypatch.setattr("sys.argv", ["review_org_values", "--write-clear", "--decisions", str(path)])
    assert review.main() == 1
    assert "retry them with --ids 1,2,3" in capsys.readouterr().out
    assert not path.exists()


def test_review_dry_run_and_changed_rows_still_succeed(monkeypatch, tmp_path):
    rows = [{"id": i, "name": f"o{i}", "website": "https://x.org", "values_raw": None} for i in range(1, 4)]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    monkeypatch.setattr(review, "extract_published_values", lambda *a: ValuesExtraction("extracted", items=["Respect"]))
    monkeypatch.setattr(review, "update_for", lambda ex: {"values_raw": ex.items})
    monkeypatch.setattr(review, "write_update", lambda row, update: False)  # changed meanwhile
    monkeypatch.setattr("sys.argv", ["review_org_values", "--write-clear", "--decisions", str(tmp_path / "d.jsonl")])
    assert review.main() == 0
    monkeypatch.setattr("sys.argv", ["review_org_values", "--write-clear", "--dry-run",
                                     "--decisions", str(tmp_path / "d.jsonl")])
    assert review.main() == 0


def test_clear_and_dry_run_lines_strip_terminal_control_codes(monkeypatch, tmp_path, capsys):
    rows = [{"id": 1, "name": "Org", "website": "https://x.org", "values_raw": None}]
    monkeypatch.setattr(review, "fetch_rows", _paged(rows, []))
    # \x9b is a one-byte escape that JSON output leaves untouched.
    ex = ValuesExtraction("extracted", items=["Respect\x9b2J", "Equity\x1b]0;x\x07"])
    monkeypatch.setattr(review, "extract_published_values", lambda *a: ex)
    monkeypatch.setattr(review, "update_for", lambda ex: {"values_raw": ex.items})
    for flags in ([], ["--write-clear", "--dry-run"]):
        monkeypatch.setattr("sys.argv", ["review_org_values", *flags, "--decisions", str(tmp_path / "d.jsonl")])
        review.main()
        out = capsys.readouterr().out
        assert not any(c in out for c in "\x1b\x07\x9b") and "Respect" in out, flags
