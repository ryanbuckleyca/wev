"""The word check the report applies to stored skills.

A skill that shares no word with its posting is dropped
(wev-scraper/utils/skill_grounding.py). This is stricter than production,
which keeps every skill and flags the ones whose quote is not found
(wev-scraper/utils/skill_quotes.py).

The file is loaded by path: putting wev-scraper on sys.path would let its
settings.py shadow this folder's settings.py.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parents[1] / "wev-scraper" / "utils" / "skill_grounding.py"
)
_spec = importlib.util.spec_from_file_location("wev_scraper_skill_grounding", _PATH)
if _spec is None or _spec.loader is None:
    raise ImportError(f"cannot load {_PATH}")
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

grounded_skills = _module.grounded_skills
