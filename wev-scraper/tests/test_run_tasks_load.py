"""Every script run.ts starts must find the scraper's modules on its own.

Python puts the script's own folder on sys.path, not the folder it was started
from, so a script in scripts/ or utils/ has to add the scraper root itself.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TASK_SCRIPTS = re.findall(r': "([\w/]+\.py)"', (ROOT / "run.ts").read_text(encoding="utf-8"))

# Loads the script as `python <script>` would, without running its main().
LOAD = (
    "import os, runpy, sys; script = sys.argv[1]; sys.argv = [script]; "
    "sys.path[0] = os.path.dirname(os.path.abspath(script)); "
    "runpy.run_path(script, run_name='load_check')"
)


def test_task_scripts_are_read_from_run_ts():
    assert "scripts/unified_post_processor.py" in TASK_SCRIPTS


@pytest.mark.parametrize("script", TASK_SCRIPTS)
def test_task_script_loads_when_started_directly(script):
    env = {**os.environ, "SUPABASE_URL": "http://127.0.0.1:1", "SUPABASE_SECRET_KEY": "x"}
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONSAFEPATH", None)
    out = subprocess.run(
        [sys.executable, "-c", LOAD, script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr[-500:]
