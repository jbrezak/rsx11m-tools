"""Tests for tools/mkpkg.py, which builds RPM .PKG files from .RPM files.

The package is a universal library written by lbr.py; the tests that read
one back need that file and are skipped when it cannot be found (set
LBR_PY, or have ../lbr11/src/lbr.py beside this checkout)."""
import datetime
import os
import struct
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import mkpkg  # noqa: E402


def find_lbr():
    for cand in (os.environ.get("LBR_PY"),
                 os.path.join(HERE, "..", "lbr11", "src", "lbr.py"),
                 os.path.join(HERE, "..", "..", "lbr11", "src", "lbr.py"),
                 os.path.join(HERE, "..", "..", "build-root", "tools", "lbr11", "src", "lbr.py")):
        if cand and os.path.isfile(cand):
            try:
                mkpkg.load_lbr(cand)
                return cand
            except mkpkg.RpmError:
                continue
    return None


LBR = find_lbr()
needs_lbr = pytest.mark.skipif(LBR is None, reason="lbr.py with universal support not found")

RPM = """\
# a comment
-NAME
DEMO
A demo package
-VERSION
V1.02
-DESCR
; Demo <tool> for RSX.
-DEP
CRTL
-FILES
LB:[DEMO]DEMO.TSK=SY:[DEMO]DEMO.TSK
'$HLP'=NOTES.TXT
LB:[DEMO]DEMO.OLB=SY:[DEMO]DEMO.OLB(DEMLIB)
-BOOT
        INS LB:[DEMO]DEMO
-PREI
        .EXIT
"""


def write(tmp_path, text=RPM):
    path = tmp_path / "demo.rpm"
    path.write_text(text)
    return str(path)


def test_files_line_module_defaults():
    entry = mkpkg.parse_files_line("LB:[DEMO]DEMO.TSK=SY:[DEMO]DEMO.TSK")
    assert (entry.module, entry.dest_dir, entry.dest_name) == ("DEMTSK", "LB:[DEMO]", "DEMO.TSK")
    assert entry.line == "LB:[DEMO]DEMO.TSK=DEMTSK"
    entry = mkpkg.parse_files_line("'$HLP'=NOTES.TXT")
    assert (entry.dest_dir, entry.dest_name, entry.module) == ("'$HLP'", "NOTES.TXT", "NOTTXT")
    entry = mkpkg.parse_files_line("LB:[X]A.OLB=SY:[X]A.OLB(LIB)")
    assert entry.module == "LIB"


def test_read_rpm_and_inputs(tmp_path):
    pkg = mkpkg.read_rpm(write(tmp_path))
    assert (pkg.name, pkg.version, pkg.filename) == ("DEMO", "V1.02", "DEMO.PKG")
    assert pkg.inputs() == ["DEMO.TSK", "NOTES.TXT", "DEMO.OLB"]
    # FILES 1, DEP 2, DESCR 4, BOOT 40, VERSION 400, NAME 1000, PREI 20000 (octal)
    assert pkg.bits == 0o21447


def test_incomplete_rpm_is_an_error(tmp_path):
    with pytest.raises(mkpkg.RpmError):
        mkpkg.read_rpm(write(tmp_path, "-NAME\nX\nd\n-FILES\n"))
    with pytest.raises(mkpkg.RpmError):
        mkpkg.read_rpm(write(tmp_path, RPM.replace("V1.02", "@DEMO.TSK")))


def test_script_modules(tmp_path):
    pkg = mkpkg.read_rpm(write(tmp_path))
    when = datetime.datetime(2026, 1, 2, 3, 4, 5)
    mods = dict(mkpkg.script_modules(pkg, when, "NODE::DU0:[DEMO]"))
    assert mods["DEP"] == [".ENABLE GLOBAL", '.SETS $DEP ""', ".EXIT", "CRTL"]
    assert mods[".MAIN."][-2:] == [";", "; (Package source is NODE::DU0:[DEMO])"]
    # a line with <...> is written twice
    assert ".IFENABLED DISPLAY ; Demo <tool> for RSX." in mods[".MAIN."]
    assert ".IFDISABLED DISPLAY ; Demo &lttool&gt for RSX." in mods[".MAIN."]
    assert mods["FILES"][0] == "LB:[DEMO]DEMO.TSK=DEMTSK"
    assert mods["VERS"][2] == '.SETS $VERS "DEMO,202601020304,V1.02,A demo package"'
    assert mods["VERS"][-1] == ".SETN $PCAP 21447"
    assert mods["BOOT"][:2] == mkpkg.HEADER


@needs_lbr
def test_build_and_read_back(tmp_path):
    rpm = write(tmp_path)
    (tmp_path / "DEMO.TSK").write_bytes(bytes(range(256)) * 5)
    (tmp_path / "NOTES.TXT").write_bytes(b"one\r\ntwo\n\nlast")
    (tmp_path / "DEMO.OLB").write_bytes(b"\x01" * 512)
    out = str(tmp_path / "out" / "DEMO.PKG")
    when = datetime.datetime(2026, 1, 2, 3, 4, 5)
    mkpkg.build(rpm, out, LBR, {}, [str(tmp_path)], "", "HOST::X", when)

    lbr = mkpkg.load_lbr(LBR)
    data = open(out, "rb").read()
    assert lbr.library_type(data) == "universal"
    mods = lbr.universal_modules(data)
    # inserted in section order, FILES' payloads first, VERS last
    assert [m["name"] for m in sorted(mods, key=lambda m: m["vbn"])] == \
        [".MAIN.", "DEP", "DEMTSK", "NOTTXT", "DEMLIB", "FILES", "BOOT", "PREI", "VERS"]
    assert all(m["vbn"] >= 6 for m in mods)

    by = {m["name"]: m for m in mods}
    assert (by["DEMTSK"]["rtype"], by["DEMTSK"]["rsize"], by["DEMTSK"]["contiguous"]) == (1, 512, True)
    assert lbr.universal_extract(data, "DEMTSK") == bytes(range(256)) * 5
    # text goes in as variable-length records, odd lengths padded
    image = lbr.universal_extract(data, "NOTTXT")
    assert image == (b"\x03\x00one\x00" + b"\x03\x00two\x00" + b"\x00\x00" + b"\x04\x00last")
    assert (by["NOTTXT"]["rtype"], by["NOTTXT"]["ratt"], by["NOTTXT"]["rsize"]) == (2, 2, 4)


@needs_lbr
def test_exact_block_file_has_eof_in_next_block(tmp_path):
    lbr = mkpkg.load_lbr(LBR)
    data = lbr.create_universal(
        [dict(name="A", data=b"x" * 1024, ext="TSK")],
        datetime.datetime(2026, 1, 1))
    # EOF block 3, first free byte 0, two data blocks, one header block
    header = data[5 * 512 + 0: 5 * 512 + 64]
    # MNT is 4 blocks at 2..5, so the module starts at block 6
    hdr = data[(6 - 1) * 512:(6 - 1) * 512 + 64]
    words = struct.unpack("<32H", hdr + bytes(0))
    assert (words[20], words[22], words[23]) == (2, 3, 0)
    assert len(data) == 5 * 512 + 3 * 512
    assert header is not None


# --- verification: what RPM's DOINS/FILES/ISINS need of a package -----------

def build_demo(tmp_path):
    rpm = write(tmp_path)
    (tmp_path / "DEMO.TSK").write_bytes(bytes(range(256)) * 5)
    (tmp_path / "NOTES.TXT").write_bytes(b"one\r\ntwo\n\nlast")
    (tmp_path / "DEMO.OLB").write_bytes(b"\x01" * 512)
    out = str(tmp_path / "DEMO.PKG")
    mkpkg.build(rpm, out, LBR, {}, [str(tmp_path)], "", "HOST::X",
                datetime.datetime(2026, 1, 2, 3, 4, 5))
    return out


def rebuild(path, edit):
    """The package with `edit(modules)` applied to its module list."""
    lbr = mkpkg.load_lbr(LBR)
    data = open(path, "rb").read()
    mods = []
    for m in sorted(lbr.universal_modules(data), key=lambda m: m["vbn"]):
        mods.append(dict(name=m["name"], image=lbr.universal_extract(data, m["name"]),
                         ext=m["ext"], version=m["version"], rtype=m["rtype"],
                         ratt=m["ratt"], rsize=m["rsize"], contiguous=m["contiguous"]))
    edit(mods)
    out = path + ".bad"
    open(out, "wb").write(lbr.create_universal(mods, datetime.datetime(2026, 1, 2), "CMD"))
    return out


def text_module(lines):
    image, longest = mkpkg.load_lbr(LBR).text_image([l.encode() for l in lines])
    return image, longest


def replace(mods, name, lines):
    image, longest = text_module(lines)
    for m in mods:
        if m["name"] == name:
            m.update(image=image, rsize=longest)


@needs_lbr
def test_verify_accepts_a_built_package(tmp_path):
    assert mkpkg.verify_package(build_demo(tmp_path), mkpkg.load_lbr(LBR)) == []


@needs_lbr
def test_verify_cli(tmp_path, capsys):
    pkg = build_demo(tmp_path)
    assert mkpkg.main(["--verify", pkg, "--lbr", LBR]) == 0
    bad = rebuild(pkg, lambda mods: mods.__setitem__(slice(None), [m for m in mods if m["name"] != "VERS"]))
    assert mkpkg.main(["--verify", bad, "--lbr", LBR]) == 1
    assert "no VERS module" in capsys.readouterr().err


@needs_lbr
def test_verify_finds_what_would_fail_on_the_target(tmp_path):
    lbr = mkpkg.load_lbr(LBR)
    pkg = build_demo(tmp_path)

    def problems(edit):
        return mkpkg.verify_package(rebuild(pkg, edit), lbr)

    # a FILES line for a module that is not there
    assert any("DEMLIB" in p for p in problems(
        lambda mods: mods.__setitem__(slice(None), [m for m in mods if m["name"] != "DEMLIB"])))
    # a capability bit without its module
    assert any("BOOT" in p and "no BOOT module" in p for p in problems(
        lambda mods: mods.__setitem__(slice(None), [m for m in mods if m["name"] != "BOOT"])))
    # a module without its bit
    vers = ['.ENABLE SUBSTITUTION', '.ENABLE GLOBAL',
            '.SETS $VERS "DEMO,202601020304,V1.02,A demo package"', '.SETS $DEP ""',
            '.SETN $PCAP 21407']
    assert any("lacks the BOOT bit" in p for p in problems(lambda mods: replace(mods, "VERS", vers)))
    # a package renamed after it was built
    assert any("names package" in p for p in problems(lambda mods: replace(
        mods, "VERS", [l.replace("DEMO,", "OTHER,") for l in vers])))
    # a script jumping to a label it does not have
    assert any("missing label NOWHERE" in p for p in problems(lambda mods: replace(
        mods, "BOOT", mkpkg.HEADER + ["        .IF <EXSTAT> = 1 .GOTO NOWHERE"])))
    # a payload nothing installs
    assert any("not installed by anything" in p for p in problems(lambda mods: replace(
        mods, "FILES", ["LB:[DEMO]DEMO.TSK=DEMTSK"])))
    # a destination with an unbalanced quote
    assert any("unbalanced quote" in p for p in problems(lambda mods: replace(
        mods, "FILES", ["'$HLP=NOTTXT", "LB:[DEMO]DEMO.TSK=DEMTSK", "LB:[DEMO]DEMO.OLB=DEMLIB"])))


@needs_lbr
def test_an_install_writes_the_files_it_was_built_from(tmp_path):
    pkg = build_demo(tmp_path)
    files = mkpkg.extract_files(pkg, mkpkg.load_lbr(LBR))
    assert files["LB:[DEMO]DEMO.TSK"] == bytes(range(256)) * 5
    assert files["LB:[DEMO]DEMO.OLB"] == b"\x01" * 512
    assert files["'$HLP'NOTES.TXT"] == b"one\ntwo\n\nlast\n"
