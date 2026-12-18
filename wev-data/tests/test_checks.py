"""checks/: status prefixes, the status table, and the new review files."""

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
CHECKS = HERE / "checks"
sys.path.insert(0, str(HERE))

from checks import review_files  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


status = _load("checks_status", CHECKS / "status.py")
details_build = _load("details_build", CHECKS / "details" / "build.py")
details_score = _load("details_score", CHECKS / "details" / "score.py")


def test_a_file_is_found_by_its_key_whatever_its_status(tmp_path):
    (tmp_path / "half_fr-abc.md").write_text("x")
    assert review_files.find(tmp_path, "fr-abc") == tmp_path / "half_fr-abc.md"
    assert review_files.find(tmp_path, "fr-zzz") is None
    assert review_files.new_path(tmp_path, "fr-zzz").name == "todo_fr-zzz.md"
    assert review_files.key_of(Path("done_1058.md")) == "1058"
    assert review_files.key_of(Path("en-abc.md")) == "en-abc"  # no prefix yet


def test_status_comes_from_the_reviewed_marks_only():
    one = status.Check("x", Path("."), ("reviewed",), 1)
    two = status.Check("x", Path("."), ("reviewed", "employer reviewed"), 1)
    assert status.status("# t\nreviewed: no\n\n## A\n- ok: suggested\n", one) == "todo"
    assert status.status("# t\nreviewed: yes\n", one) == "done"
    assert status.status("# t\nreviewed: yes\nemployer reviewed: no\n", two) == "half"
    assert status.status("# t\nreviewed: yes\nemployer reviewed: yes\n", two) == "done"


def test_sync_renames_files_to_their_status(tmp_path):
    check = status.Check("x", tmp_path, ("reviewed",), 1)
    (tmp_path / "en-a.md").write_text("# a\nreviewed: yes\n")
    (tmp_path / "done_en-b.md").write_text("# b\nreviewed: no\n")
    assert status.sync(check) == {"todo": 1, "half": 0, "done": 1}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["done_en-a.md", "todo_en-b.md"]


def test_the_readme_table_is_rewritten_between_its_markers(tmp_path, monkeypatch):
    readme = tmp_path / "README.md"
    readme.write_text(f"intro\n{status.START}\nold\n{status.END}\nrest\n")
    monkeypatch.setattr(status, "README", readme)
    monkeypatch.setattr(status, "CHECKS", (status.Check("Skills", tmp_path / "none", ("reviewed",), 5),))
    monkeypatch.setattr(status, "membership", lambda: None)
    status.main()
    text = readme.read_text()
    assert "old" not in text and "| Skills | 0 | 0 | 0 | – |" in text and text.endswith("rest\n")


JOB = {
    "id": "j1", "job_title": "Cook", "language": "en", "organization": "Co-op", "listing_url": "https://x",
    "employment_type": "full-time", "municipality": "Montreal", "province": "QC", "language_required": None,
    "qualifications": [{"kind": "credential", "label": "Food safety certificate", "quote": "food safety cert"}],
    "benefits": [{"label": "Dental", "quote": "dental insurance"}], "description": "We need a cook.",
}


def test_a_details_file_lists_every_answer_to_judge():
    text = details_build.review_file(JOB)
    assert "- ?: employment type: full-time" in text
    assert "- ?: place: Montreal, QC" in text
    assert "- n/a: languages the job needs: not read yet" in text
    assert '- ?: Food safety certificate [credential] ("food safety cert")' in text
    assert '- ?: Dental ("dental insurance")' in text
    assert "We need a cook." in text


def test_details_score_counts_reviewed_files_only(tmp_path):
    text = details_build.review_file(JOB).replace("reviewed: no", "reviewed: yes")
    text = text.replace("- ?: employment type", "- ok: employment type").replace("- ?: Dental", "- wrong: Dental")
    text = text.replace("## Benefits the model missed\n", "## Benefits the model missed\n\n- Pension plan\n")
    path = tmp_path / "x.md"
    path.write_text(text)
    row = details_score.read(path)
    assert row["reviewed"] and row["details"]["employment type"] == "ok"
    assert row["benefits"]["wrong"] == 1 and row["benefits_missed"] == 1


def test_membership_sample_keeps_earlier_draws(tmp_path, monkeypatch):
    sample = _load("membership_sample", CHECKS / "membership" / "sample.py")
    orgs = [{"id": i, "name": f"Org {i}", "website": "https://o", "governance_subtype": "GOV_4_1_MEMBER_NPO",
             "is_sse": True} for i in range(100)]
    backup = tmp_path / "orgs.json"
    backup.write_text(json.dumps(orgs))
    monkeypatch.setattr(sample, "ORGS", backup)
    monkeypatch.setattr(sample, "OUT", tmp_path / "out")
    monkeypatch.setattr(sys, "argv", ["sample.py", "--size", "5"])
    sample.main()
    first = {p.name for p in (tmp_path / "out").iterdir()}
    monkeypatch.setattr(sys, "argv", ["sample.py", "--size", "8"])
    sample.main()
    assert first <= {p.name for p in (tmp_path / "out").iterdir()}
    assert len(list((tmp_path / "out").iterdir())) == 8


def test_done_needs_exactly_reviewed_yes():
    one = status.Check("x", Path("."), ("reviewed",), 1)
    assert status.status("# t\nReviewed: yes\n", one) == "todo"  # the report would skip it too
