"""Draw every chart in this folder from the latest backups, loading the data once.

Run from the repo root: .venv/bin/python wev-data/visuals/run_all.py
Charts are written to wev-data/visuals/output/.
"""

import importlib
from pathlib import Path

CHARTS = sorted(
    p.stem
    for p in Path(__file__).resolve().parent.glob("*.py")
    if p.stem not in ("common", "run_all")
)

if __name__ == "__main__":
    for name in CHARTS:
        importlib.import_module(name).main()
