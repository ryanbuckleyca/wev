#!/usr/bin/env bash
# `python` on PATH is often MAMP's Python 2.7 — always run data.py with the repo venv.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/.venv/bin/python" "$(cd "$(dirname "$0")" && pwd)/data.py" "$@"
