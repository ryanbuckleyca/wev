"""Draw a sample of member-governed employers to check by hand.

1,742 employers are stored as member-governed non-profits (GOV_4), but the
assessor has not yet confirmed membership for any of them (review.md, built
from what the assessor found, is empty). This draws a fixed random sample, one
file per employer, so a person can check the employer's own website: can
people beyond the board join and vote? The share that can is how often the
"member-governed" label is right.

    .venv/bin/python wev-data/checks/membership/sample.py            # 30 employers
    .venv/bin/python wev-data/checks/membership/sample.py --size 50  # draw more

It never overwrites a file you've started; drawing more adds new ones (the
earlier draw is kept as long as the organizations backup is the same one).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from review_files import find, new_path  # noqa: E402

ORGS = HERE.parents[2] / "supabase" / "backups" / "backup_public_organizations.json"
OUT = HERE / "orgs"
SEED = 20261218

GUIDE = """```text
On the employer's own website, look for a membership page, an annual general
meeting (AGM / assemblée générale) notice, or bylaws (règlements généraux).
Replace the "?" with one verdict:
  open     people beyond the board can become members and vote
  closed   the directors are the only members (they choose their successors)
  unsure   nothing on its pages says either way
and put the page you used after it, e.g. "- open: membership: https://...".
Then set "reviewed: yes" at the top.
```"""


def review_file(org: dict) -> str:
    reasoning = " ".join(str(org.get("governance_reasoning") or "").split())
    return f"""# {org.get("name")}

id: {org["id"]}
website: {org.get("website") or "(none)"}
province: {org.get("province") or "?"}
reviewed: no

{GUIDE}

## Your verdict

- ?: membership

## What is stored

- governance: {org.get("governance_subtype")} (confidence {org.get("governance_confidence")})
- the assessor's reasoning: {reasoning or "(none)"}

## Notes
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--size", type=int, default=30, help="employers in the sample (default 30)")
    args = parser.parse_args()
    with ORGS.open(encoding="utf-8") as f:
        pool = sorted(
            (o for o in json.load(f)
             if (o.get("governance_subtype") or "").startswith("GOV_4") and o.get("is_sse") and o.get("website")),
            key=lambda o: o["id"],
        )
    # Picks which employers to review; reproducibility matters here, not secrecy.
    # A fixed shuffle: drawing more later keeps the employers already drawn.
    random.Random(SEED).shuffle(pool)  # nosec B311
    sample = pool[: args.size]
    OUT.mkdir(exist_ok=True)
    written = kept = 0
    for org in sample:
        if find(OUT, str(org["id"])):
            kept += 1
            continue
        new_path(OUT, str(org["id"])).write_text(review_file(org), encoding="utf-8")
        written += 1
    print(f"Wrote {written} review files to {OUT} ({kept} already there).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
