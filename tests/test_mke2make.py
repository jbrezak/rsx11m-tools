import argparse, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import mke2make as m


def args(tmp_path, **kw):
    mlb = tmp_path / "mlb"; src = tmp_path / "sources" / "011010"
    mlb.mkdir(); src.mkdir(parents=True)
    (mlb / "EXEMC.MLB").write_text("x"); (mlb / "RSXMAC.SML").write_text("x")
    (src / "RSXMC.MAC").write_text("; sys\n")
    d = dict(volume=str(tmp_path / "vol"), map=[], mlb_root=str(mlb), source_root=str(tmp_path / "sources"),
             syslib=str(mlb / "RSXMAC.SML"), lib_dir=str(tmp_path / "olb"), macro11="macro11", link11="link11", lbr="lbr.py")
    d.update(kw)
    return argparse.Namespace(**d)


MKE = """; Generated

ALL1 = APP.TSK
all: $(ALL1)

MAIN.OBJ: MAIN.MAC LIB.INC
\tMAC MAIN,MAIN=MAIN

APP.TSK: MAIN.OBJ APP.TKB
\tTKB @APP.TKB

APP.OLB: MAIN.OBJ UTIL.OBJ
\tLBR APP.OLB/CR
\tLBR APP.OLB/RP=MAIN
\tLBR APP.OLB/RP=UTIL

APP.MLB: MACS.MAC
\tLBR APP.MLB/CR::::MAC
\tLBR APP.MLB/RP=MACS.MAC

clean:
\t-PIP *.OBJ;*/DE
\t-PIP *.MAP;*/DE
"""


def test_names_are_lowercased_and_variables_kept(tmp_path):
    text, _ = m.translate(MKE, args(tmp_path))
    assert "ALL1 = app.tsk" in text
    assert "all: $(ALL1)" in text
    assert "main.obj: main.mac lib.inc" in text


def test_mac_becomes_macro11_with_system_library(tmp_path):
    (tmp_path / "main.mac").write_text("")
    text, _ = m.translate(MKE, args(tmp_path))
    assert "$(MACRO11) -o main.obj -l main.lst" in text
    assert "-s " in text and "rsxmac.sml" in text.lower()
    assert "|| { rm -f main.obj main.lst; exit 1; }" in text   # macro11's exit status decides
    assert "grep" not in text and ".log" not in text


def test_tkb_runs_link11_with_lower_case_names_and_logicals(tmp_path):
    text, _ = m.translate(MKE, args(tmp_path, map=["CRYPTO$LIB=/x/crypto"]))
    assert "$(LINK11) --tkb app.tkb" in text
    assert "'CRYPTO$$LIB'=/x/crypto" in text and "'SY'=" in text and "LOWER" not in text


def test_lbr_commands_are_collected_per_library(tmp_path):
    text, _ = m.translate(MKE, args(tmp_path))
    assert "$(LBR) create-olb app.olb main.obj util.obj" in text
    assert "$(LBR) create -P app.mlb macs.mac" in text


def test_clean_and_unknown_commands(tmp_path):
    text, _ = m.translate(MKE + "X.TSK: X.OBJ\n\tBP2 X.B2S\n", args(tmp_path))
    assert "-rm -f *.obj *.map" not in text and "-rm -f *.obj" in text and "-rm -f *.map" in text
    assert "skipped x.tsk: no cross toolchain" in text


def test_targets_made_from_a_skipped_target_are_skipped(tmp_path):
    mke = "all: Z.OLB\n\nA.OBJ: A.B2S\n\tBP2 A.B2S\n\nZ.OLB: A.OBJ\n\tLBR Z.OLB/CR\n"
    text, _ = m.translate(mke, args(tmp_path))
    assert "skipped a.obj" in text and "skipped z.olb" in text
    assert "create-olb" not in text


def test_mac_block_with_system_pass_one_file_and_local_library(tmp_path, monkeypatch):
    work = tmp_path / "x"
    work.mkdir()
    (work / "t.mac").write_text("\t.LIBRARY /MYLIB/\n")
    monkeypatch.chdir(work)
    mke = ("MYLIB.MLB: M.MAC\n\tLBR MYLIB.MLB/CR::::MAC\n\tLBR MYLIB.MLB/RP=M.MAC\n\n"
           "T.OBJ: T.MAC\n\tMAC @\n\tT,T=LB:[1,1]EXEMC/ML,LB:[11,10]RSXMC/PA:1,-\n\tSY:[X]T\n\t^Z\n")
    text, _ = m.translate(mke, args(tmp_path, volume=str(tmp_path)))
    head, _, rule = text.partition("t.obj:")
    assert rule.startswith(" t.mac mylib.mlb")          # the library built here is a prerequisite
    assert "-m mylib.mlb" in rule and "EXEMC.MLB" in rule and "RSXMC.MAC" in rule


def test_bp2_at_without_end_marker_does_not_swallow_the_rest(tmp_path):
    mke = "all: B.TSK C.OBJ\n\nB.OBJ: B.B2S\n\tBP2 @\n\tOLD $<\n\tCOMPILE $./VARIANT:0\n\nC.OBJ: C.MAC\n\tMAC C,C=C\n"
    text, _ = m.translate(mke, args(tmp_path))
    assert "skipped b.obj" in text and "c.obj: c.mac" in text


def test_library_named_through_a_producer_logical(tmp_path, monkeypatch):
    prod = tmp_path / "crypto"; prod.mkdir(); (prod / "crypto.mlb").write_text("x")
    work = tmp_path / "w"; work.mkdir(); monkeypatch.chdir(work)
    (work / "a.mac").write_text("\t.LIBRARY CRYPTO$LIB:CRYPTO\n\t.END\n")
    text, _ = m.translate("A.OBJ: A.MAC\n\tMAC A,A=A\n", args(tmp_path, map=["CRYPTO$LIB=" + str(prod)]))
    assert "-m %s" % (prod / "crypto.mlb") in text


def test_mkrpm_rule_runs_mkpkg_and_verifies(tmp_path, monkeypatch):
    work = tmp_path / "w"; work.mkdir(); monkeypatch.chdir(work)
    (work / "app.rpm").write_text("")
    other = tmp_path / "vol" / "other"; other.mkdir(parents=True); (other / "app.tsk").write_text("")
    text, _ = m.translate("all: APP.PKG\n\nAPP.PKG: APP.RPM APP.TSK NOPE.HLP\n\tMKRPM APP\n",
                          args(tmp_path, mkpkg="mkpkg.py", lbrpy="lbr.py"))
    assert "app.pkg: app.rpm " in text and "other/app.tsk" in text and "nope.hlp" not in text
    assert "\n\t$(MKPKG) app.rpm -o app.pkg --lbr $(LBRPY)" in text and "--verify app.pkg" in text


CMKE = "all: APP.TSK\n\nMAIN.OBJ: MAIN.C MAIN.H\n\tCC MAIN.C\n\nAPP.TSK: MAIN.OBJ APP.TKB\n\tTKB @APP.TKB\n"


def test_cc_runs_rsxcc_with_dependency_file(tmp_path):
    text, _ = m.translate(CMKE, args(tmp_path, rsxcc="python3 rsxcc.py --gcc /opt/xgcc"))
    assert "RSXCC ?= python3 rsxcc.py --gcc /opt/xgcc" in text
    assert "main.obj: main.c main.h" in text
    assert "\t$(RSXCC) --deps main.d -I . -o main.obj main.c" in text
    # the compiler's own dependency list is read back, so a header change rebuilds the object
    assert "-include main.d" in text


def test_cc_maps_the_dec_include_logical(tmp_path):
    inc = tmp_path / "inc"
    text, _ = m.translate(CMKE, args(tmp_path, rsxcc="rsxcc", map=["PDP11C$INCLUDE=%s" % inc]))
    assert "-I . -I %s " % inc in text


def test_cc_extra_flags_and_include_dirs(tmp_path):
    text, _ = m.translate(CMKE, args(tmp_path, rsxcc="rsxcc", c_flags="--dec-main --cflag=-w", c_inc=["/a", "/b"]))
    assert "$(RSXCC) --dec-main --cflag=-w --deps main.d -I . -I /a -I /b -o main.obj main.c" in text


def test_cc_without_a_compiler_skips_the_target_and_what_uses_it(tmp_path):
    text, _ = m.translate(CMKE, args(tmp_path))
    assert "skipped main.obj" in text and "skipped app.tsk" in text
    assert "$(RSXCC)" not in text and "--tkb" not in text


def test_cc_with_a_switch_and_a_lower_case_source(tmp_path):
    text, _ = m.translate("X.OBJ: X.C\n\tCC/LIST X.C\n", args(tmp_path, rsxcc="rsxcc"))
    assert "-o x.obj x.c" in text


def test_rsxcc_writes_the_dependency_file(tmp_path, monkeypatch):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
    import rsxcc
    seen = []

    class R:
        returncode = 0
        stdout = stderr = ""

    def fake(cmd, **kw):
        seen.append(cmd)
        if "-S" in cmd:
            open(cmd[cmd.index("-o") + 1], "w").write("\t.globl main\nmain:\n\trts pc\n")
        return R()
    monkeypatch.setattr(rsxcc, "run", fake)
    (tmp_path / "a.c").write_text("")
    rsxcc.compile_file(str(tmp_path / "a.c"), str(tmp_path / "a.obj"), "/g", "macro11", [], deps=str(tmp_path / "a.d"))
    gcc = seen[0]
    assert "-MMD" in gcc and gcc[gcc.index("-MF") + 1] == str(tmp_path / "a.d")
    assert gcc[gcc.index("-MT") + 1] == str(tmp_path / "a.obj")
