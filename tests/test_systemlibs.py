"""tools/systemlibs.py: where the cross tools find the target's system libraries (olb/, mlb/, include/, sources/), and how tools/system
is brought up to date from a harvest (tools/harvest.py output, or a directory laid out the same way)."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import systemlibs  # noqa: E402


def make_harvest(root, extra=b"", record=True):
    """A small harvest: what harvest.py writes (files under olb/ mlb/ include/ sources/, and MANIFEST: hash16, name, origin)."""
    files = {"olb/syslib.olb": b"SYSLIB" + extra, "olb/bqtlib.olb": b"BQTLIB", "mlb/rsxmac.mlb": b"RSXMAC", "include/001001/x.b2s": b"X"}
    lines = []
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        lines.append("%s  %s  001001/%s\n" % (hashlib.sha256(data).hexdigest()[:16], rel, os.path.basename(rel)))
    (root / "MANIFEST").write_text("".join(lines))
    if record:      # what tools/harvest.py writes beside the MANIFEST
        import json
        (root / "HARVEST.json").write_text(json.dumps({
            "schema": 1, "os": "RSX-11M-PLUS", "os_version": "4.6", "date": "2026-12-01", "tools_revision": "abc1234", "manifest_sha256": "0" * 64,
            "files": [{"dest": rel, "source": "001001/" + os.path.basename(rel), "sha256": hashlib.sha256(d).hexdigest(), "size": len(d), "transform": None}
                      for rel, d in files.items()]}))
    return root


def test_find_prefers_the_environment_then_tools_system_then_a_harvest(tmp_path):
    env_dir, shipped, harvest = tmp_path / "env", tmp_path / "tools" / "system", tmp_path / "root" / "system" / "current"
    for d in (env_dir, shipped, harvest):
        (d / "olb").mkdir(parents=True)
    assert systemlibs.find({"RSX_SYSTEM": str(env_dir)}, tools_dir=tmp_path / "tools", root=tmp_path / "root") == env_dir
    assert systemlibs.find({}, tools_dir=tmp_path / "tools", root=tmp_path / "root") == shipped
    (shipped / "olb").rmdir()
    assert systemlibs.find({}, tools_dir=tmp_path / "tools", root=tmp_path / "root") == harvest
    (harvest / "olb").rmdir()
    assert systemlibs.find({}, tools_dir=tmp_path / "tools", root=tmp_path / "root") is None


def test_an_environment_directory_without_libraries_is_not_taken(tmp_path):
    (tmp_path / "empty").mkdir()
    shipped = tmp_path / "tools" / "system"
    (shipped / "olb").mkdir(parents=True)
    assert systemlibs.find({"RSX_SYSTEM": str(tmp_path / "empty")}, tools_dir=tmp_path / "tools", root=None) == shipped


def test_update_copies_the_harvest_and_records_where_it_came_from(tmp_path):
    src = make_harvest(tmp_path / "harvest")
    dest = tmp_path / "tools" / "system"
    done = systemlibs.update(src, dest, when="2026-12-28")
    assert sorted(done) == ["include/001001/x.b2s", "mlb/rsxmac.mlb", "olb/bqtlib.olb", "olb/syslib.olb"]
    assert (dest / "olb" / "syslib.olb").read_bytes() == b"SYSLIB"
    assert (dest / "MANIFEST").read_text() == (src / "MANIFEST").read_text()
    note = (dest / "SOURCE.txt").read_text()
    assert "2026-12-28" in note and "4 files" in note
    assert systemlibs.check(dest) == []


def test_update_replaces_changed_files_and_removes_those_the_harvest_no_longer_has(tmp_path):
    dest = tmp_path / "tools" / "system"
    systemlibs.update(make_harvest(tmp_path / "h1"), dest)
    h2 = make_harvest(tmp_path / "h2", extra=b"-V2")
    (h2 / "olb" / "bqtlib.olb").unlink()
    text = [l for l in (h2 / "MANIFEST").read_text().splitlines(True) if "bqtlib" not in l]
    (h2 / "MANIFEST").write_text("".join(text))
    done = systemlibs.update(h2, dest)
    assert (dest / "olb" / "syslib.olb").read_bytes() == b"SYSLIB-V2"
    assert not (dest / "olb" / "bqtlib.olb").exists() and "olb/bqtlib.olb" not in done
    assert systemlibs.check(dest) == []


def test_update_refuses_a_harvest_whose_files_do_not_match_its_manifest(tmp_path):
    src = make_harvest(tmp_path / "harvest")
    (src / "olb" / "syslib.olb").write_bytes(b"CORRUPT")                       # the transfer failure system-libs.md warns about
    dest = tmp_path / "tools" / "system"
    with pytest.raises(systemlibs.SystemLibsError, match="syslib.olb"):
        systemlibs.update(src, dest)
    assert not dest.exists()                                                   # nothing was changed


def test_update_refuses_a_directory_that_is_not_a_harvest(tmp_path):
    (tmp_path / "x").mkdir()
    with pytest.raises(systemlibs.SystemLibsError, match="MANIFEST"):
        systemlibs.update(tmp_path / "x", tmp_path / "dest")


def test_check_reports_changed_and_missing_files(tmp_path):
    dest = tmp_path / "tools" / "system"
    systemlibs.update(make_harvest(tmp_path / "h"), dest)
    (dest / "olb" / "syslib.olb").write_bytes(b"edited")
    (dest / "mlb" / "rsxmac.mlb").unlink()
    problems = systemlibs.check(dest)
    assert any("syslib.olb" in p and "changed" in p for p in problems)
    assert any("rsxmac.mlb" in p and "missing" in p for p in problems)


def test_command_line_print_and_update_and_check(tmp_path):
    src = make_harvest(tmp_path / "harvest")
    dest = tmp_path / "tools" / "system"
    env = dict(os.environ, RSX_SYSTEM="")
    run = lambda *a: subprocess.run([sys.executable, str(TOOLS / "systemlibs.py"), *a], capture_output=True, text=True, env=env)
    r = run("--update", str(src), "--dest", str(dest))
    assert r.returncode == 0 and "4 files" in r.stdout
    assert run("--check", "--dest", str(dest)).returncode == 0
    assert run("--print", "--dest", str(dest)).stdout.strip() == str(dest)
    (dest / "olb" / "syslib.olb").write_bytes(b"edited")
    assert run("--check", "--dest", str(dest)).returncode == 1


def test_the_shipped_directory_is_what_the_repository_default_resolves_to():
    # in a checkout tools/system is beside the tools; find() must name it whether or not it holds files yet (it may be absent in a bare clone)
    found = systemlibs.find({}, tools_dir=TOOLS, root=None)
    assert found is None or found == TOOLS / "system"


def test_mkcross_defaults_to_the_shipped_libraries(tmp_path):
    shipped = tmp_path / "tools" / "system"
    for d in ("olb", "mlb", "sources"):
        (shipped / d).mkdir(parents=True)
    (tmp_path / "main.mac").write_text("\t.TITLE X\n\t.END\n")
    (tmp_path / "rsx11m.build.json").write_text(json.dumps({"targets": [{
        "name": "x", "output": "X", "remoteRoot": "SY:[X]", "sources": ["main.mac"], "tkb": {"task": "X", "units": 8}}]}))

    def gen(system, *extra):
        return subprocess.run([sys.executable, str(TOOLS / "mkcross.py"), "--model", str(tmp_path / "rsx11m.build.json"), "--stdout",
                               "--link11", "link11", *extra], capture_output=True, text=True, env=dict(os.environ, RSX_SYSTEM=system)).stdout
    assert "'LB'=%s" % (shipped / "olb") in gen(str(shipped))              # found, and named in every link
    assert str(shipped / "olb") not in gen("none")                         # opted out
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert str(shipped / "olb") not in gen(str(shipped), "--lib-dir", str(other))      # an explicit choice wins


def installed(tmp_path):
    """A tools/system made from a harvest, as --update leaves it."""
    h = make_harvest(tmp_path / "harvest")
    d = tmp_path / "repo" / "tools" / "system"
    systemlibs.update(h, d, when="2026-12-30", label="TEST")
    return d


def test_pack_is_reproducible_and_fetch_restores_the_files_without_touching_the_metadata(tmp_path):
    d = installed(tmp_path)
    a = systemlibs.pack(d, tmp_path / "a" / "rsx11m-system-libs-1.tar.gz")
    b = systemlibs.pack(d, tmp_path / "b" / "rsx11m-system-libs-1.tar.gz")
    assert a == b                                                      # same files, same bytes: the checksum can be recorded
    assert (tmp_path / "a" / "rsx11m-system-libs-1.tar.gz.sha256").read_text().split()[0] == a
    import shutil
    for sub in systemlibs.DATA_DIRS:                                   # a fresh clone: the metadata is in git, the files are not
        shutil.rmtree(d / sub, ignore_errors=True)
    assert systemlibs.check(d)
    prov = (d / "PROVENANCE.json").read_text()
    names = systemlibs.fetch(tmp_path / "a" / "rsx11m-system-libs-1.tar.gz", d)
    assert "olb/syslib.olb" in names and systemlibs.check(d) == []
    assert (d / "PROVENANCE.json").read_text() == prov


def test_fetch_refuses_a_tarball_whose_checksum_is_wrong_or_missing(tmp_path):
    d = installed(tmp_path)
    tb = tmp_path / "x" / "rsx11m-system-libs-1.tar.gz"
    systemlibs.pack(d, tb)
    with pytest.raises(systemlibs.SystemLibsError, match="SHA-256"):
        systemlibs.fetch(tb, d, sha256="0" * 64)
    Path(str(tb) + ".sha256").unlink()
    with pytest.raises(systemlibs.SystemLibsError, match="no checksum"):
        systemlibs.fetch(tb, d)


def test_fetch_refuses_files_that_are_not_the_ones_the_repository_lists(tmp_path):
    d = installed(tmp_path)
    other = tmp_path / "other"
    systemlibs.update(make_harvest(tmp_path / "harvest2", extra=b"-NEWER"), other, when="2026-12-31", label="TEST")
    tb = tmp_path / "x" / "rsx11m-system-libs-2.tar.gz"
    systemlibs.pack(other, tb)
    before = (d / "olb" / "syslib.olb").read_bytes()
    with pytest.raises(systemlibs.SystemLibsError, match="MANIFEST lists"):
        systemlibs.fetch(tb, d)
    assert (d / "olb" / "syslib.olb").read_bytes() == before            # nothing was changed


def test_fetch_refuses_members_outside_the_directory(tmp_path):
    import io, tarfile, gzip
    tb = tmp_path / "evil.tar.gz"
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as t:
        ti = tarfile.TarInfo("../escape"); ti.size = 1
        t.addfile(ti, io.BytesIO(b"x"))
    tb.write_bytes(gzip.compress(raw.getvalue()))
    digest = hashlib.sha256(tb.read_bytes()).hexdigest()
    with pytest.raises(systemlibs.SystemLibsError, match="refusing member"):
        systemlibs.fetch(tb, tmp_path / "dest", sha256=digest)
    assert not (tmp_path / "escape").exists()


def test_command_line_pack_and_fetch(tmp_path):
    d = installed(tmp_path)
    tb = tmp_path / "rsx11m-system-libs-1.tar.gz"
    run = lambda *a: subprocess.run([sys.executable, str(TOOLS / "systemlibs.py"), "--dest", str(d), *a], capture_output=True, text=True)
    assert run("--pack", str(tb)).returncode == 0 and tb.is_file()
    import shutil
    shutil.rmtree(d / "olb")
    r = run("--fetch", str(tb))
    assert r.returncode == 0, r.stderr
    assert run("--check").returncode == 0
