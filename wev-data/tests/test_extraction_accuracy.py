"""With no posting text the word check is not measured, not passed."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checks.tools.review_files import write_block  # noqa: E402
from measures import extraction_accuracy  # noqa: E402

REVIEW = """# A posting
id: {id}
language: en
reviewed: yes

## Skills the model listed

- ok: budgeting
- ok: knitting

## Skills the model missed

## Posting

```text
{text}
```
"""


def _accuracy(tmp_path, monkeypatch, saved_text, backup_text=None):
    write_block(tmp_path / "1-todo_en-p1.md", "skills", REVIEW.format(id="p1", text=saved_text))
    monkeypatch.setattr(extraction_accuracy, "JOBS", tmp_path)
    descriptions = {"p1": backup_text} if backup_text is not None else {}
    return extraction_accuracy.skill_accuracy(descriptions)["en"]


def test_saved_text_is_used_when_the_backup_has_no_posting(tmp_path, monkeypatch):
    result = _accuracy(tmp_path, monkeypatch, "We need budgeting skills.")
    assert result.no_text == 0
    assert (result.precision_after.hits, result.precision_after.total) == (1, 1)


def test_no_text_anywhere_leaves_the_word_check_unmeasured(tmp_path, monkeypatch):
    result = _accuracy(tmp_path, monkeypatch, "", backup_text="  ")
    assert result.no_text == 1
    assert result.precision_after.total == 0
    assert result.precision_before.total == 2


def test_a_heading_inside_the_saved_posting_is_kept(tmp_path, monkeypatch):
    result = _accuracy(tmp_path, monkeypatch, "About us\n\n## Requirements\n\nBudgeting skills.")
    assert result.no_text == 0
    assert (result.precision_after.hits, result.precision_after.total) == (1, 1)
