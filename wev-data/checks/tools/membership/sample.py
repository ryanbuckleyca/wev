"""Draw a sample of member-governed employers to check by hand.

About 1,700 social-economy employers are stored as member-governed non-profits
(GOV_4_1_MEMBER_NPO), but the assessor has not yet confirmed membership for any
of them (membership_list.md, built from what the assessor found, is empty).
This draws a fixed random sample of those that have a website, one file per
employer, so a person can check the employer's own website: can people beyond
the board join and vote? The share that can is how often the "member-governed"
label is right. (The other GOV_4 kinds, work-integration social enterprises
and community development corporations, are not about members.)

    .venv/bin/python wev-data/checks/tools/membership/sample.py            # 30 employers
    .venv/bin/python wev-data/checks/tools/membership/sample.py --size 50  # draw more

It only tops up: employers that already have a membership block are kept as
they are, and only the shortfall is drawn, from the employers not drawn yet.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from review_files import ORGS as OUT  # noqa: E402
from review_files import key_of, path_for, with_block, write_block  # noqa: E402

ORGS = HERE.parents[3] / "supabase" / "backups" / "backup_public_organizations.json"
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
    drawn = {key_of(path) for path in with_block(OUT, "membership")}
    need = args.size - len(drawn)
    if need <= 0:
        print(f"{len(drawn)} employers already have a membership check in {OUT}; nothing added.")
        return 0
    with ORGS.open(encoding="utf-8") as f:
        pool = sorted(
            (o for o in json.load(f)
             if o.get("governance_subtype") == "GOV_4_1_MEMBER_NPO" and o.get("is_sse")
             and o.get("website") and str(o["id"]) not in drawn),
            key=lambda o: o["id"],
        )
    # Picks which employers to review; reproducibility matters here, not secrecy.
    random.Random(SEED).shuffle(pool)  # nosec B311
    added = pool[:need]
    for org in added:
        write_block(path_for(OUT, str(org["id"])), "membership", review_file(org))
    print(f"Added {len(added)} employers to check in {OUT} ({len(drawn)} already there).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
