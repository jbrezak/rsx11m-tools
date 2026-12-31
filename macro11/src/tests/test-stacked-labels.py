"""Several labels may stand on one line without white space (T1:T2:T3:), as DEC's BASIC-PLUS-2 /MACRO output
writes them: every label gets the address, not just the first."""
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent

with tempfile.TemporaryDirectory(prefix="macro11-labels-") as tmp:
    d = Path(tmp)
    src = d / "t.mac"
    src.write_text("\t.TITLE T\n\t.PSECT A\nA1:\t.WORD\tT8, T9\nT13:T8:T4:\t.WORD 1\nT9: T10:\t.WORD 2\n\t.WORD T10\n\t.END\n")
    r = subprocess.run([str(root / "macro11"), "-o", str(d / "t.obj"), "-l", str(d / "t.lst"), str(src)],
                       capture_output=True, text=True, cwd=d)
    assert r.returncode == 0 and "***ERROR" not in r.stderr, r.stderr
    lst = (d / "t.lst").read_text()
    assert "000004  000006" in lst, lst            # T8 = 4, T9 = 6 (no unresolved G)
    assert "000000G" not in lst, lst
    assert "T10" in lst and "000006" in lst
print("PASS: macro11 stacked labels")
