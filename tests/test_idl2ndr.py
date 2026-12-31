"""idl2ndr on the srvsvc interface (tests/rpc/srvsvc.idl and .acf): the client and server stubs and the interface metadata."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent / "tools" / "idl2ndr.py"


def _body(path):
    """the generated text without its time stamp line"""
    return [l for l in path.read_text().splitlines() if not l.lstrip("; ").startswith("Generated")]


def _run(out):
    return subprocess.run([sys.executable, "-I", str(TOOL), "-o", str(out), str(HERE / "rpc" / "srvsvc.idl")],
                          capture_output=True, text=True)


def test_srvsvc_stubs(tmp_path):
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr[-500:]
    names = {p.name for p in tmp_path.iterdir()}
    assert {"srvsvcs.mac", "nsec.mac", "nses.mac", "nsgc.mac", "nsgs.mac", "nse.inc", "nsg.inc", "srvsvc.inc"} <= names
    assert "2 of 2 operations generated" in r.stdout


def test_one_operation_only(tmp_path):
    r = subprocess.run([sys.executable, "-I", str(TOOL), "-r", "NetrShareGetInfo", "-o", str(tmp_path),
                        str(HERE / "rpc" / "srvsvc.idl")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-300:]
    assert not (tmp_path / "nsec.mac").exists() or not (tmp_path / "nses.mac").exists()   # only the named operation
    assert (tmp_path / "srvsvcs.mac").exists()


def test_generation_is_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    assert _run(a).returncode == 0 and _run(b).returncode == 0
    for p in a.iterdir():
        assert _body(p) == _body(b / p.name), p.name
