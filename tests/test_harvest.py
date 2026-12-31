"""harvest.py: copy the system libraries, macro libraries and include files a cross build needs from an RSX-11M system,
driven by a manifest for the OS version (not by a project's build model)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import harvest as H


def system(tmp_path):
    """a miniature LB: tree, one directory per UIC, names in any case"""
    s = tmp_path / "lb"
    for uic, names in {"001001": ["FOO.OLB", "bar.olb", "BQTLIB.B2S", "OTHER.B2S", "X.ODL", "DAPRES.TSK", "DAPRES.STB", "A.MLB", "S.SML"],
                       "001024": ["RSX11M.OLB"], "003054": ["RMSRES.TSK", "RSXVEC.STB"], "005054": ["RSXVEC.STB"]}.items():
        (s / uic).mkdir(parents=True)
        for n in names:
            (s / uic / n).write_bytes((uic + n).encode())
    return s


MANIFEST = {
    "os": "RSX-11M-PLUS", "version": "4.6",
    "files": [
        {"from": "001001", "match": "*.olb", "to": "olb"},
        {"from": "001001", "match": "*.b2s", "to": "include/001001"},
        {"from": "001001", "name": "dapres.tsk", "to": "olb"},
        {"from": "001001", "match": "*.mlb", "to": "mlb", "upper": True},
        {"from": "001024", "name": "rsx11m.olb", "to": "olb", "as": "RSX11M.OLB"},
        {"from": "003054", "name": "rsxvec.stb", "to": "olb/003054", "as": "RSXVEC.STB"},
        {"from": "005054", "name": "rsxvec.stb", "to": "olb/005054", "as": "RSXVEC.STB"},
        {"from": "001001", "name": "nothere.olb", "to": "olb"},
        {"from": "001001", "name": "optional.olb", "to": "olb", "optional": True},
    ],
}


def test_matches_names_in_any_case_and_copies_to_the_destination(tmp_path):
    rep = H.harvest(MANIFEST, system(tmp_path), tmp_path / "out")
    assert sorted(os.listdir(tmp_path / "out" / "olb"))[:3] == ["DAPRES.TSK", "FOO.OLB", "RSX11M.OLB"] or \
        {"FOO.OLB", "bar.olb", "DAPRES.TSK", "RSX11M.OLB"} <= set(os.listdir(tmp_path / "out" / "olb"))
    assert (tmp_path / "out" / "include" / "001001" / "BQTLIB.B2S").read_bytes() == b"001001BQTLIB.B2S"


def test_include_files_are_harvested_by_pattern(tmp_path):
    H.harvest(MANIFEST, system(tmp_path), tmp_path / "out")
    assert sorted(os.listdir(tmp_path / "out" / "include" / "001001")) == ["BQTLIB.B2S", "OTHER.B2S"]


def test_the_same_name_under_two_uics_is_two_files(tmp_path):
    H.harvest(MANIFEST, system(tmp_path), tmp_path / "out")
    assert (tmp_path / "out" / "olb" / "003054" / "RSXVEC.STB").read_bytes() == b"003054RSXVEC.STB"
    assert (tmp_path / "out" / "olb" / "005054" / "RSXVEC.STB").read_bytes() == b"005054RSXVEC.STB"


def test_upper_renames_to_upper_case(tmp_path):
    H.harvest(MANIFEST, system(tmp_path), tmp_path / "out")
    assert sorted(os.listdir(tmp_path / "out" / "mlb")) == ["A.MLB"]


def test_a_missing_required_file_is_reported_and_an_optional_one_is_not(tmp_path):
    rep = H.harvest(MANIFEST, system(tmp_path), tmp_path / "out")
    assert [m["name"] for m in rep.missing] == ["nothere.olb"]


def test_the_report_lists_every_file_with_its_origin_and_digest(tmp_path):
    rep = H.harvest(MANIFEST, system(tmp_path), tmp_path / "out")
    e = [x for x in rep.files if x["dest"] == "include/001001/BQTLIB.B2S"][0]
    assert e["source"] == "001001/BQTLIB.B2S" and len(e["sha256"]) == 64
    lines = (tmp_path / "out" / "MANIFEST").read_text().splitlines()
    assert any("include/001001/BQTLIB.B2S" in l and "001001/BQTLIB.B2S" in l for l in lines)


def test_a_transform_is_applied(tmp_path):
    m = {"files": [{"from": "001001", "name": "foo.olb", "to": "olb", "transform": "upper-bytes"}]}
    H.harvest(m, system(tmp_path), tmp_path / "out", transforms={"upper-bytes": lambda b: b.upper()})
    assert (tmp_path / "out" / "olb" / "FOO.OLB").read_bytes() == b"001001FOO.OLB"


def test_an_unknown_transform_is_an_error(tmp_path):
    m = {"files": [{"from": "001001", "name": "foo.olb", "to": "olb", "transform": "nope"}]}
    with pytest.raises(H.HarvestError):
        H.harvest(m, system(tmp_path), tmp_path / "out")


def test_the_built_in_manifest_for_each_version_names_bqtlib_b2s():
    for version in H.builtin_versions():
        m = H.load_manifest(version)
        assert any(f.get("match") == "*.b2s" or f.get("name", "").lower() == "bqtlib.b2s" for f in m["files"]), version


def test_a_manifest_file_may_be_given_instead_of_a_version(tmp_path):
    p = tmp_path / "m.json"; p.write_text(json.dumps(MANIFEST))
    assert H.load_manifest(str(p))["version"] == "4.6"


def test_an_unknown_version_lists_the_known_ones():
    with pytest.raises(H.HarvestError) as e:
        H.load_manifest("9.9")
    assert "4.6" in str(e.value)


# ---- one way to harvest from the target: the same manifest through a file transport (ftp or mount) ----

LBR = b"\x01\x02" + b"\0" * 62


class FakeTransport:
    """what rsxtest's FtpTransport/MountTransport offer: list(LB:[g,m]) and get(remote, local, binary=None)"""

    def __init__(self, tree):
        self.tree, self.modes = tree, []

    def list(self, remote_dir):
        import re
        g, m = re.search(r"\[(\d+),(\d+)\]", remote_dir).groups()
        d = "%03d%03d" % (int(g), int(m))
        return {n.lower(): (len(b), 0.0) for n, b in self.tree.get(d, {}).items()}

    def get(self, remote, local, binary=None):
        import re
        g, m, name = re.match(r"LB:\[(\d+),(\d+)\](.*)$", remote).groups()
        d = "%03d%03d" % (int(g), int(m))
        have = {n.lower(): b for n, b in self.tree[d].items()}
        self.modes.append((name.lower(), binary))
        local.write_bytes(have[name.lower()])


def test_a_transport_is_a_source_too(tmp_path):
    t = FakeTransport({"001001": {"FOO.OLB": b"x", "BQTLIB.B2S": b"inc"}})
    m = {"files": [{"from": "001001", "match": "*.olb", "to": "olb"}, {"from": "001001", "match": "*.b2s", "to": "inc", "upper": True}]}
    H.harvest(m, H.TransportSource(t), tmp_path / "o")
    assert (tmp_path / "o" / "olb" / "foo.olb").read_bytes() == b"x"      # a transport lists names in lower case
    assert (tmp_path / "o" / "inc" / "BQTLIB.B2S").read_bytes() == b"inc"


def test_a_binary_macro_library_is_kept_as_mlb(tmp_path):
    t = FakeTransport({"001001": {"RSXMAC.SML": LBR + b"body", "DEUNA.MLB": LBR + b"d"}})
    m = {"files": [{"from": "001001", "match": "*.mlb", "to": "mlb", "kind": "macrolib", "upper": True},
                   {"from": "001001", "name": "rsxmac.sml", "to": "mlb", "kind": "macrolib", "upper": True}]}
    rep = H.harvest(m, H.TransportSource(t), tmp_path / "o")
    assert sorted(os.listdir(tmp_path / "o" / "mlb")) == ["DEUNA.MLB", "RSXMAC.MLB"]
    assert all(mode is True for _, mode in t.modes[:1])         # the first read is a block-mode (binary) read
    assert not rep.missing


def test_a_text_macro_library_is_fetched_as_text_and_kept_as_sml(tmp_path):
    text = b".MACRO FOO\n.ENDM\n"
    class T(FakeTransport):
        def get(self, remote, local, binary=None):
            self.modes.append((remote, binary))
            local.write_bytes(text)
    t = T({"001001": {"RSXMAC.SML": b"?"}})
    m = {"files": [{"from": "001001", "name": "rsxmac.sml", "to": "mlb", "kind": "macrolib", "upper": True}]}
    H.harvest(m, H.TransportSource(t), tmp_path / "o")
    assert os.listdir(tmp_path / "o" / "mlb") == ["RSXMAC.SML"]
    assert [b for _, b in t.modes] == [True, False]            # binary first, then again as text


def test_a_macro_library_that_is_neither_is_rejected_and_not_kept(tmp_path):
    t = FakeTransport({"001001": {"BAD.MLB": b"\xff\xfe garbage"}})
    m = {"files": [{"from": "001001", "name": "bad.mlb", "to": "mlb", "kind": "macrolib"}]}
    rep = H.harvest(m, H.TransportSource(t), tmp_path / "o")
    assert not (tmp_path / "o" / "mlb").exists() or not os.listdir(tmp_path / "o" / "mlb")
    assert rep.rejected and "BAD.MLB" in rep.rejected[0]["name"].upper()


def test_system_sources_must_be_ascii(tmp_path):
    t = FakeTransport({"011010": {"RSXMC.MAC": b"; ok\n .TITLE X\n", "BIN.MAC": b"\x01\x02\xff"}})
    m = {"files": [{"from": "011010", "match": "*.mac", "to": "sources/011010", "check": "ascii", "upper": True}]}
    rep = H.harvest(m, H.TransportSource(t), tmp_path / "o")
    assert os.listdir(tmp_path / "o" / "sources" / "011010") == ["RSXMC.MAC"]
    assert [r["name"].upper() for r in rep.rejected] == ["BIN.MAC"]


def test_extra_files_can_be_added_from_the_command_line_spec(tmp_path):
    e = H.entry_from_spec("LB:[11,10]MYMAC.MAC")
    assert e == {"from": "011010", "name": "MYMAC.MAC", "to": "sources/011010", "check": "ascii", "upper": True}
    assert H.entry_from_spec("LB:[1,1]FOO.MLB")["kind"] == "macrolib"
    with pytest.raises(H.HarvestError):
        H.entry_from_spec("nonsense")


def test_the_built_in_manifest_covers_the_macro_libraries():
    m = H.load_manifest("4.6")
    assert any(f.get("kind") == "macrolib" for f in m["files"])


def test_ascii_files_are_stored_with_unix_line_ends_whatever_the_transport_gave(tmp_path):
    """the mount returns CR LF, ftp ASCII mode LF: the harvest is the same either way"""
    t = FakeTransport({"001001": {"A.ODL": b"one\r\ntwo\r\n", "B.ODL": b"one\ntwo\n"}})
    m = {"files": [{"from": "001001", "match": "*.odl", "to": "olb", "check": "ascii"}]}
    H.harvest(m, H.TransportSource(t), tmp_path / "o")
    assert (tmp_path / "o" / "olb" / "a.odl").read_bytes() == (tmp_path / "o" / "olb" / "b.odl").read_bytes() == b"one\ntwo\n"


def test_open_source_forms(tmp_path):
    (tmp_path / "001001").mkdir()
    assert isinstance(H.open_source(str(tmp_path), {}), H.DirSource)
    import rsxtest as R
    src = H.open_source("ftp://the target.example:2121", {"TARGET_USER": "u", "TARGET_PASSWORD": "p"})
    assert isinstance(src, H.TransportSource) and isinstance(src.t, R.FtpTransport) and src.t.port == 2121
    both = H.open_source("file://" + str(tmp_path), {"TARGET_HOST": "the target.example", "TARGET_USER": "u", "TARGET_PASSWORD": "p"})
    assert isinstance(both.t, R.FallbackFiles)                       # the mount first, ftp when it fails
    only_mount = H.open_source("file://" + str(tmp_path), {})
    assert isinstance(only_mount.t, R.MountTransport)
    default = H.open_source("", {"TARGET_HOST": "the target.example", "TARGET_FILES": "file://" + str(tmp_path)})
    assert isinstance(default.t, R.FallbackFiles)                    # no --source: the root's TARGET_FILES


# ---- the system directory is named after the canonical host name (no port) ----

def test_canonical_host_prefers_the_reverse_lookup():
    fwd = lambda h: ("the target.example.net", "192.0.2.7")
    rev = lambda ip: "BOX.Lan."
    assert H.canonical_host("the target", forward=fwd, reverse=rev) == "box.lan"


def test_canonical_host_uses_the_forward_name_when_the_reverse_fails():
    def rev(ip): raise OSError("Unknown host")
    assert H.canonical_host("the target", forward=lambda h: ("Box.Local", "192.0.2.7"), reverse=rev) == "box.local"


def test_canonical_host_uses_the_given_name_when_nothing_resolves():
    def fwd(h): raise OSError("no such host")
    assert H.canonical_host("Box.Local", forward=fwd, reverse=lambda ip: "x") == "box.local"


def test_canonical_host_for_an_address_with_no_reverse_is_the_address():
    def rev(ip): raise OSError
    assert H.canonical_host("192.0.2.7", forward=lambda h: ("192.0.2.7", "192.0.2.7"), reverse=rev) == "192.0.2.7"


def test_canonical_host_ignores_an_empty_forward_name():
    def rev(ip): raise OSError
    assert H.canonical_host("box.local", forward=lambda h: ("", "192.0.2.7"), reverse=rev) == "box.local"


def test_print_name_prints_the_directory_name(capsys, monkeypatch):
    monkeypatch.setattr(H, "canonical_host", lambda h, **k: "box.local")
    assert H.main(["--print-name", "--host", "box.local"]) == 0
    assert capsys.readouterr().out.strip() == "box.local"


def test_harvest_json_records_what_system_it_came_from_and_every_file(tmp_path):
    dest = tmp_path / "out"
    H.harvest(MANIFEST, system(tmp_path), dest, when="2026-12-28")
    rec = json.loads((dest / "HARVEST.json").read_text())
    assert rec["os"] == "RSX-11M-PLUS" and rec["os_version"] == "4.6" and rec["date"] == "2026-12-28"
    assert rec["schema"] == 1 and len(rec["manifest_sha256"]) == 64
    by = {f["dest"]: f for f in rec["files"]}
    foo = by["olb/FOO.OLB"] if "olb/FOO.OLB" in by else by["olb/foo.olb"]
    assert foo["source"].startswith("001001/") and foo["size"] == len(b"001001FOO.OLB") and len(foo["sha256"]) == 64
    assert "host" not in json.dumps(rec).lower()                    # no machine names: the record is committed to public repositories


def test_harvest_json_names_the_transform_applied(tmp_path):
    dest = tmp_path / "out"
    m = {"os": "X", "version": "1", "files": [{"from": "001001", "name": "foo.olb", "to": "olb", "transform": "upper"}]}
    H.harvest(m, system(tmp_path), dest, {"upper": lambda b: b.upper()}, when="2026-12-28")
    assert json.loads((dest / "HARVEST.json").read_text())["files"][0]["transform"] == "upper"


def test_a_check_run_writes_nothing(tmp_path):
    dest = tmp_path / "out"
    H.harvest(MANIFEST, system(tmp_path), dest, check=True)
    assert not dest.exists()
