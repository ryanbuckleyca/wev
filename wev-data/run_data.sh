#!/usr/bin/env bash
# `python` on PATH is often MAMP's Python 2.7 — always run data.py with the repo venv.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec "${HERE}/../.venv/bin/python" "${HERE}/data.py" "$@"
