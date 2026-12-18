"""checks/: job and employer files with a block per check, status names, new checks."""

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TOOLS = HERE / "checks" / "tools"
sys.path.insert(0, str(HERE))

from checks.tools import review_files as rf  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


status = _load("checks_status", TOOLS / "status.py")
details_build = _load("details_build", TOOLS / "details" / "build.py")
details_score = _load("details_score", TOOLS / "details" / "score.py")

SKILLS = """# Cook

id: j1
language: en
link: https://x
reviewed: no

```text
guide: set "reviewed: yes" at the top
```

## Skills the model listed

- ok: cooking

## Notes

## Posting

```text
We need a cook.
## not a heading: part of the posting
```
"""


def test_a_file_is_found_by_its_key_whatever_its_status(tmp_path):
    (tmp_path / "2-half_fr-abc.md").write_text("x")
    assert rf.find(tmp_path, "fr-abc") == tmp_path / "2-half_fr-abc.md"
    assert rf.find(tmp_path, "fr-zzz") is None
    assert rf.path_for(tmp_path, "fr-zzz").name == "1-todo_fr-zzz.md"
    assert rf.key_of(Path("3-done_1058.md")) == "1058"
    # The older names without the number are still read.
    assert rf.key_of(Path("done_1058.md")) == "1058"
    (tmp_path / "half_fr-old.md").write_text("x")
    assert rf.find(tmp_path, "fr-old") == tmp_path / "half_fr-old.md"
    assert rf.key_of(Path("en-abc.md")) == "en-abc"  # no prefix yet


def test_a_block_reads_back_as_the_check_wrote_it(tmp_path):
    path = tmp_path / "1-todo_en-j1.md"
    rf.write_block(path, "skills", SKILLS)
    back = rf.read_block(path, "skills")
    assert back is not None
    assert "id: j1\nlanguage: en\nlink: https://x\nreviewed: no\n" in back
    assert "- ok: cooking" in back
    assert back.endswith("## Posting\n\n```text\nWe need a cook.\n## not a heading: part of the posting\n```\n")
    assert '"skills reviewed: yes"' in back  # the guide names the block's own line
    assert rf.read_block(path, "details") is None


def test_writing_one_block_leaves_the_others_alone(tmp_path):
    path = tmp_path / "1-todo_en-j1.md"
    rf.write_block(path, "skills", SKILLS.replace("reviewed: no", "reviewed: yes"))
    details = details_build.review_file(JOB)
    rf.write_block(path, "details", details)
    rf.write_block(path, "skills", SKILLS.replace("reviewed: no", "reviewed: yes").replace("ok: cooking", "wrong: cooking"))
    doc = rf.parse(path.read_text())
    assert list(doc.blocks) == ["details", "skills"]  # in the file's fixed order
    assert doc.flags == {"skills": "yes", "details": "no"}
    assert "wrong: cooking" in doc.blocks["skills"]
    assert doc.posting == "We need a cook.\n## not a heading: part of the posting"  # the first one written stays
    assert "Montreal, QC" in doc.blocks["details"]
    assert rf.with_block(tmp_path, "details") == [path]


def test_status_comes_from_every_blocks_reviewed_line():
    doc = rf.Doc(blocks={"skills": "", "details": ""}, flags={"skills": "yes", "details": "no"})
    assert rf.status_of(doc) == "half"
    doc.flags["details"] = "yes"
    assert rf.status_of(doc) == "done"
    doc.flags["details"] = "Yes"  # the scores would skip it, so it is not done
    assert rf.status_of(doc) == "half"
    assert rf.status_of(rf.Doc(blocks={"skills": ""})) == "todo"


def test_sync_renames_files_and_counts_each_block(tmp_path):
    done = tmp_path / "en-a.md"
    rf.write_block(done, "skills", SKILLS.replace("reviewed: no", "reviewed: yes"))
    todo = tmp_path / "done_en-b.md"
    rf.write_block(todo, "skills", SKILLS)
    files, blocks = status.sync(tmp_path)
    assert files == {"todo": 1, "half": 0, "done": 1}
    assert blocks == {"skills": [2, 1]}
    # An old name is renamed too; work left sorts first.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["1-todo_en-b.md", "3-done_en-a.md"]


def test_the_readme_tables_are_rewritten_between_their_markers(tmp_path, monkeypatch):
    readme = tmp_path / "README.md"
    readme.write_text(f"intro\n{status.START}\nold\n{status.END}\nrest\n")
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    rf.write_block(jobs / "en-a.md", "skills", SKILLS)
    monkeypatch.setattr(status, "README", readme)
    monkeypatch.setattr(status, "JOBS", jobs)
    monkeypatch.setattr(status, "ORGS", tmp_path / "none")
    monkeypatch.setattr(status, "MEMBERSHIP_LIST", tmp_path / "none.md")
    status.main()
    text = readme.read_text()
    assert "old" not in text and text.endswith("rest\n")
    assert "| Jobs (`jobs/`) | 1 | 0 | 0 |" in text
    assert "| Jobs: skills | 1 | 0 | 5 min |" in text


JOB = {
    "id": "j1", "job_title": "Cook", "language": "en", "organization": "Co-op", "listing_url": "https://x",
    "employment_type": "full-time", "municipality": "Montreal", "province": "QC", "language_required": None,
    "qualifications": [{"kind": "credential", "label": "Food safety certificate", "quote": "food safety cert"}],
    "benefits": [{"label": "Dental", "quote": "dental insurance"}], "description": "We need a cook.",
}


def test_a_details_block_lists_every_answer_to_judge():
    text = details_build.review_file(JOB)
    assert "- ?: employment type: full-time" in text
    assert "- ?: place: Montreal, QC" in text
    assert "## Languages the job needs" in text and "- your answer: ?" in text  # no model answer yet
    assert '- ?: Food safety certificate [credential] ("food safety cert")' in text
    assert '- ?: Dental ("dental insurance")' in text
    assert "We need a cook." in text
    read = details_build.review_file({**JOB, "language_required": "bilingual"})
    assert "- ?: languages the job needs: bilingual" in read and "your answer" not in read


def test_details_score_counts_reviewed_blocks_only(tmp_path):
    text = details_build.review_file(JOB).replace("reviewed: no", "reviewed: yes")
    text = text.replace("- ?: employment type", "- ok: employment type").replace("- ?: Dental", "- wrong: Dental")
    text = text.replace("## Benefits the model missed\n", "## Benefits the model missed\n\n- Pension plan\n")
    text = text.replace("- your answer: ?", "- your answer: English and French")
    path = tmp_path / "1-todo_en-j1.md"
    rf.write_block(path, "details", text)
    row = details_score.read(path)
    assert row["reviewed"] and row["details"]["employment type"] == "ok"
    assert row["benefits"]["wrong"] == 1 and row["benefits_missed"] == 1
    assert row["languages_key"] == "English and French"


def test_membership_sample_keeps_earlier_draws(tmp_path, monkeypatch):
    sample = _load("membership_sample", TOOLS / "membership" / "sample.py")
    orgs = [{"id": i, "name": f"Org {i}", "website": "https://o", "governance_subtype": "GOV_4_1_MEMBER_NPO",
             "is_sse": True} for i in range(100)]
    # Not about members: never drawn.
    orgs += [{"id": 200 + i, "name": f"Other {i}", "website": "https://o", "governance_subtype": kind,
              "is_sse": True} for i, kind in enumerate(["GOV_4_2_WISE", "GOV_4_3_COMMUNITY_DEV_CORP"] * 50)]
    backup = tmp_path / "orgs.json"
    backup.write_text(json.dumps(orgs))
    out = tmp_path / "out"
    monkeypatch.setattr(sample, "ORGS", backup)
    monkeypatch.setattr(sample, "OUT", out)
    monkeypatch.setattr(sys, "argv", ["sample.py", "--size", "5"])
    sample.main()
    first = {p.name for p in out.iterdir()}
    monkeypatch.setattr(sys, "argv", ["sample.py", "--size", "8"])
    sample.main()
    assert first <= {p.name for p in out.iterdir()}
    assert len(rf.with_block(out, "membership")) == 8
    assert all(int(rf.key_of(p)) < 100 for p in rf.with_block(out, "membership"))


def test_membership_sample_tops_up_whatever_the_backup(tmp_path, monkeypatch):
    # A newer backup (other ids, another order) must not redraw: only the shortfall is added.
    sample = _load("membership_sample_topup", TOOLS / "membership" / "sample.py")
    out = tmp_path / "out"
    monkeypatch.setattr(sample, "OUT", out)
    backup = tmp_path / "orgs.json"
    monkeypatch.setattr(sample, "ORGS", backup)

    def org(i):
        return {"id": i, "name": f"Org {i}", "website": "https://o", "governance_subtype": "GOV_4_1_MEMBER_NPO",
                "is_sse": True}

    backup.write_text(json.dumps([org(i) for i in range(10)]))
    monkeypatch.setattr(sys, "argv", ["sample.py", "--size", "3"])
    sample.main()
    first = {rf.key_of(p) for p in rf.with_block(out, "membership")}
    backup.write_text(json.dumps([org(i) for i in range(5, 40)]))
    sample.main()  # already 3: nothing added
    assert {rf.key_of(p) for p in rf.with_block(out, "membership")} == first
    monkeypatch.setattr(sys, "argv", ["sample.py", "--size", "6"])
    sample.main()
    now = {rf.key_of(p) for p in rf.with_block(out, "membership")}
    assert first < now and len(now) == 6


def test_skills_sample_only_tops_up(tmp_path, monkeypatch):
    sample = _load("skills_sample", TOOLS / "skills" / "sample.py")
    jobs = [{"id": f"{lang}{i}", "language": lang, "is_sse": True, "skills_raw": ["x"], "description": "d",
             "job_title": "t"} for lang in ("en", "fr") for i in range(20)]
    backup = tmp_path / "jobs.json"
    backup.write_text(json.dumps(jobs))
    out = tmp_path / "jobs"
    monkeypatch.setattr(sample, "JOBS", backup)
    monkeypatch.setattr(sample, "OUT", out)
    monkeypatch.setattr(sys, "argv", ["sample.py", "--per-language", "3"])
    sample.main()
    first = {p.name for p in out.iterdir()}
    backup.write_text(json.dumps(jobs[::-1] + [{**jobs[0], "id": "en99"}]))  # the backup changed
    sample.main()
    assert {p.name for p in out.iterdir()} == first  # no new draw
    monkeypatch.setattr(sys, "argv", ["sample.py", "--per-language", "4"])
    sample.main()
    names = {p.name for p in out.iterdir()}
    assert first < names and len(names) == 8
