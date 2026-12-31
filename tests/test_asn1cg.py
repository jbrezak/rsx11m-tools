"""asn1cg on the Kerberos V5 ASN.1 module (tests/asn1/krb5.asn1, extracted from the IETF Kerberos 5 RFC) with the profile the Kerberos port uses."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent / "tools" / "asn1cg.py"


def _body(path):
    """the generated text without its time stamp line"""
    return [l for l in path.read_text().splitlines() if not l.lstrip("; ").startswith("Generated")]


def _run(out):
    return subprocess.run([sys.executable, "-I", str(TOOL), "-p", str(HERE / "asn1" / "profiles_full_kerb.json"),
                           str(HERE / "asn1" / "krb5.asn1"), "-o", str(out)], capture_output=True, text=True)


def test_krb5_generates_an_encoder_and_decoder_per_type(tmp_path):
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr[-500:]
    names = sorted(p.name for p in tmp_path.iterdir())
    assert "krb5def.mac" in names                      # the shared macro sidecar
    assert "asreq16d.mac" in names and "asreq16e.mac" in names   # AS-REQ: decoder (d) and encoder (e)
    assert len(names) > 40


def test_generation_is_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    assert _run(a).returncode == 0 and _run(b).returncode == 0
    for p in a.iterdir():
        assert _body(p) == _body(b / p.name), p.name
