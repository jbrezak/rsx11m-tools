import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import pytest
import mkadapt, rsxcc

GCC = """.title x.c
\t.psect\tcode,i,ro,con
\t.globl\tmy_function
my_function:
\tjsr\tpc,__udivhi3
\tmov\t#data_in_string,r0
\t.asciz\t"my_function ; not code"
\t.globl\t*G$TIM
\tjsr\tpc,__main
\tjsr\tpc,G$TIM
\t.psect\tdata,d,rw,con
"""

def test_transform_maps_names_and_psects():
    out = rsxcc.transform(GCC, {"__udivhi3": "G$UDV"}, "x")
    assert "\t.globl\tMY.FUN" in out
    assert "\tjsr\tpc,G$UDV" in out
    assert "__main" not in out
    assert ".psect\t$CODEI,RO,I,LCL,REL,CON" in out
    assert ".psect\t$READW,RW,D,GBL,REL,CON,SAV" in out
    assert '"my_function ; not code"' in out      # strings untouched
    assert "\t.globl\tG$TIM" in out and "*G$TIM" not in out

def test_collision_is_an_error():
    src = "\t.globl\tlong_name_a\n\t.globl\tlong_name_b\n"
    with pytest.raises(rsxcc.CompileError, match="both map"):
        rsxcc.transform(src, {})

def test_unknown_psect_is_an_error():
    with pytest.raises(rsxcc.CompileError):
        rsxcc.transform("\t.psect\tweird,d\n", {})

def test_dec_name():
    assert rsxcc.dec_name("my_underscore_function") == "MY.UND"
    assert rsxcc.dec_name("main") == "MAIN"

def test_adapter_generation(tmp_path):
    files = mkadapt.generate(mkadapt.__file__.replace("mkadapt.py", "rsxadapt.json"), str(tmp_path))
    assert len(files) == 12
    tim = (tmp_path / "GTIM.mac").read_text()
    assert "G$TIM::" in tim and "JSR\tPC,GETTIM" in tim and "#2." in tim
    h = (tmp_path / "rsxsys.h").read_text()
    assert 'void GETTIM(short *buf, short *sts) __asm__("G$TIM");' in h
    assert '#ifdef __cplusplus\nextern "C" {' in h and h.rstrip().endswith("#endif")   # usable from C++

def test_adapter_names_validated(tmp_path):
    t = tmp_path / "t.json"
    t.write_text('{"adapters":[{"name":"toolong1","routine":"X","args":1,"c":"void X(void)"}]}')
    with pytest.raises(SystemExit):
        mkadapt.load(str(t))


def test_dec_adapter_copies_arguments_and_reserves_the_slot(tmp_path):
    t = tmp_path / "d.json"
    t.write_text('{"adapters":[{"name":"G$TCP","routine":"TCP","words":1,"conv":"dec"},'
                 '{"name":"G$ISM","routine":".ISME","words":2,"conv":"dec"}]}')
    mkadapt.generate(str(t), str(tmp_path))
    one = (tmp_path / "GTCP.mac").read_text()
    two = (tmp_path / "GISM.mac").read_text()
    assert one.count("MOV\t2.(SP),-(SP)") == 1 and "CLR\t-(SP)" in one and "JSR\tPC,TCP" in one
    # two words: the last argument is at 4(SP) and, once copied, the first is again at 4(SP)
    assert two.count("MOV\t4.(SP),-(SP)") == 2 and "ADD\t#4.,SP" in two and "MOV\t(SP)+,R0" in two
    assert "G$ISM" not in (tmp_path / "rsxsys.h").read_text()      # declared by hand, not generated


def test_dec_main_renames_main_and_references_the_startup():
    asm = "\t.globl\tmain\nmain:\n\tjsr\tpc,foo\n\trts\tpc\n"
    out = rsxcc.transform(asm, {}, "x", dec_main=True)
    assert ".GLOBL\tC$MAIN" in out and "G$MAIN" in out and "\tMAIN" not in out.replace("G$MAIN", "")
    plain = rsxcc.transform(asm, {}, "x")
    assert "C$MAIN" not in plain and "G$MAIN" not in plain


CXX = """.title x.cpp
\t.psect\tcode,i,ro,con
_ZN4Base1fEi:
\trts\tpc
\t.globl\t_ZN5Stack4pushEi
_ZN5Stack4pushEi:
\tjsr\tpc,_ZN4Base1fEi
\trts\tpc
_GLOBAL__I_65535_0_g:
\tjsr\tpc,puts
\trts\tpc
_GLOBAL__D_65535_1_g:
\trts\tpc
\t.globl\t_ZTV4Base
\t.psect\trodata,d,ro,con
_ZTV4Base:
\t.word\t_ZN4Base1fEi
\t.globl\tputs
\t.globl\tmain
"""

def test_cxx_names_become_six_character_object_names():
    out = rsxcc.transform(CXX, {}, "x", cxx=True)
    short = rsxcc.cxx_name("_ZN5Stack4pushEi")
    assert len(short) == 6 and rsxcc.OBJ_OK.match(short)
    assert "\t.globl\t%s" % short in out
    code = [ln for ln in out.splitlines() if not ln.startswith(";")]
    assert not any("_Z" in ln for ln in code)           # only the map comments keep the mangled names

def test_cxx_name_is_stable_and_distinct():
    a, b = rsxcc.cxx_name("_ZN4Base1fEi"), rsxcc.cxx_name("_ZN4BaseD1Ev")
    assert a != b
    assert a == rsxcc.cxx_name("_ZN4Base1fEi")
    assert a[0] == "Z"

def test_cxx_leaves_extern_c_names_to_the_c_mapping():
    out = rsxcc.transform(CXX, {}, "x", cxx=True)
    assert "\t.globl\tPUTS" in out and "\t.globl\tMAIN" in out

def test_cxx_vtable_references_use_the_short_names():
    out = rsxcc.transform(CXX, {}, "x", cxx=True)
    f = rsxcc.cxx_name("_ZN4Base1fEi")
    assert "\t.word\t%s" % f in out

def test_cxx_static_constructors_are_listed_in_the_ctor_psect():
    out = rsxcc.transform(CXX, {}, "x", cxx=True)
    ctor = rsxcc.cxx_name("_GLOBAL__I_65535_0_g")
    assert "\t.word\t%s" % ctor in out
    assert "\t.psect\t$CTORS,RO,D,GBL,REL,CON" in out

def test_cxx_name_collision_is_an_error(monkeypatch):
    monkeypatch.setattr(rsxcc, "cxx_name", lambda s: "ZAAAAA")
    with pytest.raises(rsxcc.CompileError, match="both map"):
        rsxcc.transform("\t.globl\t_ZN1aEv\n\t.globl\t_ZN1bEv\n", {}, cxx=True)


def test_cxx_ctor_table_goes_before_the_end_directive():
    out = rsxcc.transform(CXX + "\t.end\n", {}, "x", cxx=True)
    assert out.rstrip().endswith("\t.end")
    assert out.index("$CTORS") < out.rindex(".end")


def test_cxx_sources_use_the_cxx_driver_and_flags():
    assert rsxcc.is_cxx("a.cpp") and rsxcc.is_cxx("b.cc") and rsxcc.is_cxx("c.cxx")
    assert not rsxcc.is_cxx("d.c")
    assert rsxcc.driver_for("a.cpp") == "xg++" and rsxcc.driver_for("d.c") == "xgcc"
    assert "-fno-exceptions" in rsxcc.CXX_FLAGS and "-fno-rtti" in rsxcc.CXX_FLAGS
    assert "-fno-exceptions" not in rsxcc.GCC_FLAGS


def test_cxx_static_destructors_are_listed_in_their_own_psect():
    out = rsxcc.transform(CXX, {}, "x", cxx=True)
    dtor = rsxcc.cxx_name("_GLOBAL__D_65535_1_g")
    assert "\t.psect\t$DTORS,RO,D,GBL,REL,CON" in out
    assert out.index("$DTORS") < out.index("\t.word\t%s" % dtor)
    assert out.index("\t.word\t%s" % dtor) > out.index("\t.word\t%s" % rsxcc.cxx_name("_GLOBAL__I_65535_0_g"))


def test_every_psect_contribution_ends_even():
    # TKB concatenates the modules' pieces of a psect byte by byte, so an odd-length piece (a string) would put the
    # next module's words at an odd address: each piece ends with .even
    out = rsxcc.transform(GCC + "\t.psect\trodata,d,ro,con\n\t.asciz\t\"odd\"\n\t.end\n", {})
    lines = [l.strip() for l in out.splitlines()]
    for i, l in enumerate(lines):
        if l.startswith(".psect") and i > 2:
            assert lines[i - 1] == ".even", lines[i - 3:i + 1]
    assert lines[-2:] == [".even", ".end"]


def test_end_of_file_without_end_directive_is_padded_too():
    out = rsxcc.transform("\t.psect\trodata,d,ro,con\n\t.asciz\t\"odd\"\n", {})
    assert out.rstrip().endswith(".even")


def test_dec_adapter_long_result_and_swapped_long_argument(tmp_path):
    # DEC C passes a long with the high word first; GCC pushes the low word first.  ftell returns a long in a two-word
    # slot; fseek takes one as argument words 1 and 2.
    t = tmp_path / "d.json"
    t.write_text('{"adapters":[{"name":"G$FTL","routine":"$PTELL","words":1,"conv":"dec","ret":"long"},'
                 '{"name":"G$FSK","routine":"$PSEEK","words":4,"conv":"dec","swap":[1]}]}')
    mkadapt.generate(str(t), str(tmp_path))
    tell = (tmp_path / "GFTL.mac").read_text()
    seek = (tmp_path / "GFSK.mac").read_text()
    assert tell.count("CLR\t-(SP)") == 2 and "MOV\t(SP)+,R1" in tell and "MOV\t(SP)+,R0" in tell
    assert "MOV\t2.(SP),R0" in seek and "MOV\t4.(SP),2.(SP)" in seek and "MOV\tR0,4.(SP)" in seek
    assert seek.index("MOV\tR0,4.(SP)") < seek.index("CLR\t-(SP)")      # swapped before the result slot is pushed


def test_dec_adapter_void_routine_has_no_result_slot(tmp_path):
    # DEC C calls rewind and clearerr without a result slot; one pushed by the adapter makes the callee trap.
    t = tmp_path / "d.json"
    t.write_text('{"adapters":[{"name":"G$RWD","routine":"$PREWI","words":1,"conv":"dec","ret":"void"}]}')
    mkadapt.generate(str(t), str(tmp_path))
    text = (tmp_path / "GRWD.mac").read_text()
    assert "JSR\tPC,$PREWI" in text and "CLR\t-(SP)" not in text and "ADD\t#2.,SP" in text


def test_empty_string_literal_is_one_nul():
    # pdp11.cc output_ascii prints a bare `.asciz` for "" (nothing is left after the terminating NUL is dropped); macro11 makes no byte of it
    src = GCC + "LC1$:\n\t.asciz\t\n\t.even\nLC2$:\n\t.asciz\t\"x\"\n"
    out = rsxcc.transform(src, {"__udivhi3": "G$UDV"}, "x")
    lines = out.splitlines()
    i = lines.index("LC1$:")
    assert lines[i + 1] == "\t.byte\t0"
    assert not any(l.strip() == ".asciz" for l in lines)
    assert '\t.asciz\t"x"' in out
