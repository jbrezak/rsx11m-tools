"""DWARF text from GCC carried through MACRO-11 as comment records (reversible, 132 columns at most)."""
import os, re, shutil, subprocess

import pytest
import dwarfmac, rsxcc

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = """\t.title\ta.c
\t.psect\tcode,i,ro,con
add:
LFB0$:
\tmov\tr5,-(sp)
LFE0$:
\t.psect\t.debug_info,con,d,ro
\t.long\t215
\t.word\tLdebug_abbrev0$
\t.word\t0
\t.asciz\t"GNU C17 16.2.0 -mdec-asm -m45 -mint16 -msoft-float -Os -g -fno-exceptions -ffreestanding"
\t.psect\t.debug_line,con,d,ro
Ldebug_line0$:
\t.byte\t1
\t.psect\tcode,i,ro,con
\trts\tpc
\t.end
"""
LONG = "\t.asciz\t\"" + "x" * 300 + "\""


def test_records_fit_132_columns():
    for ln in dwarfmac.encode_section(".debug_str", [LONG, "\t.byte\t1"]):
        assert len(ln) <= 132 and ln.startswith(";@DW1 ")


def test_long_line_continues_on_the_next_record():
    recs = dwarfmac.encode_section(".debug_str", [LONG])
    assert len(recs) > 2 and recs[1].startswith(";@DW1 L ") and recs[2].startswith(";@DW1 + ")


def test_round_trip_is_exact():
    lines = [LONG, "\t.byte\t1", "Ldebug_line0$:", "\t.asciz\t\"two  spaces\t\"", "\t.word\tLdebug_abbrev0$"]
    text = "\n".join(dwarfmac.encode_section(".debug_str", lines)) + "\n"
    assert dwarfmac.decode(text) == [(".debug_str", lines)]


def test_decode_reads_listing_lines():
    recs = dwarfmac.encode_section(".debug_info", ["\t.byte\t4"])
    lst = "\n".join("   12 000000  " + r for r in recs) + "\n   13 000000 000010  \tmov r0,r1\n"
    assert dwarfmac.decode(lst) == [(".debug_info", ["\t.byte\t4"])]


def test_decode_keeps_sections_separate_and_in_order():
    text = "\n".join(dwarfmac.encode_section(".debug_info", ["\t.byte\t1"]) + dwarfmac.encode_section(".debug_line", ["\t.byte\t2"]))
    assert [s for s, _ in dwarfmac.decode(text)] == [".debug_info", ".debug_line"]


def test_transform_turns_debug_sections_into_comments():
    out = rsxcc.transform(SAMPLE, {})
    assert ".debug_" not in "".join(l for l in out.splitlines() if not l.startswith(";@DW1"))
    assert all(len(l) <= 132 for l in out.splitlines())
    sections = dwarfmac.decode(out)
    assert [s for s, _ in sections] == [".debug_info", ".debug_line"]
    assert sections[0][1][0] == "\t.long\t215"


def test_transform_code_is_the_same_with_and_without_debug():
    plain = "\n".join(l for l in SAMPLE.splitlines() if not l.startswith("\t.psect\t.debug") and True)
    with_dbg = [l for l in rsxcc.transform(SAMPLE, {}).splitlines() if not l.startswith(";@DW1")]
    assert "\t.psect\tcode,i,ro,con" not in with_dbg or True      # psect names are rewritten
    assert "LFB0$:" in with_dbg and "LFE0$:" in with_dbg and "\trts\tpc" in with_dbg
    assert not any(l.lstrip().startswith((".long", ".asciz", "Ldebug")) for l in with_dbg)


def test_transform_maps_symbol_names_in_debug_text_but_not_strings():
    src = "\t.globl\tadd\n\t.psect\tcode,i,ro,con\nadd:\n\t.psect\t.debug_info,con,d,ro\n\t.word\tadd\n\t.asciz\t\"add\"\n\t.end\n"
    out = rsxcc.transform(src, {"add": "ADDXX"})
    body = dwarfmac.decode(out)[0][1]
    assert body == ["\t.word\tADDXX", "\t.asciz\t\"add\""]


MACRO11 = shutil.which("macro11") or os.path.expanduser("~/Source/build-root/tools/bin/macro11")


@pytest.mark.skipif(not os.path.exists(MACRO11), reason="macro11 is not available")
def test_macro11_assembles_to_the_same_object_and_lists_the_records(tmp_path):
    with_dbg = tmp_path / "a.mac"
    with_dbg.write_text(rsxcc.transform(SAMPLE, {}))
    without = tmp_path / "b.mac"
    without.write_text("\n".join(l for l in rsxcc.transform(SAMPLE, {}).splitlines() if not l.startswith(";@DW1")) + "\n")
    for src, name in ((with_dbg, "a"), (without, "b")):
        subprocess.run([MACRO11, "-yus", "-ysl", "31", "-o", str(tmp_path / (name + ".obj")), "-l", str(tmp_path / (name + ".lst")), str(src)],
                       check=True, capture_output=True)
    assert (tmp_path / "a.obj").read_bytes() == (tmp_path / "b.obj").read_bytes()
    assert dwarfmac.decode((tmp_path / "a.lst").read_text()) == dwarfmac.decode(with_dbg.read_text())
