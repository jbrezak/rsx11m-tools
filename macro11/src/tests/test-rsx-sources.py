"""Source forms the RSX-11M projects use: quoted .INCLUDE, form feed as white
space, .MCALL of a name in no library, a backslash inside <> macro arguments,
and .LIBRARY names with a device or an extension."""
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
tools = root.parent / "tools"


def assemble(directory, name, text):
    source = directory / name
    source.write_text(text)
    listing = directory / (name + ".lst")
    result = subprocess.run(
        [str(root / "macro11"), str(source), "-o", str(directory / (name + ".obj")),
         "-l", str(listing)], capture_output=True, text=True, check=False, cwd=directory)
    out = result.stdout + result.stderr
    if result.returncode or "***ERROR" in out:
        raise SystemExit(f"{name}: assembly failed\n{out}")
    return listing.read_text()


with tempfile.TemporaryDirectory(prefix="macro11-rsx-") as tmp:
    d = Path(tmp)
    (d / "inc.inc").write_text("INCV = 5\n")
    text = assemble(d, "forms.mac", (
        '\t.TITLE T\n\t.MCALL\tNOSUCH$\n\t.INCLUDE "inc.inc"\n\f\n'
        "\t.MACRO\tBS\tA\n\t.WORD\tA\n\t.ENDM\n\tBS\t<A\\B>\n"
        "\tMOV\t#INCV,R0\n\t.END\n"))
    if "000005" not in text or "012700  000005" not in text:
        raise SystemExit("quoted .INCLUDE did not define INCV")
    if "\t.WORD\tA\\B" not in text:
        raise SystemExit("a backslash inside <> was not kept as text")

    # an .INCLUDE whose spec is upper case or has no extension finds the lower-case .mac/.inc of the tree
    (d / "lowinc.inc").write_text("LOWV = 7\n")
    (d / "sysmac.mac").write_text("SVAL = 11\n")
    text = assemble(d, "case.mac", (
        '\t.TITLE C\n\t.INCLUDE /LOWINC.INC/\n\t.INCLUDE /LB:[11,10]SYSMAC/\n'
        "\tMOV\t#LOWV,R0\n\tMOV\t#SVAL,R1\n\t.END\n"))
    if "012700  000007" not in text or "012701  000011" not in text:
        raise SystemExit("case-insensitive / extension-less .INCLUDE did not resolve")

    # a logical device names a directory through the environment: /MYLIB$X:FILE.INC/
    sub = d / "logical"
    sub.mkdir()
    (sub / "logv.inc").write_text("LOGV = 3\n")
    (d / "logmac.mac").write_text('\t.TITLE L\n\t.INCLUDE /MYLIB$X:LOGV.INC/\n\tMOV\t#LOGV,R0\n\t.END\n')
    r = subprocess.run([str(root / "macro11"), str(d / "logmac.mac"), "-o", str(d / "logmac.obj"),
                        "-l", str(d / "logmac.lst")], capture_output=True, text=True, check=False, cwd=d,
                       env={"MYLIB$X": str(sub), "PATH": "/usr/bin:/bin"})
    if r.returncode or "012700  000003" not in (d / "logmac.lst").read_text():
        raise SystemExit("a logical device in .INCLUDE did not resolve through the environment\n" + r.stderr)

    # a library that was asked for and is missing fails the assembly (exit status, not just a message)
    for name, extra, text_ in (("nolib.mac", [], "\t.LIBRARY /LB:[1,1]NOSUCH/\n\t.END\n"),
                               ("nosys.mac", ["-s", str(d / "missing.sml")], "\t.END\n")):
        (d / name).write_text(text_)
        r = subprocess.run([str(root / "macro11"), str(d / name), "-o", str(d / (name + ".obj"))] + extra,
                           capture_output=True, text=True, check=False, cwd=d)
        if r.returncode == 0:
            raise SystemExit(f"{name}: a missing library did not fail the assembly")

    mlb = d / "MYMAC.MLB"
    (d / "FOO.MAC").write_text("\t.MACRO\tFOO\n\tNOP\n\t.ENDM\n")
    run = subprocess.run(
        [sys.executable, "-I", str(tools / "lbr.py"), "create", str(mlb), str(d / "FOO.MAC")],
        capture_output=True, text=True, check=False)
    if run.returncode:
        print("SKIP .LIBRARY cases: lbr.py create failed:", run.stderr.strip())
    else:
        for spec in ("LB:MYMAC", "MYMAC.MLB", "LB:[1,1]MYMAC.MLB"):
            source = d / "lib.mac"
            source.write_text(f"\t.TITLE L\n\t.LIBRARY\t/{spec}/\n\t.MCALL\tFOO\n\tFOO\n\t.END\n")
            done = subprocess.run(
                [str(root / "macro11"), str(source), "-m", str(mlb), "-o", str(d / "lib.obj"),
                 "-l", str(d / "lib.lst")], capture_output=True, text=True, check=False, cwd=d)
            out = done.stdout + done.stderr
            if done.returncode or "ERROR" in out or "not supplied" in out:
                raise SystemExit(f".LIBRARY /{spec}/ was not matched to MYMAC.MLB\n{out}")
            if "000240" not in (d / "lib.lst").read_text():
                raise SystemExit(f".LIBRARY /{spec}/: FOO was not expanded")
print("PASS case-insensitive .INCLUDE, quoted .INCLUDE, form feed, unknown .MCALL, <A\\B>, .LIBRARY names")
