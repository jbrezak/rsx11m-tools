"""S0 of the SEH design: frame chain, rsx_sj/rsx_lj and unwinding, run on a bare PDP-11/70 under simh (tests/seh).

Needs the pdp11 simulator (SIMH_PDP11 or ~/Source/simh/BIN/pdp11), the GCC build (RSXCC_GCC) and macro11/link11; skipped
without them.  Each program ends in HALT with the result in R0: 0 is a pass, any other value is the failing check.
"""
import os
import re
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "..", "tools")
LIB = os.path.join(TOOLS, "rsxlib")
ROOT = os.path.expanduser("~/Source/build-root")
GCC = os.environ.get("RSXCC_GCC") or os.path.join(ROOT, "tools", "gcc-pdp11", "obj", "gcc")
BIN = os.path.join(ROOT, "tools", "bin")
SIMH = os.environ.get("SIMH_PDP11") or shutil.which("pdp11") or os.path.expanduser("~/Source/simh/BIN/pdp11")
MACRO11 = shutil.which("macro11") or os.path.join(BIN, "macro11")
LINK11 = shutil.which("link11") or os.path.join(BIN, "link11")

pytestmark = pytest.mark.skipif(
    not all(os.path.exists(p) for p in (os.path.join(GCC, "xgcc"), SIMH, MACRO11, LINK11)),
    reason="needs simh pdp11, the pdp11 GCC build, macro11 and link11")


# The exception tests need the compiler configured --enable-sjlj-exceptions (tools/build-gcc-pdp11.sh with GCC_SJLJ=1): the production compiler is
GCC_EH = os.environ.get("RSXCC_GCC_SJLJ") or GCC        # the production compiler is the SJLJ one (2026-12-27); RSXCC_GCC_SJLJ names another
needs_sjlj = pytest.mark.skipif(not os.path.exists(os.path.join(GCC_EH, "xg++")), reason="needs the SJLJ GCC build (RSXCC_GCC_SJLJ)")


def build(tmp, name, flags=()):
    """Assemble/compile the test program NAME (a .c or a .mac in tests/seh) with the eh library and bare start."""
    objs = []
    def mac(src, obj):
        subprocess.run([MACRO11, "-yus", "-o", obj, src], check=True, capture_output=True)
        objs.append(obj)
    opt = [f for f in flags if not f.startswith("--cflag")]
    extra = [f for f in flags if f.startswith("--cflag")]
    def cc(src, obj, gcc=None, test=False, defs=(), cflags=()):
        subprocess.run(["python3", os.path.join(TOOLS, "rsxcc.py"), "--gcc", gcc or GCC, "--macro11", MACRO11,
                        "-I", os.path.join(LIB, "eh", "include"), "-I", os.path.join(LIB, "cxx", "include"), *opt, *(extra if test else []),
                        *["--cflag=-D" + d for d in defs], *["--cflag=" + f for f in cflags], src, "-o", obj],
                       check=True, capture_output=True)
        objs.append(obj)
    mac(os.path.join(HERE, "seh", "bare.mac"), str(tmp / "bare.obj"))
    mac(os.path.join(LIB, "eh", "rsxjmp.mac"), str(tmp / "rsxjmp.obj"))
    if name.startswith(("s1_", "s2_", "s2b_")):
        mac(os.path.join(LIB, "eh", "rsxsst.mac"), str(tmp / "rsxsst.obj"))
        mac(os.path.join(HERE, "seh", "faults.mac"), str(tmp / "faults.obj"))
        mac(os.path.join(HERE, "seh", "vectors.mac"), str(tmp / "vectors.obj"))
        cc(os.path.join(LIB, "eh", "seh.c"), str(tmp / "seh.obj"))
        cc(os.path.join(LIB, "eh", "sehx.c"), str(tmp / "sehx.obj"))
        cc(os.path.join(LIB, "eh", "rsxia.c"), str(tmp / "rsxia.obj"))     # rsx_ia moved out of seh.c
    if name.startswith(("s2_", "s2b_")):
        cc(os.path.join(LIB, "eh", "unwind.c"), str(tmp / "unwind.obj"), GCC_EH)
    if name.startswith("s2b_"):
        cc(os.path.join(LIB, "eh", "cxxeh.cpp"), str(tmp / "cxxeh.obj"), GCC_EH, test=True)
    c1 = name.startswith(("c1_", "c2_", "c3_", "c4_", "e2_"))          # the value types (tests/cxx): no frame chain, but the compiler's helper routines
    src = os.path.join(HERE, "cxx" if c1 else "seh", name)
    if c1:
        cc(os.path.join(LIB, "libgcc.c"), str(tmp / "libgcc.obj"))
    if name.startswith(("c2_", "c3_ast", "c3_input", "c3_timer", "c4_", "e2_")):
        cc(os.path.join(HERE, "cxx", "fake_exec.cpp"), str(tmp / "fake.obj"), test=True)
    if name == "c3_tramp.cpp":
        subprocess.run([MACRO11, "-yus", "-m", os.path.join(ROOT, "system", "current", "mlb", "RSXMAC.MLB"), "-o", str(tmp / "rsxast.obj"),
                        os.path.join(LIB, "ast", "rsxast.mac")], check=True, capture_output=True)
        objs.append(str(tmp / "rsxast.obj"))
        mac(os.path.join(HERE, "ast", "astemu.mac"), str(tmp / "astemu.obj"))
        cc(os.path.join(HERE, "cxx", "exec_ast.cpp"), str(tmp / "execast.obj"), test=True)
    if name == "c3_timer.cpp":
        cc(os.path.join(LIB, "cxx", "timer.cpp"), str(tmp / "timer.obj"), test=True)
        cc(os.path.join(LIB, "cxx", "tty.cpp"), str(tmp / "tty.obj"), test=True)
    if name.startswith(("c2_", "c3_", "c4_", "e2_")):
        cc(os.path.join(LIB, "ast", "ast.cpp"), str(tmp / "ast.obj"), test=True)
        cc(os.path.join(LIB, "eh", "rsxia.c"), str(tmp / "rsxia.obj"))
    if c1:
        cc(os.path.join(LIB, "cxx", "cxxrt.cpp"), str(tmp / "cxxrt.obj"), test=True)
        cc(os.path.join(LIB, "cxx", "newfail.cpp"), str(tmp / "newfail.obj"), test=True)
        # the heap backends under operator new (tools/rsxlib/cxx/heap_*.cpp): bqt is the default binding unless the test is about another one;
        # c1_tags uses all three that can run here, with the default on bqt
        backend = "static" if name == "c1_alloc_static.cpp" else "decc" if name == "c1_alloc_decc.cpp" else "bqt"
        cc(os.path.join(LIB, "cxx", "heapuse.cpp"), str(tmp / "heapuse.obj"), test=True, defs=("RSX_HEAP_%s" % backend.upper(),) if backend != "bqt" else ())
        used = ("bqt", "decc", "static") if name == "c1_tags.cpp" else (backend,)
        for b in used:
            cc(os.path.join(LIB, "cxx", "heap%s.cpp" % {"static": "stat"}.get(b, b)), str(tmp / ("heap%s.obj" % b)), test=True)
        if "bqt" in used:
            cc(os.path.join(HERE, "cxx", "fake_bqt.cpp"), str(tmp / "fakebqt.obj"), test=True)     # BQTLIB's MEMINI/ALLOC/FREE
        if "decc" in used:
            cc(os.path.join(HERE, "cxx", "fake_decc.cpp"), str(tmp / "fakedecc.obj"), test=True)   # C$INIT, G$MAL, G$FRE
        if name == "c1_tags.cpp":
            for t in ("bqt", "decc", "static"):
                cc(os.path.join(LIB, "cxx", "tag%s.cpp" % {"static": "stat"}.get(t, t)), str(tmp / ("tag%s.obj" % t)), test=True)
    if name == "s2b_new.cpp":
        # throwing new: newthrow.cpp with the exception compiler; the heap under it (bqt against the fake), the tag operators and cxxrt without exceptions
        noeh = ("-fno-exceptions", "-fno-rtti")
        cc(os.path.join(LIB, "cxx", "newthrow.cpp"), str(tmp / "newthrow.obj"), GCC_EH, cflags=("-fexceptions", "-fno-rtti"))
        for f in ("cxxrt", "heapuse", "heapbqt", "tagbqt"):
            cc(os.path.join(LIB, "cxx", f + ".cpp"), str(tmp / (f + ".obj")), cflags=noeh)
        cc(os.path.join(HERE, "cxx", "fake_bqt.cpp"), str(tmp / "fakebqt.obj"), cflags=noeh)
    if name.startswith("e2_"):
        # the throwing facade (E2): the library classes run on the fake executive, the exception runtime and frame chain are the real ones
        mac(os.path.join(LIB, "eh", "rsxsst.mac"), str(tmp / "rsxsst.obj"))
        mac(os.path.join(HERE, "seh", "faults.mac"), str(tmp / "faults.obj"))
        mac(os.path.join(HERE, "seh", "vectors.mac"), str(tmp / "vectors.obj"))
        cc(os.path.join(LIB, "eh", "seh.c"), str(tmp / "seh.obj"))
        cc(os.path.join(LIB, "eh", "sehx.c"), str(tmp / "sehx.obj"))
        cc(os.path.join(LIB, "eh", "unwind.c"), str(tmp / "unwind.obj"), GCC_EH)
        cc(os.path.join(LIB, "eh", "cxxeh.cpp"), str(tmp / "cxxeh.obj"), GCC_EH, test=True)
        cc(os.path.join(LIB, "eh", "frame.c"), str(tmp / "frame.obj"), GCC_EH)
        cc(os.path.join(LIB, "eh", "lsda.c"), str(tmp / "lsda.obj"), GCC_EH)
    if not name.endswith(".mac") and not c1:          # the frame chain needs rsx_fatal, which the C tests define
        cc(os.path.join(LIB, "eh", "frame.c"), str(tmp / "frame.obj"), GCC_EH if name.startswith(("s2_", "s2b_")) else None)
        cc(os.path.join(LIB, "eh", "lsda.c"), str(tmp / "lsda.obj"), GCC_EH if name.startswith(("s2_", "s2b_")) else None)
    if name.endswith(".mac"):
        mac(src, str(tmp / "t.obj"))
    else:
        cc(src, str(tmp / "t.obj"), GCC_EH if name.startswith(("s2_", "s2b_", "e2_")) else None, test=True)
    lda = str(tmp / "t.lda")
    subprocess.run([LINK11, "--lda", "-b", "1000", "-o", lda, *objs], check=True, capture_output=True, cwd=tmp)
    return lda


def run(tmp, lda):
    ini = tmp / "run.ini"
    ini.write_text("set cpu 11/70\nset cpu 1m\nload %s\ndeposit pc 1000\nrun\nexamine r0\nexamine pc\nexit\n" % lda)
    out = subprocess.run([SIMH, str(ini)], capture_output=True, text=True, timeout=60).stdout
    assert "HALT instruction" in out, "the program did not reach its HALT:\n" + out
    m = re.search(r"^R0:\s+(\d+)", out, re.M)
    assert m, out
    return int(m.group(1), 8), out


def test_harness_reports_the_program_result(tmp_path):
    result, out = run(tmp_path, build(tmp_path, "s0_smoke.mac"))
    assert result == 7, out


def test_harness_sees_a_failing_check(tmp_path):
    src = tmp_path / "bad.mac"
    src.write_text(open(os.path.join(HERE, "seh", "s0_regs.mac")).read().replace("CMP\tR0,#42.", "CMP\tR0,#43."))
    shutil.copy(str(src), os.path.join(HERE, "seh", "_bad.mac"))
    try:
        result, out = run(tmp_path, build(tmp_path, "_bad.mac"))
    finally:
        os.remove(os.path.join(HERE, "seh", "_bad.mac"))
    assert result == 10, out


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_sst_dispatch_and_handlers(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "s1_seh.c", flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_chain_and_unwind(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "s0_chain.c", flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


def test_registers_and_sp_are_restored(tmp_path):
    result, out = run(tmp_path, build(tmp_path, "s0_regs.mac"))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_destructors_run_on_a_fault_a_raise_and_a_resume(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "s2_cleanup.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_cxx_throw_and_catch(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "s2b_throw.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_cxx_bases_pointers_and_nesting(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "s2b_misc.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
def test_cxx_uncaught_is_fatal(tmp_path):
    result, out = run(tmp_path, build(tmp_path, "s2b_uncaught.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti", "-O", "s")))
    assert result == 6, out         # RSX_FATAL_UNCAUGHT


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_value_types_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c1_types.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


def test_allocator_on_the_pdp11(tmp_path):
    result, out = run(tmp_path, build(tmp_path, "c1_alloc.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti",
                                                                  "-O", "s")))
    assert result == 0, "failing check %d\n%s" % (result, out)


def test_tagged_new_on_each_heap_on_the_pdp11(tmp_path):
    result, out = run(tmp_path, build(tmp_path, "c1_tags.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti",
                                                                "--cflag=-DRSX_HEAP_WORDS=256", "-O", "s")))
    assert result == 0, "failing check %d\n%s" % (result, out)


def test_static_heap_backend_on_the_pdp11(tmp_path):
    result, out = run(tmp_path, build(tmp_path, "c1_alloc_static.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti",
                                                                        "--cflag=-DRSX_HEAP_WORDS=256", "-O", "s")))
    assert result == 0, "failing check %d\n%s" % (result, out)


def test_decc_heap_backend_on_the_pdp11(tmp_path):
    result, out = run(tmp_path, build(tmp_path, "c1_alloc_decc.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti", "-O", "s")))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_throwing_new_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "s2b_new.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_resources_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c2_resources.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_variable_right_shift_counts(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c1_shift.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_ast_registry_queue_and_reactor_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c3_ast.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_ast_entry_points_under_an_emulated_executive(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c3_tramp.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_terminal_input_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c3_input.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_timer_and_seed_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c3_timer.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_tcp_endpoints_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c4_net.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_notices_and_inline_ast_routines_on_the_pdp11(tmp_path, flags):
    result, out = run(tmp_path, build(tmp_path, "c4_notice.cpp", ("--cflag=-fno-exceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_cxx_value_types_under_exceptions(tmp_path, flags):
    """E1: scope_exit, UniquePtr and Optional released by a throw, cleanup order, partial construction, matching, rethrow."""
    result, out = run(tmp_path, build(tmp_path, "s2b_lib.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_throwing_facade(tmp_path, flags):
    """E2: rsx/throwing.h over the status API: the status survives the throw, a refused submit leaves nothing in flight, a throw across a
    pending request cancels it and returns the LUN and flags, status mode still works beside it."""
    result, out = run(tmp_path, build(tmp_path, "e2_throwing.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_hardware_faults_as_cxx_exceptions(tmp_path, flags):
    """E3: rsx/sst_throw.h: the SST delivers the fault, the stack unwinds to trapped(), the fault is thrown as rsx::Fault."""
    result, out = run(tmp_path, build(tmp_path, "s2b_sst.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)


@needs_sjlj
@pytest.mark.parametrize("flags", [("-O", "0"), ("-O", "s")], ids=["O0", "Os"])
def test_throwing_facade_over_terminal_and_tcp(tmp_path, flags):
    """E2: RSX_CHECK names the expression; a throw with a TC: read pending cancels with IO.CAN and closes the endpoint; a throw with the terminal
    open and a read pending detaches it."""
    result, out = run(tmp_path, build(tmp_path, "e2_throwing_io.cpp", ("--cflag=-fexceptions", "--cflag=-fno-rtti") + flags))
    assert result == 0, "failing check %d\n%s" % (result, out)
