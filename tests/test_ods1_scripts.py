"""The ODS-1 round trip (tools/ods1_create.py to tools/ods1_reader.py) and the classifier script run."""
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def test_ods1_round_trip():
    pytest.importorskip("puremagic", reason="ods1_create classifies files with puremagic")
    r = subprocess.run([sys.executable, "-I", str(HERE / "ods1_roundtrip_test.py")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-400:] + r.stderr[-400:]
    assert "round-trip regression passed" in r.stdout


def test_ods1_diag_help():
    r = subprocess.run([sys.executable, "-I", str(HERE / "ods1_diag.py"), "-h"], capture_output=True, text=True)
    assert r.returncode == 0
