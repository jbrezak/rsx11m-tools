import re
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
with tempfile.TemporaryDirectory(prefix="macro11-forms-") as directory:
    listing = Path(directory) / "forms.lst"
    result = subprocess.run(
        [str(root / "macro11"), str(root / "tests" / "test-smb-forms.mac"),
         "-o", str(Path(directory) / "forms.obj"), "-l", str(listing)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode or "***ERROR" in result.stdout + result.stderr:
        raise SystemExit(result.stdout + result.stderr)
    text = listing.read_text()
    if "\x01" in text:
        raise SystemExit("a block mark reached the listing")
    if not re.search(r"MOV\s+#\^R ABC,R2", text) or "000052" not in text:
        raise SystemExit("^R ABC did not assemble to 000052")
print("PASS CON, .PAGE, ^R, 5A$, caller locals in a generated-label macro")
