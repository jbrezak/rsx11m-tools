"""C1 value types (tools/rsxlib/cxx/include/rsx) on the host compilers; the PDP-11 run is test_value_types_on_the_pdp11 in test_seh_s0.py."""
import os
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
INC = os.path.join(HERE, "..", "tools", "rsxlib", "cxx", "include")
CXXDIR = os.path.join(HERE, "cxx")


@pytest.mark.parametrize("cxx", ["clang++", "g++"])
@pytest.mark.parametrize("opt", ["-O0", "-O2"])
@pytest.mark.parametrize("program", [("c1_types.cpp",), ("c2_resources.cpp", "fake_exec.cpp", "../../tools/rsxlib/ast/ast.cpp", "ia.cpp"),
                                     ("c3_ast.cpp", "fake_exec.cpp", "../../tools/rsxlib/ast/ast.cpp", "ia.cpp"),
                                     ("c3_input.cpp", "fake_exec.cpp", "../../tools/rsxlib/ast/ast.cpp", "ia.cpp"),
                                     ("c3_timer.cpp", "fake_exec.cpp", "../../tools/rsxlib/ast/ast.cpp", "ia.cpp",
                                      "../../tools/rsxlib/cxx/timer.cpp", "../../tools/rsxlib/cxx/tty.cpp"),
                                     ("c4_net.cpp", "fake_exec.cpp", "../../tools/rsxlib/ast/ast.cpp", "ia.cpp"),
                                     ("c4_notice.cpp", "fake_exec.cpp", "../../tools/rsxlib/ast/ast.cpp", "ia.cpp")],
                         ids=["c1_types", "c2_resources", "c3_ast", "c3_input", "c3_timer", "c4_net", "c4_notice"])
def test_on_the_host(tmp_path, cxx, opt, program):
    if not shutil.which(cxx):
        pytest.skip(cxx + " not installed")
    exe = str(tmp_path / "c1")
    subprocess.run([cxx, "-std=c++17", "-fno-exceptions", "-fno-rtti", "-Wall", "-Wextra", "-Werror", opt,
                    "-I", INC, *[os.path.join(CXXDIR, p) for p in program], "-o", exe], check=True, capture_output=True)
    r = subprocess.run([exe], capture_output=True)
    assert r.returncode == 0, "failing check %d" % (r.returncode,)   # exit status is the check number modulo 256
