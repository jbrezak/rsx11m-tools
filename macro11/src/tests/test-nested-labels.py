import re
import subprocess
import tempfile
from pathlib import Path


root = Path(__file__).resolve().parent.parent
with tempfile.TemporaryDirectory(prefix="macro11-nested-") as directory:
    listing = Path(directory) / "nested.lst"
    result = subprocess.run(
        [str(root / "macro11"), str(root / "tests" / "test-nested-labels.mac"),
         "-o", str(Path(directory) / "nested.obj"), "-l", str(listing)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode or "***ERROR" in result.stdout + result.stderr:
        raise SystemExit(result.stdout + result.stderr)
    words = []
    for line in listing.read_text().splitlines():
        match = re.match(r"\s*\d+\s+[0-7]{6}\s+([0-7]{6})\s", line)
        if match:
            words.append(match.group(1))
    inner = ["000401", "000240", "000240"]
    shift = ["000406"] + inner * 2 + ["000240"]
    expected = inner * 4 + shift * 2 + inner * 2
    if words != expected:
        raise SystemExit(f"Unexpected assembled words:\n{words}\nExpected:\n{expected}")
print("PASS nested generated local labels")
