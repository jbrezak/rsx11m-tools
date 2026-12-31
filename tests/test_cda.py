"""Tests for tools/cda.py against the real crash-dump fixtures.

crash.dsk.gz and CRASH1.dsk.gz are two captures of the *same* forced crash
(XDT>x of task TT0 on the [1,54] 06.10 Executive). They pin down what must be
invariant (build, fault PC/PS, task identity/attributes, the R5==$TKTCB and
kernel-D-space translation invariants) versus what may legitimately vary
(absolute pool addresses, register contents) — see doc/cda.md §2.5.
"""
from __future__ import annotations
import os, re, sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import cda

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
STB = os.path.join(FIX, "rsx11m.stb")
MAP = os.path.join(FIX, "rsx11m.map")
DUMPS = [os.path.join(FIX, "CRASH.dsk.gz"), os.path.join(FIX, "CRASH1.dsk.gz")]

# the system's own symbol table and maps are not in git
pytestmark = pytest.mark.skipif(not (os.path.exists(STB) and os.path.exists(MAP) and os.path.isdir(os.path.join(FIX, "dirmaps"))
                                     and len(os.listdir(os.path.join(FIX, "dirmaps"))) >= 4)
                                or not all(os.path.exists(d) for d in DUMPS),
                                reason="the target's own rsx11m.stb/.map are not present")


def load(dump, execmap=None):
    return cda.CrashDump(cda.DumpImage(dump, 1), cda.SymbolTable(STB), execmap)


@pytest.fixture(scope="module")
def stb():
    return cda.SymbolTable(STB)


def test_stb_parses(stb):
    assert stb.module == "LOWCR"
    assert stb.version == "06.10"
    assert len(stb.symbols) == 2315
    for req in ("$CRDMP", "$CRSBN", "$CRSCS", "$TKTCB", "$STKDP",
                "$CRSST", "$SCMOF", "T.NAM", "T.PCB", "T.ST3", "P.NAM"):
        assert req in stb, req


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_valid_dump(dump):
    v = load(dump).validate()
    assert v["registers_saved"] is True          # $CRDMP != 0
    assert v["crscs_ok"] is True                  # $CRSBN checksum
    assert v["r5_equals_tktcb"] is True           # exec keeps cur TCB in R5
    assert v["kernel_data_space"] is True         # $SCMOF != 0
    assert v["scmof"] == "001015"                 # == kernel D-PAR1
    assert v["valid"] is True


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_registers_invariant(dump):
    r = load(dump).registers()
    assert r["pc"] == "120510"                    # same fault point
    assert r["ps"] == "030002"
    assert r["ps_decode"]["cur_mode"] == "kernel"
    assert r["ps_decode"]["prev_mode"] == "user"
    assert r["state"] == "system"                 # $STKDP == 0
    assert r["kernel_i_par"][0] == "000000"       # I-space APR0 identity
    assert r["kernel_d_par"][1] == "001015"       # D-space APR1 relocated == $SCMOF


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_current_task_invariant(dump):
    """Requires kernel-D-space translation: a raw read yields plausible
    garbage (e.g. 'QNP  N' / 'CR9W8B'); only D-space gives the truth."""
    t = load(dump).current_task()
    assert t["name"] == "TT0"
    assert t["partition"] == "GEN"
    assert t["priority"] == 50
    assert t["is_acp"] is False
    assert t["attributes"] == ["REM", "CMD"]


def test_pool_addresses_vary_but_r5_tracks():
    """The two dumps differ in absolute pool placement; R5 must track $TKTCB
    in each (a parser that hard-codes an address would fail one)."""
    tcbs = []
    for dump in DUMPS:
        d = load(dump)
        tcbs.append(d.current_task()["tktcb"])
        assert d.validate()["r5_equals_tktcb"] is True
    assert tcbs[0] != tcbs[1]                      # 057314 vs 057500


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_kernel_stack(dump):
    ks = load(dump).kernel_stack()
    assert ks["sp_k"] == "000710"
    assert ks["stack_top"] == "000754"
    assert len(ks["words"]) == (0o754 - 0o710) // 2  # SP(K)..$STACK
    assert all(set(wd) == {"addr", "value"} for wd in ks["words"])


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_backtrace(dump):
    bt = load(dump).backtrace()
    f0 = bt["frames"][0]
    assert f0["n"] == 0 and f0["kind"] == "fault-pc"
    assert f0["addr"] == "120510"                 # fault PC == $CRUPC
    assert f0["symbol"] == "DCBTA.+42"            # nearest exec symbol (heuristic)
    # flat handoff list for rsx11m_find_pc, innermost first, starts at the fault PC
    assert bt["pc_addresses"][0] == "120510"
    assert all(re.fullmatch(r"[0-7]{6}", a) for a in bt["pc_addresses"])
    assert "find_pc" in bt["note"]


def test_nearest_symbol_skips_offset_symbols(stb):
    # structure-offset / IO-code symbols (X.YYY) must not shadow code addresses
    assert stb.nearest(0o120510) == "DCBTA.+42"
    assert "T.NAM" not in (stb.nearest(0o000010) or "")   # would be an offset sym


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_crash_reason_cpu_abort(dump):
    # These dumps landed in XDT as OD:120510 (odd-address trap), then saved via X.
    # No bugcheck ($BCFAC/$BCERR=0), but CPUERR bit 6 => odd address.
    cr = load(dump).crash_reason()
    assert cr["bugcheck"] is False
    assert cr["cpu_abort"] is True
    assert cr["cpuerr"] == "000100"
    assert "odd address" in cr["causes"]
    assert cr["pc"] == "120510"                # matches XDT's OD:120510
    # internals.txt Ch.10: classify the crash sequence + SST fault code (Table 18-2)
    assert cr["crash_sequence"] == "SST (trap in system state)"
    assert cr["sst_fault_code"] == "000000"    # trap through vector 4
    assert "odd address" in cr["sst_trap"]


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_pool_free_list_intact(dump):
    """Walk the pool free list from $CRAVL and validate every link. These dumps
    crashed on a corrupted *UCB* (an allocated block), not the free list, so the
    free list itself is intact and address-ordered."""
    p = load(dump).pool_check()
    assert p["available"] is True
    assert p["listhead"] == "020550"
    assert p["ok"] is True and p["errors"] == []
    assert p["free_blocks"] >= 10
    addrs = [int(b["addr"], 8) for b in p["blocks"]]
    assert addrs == sorted(addrs)              # free list is address-ordered


def test_pool_check_detects_broken_link():
    """A task that overran an allocated block into the adjacent free block's
    link words yields the classic 'Pool link error' crash (internals Ch.10).
    Inject a corrupt link and confirm cda.py reports it in CDA's wording."""
    d = load(DUMPS[0])
    head = d.S["$CRAVL"]
    mem = {head: 0o2000, 0o2000: 0o2001, 0o2002: 0o4}   # block0 fwd -> odd 2001
    d.kspace.dword = lambda a: mem.get(a, 0)
    p = d.pool_check()
    assert p["ok"] is False
    e = p["errors"][0]
    assert e["reason"] == "odd link pointer"
    assert e["note"] == "Pool link error at 002001 -- FWD ptr = 000000, Size = 000000"


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_active_tasks(dump):
    at = load(dump).active_tasks()
    assert at["current"] == {"CRASH.dsk.gz": "057314", "CRASH1.dsk.gz": "057500"}[os.path.basename(dump)]
    names = {t["name"] for t in at["tasks"]}
    assert {"TT0", "F11ACP", "TELNET", "SSHD", "MCR..."} <= names
    cur = [t for t in at["tasks"] if t["current"]]
    assert len(cur) == 1 and cur[0]["name"] == "TT0" and cur[0]["partition"] == "GEN"
    # the walk terminates at the listhead (no spurious tail entry)
    assert at["count"] >= 15



@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_tcb_status_live_and_stale(dump):
    d = load(dump)
    at = d.active_tasks()
    live = int(at["tasks"][0]["tcb"], 8)
    r = d.tcb_status(live)
    assert r["live"] and r["on_active_list"] and r["name"] == at["tasks"][0]["name"]
    # the active list is a subset of the task list; the walk is not cut at 64
    assert r["active_list_count"] == at["count"]
    # a pool address that is not a TCB is reported as such (use-after-free check)
    stale = d.tcb_status(live + 2)
    assert not stale["live"] and stale["name"] is None

@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_fault_analysis(dump):
    """Automatic OD/NXM root cause: disassemble the faulting instruction,
    compute the odd EA from the saved registers, trace the register source.
    Reproduces the hand analysis of OD:120510 (DRQIO offset-40 corrupt link)."""
    fa = load(dump).fault()
    assert fa["fault_pc"] == "120510"
    fi = fa["faulting_instruction"]
    assert fi["va"] == "120502"
    assert fi["text"] == "CMP 000006(SP),000004(R1)"
    odd = fa["odd_reference"]
    assert odd["register"] == "R1"
    assert odd["register_value"] == "000001"
    assert odd["effective_address"] == "000005"     # R1 + 4, odd
    prov = fa["register_provenance"]
    assert prov["va"] == "120466"
    assert prov["text"] == "MOV 000040(R1),R1"       # followed a corrupt link at offset 40


def test_windowed_frame_symbolication():
    """(a): a kernel APR5/6 frame is symbolicated against the correct windowed
    directive image, picked from the saved PAR + image layout — not by address
    alone (all directive images build at 120000)."""
    dirmaps = os.path.join(FIX, "dirmaps")
    maps = [cda.MapSymbols(os.path.join(dirmaps, f)) for f in sorted(os.listdir(dirmaps))]
    d = cda.CrashDump(cda.DumpImage(DUMPS[0], 1), cda.SymbolTable(STB),
                      region_maps=maps)
    sym, src = d.symbolize(0o120510)
    assert sym == "DRQIO+264"          # DRQIO, the QIO directive processor (DR211M)
    assert src == "map:DR211M"
    # the fault report picks up the same resolution
    fa = d.fault()
    assert fa["faulting_instruction"]["symbol"] == "DRQIO+256"


def test_fault_finds_corrupted_ucb_field():
    """cda.py names the corrupted structure from the crash alone: the SM0: UCB's
    U.PTCB (offset 40) holds 1 — the SMDRV/SMBACP UCB-extension collision bug."""
    fa = load(DUMPS[0]).fault()
    cs = fa["corrupted_structure"]
    assert cs["device"] == "SM0:"
    assert cs["offset"] == "000040"
    assert cs["value"] == "000001"
    assert "U.PTCB" in cs["field"]


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_active_tasks_decode_state(dump):
    """The ATL now decodes each task's T.STAT/T.ST2 into state mnemonics and a
    checkpoint-in-progress flag (used to gate a task-space read)."""
    at = load(dump).active_tasks()
    for t in at["tasks"]:
        assert isinstance(t["state"], list)
        assert "checkpointing" in t
    # F11ACP is present and checkpointable (CHK is an attribute, not CIP)
    f11 = [t for t in at["tasks"] if t["name"] == "F11ACP"][0]
    assert "CHK" in f11["state"] and f11["checkpointing"] is False


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_read_task_matches_saved_dpar(dump):
    """CDA /TASK=name:a:n analog. The current task's virtual-space read must
    agree with the independent saved-D-PAR translation cda.py already does — the
    two derivations of the task's D-space mapping (P.REL+T.OFF vs the crash
    stack) must give the same physical word."""
    d = load(dump)
    cur = d.current_task()["name"]
    r = d.read_task(cur, 0o1234, 16)
    assert r["found"] and r["resident"] is True
    assert r["rows"][0]["addr"] == "001234"
    # cross-check first word against the saved user D-PAR0 route
    k = d.kspace
    pa = (k.udpar[0] << 6) + (0o1234 & 0o17777)
    assert r["rows"][0]["words"][0] == cda.octal(d.img.word(pa))
    # and P.REL+T.OFF equals the saved D-PAR0 (the invariant that makes it work)
    assert (int(r["p_rel"], 8) + int(r["t_off"], 8)) & 0xFFFF == k.udpar[0]


def test_read_task_by_name_and_not_found():
    d = load(DUMPS[0])
    assert d.read_task("NOSUCHTASK", 0)["found"] is False
    # a resident non-current task resolves and reports its partition + state
    r = d.read_task("F11ACP", 0o1000, 0o40)
    assert r["found"] and r["name"] == "F11ACP" and r["partition"] == "GEN"
    assert len(r["rows"]) == 0o40 // 8            # 8 bytes per row


def test_read_task_flags_attached_region():
    """A VA that maps outside the task's own partition (attached resident
    library/common, typically the high APRs) is flagged, never mis-read."""
    r = load(DUMPS[0]).read_task("TT0", 0o160000, 0o20)
    assert all(w == "~attach" for row in r["rows"] for w in row["words"])


CRASH2 = os.path.join(FIX, "CRASH2.dsk.gz")


def test_crash2_is_acp_abort_bugcheck():
    """CRASH2 (XDT 'EM:053122') is a *deliberate* bugcheck: aborting an ACP
    (`ABO SMBACP`) hits `BGCK$A BF.XIT,BE.ACP` in $ABTSK ('CRASH SYSTEM ON ACP
    ABORTS'). The bugcheck macro assembles to EMT 374 with the facility/error
    codes inline (XDT caught the trap before the handler filled $BCFAC/$BCERR),
    so it sets no CPUERR and no $BCFAC — the codes must be read after the EMT."""
    d = load(CRASH2)
    cr = d.crash_reason()
    assert cr["software_trap"] is True          # delivered via the EMT-374 trap
    assert cr["bugcheck"] is True               # ...but it IS a formal bugcheck
    assert cr["cpu_abort"] is False
    assert cr["pc"] == "053122"                 # matches XDT's EM:053122
    assert cr["trap_va"] == "053120"
    assert cr["trap_instruction"] == "104374"   # EMT 374 (the BGCK$ trap)
    assert cr["facility"] == "000311" and cr["facility_name"] == "task exit/abort"
    assert cr["error"] == "000207" and cr["error_name"] == "ACP aborted"
    assert "ACP aborted" in cr["text"] and "forced" not in cr["text"]


def test_crash2_regs_and_fault_defer():
    d = load(CRASH2)
    r = d.registers()
    assert r["pc"] == "053122" and r["ps"] == "030005"
    assert r["ps_decode"]["cur_mode"] == "kernel"
    # fault (an OD/NXM tool) must defer rather than fabricate an operand analysis
    fa = d.fault()
    assert fa["crash_reason"]["software_trap"] is True
    assert fa["faulting_instruction"]["text"] == "EMT 374"
    assert "not an odd-address/NXM fault" in fa["note"]
    assert "odd_reference" not in fa


def test_disassembler_decodes_traps():
    """The decoder now renders EMT/TRAP/IOT/BPT/HALT instead of a bare .WORD."""
    fetch = lambda a: {0: 0o104374, 2: 0o104777, 4: 0o000004,
                       6: 0o000003, 8: 0o000000}.get(a, 0)
    assert cda.decode_insn(0, fetch).text() == "EMT 374"
    assert cda.decode_insn(2, fetch).text() == "TRAP 377"
    assert cda.decode_insn(4, fetch).text() == "IOT"
    assert cda.decode_insn(6, fetch).text() == "BPT"
    assert cda.decode_insn(8, fetch).text() == "HALT"


def test_disassembler_effective_address():
    """The disassembler decodes and computes effective addresses correctly."""
    mem = {0o1000: 0o026661, 0o1002: 0o000006, 0o1004: 0o000004}  # CMP 6(SP),4(R1)
    ins = cda.decode_insn(0o1000, lambda a: mem.get(a, 0))
    assert ins.mnemonic == "CMP" and ins.nwords == 3
    assert ins.text() == "CMP 000006(SP),000004(R1)"
    regs = [0, 1, 0, 0, 0, 0, 0o710, 0o1006]  # R1=1, SP=0710
    dst = ins.ops[1]
    assert dst.effective_address(regs, lambda a: 0) == 0o5   # R1 + 4 = 5 (odd)


@pytest.mark.parametrize("dump", DUMPS, ids=lambda p: os.path.basename(p))
def test_current_task_user_stack(dump):
    """(b): the current task's user stack is reconstructed via the saved user
    PARs, then scanned PMD-style for return-address candidates -> find_pc."""
    ub = load(dump).current_task_stack()
    assert ub["user_sp"] == "001406"
    # candidates are filtered: even, in the task's mapped I-space, >= 001000
    for a in ub["pc_addresses"]:
        assert re.fullmatch(r"[0-7]{6}", a)
        assert int(a, 8) % 2 == 0 and int(a, 8) >= 0o1000
    assert "find_pc" in ub["note"]


def test_exec_map_symbolication():
    """(a): the exec MAP resolves in-image kernel-stack frames to real
    Executive modules — authoritative, vs the heuristic STB fallback."""
    em = cda.MapSymbols(MAP)
    assert em.partition == "EXEPAR"
    assert em.resolve(0o072744) == "DRSUB+3162"
    assert em.resolve(0o042710) == "MDSUB+1132"
    assert em.resolve(0o022052) == "SYSXT+24"
    assert em.resolve(0o120510) is None        # above image -> loaded-driver region

    d = load(DUMPS[0], execmap=em)
    frames = {f["addr"]: f for f in d.backtrace()["frames"]}
    assert frames["072744"]["symbol"] == "DRSUB+3162"
    assert frames["072744"]["sym_source"] == "map"
    assert frames["120510"]["sym_source"] == "stb-heuristic"   # fault PC, above image


def test_gzip_and_raw_agree(tmp_path):
    """DumpImage transparently handles .gz; a decompressed copy reads identically."""
    import gzip
    raw = tmp_path / "crash.dsk"
    raw.write_bytes(gzip.open(DUMPS[0], "rb").read())
    a = load(DUMPS[0]).current_task()
    b = cda.CrashDump(cda.DumpImage(str(raw), 1), cda.SymbolTable(STB)).current_task()
    assert a == b


CRASH3 = os.path.join(FIX, "CRASH3.dsk.gz")
CRASH4 = os.path.join(FIX, "CRASH4.dsk.gz")

# The DR211M image lives in the resident, 38 KB *windowed* DIR11M directive
# partition (P.REL=12015, phys base 1201500). DRSPW's corrupt words sit at
# physical 1220400 (DIR11M offset 017100), which windows into the partition's
# APR6 half (kernel VA ~144xxx, the 140000-157777 range). This physical base is
# NOT the crashing task's saved kernel I-PAR5 << 6 — in a forced capture (CRASH4)
# APR5/6 map the break task, not the directive partition; it is found by matching
# DRSPW's pristine opcode words. Reads below use 1220400 as the DRSPW anchor.
DR211M_PBASE = 0o1220400
DR211M_SIZE = 0o20000
# DRSPW's RPOI$ exit-flag sequence, from the pristine DRSPW.LST:
#   MOVB 13(R3),R2   = 116302 000013     (VA 125266 / 125270)
#   MOV  #1,$TEMP3   = 012767 000001 …   (VA 125274 / 125276)
DRSPW_VA = {0o125266: 0o116302, 0o125274: 0o012767, 0o125276: 0o000001}


def _dr211m_word(path, va):
    img = cda.DumpImage(path, 1)
    return img.word(DR211M_PBASE + (va - 0o120000))


def test_crash3_crash4_directive_code_corruption():
    """CRASH3 and CRASH4 capture the SAME wild write into resident directive
    (DR211M / DRSPW) code, in two different Executive builds. The corruption is a
    byte-level `+2` read-modify (low byte only, no carry) that roves within a
    4-word window of DRSPW's RPOI$ exit-flag path — proving overwritten *code*,
    not a data pointer and not a copy (a copy would deposit buffer bytes; a byte
    +2 is an INCB-class increment through a bad pointer). The shipped build's UCB
    is correctly sized (`smdat.mac` V02.11 `.BLKW 8.`), so the exact writer is not
    yet pinned. See doc/cda.md §3.2."""
    # The intact words confirm the physical base is right; the +2 is the corruption.
    assert _dr211m_word(CRASH3, 0o125266) == DRSPW_VA[0o125266] + 2   # opcode +2
    assert _dr211m_word(CRASH3, 0o125274) == DRSPW_VA[0o125274] + 2   # opcode +2
    assert _dr211m_word(CRASH3, 0o125276) == DRSPW_VA[0o125276]       # operand intact

    # CRASH4 is the matching build for SMDRV V03.17: opcodes pristine, the
    # immediate #1 -> #3 (+2). The corruption roved by a few words vs CRASH3.
    assert _dr211m_word(CRASH4, 0o125266) == DRSPW_VA[0o125266]       # opcode intact
    assert _dr211m_word(CRASH4, 0o125274) == DRSPW_VA[0o125274]       # opcode intact
    assert _dr211m_word(CRASH4, 0o125276) == DRSPW_VA[0o125276] + 2   # #1 -> #3


def test_crash4_is_forced_capture_pool_intact():
    """CRASH4 was forced from XDT (`X`) to capture the corrupted-but-stable state
    in the matching build; it is not itself a fault. The pool free list is intact
    (the corruption is in resident code, not pool), and the running task is the
    innocent `BRK` task, a victim of the dormant corruption."""
    d = load(CRASH4)
    cr = d.crash_reason()
    assert cr["cpu_abort"] is False and cr["bugcheck"] is False
    assert "forced" in cr["text"]
    assert d.pool_check()["ok"] is True
