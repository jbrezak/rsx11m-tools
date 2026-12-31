"""Tests for tools/pmd.py against the real post-mortem-dump fixtures.

Two shapes are pinned:

* ``ssh.pmd`` — a clean (FTP-ASCII) M-PLUS split-I/D dump of the SSH client
  task (TT31). It carries the full symbolication chain (SSH.MAP /
  SSH.symbol-table.json), so its backtrace call sites are the exact addresses
  doc/pmd.md §5b resolves to sshpkt/sshses/sshmain.
* ``NTNNS.PMD.gz`` — the raw-record form (binary FCS framing bytes at line
  starts, CR line ends), a single-I-space task with a resident library. Pins
  the tolerant line-hygiene path and an even-PC ``fault`` (bad dispatch).
"""
from __future__ import annotations
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import pmd

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
SSH = os.path.join(FIX, "ssh.pmd")
NTNNS = os.path.join(FIX, "NTNNS.PMD.gz")

# the post-mortem dumps are the target's memory images: not in the public tree, and the tests skip without them
pytestmark = pytest.mark.skipif(not (os.path.exists(SSH) and os.path.exists(NTNNS) and os.path.exists(os.path.join(FIX, "SSH.symbol-table.json"))),
                                reason="the post-mortem dump fixtures are not present")


@pytest.fixture(scope="module")
def ssh():
    return pmd.Pmd(SSH)


@pytest.fixture(scope="module")
def ntnns():
    return pmd.Pmd(NTNNS)


# -- header / info -------------------------------------------------------- #
def test_ssh_info(ssh):
    i = ssh.info()
    assert i["dump_type"] == "post-mortem"
    assert i["snapshot_id"] is None
    assert i["task"] == "TT31"
    assert i["time"] == "10-JUL-26 20:47"
    assert i["pc"] == "000001"
    assert i["abort_reason"] == "T BIT TRAP OR BPT EXECUTION"
    assert i["ti_device"] == "TT31:"
    assert i["load_device"] == "DU0:"
    assert i["integrity_mismatches"] == 0


def test_ssh_registers(ssh):
    r = ssh.registers()
    assert r["regs"] == {"R0": "014516", "R1": "000004", "R2": "000044",
                         "R3": "000000", "R4": "052524", "R5": "000004",
                         "SP": "001370", "PS": "154026"}
    # PS=154026 decodes to the coherent T-bit signature of §5a.
    assert r["ps_decode"]["cur_mode"] == "user"
    assert r["ps_decode"]["prev_mode"] == "super"
    assert r["ps_decode"]["tbit"] is True
    assert r["dsw"] == -4095
    assert r["uic"] == "001,001"
    assert "REM" in r["status_flags"] and "CMD" in r["status_flags"]
    assert r["event_flags"] == [{"range": "1-16", "mask": "170010"}]


def test_ssh_fpu_block_does_not_clobber_registers(ssh):
    # The FPU section reuses R0-R5 (with four zero words each) and contains its
    # own blank lines — the parser must not let it overwrite the real regs.
    assert ssh.regs["R4"] == 0o052524
    assert ssh.fpu["kind"] == "FPU"
    assert ssh.fpu["status"] == "000000"


# -- split I/D windows + duplicate re-expansion --------------------------- #
def test_ssh_windows_split_id(ssh):
    spaces = [(w["space"], oct(w["lo"]), oct(w["hi"])) for w in ssh.windows]
    assert ("I", "0o0", "0o477") in spaces
    assert ("D", "0o0", "0o131377") in spaces
    assert ("I", "0o100000", "0o161777") in spaces
    assert ("D", "0o160000", "0o171377") in spaces


def test_ssh_duplicate_through_reexpands(ssh):
    # In I-space window 0-477: row 000100 is all-zero, then
    # `DUPLICATE THROUGH 000126`, then explicit row 000130 (last word 6).
    assert ssh.imem[0o120] == 0          # a duplicated row, re-expanded
    assert ssh.imem[0o136] == 0o6        # the explicit row after the dup


def test_ssh_luns(ssh):
    luns = {l["unit"]: l["device"] for l in ssh.luns_report()["luns"]}
    assert luns[1] == "TC0:"
    assert luns[4] == "TT31:"
    assert luns[7] is None               # a LUN with no assignment


# -- stack + backtrace (the §5b payoff addresses) ------------------------- #
def test_ssh_stack(ssh):
    words = ssh.stack_report()["words"]
    assert words[0]["addr"] == "001370" and words[0]["value"] == "162610"
    # RAD50 column computed from the word, matching the listing.
    assert words[1]["value"] == "137644" and words[1]["rad50"] == "0ZT"


def test_ssh_backtrace_call_sites(ssh):
    bt = ssh.backtrace()
    # innermost first; each frame is a real JSR PC return site.
    assert bt["pc_addresses"] == ["137640", "136106", "135744", "133450", "104714"]
    assert all(f["via"] == "JSR PC" and f["confidence"] == "high"
               for f in bt["frames"])
    assert "find_pc" in bt["note"]


def test_ssh_find_pc(ssh):
    fp = ssh.find_pc(0o137640)
    assert len(fp["windows"]) == 1
    assert fp["windows"][0]["space"] == "I"
    assert fp["windows"][0]["lo"] == "100000"


# -- fault: the wild-branch (odd/near-null PC) case ----------------------- #
def test_ssh_fault_wild_branch(ssh):
    fa = ssh.fault()
    assert fa["fault_pc"] == "000001"
    assert "wild_branch" in fa
    assert "faulting_instruction" not in fa
    # points at the innermost caller that dispatched through the bad pointer
    assert fa["jumped_from"]["call_site"] == "137640"


# -- supervisor-mode awareness -------------------------------------------- #
def test_ssh_fault_flags_supervisor_mode(ssh):
    # PS=154026 has previous-mode = supervisor: the task maps a supervisor-mode
    # library, so a PC that doesn't resolve in user space must be checked
    # against that library. The fault report must carry that guidance.
    fa = ssh.fault()
    mode = fa["mode"]
    assert mode["supervisor_involved"] is True
    assert "supervisor" in mode["note"].lower()
    # this dump has no RESIDENT LIBRARIES MAPPED section, so no library range is
    # available — the note must say so rather than imply one exists.
    assert mode["mapped_libraries"] == []
    assert "no RESIDENT LIBRARIES MAPPED" in mode["note"]


def test_ntnns_fault_not_supervisor(ntnns):
    # PS=170000: current and previous mode both user — no supervisor guidance.
    assert ntnns.fault()["mode"]["supervisor_involved"] is False


# -- supervisor-mode libraries supplied from the label block / .MAP ------- #
# ssh.tsk links two Read-Only SUP PIC libraries (from `tin ...SSH`):
#   FCSRES  supervisor 140000-177777   (FCS file system)
#   CRPSSH  supervisor 000000-067077   (SSH crypto)
# The dump carries neither their code (R-O shared commons) nor a RESIDENT
# LIBRARIES MAPPED section, so the mapping is supplied externally.
SUPLIBS = ["FCSRES:140000-177777", "CRPSSH:0-67077"]


def test_parse_suplib_spec():
    s = pmd.parse_suplib("FCSRES:140000-177777")
    assert s == {"name": "FCSRES", "lo": 0o140000, "hi": 0o177777, "mode": "super"}
    assert pmd.parse_suplib("X:0-77:user")["mode"] == "user"
    with pytest.raises(ValueError):
        pmd.parse_suplib("bogus")


def test_supplied_suplibs_appear_in_fault_mode():
    p = pmd.Pmd(SSH, suplibs=[pmd.parse_suplib(s) for s in SUPLIBS])
    libs = {l["name"]: l for l in p.fault()["mode"]["mapped_libraries"]}
    assert set(libs) == {"FCSRES", "CRPSSH"}
    assert libs["FCSRES"]["base"] == "140000" and libs["FCSRES"]["length"] == "040000"
    assert libs["CRPSSH"]["mode"] == "super" and libs["CRPSSH"]["source"] == "label-block/map"
    assert "NOT in the task dump" in p.fault()["mode"]["note"]


def test_find_pc_reports_mode_aliasing():
    # .R.SUP lives at 153536 (SSH.MAP): the SAME virtual address is user SSH
    # code (I-space window) AND supervisor FCSRES — mode selects the image.
    p = pmd.Pmd(SSH, suplibs=[pmd.parse_suplib(s) for s in SUPLIBS])
    fp = p.find_pc(0o153536)
    assert any(w["space"] == "I" and w["lo"] == "100000" for w in fp["windows"])
    lib = fp["libraries"]
    assert len(lib) == 1 and lib[0]["name"] == "FCSRES"
    assert lib[0]["kind"] == "supervisor-library"
    assert lib[0]["offset"] == "013536"


def test_suplib_code_absent_from_dump():
    # The R-O shared supervisor library code is not part of the task image, so
    # neither CRPSSH (0-67077) nor the FCSRES tail (162000-177777) is dumped.
    p = pmd.Pmd(SSH)
    assert not any(w["lo"] <= 0o040000 <= w["hi"]
                   for w in p.windows if w["space"] == "I")
    assert not any(w["lo"] <= 0o170000 <= w["hi"]
                   for w in p.windows if w["space"] == "I")


def test_find_pc_labels_segment_kind(ntnns):
    # NTNNS's segments are unnamed overlay/co-tree roots, not named libraries.
    segs = ntnns.find_pc(0o120002)["segments"]
    assert segs and all(s["kind"] == "overlay-segment" for s in segs)


# -- symbolication via .MAP / symbol-table.json --------------------------- #
SYMTAB = os.path.join(FIX, "SSH.symbol-table.json")


def test_backtrace_resolves_against_task_symbols():
    # The §5b payoff, in pmd.py: with the task's symbol-table.json the JSR-scan
    # call sites resolve to module!symbol+offset AND source line.
    p = pmd.Pmd(SSH, task_syms=pmd.load_region(SYMTAB))
    frames = p.backtrace()["frames"]
    got = [(f["call_site"], f.get("symbol"), f.get("source")) for f in frames]
    assert got == [
        ("137640", "SSHPKT!RCVENC+10",  "SSHPKT.LST:207"),
        ("136106", "SSHSES!RCVSES",     "SSHSES.LST:518"),
        ("135744", "SSHSES!READOUT+20", "SSHSES.LST:483"),
        ("133450", "SSHSES!DOSES+774",  "SSHSES.LST:107"),
        ("104714", "SSHMAIN!DOCN2+1736", "SSHMAIN.LST:1206"),
    ]


def test_json_symbols_resolve():
    js = pmd.JsonSymbols(SYMTAB)
    assert js.name == "SSH"
    r = js.resolve(0o137640)               # RCVENC + 10
    assert r["symbol"] == "SSHPKT!RCVENC+10"
    assert r["source"] == "SSHPKT.LST:207"
    assert js.resolve(0o137630)["symbol"] == "SSHPKT!RCVENC"   # exact hit, no +off


def test_maps_dir_indexes_by_name_and_filestem(tmp_path):
    # A library artifact is usually named for the library; its internal task
    # name may differ. Index by both so a --suplib name finds it.
    import shutil
    shutil.copy(SYMTAB, tmp_path / "FCSRES.symbol-table.json")
    regions = pmd.load_maps_dir(str(tmp_path))
    assert "FCSRES" in regions          # file stem
    assert "SSH" in regions             # internal task name


def test_suplib_pc_resolved_via_located_region(tmp_path):
    # End-to-end: given the suplib NAME, locate its artifact in the maps dir and
    # symbolicate the supervisor-mode PC. (SSH's own table stands in for a real
    # FCSRES.symbol-table.json — the fixture gap — but the mechanism is exact.)
    import shutil
    shutil.copy(SYMTAB, tmp_path / "FCSRES.symbol-table.json")
    p = pmd.Pmd(SSH, suplibs=[pmd.parse_suplib("FCSRES:100000-161777")],
                regions=pmd.load_maps_dir(str(tmp_path)))
    lib = p.find_pc(0o137640)["libraries"][0]
    assert lib["name"] == "FCSRES"
    assert lib["symbol"] == "SSHPKT!RCVENC+10"
    assert lib["symbol_source"] == "region:FCSRES"


def test_suplib_without_region_says_how_to_resolve():
    # No maps dir supplied: the hit still explains what artifact to provide.
    p = pmd.Pmd(SSH, suplibs=[pmd.parse_suplib("FCSRES:140000-177777")])
    lib = p.find_pc(0o153536)["libraries"][0]
    assert "symbol" not in lib
    assert "--maps-dir" in lib["note"]


# -- strings: the §5a evidence source ------------------------------------- #
def test_ssh_strings_name_the_subsystem(ssh):
    st = ssh.strings()
    blob = " ".join(r["text"] for r in st["d_space_ascii"])
    assert "chacha20-poly1305@openssh.com" in blob
    assert "curve25519-sha256" in blob
    assert "Version exchange" in blob     # the UI state string pins the phase


# ======================================================================== #
# NTNNS — raw-record form + even-PC fault
# ======================================================================== #
def test_ntnns_raw_record_parses(ntnns):
    # Binary FCS framing bytes + CR line ends must be tolerated.
    assert ntnns.task == "NT.NNS"
    assert ntnns.pc == 0o120002
    assert ntnns.abort_reason == "ODD ADDRESS OR OTHER TRAP FOUR"
    assert ntnns.regs["PS"] == 0o170000
    assert ntnns.integrity_mismatches == 0


def test_ntnns_overlay_segments(ntnns):
    segs = ntnns.overlays()["segments"]
    assert len(segs) == 2
    assert segs[0]["base"] == "000000" and segs[0]["length"] == "117200"
    assert segs[1]["base"] == "120000" and segs[1]["length"] == "000100"


def test_ntnns_find_pc_in_segment(ntnns):
    fp = ntnns.find_pc(0o120002)
    assert any(s["base"] == "120000" for s in fp["segments"])
    assert any(w["space"] == "I" for w in fp["windows"])


def test_ntnns_fault_bad_dispatch(ntnns):
    # PC=120002 is even and mapped, but lands on a zero word (HALT) in the
    # tiny resident-library window: a bad dispatch, not real code.
    fa = ntnns.fault()
    assert fa["fault_pc"] == "120002"
    fi = fa["faulting_instruction"]
    assert "HALT" in fi["text"]
    assert "does not point at a valid instruction" in fi["note"]


def test_ntnns_non_split_id_data_reads_fall_back_to_ispace(ntnns):
    # A single-I-space task has no D windows; the data reader must fall back to
    # I-space so effective-address computation still works in fault analysis.
    assert ntnns.dmem == {}
    assert ntnns._dread(0o120004) == ntnns.imem[0o120004]


# -- gzip transparency ---------------------------------------------------- #
def test_gzip_and_raw_agree(tmp_path):
    import gzip
    raw = tmp_path / "NTNNS.PMD"
    raw.write_bytes(gzip.open(NTNNS, "rb").read())
    a = pmd.Pmd(NTNNS).info()
    b = pmd.Pmd(str(raw)).info()
    assert a == b
