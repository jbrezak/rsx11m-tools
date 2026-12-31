"""bp2c: the host BASIC-PLUS-2 compiler must emit what DEC's `BP2 /MACRO` emits.

Gold files are DEC's own output and are kept out of the repository: set BP2_GOLD to the directory of
`*.mac` (default ~/Source/build-root/bp2-gold) and BP2_SOURCES to the httpd tree (default
~/Source/build-root/src/https).  Without them the comparison tests skip.
"""
import difflib
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import bp2c  # noqa: E402

HOME = Path.home()
GOLD = Path(os.environ.get("BP2_GOLD", HOME / "Source/build-root/bp2-gold"))
SRC = Path(os.environ.get("BP2_SOURCES", HOME / "Source/build-root/src/https"))
INC = [Path(os.environ.get("BP2_LB11", HOME / "net/target.lb/001001")),
       HOME / "Source/build-root/system/current/include/001001",      # harvested by tools/harvest.py (*.b2s)
       SRC / "src"]


def normalize(text):
    out = []
    for line in text.replace("\r", "").split("\n"):
        line = re.sub(r"\s+", " ", re.sub(r";.*", "", line).strip())
        if line:
            out.append(line)
    names = {}
    txt = "\n".join(out)
    for t in re.findall(r"\bT\d+\b", txt):
        names.setdefault(t, "Tn%d" % len(names))
    return re.sub(r"\bT\d+\b", lambda m: names[m.group(0)], txt).split("\n")


def compile_source(rel):
    return bp2c.compile_file(str(SRC / rel), [str(d) for d in INC])


needs_gold = pytest.mark.skipif(not (GOLD.is_dir() and SRC.is_dir()), reason="gold corpus or httpd sources not present")

M1 = [("src/b64idx.b2s", "b64idx"), ("src/b64enc.b2s", "b64enc"), ("src/b64dec.b2s", "b64dec"),
      ("tests/tstb64.b2s", "tstb64")]


@needs_gold
@pytest.mark.parametrize("rel,name", M1)
def test_matches_dec_output(rel, name):
    ours = normalize(compile_source(rel))
    gold = normalize((GOLD / (name + ".mac")).read_text(errors="replace"))
    diff = list(difflib.unified_diff(gold, ours, "gold", "ours", lineterm="", n=2))
    assert not diff, "\n".join(diff[:40])


def test_literals_and_layout(tmp_path):
    src = tmp_path / "t.b2s"
    src.write_text('10\tFUNCTION WORD F(WORD A)\n\tOPTION CONSTANT TYPE=INTEGER\n'
                   '\tDECLARE WORD B\n\tB = A + 1\n\tEND FUNCTION B\n')
    text = bp2c.compile_file(str(src), [])
    assert "F::" in text and "JMP\t$INITS" in text
    assert "ADI$PM" in text and text.rstrip().endswith(".END")


def test_unsupported_is_an_error(tmp_path):
    src = tmp_path / "t.b2s"
    src.write_text('10\tSUB S\n\tCALL NOSUCH(1)\n\tEND SUB\n')
    with pytest.raises(bp2c.BP2Error):
        bp2c.compile_file(str(src), [])


def test_variable_for_step(tmp_path):
    src = tmp_path / "t.b2s"
    src.write_text('10\tSUB S(WORD I, WORD J)\n\tOPTION CONSTANT TYPE=INTEGER\n\tOPTION TYPE=EXPLICIT\n'
                   '\tDECLARE WORD K, Z\n\tFOR K=I TO J STEP I+1\n\tZ = Z + K\n\tNEXT K\n\tEND SUB\n')
    text = bp2c.compile_file(str(src), [])
    ops = [ln.split()[0] for ln in text.split("\n") if re.match(r"\t[A-Z]{3}\$", ln)]
    # the step is built on the stack into a temporary; K starts at start-step; NVI$ steps and tests at run time
    assert ops.count("NVI$M") == 2 and ops.count("SUI$MM") == 2 and "ONI$S" in ops
    assert ops.index("SUI$MM") < ops.index("NVI$M") < ops.index("BRA$")


def _body(tmp_path, decl, stmts):
    src = tmp_path / "t.b2s"
    src.write_text('10\tSUB S(WORD I, WORD J)\n\tOPTION CONSTANT TYPE=INTEGER\n\tOPTION TYPE=EXPLICIT\n'
                   '\tDECLARE WORD K\n\t%s\n%s\tEND SUB\n' % (decl, "".join("\t%s\n" % x for x in stmts)))
    return bp2c.compile_file(str(src), [])


def test_long_constants_fold_and_pool(tmp_path):
    text = _body(tmp_path, "DECLARE LONG CONSTANT LC=-1, LD=100000\n\tDECLARE LONG SZ", ["SZ = LD + 1"])
    # 100001 is one 32-bit pool item, low word first
    assert "\t.WORD\t34465\n\t.WORD\t1\n" in text and "MOF$MM" in text


def test_long_constant_operand_and_compare(tmp_path):
    text = _body(tmp_path, "DECLARE LONG CONSTANT LC=-1\n\tDECLARE LONG SZ", ["K = 1 IF SZ + K > LC"])
    assert "CML$SM" in text


def test_call_of_function_discards_result_and_passes_by_reference(tmp_path):
    text = _body(tmp_path, "EXTERNAL WORD FUNCTION WF(WORD BY VALUE)", ["CALL WF(I)"])
    assert "RLI$P" in text and "CAL$\t,1" in text and "RLI$M" not in text
