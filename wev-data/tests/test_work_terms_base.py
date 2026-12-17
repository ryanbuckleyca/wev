"""Part 8 (work terms) counts every SSE posting, not only those with skills."""

import sys
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dataset import all_sse_postings  # noqa: E402


def test_every_sse_posting_is_counted_with_its_organization():
    postings = all_sse_postings(
        [
            {"id": "a", "is_sse": True, "organization_id": "o1", "skills_raw": ["budgeting"]},
            {"id": "b", "is_sse": True, "organization_id": "o1", "skills_raw": []},
            {"id": "c", "is_sse": True, "organization_id": None, "skills_raw": None},
            {"id": "d", "is_sse": False, "organization_id": "o1"},
            {"id": "e", "is_sse": None, "organization_id": "o1"},
        ],
        pd.DataFrame(
            [{"id": "o1", "name": "Org", "sector_id": "s1",
              "governance_category": None, "governance_subtype": None}]
        ),
    )
    assert list(postings["id"]) == ["a", "b", "c"]
    assert list(postings["sector_id"].fillna("-")) == ["s1", "s1", "-"]
