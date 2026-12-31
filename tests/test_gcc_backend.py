"""pdp11 backend regressions: compile a small input with the real cross compiler and check the assembly.

Needs the GCC build (RSXCC_GCC, or the default ~/Source/build-root/tools/gcc-pdp11/obj/gcc); skipped without it.
"""
import os
import re
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
GCC = os.environ.get("RSXCC_GCC") or os.path.expanduser("~/Source/build-root/tools/gcc-pdp11/obj/gcc")
XGXX = os.path.join(GCC, "xg++")
BASE = ["-mdec-asm", "-m45", "-mint16", "-msoft-float", "-ffreestanding", "-fno-builtin", "-fno-exceptions", "-fno-rtti"]

pytestmark = pytest.mark.skipif(not os.path.exists(XGXX), reason="the pdp11 GCC build is not available")


def compile_s(src, *flags):
    out = subprocess.run([XGXX, "-B" + GCC + "/", "-S", *BASE, *flags, os.path.join(HERE, "gcc", "regress", src), "-o", "-"],
                         capture_output=True, text=True, check=True)
    return out.stdout


def sp_arguments_in_framed_functions(asm):
    """Incoming arguments addressed from SP in a function that has a frame pointer (mov sp,r5).

    Such an offset is only right with SP at its base; after a call whose pushed arguments are still on the stack it
    reads the wrong word.  A framed function must reach its arguments through r5.
    """
    bad = []
    for fn in re.split(r"\n(?=[A-Za-z_][\w$]*:\n)", asm):
        m = re.search(r"add\t#-(\d+),sp", fn)
        if "mov\tsp,r5" not in fn or not m:
            continue
        frame = int(m.group(1), 8)
        for off in re.findall(r"\n\t[^\n]*?(-?\d+)\(sp\)", fn):
            if int(off, 8) >= frame + 8:
                bad.append(off)
    return bad


@pytest.mark.parametrize("opt", ["-Os", "-O1", "-O2"])
def test_framed_functions_address_arguments_through_the_frame_pointer(opt):
    # Scene::draw at -Os: `mov @346(sp),r0` after `mov r0,-(sp); jsr pc,@6(r1)` with no pop (deferred): the wrong word.
    assert sp_arguments_in_framed_functions(compile_s("scene_args.cpp", opt)) == []


def loads_through_a_clobbered_address(asm):
    """A load whose destination register is the address register of a later word of the same value.

    `mov (r0),r0` followed by `mov 2(r0),r1` reads the second word through the first word.  The word that overwrites the
    address register must be the last one moved.
    """
    bad = []
    lines = asm.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"\tmov\t(?:-?\d+)?\((r\d)\),(r\d)$", ln)
        if m and m.group(1) == m.group(2):
            for nxt in lines[i + 1:i + 4]:
                if re.match(r"\tmov\t(?:-?\d+)?\(" + m.group(1) + r"\),r\d$", nxt):
                    bad.append(ln + " / " + nxt)
    return bad


@pytest.mark.parametrize("opt", ["-O0", "-Os", "-O2"])
def test_multiword_loads_do_not_overwrite_their_own_address(opt):
    assert loads_through_a_clobbered_address(compile_s("long_load.cpp", opt)) == []


def test_virtual_table_without_a_key_function_is_internal():
    """No weak symbols: the table of a class with no key function is defined in every unit that needs it, so it must not be global (two
    definitions of one symbol are an error for the task builder); the declaration of a class with a key function stays external."""
    asm = compile_s("vtable_internal.cpp", "-O1")
    globs = set(re.findall(r"\.globl\t(\S+)", asm))
    assert not any(g.lstrip("_").startswith("ZTV5Loose") for g in globs), globs
    assert any("_Z8useKeyedP5Keyed" in g for g in globs)
