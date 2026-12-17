"""The scraper's "office" also means "not stated", and the charts say so."""

import importlib.util
from pathlib import Path

COMMON = Path(__file__).resolve().parent.parent / "visuals" / "common.py"


def _common():
    spec = importlib.util.spec_from_file_location("visuals_common_under_test", COMMON)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_office_reads_as_office_or_not_stated():
    common = _common()
    assert common.work_arrangement("office") == "office or not stated"
    assert common.work_arrangement("hybrid") == "hybrid"
    assert common.work_arrangement(None) is None
