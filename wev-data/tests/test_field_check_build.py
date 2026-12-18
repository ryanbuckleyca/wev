"""Field-check pages: which run backs a shown value, and when a part stays confirmed."""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
_spec = importlib.util.spec_from_file_location("field_check_build", HERE / "checks" / "fields" / "build.py")
assert _spec and _spec.loader
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

PAGE = """# Posting
reviewed: {posting}
employer reviewed: {employer}

## From the posting

- {title_verdict}: job title: Cook

## About the employer

- {mission_verdict}: mission: {mission}

## Corrections

## Notes
"""


def _page(posting="no", employer="no", title_verdict="?", mission_verdict="?", mission="Feed people"):
    return PAGE.format(posting=posting, employer=employer, title_verdict=title_verdict,
                       mission_verdict=mission_verdict, mission=mission)


def test_unchanged_answers_keep_both_confirmations():
    old = _page("yes", "yes", "ok", "ok")
    out = build.migrate(old, _page())
    assert "\nreviewed: yes\n" in out
    assert "\nemployer reviewed: yes\n" in out


def test_a_changed_answer_needs_a_person_again_in_that_part_only():
    old = _page("yes", "yes", "ok", "ok")
    out = build.migrate(old, _page(mission="House people"))
    assert "\nreviewed: yes\n" in out
    assert "\nemployer reviewed: no\n" in out
    assert "- ?: mission: House people" in out


def test_a_translation_alone_does_not_back_the_shown_mission():
    older = {"id": 1, "fields_written": ["mission_statement", "mission_statement_en"]}
    newer = {"id": 2, "fields_written": ["mission_statement_fr"]}
    assert build.backing_rows([older, newer])["mission"] is older
