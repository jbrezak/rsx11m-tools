"""tools/mapsize.py: bytes of I and D space attributed to the library each module came from."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "tools", "mapsize.py")

MAP = """T.TSK;1   Memory allocation map  LINK11 V0.495      Page 1
Section                                            Title  Ident  File
-------                                            -----  -----  ----
. BLK.:(RW,I,LCL,REL,CON)     002270 000000 00000.
PIC$I :(RO,I,LCL,REL,CON)     002270 000100 00064.
                              002270 000032 00026. .ASLUN 05     SYSLIB.OLB;1
                              002322 000040 00032. .CNMRK 07     SYSLIB.OLB;1
$CODEI:(RO,I,LCL,REL,CON)     003636 000500 00320.
                              003636 000140 00096. START  V1.2   START.OBJ;1
                              003776 000200 00128. TTY    V1.0   GCC.OLB;1
                              004176 000100 00064. LIBGCC V1.0   GCC.OLB;1
$READW:(RW,D,GBL,REL,CON)     010000 000300 00192.
                              010000 000200 00128. CXXRT  V1.0   GCC.OLB;1
                              010200 000100 00064. MAIN   V1.0   MAIN.OBJ;1
"""


def run(tmp_path, *args):
    p = tmp_path / "t.map"
    p.write_text(MAP)
    r = subprocess.run([sys.executable, TOOL, str(p), *args], capture_output=True, text=True, check=True)
    return r.stdout


def test_bytes_are_attributed_to_library_and_space(tmp_path):
    row = json.loads(run(tmp_path, "--json"))[0]
    assert row["task"] == "T"
    assert row["I"] == {"gcc": 0o300, "syslib": 0o72, "own": 0o140, "total": 0o300 + 0o72 + 0o140}
    assert row["D"] == {"gcc": 0o200, "syslib": 0, "own": 0o100, "total": 0o300}
    assert row["modules"] == {"D:CXXRT": 0o200, "I:LIBGCC": 0o100, "I:TTY": 0o200}


def test_text_table_and_module_list(tmp_path):
    out = run(tmp_path, "--modules")
    assert "I gcc" in out and "T " in out
    assert out.index("I:TTY") < out.index("I:LIBGCC")      # biggest first
