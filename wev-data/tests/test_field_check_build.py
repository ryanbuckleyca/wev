"""Field-check pages: which run backs a shown value, and when a part stays confirmed."""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
_spec = importlib.util.spec_from_file_location("field_check_build", HERE / "checks" / "tools" / "fields" / "build.py")
assert _spec and _spec.loader
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

BASICS = """# Posting
reviewed: {flag}

## From the posting

- {verdict}: job title: Cook

## Corrections

## Notes
"""

STORED = """# Employer
reviewed: {flag}

## About the employer

- {verdict}: mission: {mission}

## Corrections

## Notes
"""


def test_unchanged_answers_keep_their_confirmation():
    old = BASICS.format(flag="yes", verdict="ok")
    assert "\nreviewed: yes\n" in build.migrate(old, BASICS.format(flag="no", verdict="?"))
    old = STORED.format(flag="yes", verdict="ok", mission="Feed people")
    assert "\nreviewed: yes\n" in build.migrate(old, STORED.format(flag="no", verdict="?", mission="Feed people"))


def test_a_changed_answer_needs_a_person_again():
    old = STORED.format(flag="yes", verdict="ok", mission="Feed people")
    out = build.migrate(old, STORED.format(flag="no", verdict="?", mission="House people"))
    assert "\nreviewed: no\n" in out
    assert "- ?: mission: House people" in out


WHOLE = """# Cook

id: j1
organization: Co-op
reviewed: yes
employer reviewed: no

## From the posting

- ok: work type: office

## About the employer

- ?: mission: Feed people

### What the model read

```text
## a heading on the employer's page
```

## Corrections

One per line, as "- field: right answer".

- work type: hybrid
- mission: Feed everyone

## Notes

```text
drafted: claude
work type: meets online
mission: from the about page
```

## Posting

```text
We need a cook.
```
"""


def test_a_whole_file_splits_into_the_job_and_the_employer_part():
    basics, stored = build.split_parts(WHOLE, "Co-op", 7)
    assert "reviewed: yes" in basics and "- ok: work type: office" in basics
    assert "- work type: hybrid" in basics and "work type: meets online" in basics
    assert "mission" not in basics and "We need a cook." in basics
    assert stored.startswith("# Co-op\n\nid: 7\nreviewed: no\n")
    assert "- ?: mission: Feed people" in stored and "## a heading on the employer's page" in stored
    assert "- mission: Feed everyone" in stored and "mission: from the about page" in stored
    assert "work type" not in stored and "We need a cook." not in stored
    assert "drafted: claude" in basics and "drafted: claude" in stored


def test_a_translation_alone_does_not_back_the_shown_mission():
    older = {"id": 1, "fields_written": ["mission_statement", "mission_statement_en"]}
    newer = {"id": 2, "fields_written": ["mission_statement_fr"]}
    assert build.backing_rows([older, newer])["mission"] is older
