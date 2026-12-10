#!/usr/bin/env python
"""Print the bilingual published-values profile for a few organizations (no DB writes).

    python scripts/preview_org_profiles.py --ids 22,365,358,524,413
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from settings import ensure_env_loaded  # noqa: E402

ensure_env_loaded()

from utils.db import supabase  # noqa: E402
from utils.org_profile import build_published_profile  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ids", required=True, help="comma-separated organization ids")
    ap.add_argument("--out", default=".tmp/org_profiles_preview.json")
    args = ap.parse_args()
    ids = [int(x) for x in args.ids.split(",")]
    rows = supabase.table("organizations").select("id,name,website").in_("id", ids).execute().data or []
    out = []
    for row in sorted(rows, key=lambda r: ids.index(r["id"])):
        t0 = time.perf_counter()
        doc = build_published_profile(row["name"], row["website"])
        out.append({"id": row["id"], "name": row["name"], "website": row["website"], "profile": doc})
        print(f"{row['id']} {row['name']!r}: {doc.get('status')} ({time.perf_counter() - t0:.1f}s)", flush=True)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
