"""macro11 exits non-zero whenever it printed ***ERROR, including for errors in lines it still assembles
(a duplicate label)."""
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent


def run(directory, text):
    source = directory / "t.mac"
    source.write_text(text)
    return subprocess.run([str(root / "macro11"), str(source), "-o", str(directory / "t.obj")],
                          capture_output=True, text=True, check=False, cwd=directory)


with tempfile.TemporaryDirectory(prefix="macro11-exit-") as tmp:
    d = Path(tmp)
    ok = run(d, "\t.TITLE T\nA:\tNOP\nB:\tNOP\n\t.END\n")
    assert ok.returncode == 0 and "***ERROR" not in ok.stderr, ok.stderr
    dup = run(d, "\t.TITLE T\nA:\tNOP\nA:\tNOP\n\t.END\n")
    assert "***ERROR" in dup.stderr, dup.stderr
    assert dup.returncode != 0, "a duplicate label printed ***ERROR but exited 0"
print("PASS: macro11 exit status follows ***ERROR")
