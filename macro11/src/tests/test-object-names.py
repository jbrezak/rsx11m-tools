"""One naming rule at the object file: a global or program section is up to six RAD50 characters, written
exactly.  A name that does not fit is an error (it used to be cut at six characters, or an underscore became a
blank).  Longer and underscore names stay legal for symbols inside the module."""
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent


def run(directory, text, *opts):
    source = directory / "t.mac"
    source.write_text(text)
    return subprocess.run([str(root / "macro11"), *opts, str(source), "-o", str(directory / "t.obj")],
                          capture_output=True, text=True, check=False, cwd=directory)


with tempfile.TemporaryDirectory(prefix="macro11-names-") as tmp:
    d = Path(tmp)
    ok = run(d, "\t.TITLE T\n\t.GLOBL GMSTRT,C$SAVR\nGMSTRT:\tJSR\tPC,C$SAVR\n\t.END\n")
    assert ok.returncode == 0 and "***ERROR" not in ok.stderr, ok.stderr

    long_global = run(d, "\t.TITLE T\n\t.GLOBL LONGNAMEONE\nLONGNAMEONE:\tNOP\n\t.END\n", "-ysl", "12")
    assert long_global.returncode != 0 and "longer than 6" in long_global.stderr, long_global.stderr

    under = run(d, "\t.TITLE T\n\t.GLOBL EXT_VAR\n\tMOV\tEXT_VAR,R0\n\t.END\n", "-yus", "-ysl", "12")
    assert under.returncode != 0 and "RAD50 cannot hold" in under.stderr, under.stderr

    local_long = run(d, "\t.TITLE T\nLONG_LOCAL_LABEL:\tNOP\n\tBR\tLONG_LOCAL_LABEL\n\t.END\n", "-yus", "-ysl", "31")
    assert local_long.returncode == 0 and "***ERROR" not in local_long.stderr, local_long.stderr
print("PASS: object names follow the six-character RAD50 rule")
