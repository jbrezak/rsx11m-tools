#!/usr/bin/env python3
"""mkpkg.py -- build an RPM package (.PKG) from a .RPM description on the host.

MKRPM.CMD (Johnny Billquist's RSX Package Manager) is an
indirect command file: it reads NAME.RPM and drives LBR on the target to
make NAME.PKG, a universal library holding the payload files and a few
generated scripts.  This does the same thing without an RSX system, from
the same .RPM files, so a cross build can produce the package as one of
its artifacts.

The .RPM format (sections start with "-NAME" at the beginning of a line;
lines starting with # or ! are comments):

    -NAME      package name, then one description line
    -VERSION   Vn.m, or @TASK.TSK to read it from a task image
    -DESCR     text shown by RPM, copied as-is
    -DEP       names of the packages this one needs
    -FILES     DEST=SOURCE(MODULE), one per line
    -CONF -BOOT -SHUT -UPD -POSTI -POSTU -POSTR -PREI -PREU -PRER
               command-file fragments, copied as-is

and the package it makes has one module per payload file (named MODULE, or
the first three characters of the file name plus its type), a FILES module
listing DEST=MODULE, and the script modules: .MAIN. (DESCR), DEP, CONF,
BOOT, SHUT, UPD, POSTI, POSTU, POSTR, PREI, PREU, PRER and VERS.  The
modules go in in the order MKRPM inserts them, which is the order of the
sections in the .RPM, with VERS last.

Payload files are found by name (NAME.EXT, any case, device and directory
ignored) in the --file NAME=PATH list first and then by searching the
--search directories.

Usage:
    mkpkg.py tools/crypto.rpm -o build/pkg/CRYPTO.PKG \\
        --lbr ../tools/lbr11/src/lbr.py --file CRYPTO.OLB=build/CRYPTO/CRYPTO.OLB
    mkpkg.py tools/crypto.rpm --list     # the package name and its inputs
"""

import argparse
import datetime
import importlib.util
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

# The sections MKRPM knows, with the bit it sets in SSET (octal).
SECTION_BITS = {
    "FILES": 0o1, "DEP": 0o2, "DESCR": 0o4, "CONF": 0o10, "BOOT": 0o40,
    "SHUT": 0o100, "UPD": 0o200, "VERSION": 0o400, "NAME": 0o1000,
    "POSTI": 0o2000, "POSTU": 0o4000, "POSTR": 0o10000,
    "PREI": 0o20000, "PREU": 0o40000, "PRER": 0o100000,
}
REQUIRED = SECTION_BITS["FILES"] | SECTION_BITS["DEP"] | SECTION_BITS["DESCR"] \
    | SECTION_BITS["VERSION"] | SECTION_BITS["NAME"]
# The module each script section is inserted as.
MODULE = {"DESCR": ".MAIN.", "DEP": "DEP", "CONF": "CONF", "BOOT": "BOOT",
          "SHUT": "SHUT", "UPD": "UPD", "POSTI": "POSTI", "POSTU": "POSTU",
          "POSTR": "POSTR", "PREI": "PREI", "PREU": "PREU", "PRER": "PRER",
          "FILES": "FILES"}
HEADER = [".ENABLE SUBSTITUTION", ".ENABLE GLOBAL"]


class RpmError(ValueError):
    pass


class FileEntry:
    """One -FILES line: DEST=SOURCE(MODULE)."""

    def __init__(self, dest_dir: str, dest_name: str, source: str,
                 source_name: str, module: str):
        self.dest_dir = dest_dir
        self.dest_name = dest_name
        self.source = source
        self.source_name = source_name
        self.module = module

    @property
    def listed(self) -> bool:
        return bool(self.dest_name)

    @property
    def line(self) -> str:
        return "%s%s=%s" % (self.dest_dir, self.dest_name, self.module)


class Package:
    def __init__(self):
        self.name = ""
        self.description = ""
        self.version = ""
        self.sections: List[Tuple[str, List[str]]] = []   # in file order
        self.files: List[FileEntry] = []
        self.bits = 0

    @property
    def filename(self) -> str:
        return self.name + ".PKG"

    def inputs(self) -> List[str]:
        """NAME.EXT of every payload file, in order, without repeats."""
        out: List[str] = []
        for entry in self.files:
            if entry.source_name and entry.source_name not in out:
                out.append(entry.source_name)
        return out


def split_spec(spec: str) -> Tuple[str, str]:
    """MKRPM's CFIL: (device and directory, file name) of a specification.

    A quoted variable ('$BIN'NAME.EXT) counts as the directory; failing
    that the part up to the last ], then up to the last colon."""
    m = re.match(r"^((?:'[^']*')+)(.*)$", spec)
    if m:
        return m.group(1), m.group(2)
    if "]" in spec:
        head, _, tail = spec.rpartition("]")
        return head + "]", tail
    if ":" in spec:
        head, _, tail = spec.rpartition(":")
        return head + ":", tail
    return "", spec


def split_name(name: str) -> Tuple[str, str, str]:
    """(name, type, version) of NAME.EXT;VER, the dot and semicolon kept
    off the pieces."""
    base, _, version = name.partition(";")
    stem, dot, ext = base.partition(".")
    return stem, ext, version


def parse_files_line(line: str) -> FileEntry:
    parts = re.split(r"[=()]", line)
    parts = [p for p in parts]
    # DEST=SOURCE(MODULE) -> DEST, SOURCE, MODULE, ''
    dest = parts[0] if len(parts) > 0 else ""
    source = parts[1] if len(parts) > 1 else ""
    module = parts[2] if len(parts) > 2 else ""
    nonempty = [p for p in parts if p]
    if "=" not in line or len(nonempty) < 2 and not (dest == "" and source):
        raise RpmError("error processing files: %r" % line)
    if len([p for p in parts[:3] if p != ""]) > 3:
        raise RpmError("error processing files: %r" % line)
    src_dir, src_name = split_spec(source)
    if not module:
        stem, ext, _ = split_name(src_name)
        module = stem[:3] + ext
    dst_dir, dst_name = split_spec(dest)
    if dest and not dst_name:
        dst_name = src_name
    return FileEntry(dst_dir, dst_name, source, src_name, module.upper())


def read_rpm(path: str, version: str = "") -> Package:
    """Parse a .RPM description the way MKRPM does."""
    with open(path, encoding="latin-1") as handle:
        raw = handle.read().splitlines()
    pkg = Package()
    pkg.version = version
    current: Optional[str] = None
    lines: List[str] = []

    def finish():
        if current is None:
            return
        pkg.sections.append((current, lines[:]))

    for number, line in enumerate(raw, 1):
        if line[:1] in ("#", "!"):
            continue
        if line.startswith("-") and len(line) > 1:
            finish()
            current = line[1:].strip().upper()
            # labels are matched on their first six characters
            for known in SECTION_BITS:
                if known[:6] == current[:6]:
                    current = known
                    break
            else:
                raise RpmError("%s:%d: unknown section -%s" % (path, number, current))
            lines = []
            continue
        if current is None:
            if not line.strip():
                continue
            raise RpmError("%s:%d: text before the first section" % (path, number))
        lines.append(line)
    finish()

    for index, (section, body) in enumerate(pkg.sections):
        if section == "NAME" and index != 0:
            raise RpmError("%s: NAME is not the first section" % path)
        bit = SECTION_BITS[section]
        pkg.bits |= bit
        if section == "NAME":
            pkg.name = body[0].strip().upper() if body else ""
            pkg.description = body[1].strip() if len(body) > 1 else ""
        elif section == "VERSION":
            if body and body[0].strip():
                pkg.version = body[0].strip()
        elif section == "FILES":
            for entry in body:
                if entry.strip():
                    pkg.files.append(parse_files_line(entry.strip()))
    if pkg.bits & REQUIRED != REQUIRED:
        raise RpmError("%s: RPM is not complete (%o/%o)" % (path, pkg.bits, REQUIRED))
    if not pkg.name:
        raise RpmError("%s: no package name" % path)
    if not pkg.version:
        raise RpmError("%s: version missing" % path)
    if pkg.version.startswith("@"):
        raise RpmError("%s: version %s is read from a task image on the target; "
                       "give --version" % (path, pkg.version))
    return pkg


def descr_lines(lines: List[str]) -> List[str]:
    """RDFILH: a line containing <...> is written twice, once with the
    brackets as &lt and &gt for terminals that would swallow them."""
    out = list(HEADER)
    for line in lines:
        alt = line
        while True:
            replaced = re.sub(r"<([^<>]*)>", r"&lt\1&gt", alt, count=1)
            if replaced == alt:
                break
            alt = replaced
        if alt == line:
            out.append(line)
        else:
            out.append(".IFENABLED DISPLAY " + line)
            out.append(".IFDISABLED DISPLAY " + alt)
    return out


def script_modules(pkg: Package, when: datetime.datetime, origin: str
                   ) -> List[Tuple[str, List[str]]]:
    """[(module name, lines)] for everything MKRPM writes itself, in the
    order of the sections, with the file modules left to the caller."""
    out: List[Tuple[str, List[str]]] = []
    for section, body in pkg.sections:
        if section in ("NAME", "VERSION"):
            continue
        if section == "FILES":
            out.append(("FILES", [e.line for e in pkg.files if e.listed]))
        elif section == "DESCR":
            lines = descr_lines(body)
            lines += [";", "; (Package source is %s)" % origin]
            out.append((MODULE[section], lines))
        elif section == "DEP":
            out.append(("DEP", [".ENABLE GLOBAL", '.SETS $DEP ""', ".EXIT"] + body))
        else:
            out.append((MODULE[section], HEADER + body))
    stamp = when.strftime("%Y%m%d%H%M")
    out.append(("VERS", HEADER + [
        '.SETS $VERS "%s,%s,%s,%s"' % (pkg.name, stamp, pkg.version, pkg.description),
        '.SETS $DEP ""',
        ".SETN $PCAP %o" % pkg.bits,
    ]))
    return out


def find_file(name: str, files: Dict[str, str], search: List[str]) -> Optional[str]:
    key = name.upper()
    if key in files:
        return files[key]
    for root in search:
        if os.path.isfile(os.path.join(root, name)):
            return os.path.join(root, name)
        for here, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in (".git", ".vscode", "node_modules"))
            for candidate in sorted(names):
                if candidate.upper() == key:
                    return os.path.join(here, candidate)
    return None


def load_lbr(path: Optional[str]):
    candidates = [path] if path else []
    here = os.path.dirname(os.path.abspath(__file__))
    candidates += [os.path.join(here, "lbr.py"),
                   os.path.join(here, "..", "lbr11", "src", "lbr.py"),
                   os.path.join(here, "..", "..", "lbr11", "src", "lbr.py")]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            spec = importlib.util.spec_from_file_location("lbr", cand)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if hasattr(module, "create_universal"):
                return module
            if cand == path:
                raise RpmError("%s cannot write universal libraries" % cand)
    raise RpmError("an lbr.py that writes universal libraries was not found; use --lbr")


def build(rpm: str, out: str, lbr_path: Optional[str], files: Dict[str, str],
          search: List[str], version: str, origin: str,
          when: datetime.datetime) -> Package:
    pkg = read_rpm(rpm, version)
    lbr = load_lbr(lbr_path)
    modules = []
    seen = set()
    # the script modules and file modules are interleaved the way MKRPM does:
    # FILES inserts the payload files first, then the FILES module itself
    scripts = dict((name, lines) for name, lines in script_modules(pkg, when, origin))
    for section, _ in pkg.sections:
        if section in ("NAME", "VERSION"):
            continue
        if section == "FILES":
            for entry in pkg.files:
                if not entry.source_name:
                    continue
                path = find_file(entry.source_name, files, search)
                if path is None:
                    raise RpmError("%s: cannot find %s" % (rpm, entry.source_name))
                if entry.module in seen:
                    raise RpmError("%s: two files are module %s" % (rpm, entry.module))
                seen.add(entry.module)
                with open(path, "rb") as handle:
                    data = handle.read()
                stem, ext, _ = split_name(entry.source_name)
                modules.append(dict(name=entry.module, data=data, ext=ext.upper() or "DAT",
                                    contiguous=ext.upper() in ("TSK", "MLB")))
        name = MODULE[section]
        text = "\r\n".join(scripts[name]).encode("latin-1")
        modules.append(dict(name=name, data=text, ext="TMP", force_text=True))
    modules.append(dict(name="VERS", data="\r\n".join(scripts["VERS"]).encode("latin-1"),
                        ext="TMP", force_text=True))
    for index, module in enumerate(modules, 1):
        if module.pop("force_text", False):
            image, longest = lbr.text_image(lbr.host_lines(module["data"]))
            module.update(image=image, rtype=lbr.VARIABLE, ratt=lbr.CR_IMPLIED,
                          rsize=longest)
    data = lbr.create_universal(modules, when, "CMD")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    lbr.write_atomic(out, data)
    os.chmod(out, 0o644)
    return pkg


# --- verification -----------------------------------------------------------
#
# What RPM does with a package is in its command library (RPM.CLB, modules
# DOINS, FILES, ISINS, ...).  It runs VERS as an indirect file to learn
# $VERS ("NAME,DATE,VERSION,DESC") and $PCAP, the capability bits, then
# runs only the sections the bits name -- PREI, FILES (LBR FN=PKG/EX:MODULE
# for every DEST=MODULE line of the FILES module), POSTI, BOOT -- so a bit
# without its module, a FILES line naming a module that is not there, or a
# script jumping to a label it does not have fails on the target, midway
# through an install.  verify_package finds those before the package leaves
# the build.

SCRIPT_BITS = {"CONF": 0o10, "BOOT": 0o40, "SHUT": 0o100, "UPD": 0o200,
               "POSTI": 0o2000, "POSTU": 0o4000, "POSTR": 0o10000,
               "PREI": 0o20000, "PREU": 0o40000, "PRER": 0o100000}
LABEL_DEF = re.compile(r"^\s*\.([A-Za-z0-9$_]+):")
LABEL_USE = re.compile(r"\.GO(?:TO|SUB)\s+([A-Za-z0-9$_]+)", re.I)


def records(image: bytes) -> Optional[List[bytes]]:
    """The records of a variable-length image, or None if it does not
    parse to exactly its end."""
    out: List[bytes] = []
    pos = 0
    while pos < len(image):
        if pos + 2 > len(image):
            return None
        n = int.from_bytes(image[pos:pos + 2], "little")
        if pos + 2 + n > len(image):
            return None
        out.append(image[pos + 2:pos + 2 + n])
        pos += 2 + n + (n & 1)
    return out if pos in (len(image), len(image) + 1) else None


def verify_package(path: str, lbr=None) -> List[str]:
    """Problems that would stop RPM installing the package; [] if none."""
    lbr = lbr or load_lbr(None)
    problems: List[str] = []
    with open(path, "rb") as handle:
        data = handle.read()
    if lbr.library_type(data) != "universal":
        return ["%s is not a universal library" % path]
    try:
        mods = {m["name"]: m for m in lbr.universal_modules(data)}
    except ValueError as exc:
        return ["%s: %s" % (path, exc)]
    stem = os.path.splitext(os.path.basename(path))[0].upper()

    def lines_of(name: str) -> Optional[List[str]]:
        image = lbr.universal_extract(data, name)
        recs = records(image) if image is not None else None
        if recs is None:
            problems.append("module %s is not a text file of variable-length records" % name)
            return None
        return [r.decode("latin-1") for r in recs]

    for name, mod in mods.items():
        end = mod["start"] + mod["length"]
        if end > len(data):
            problems.append("module %s runs past the end of the library" % name)
        if mod["rtype"] not in (1, 2):
            problems.append("module %s has record type %d" % (name, mod["rtype"]))

    # VERS: $VERS and $PCAP
    pcap = None
    if "VERS" not in mods:
        problems.append("no VERS module")
    else:
        vers = lines_of("VERS") or []
        if vers[:2] != HEADER:
            problems.append("VERS does not begin with .ENABLE SUBSTITUTION / .ENABLE GLOBAL")
        text = "\n".join(vers)
        m = re.search(r'^\.SETS \$VERS "([^,"]*),(\d{12}),([^,"]*),(.*)"$', text, re.M)
        if not m:
            problems.append('VERS has no .SETS $VERS "NAME,YYYYMMDDHHMM,VERSION,DESCRIPTION"')
        else:
            if m.group(1) != stem:
                problems.append("VERS names package %s, the file is %s" % (m.group(1), stem))
            try:
                datetime.datetime.strptime(m.group(2), "%Y%m%d%H%M")
            except ValueError:
                problems.append("VERS date %s is not a date" % m.group(2))
            if not m.group(3):
                problems.append("VERS has no version")
        m = re.search(r"^\.SETN \$PCAP ([0-7]+)$", text, re.M)
        if not m:
            problems.append("VERS has no .SETN $PCAP <octal>")
        else:
            pcap = int(m.group(1), 8)

    # capability bits against modules
    if pcap is not None:
        for bit_name in ("NAME", "VERSION"):
            if not pcap & SECTION_BITS[bit_name]:
                problems.append("$PCAP lacks the %s bit" % bit_name)
        wanted = {"FILES": "FILES", "DEP": "DEP", "DESCR": ".MAIN."}
        wanted.update({k: k for k in SCRIPT_BITS})
        for section, module in wanted.items():
            bit = SECTION_BITS[section]
            if pcap & bit and module not in mods:
                problems.append("$PCAP says %s but there is no %s module" % (section, module))
            if not pcap & bit and module in mods:
                problems.append("module %s exists but $PCAP lacks the %s bit" % (module, section))

    # FILES: DEST=MODULE
    referenced = set()
    if "FILES" in mods:
        for line in lines_of("FILES") or []:
            dest, sep, module = line.partition("=")
            if not sep or not dest or not module:
                problems.append("FILES line %r is not DEST=MODULE" % line)
                continue
            if dest.count("'") % 2:
                problems.append("FILES destination %r has an unbalanced quote" % dest)
            if module not in mods:
                problems.append("FILES names module %s, which is not in the package" % module)
            elif module in referenced:
                problems.append("FILES lists module %s twice" % module)
            referenced.add(module)
    scripts = {"FILES", "DEP", ".MAIN.", "VERS"} | set(SCRIPT_BITS)
    for name in sorted(set(mods) - referenced - scripts):
        problems.append("module %s is not installed by anything" % name)

    # DEP and the scripts
    if "DEP" in mods:
        dep = lines_of("DEP") or []
        if dep[:3] != [".ENABLE GLOBAL", '.SETS $DEP ""', ".EXIT"]:
            problems.append("DEP does not begin with .ENABLE GLOBAL / .SETS $DEP \"\" / .EXIT")
    for name in sorted(set(mods) & ({".MAIN."} | set(SCRIPT_BITS))):
        body = lines_of(name)
        if body is None:
            continue
        labels = {}
        for line in body:
            m = LABEL_DEF.match(line)
            if m:
                key = m.group(1).upper()[:6]
                if key in labels:
                    problems.append("%s defines label %s twice" % (name, m.group(1)))
                labels[key] = True
        for number, line in enumerate(body, 1):
            if line.lstrip().startswith(";") or line.startswith(".;"):
                continue
            for m in LABEL_USE.finditer(line):
                if m.group(1).upper()[:6] not in labels:
                    problems.append("%s line %d jumps to missing label %s" % (name, number, m.group(1)))
    return problems


def extract_files(path: str, lbr=None) -> Dict[str, bytes]:
    """What an install would write: {DEST: host bytes}, with RMS text
    turned back into lines.  DEST keeps its device and directory."""
    lbr = lbr or load_lbr(None)
    with open(path, "rb") as handle:
        data = handle.read()
    mods = {m["name"]: m for m in lbr.universal_modules(data)}
    out: Dict[str, bytes] = {}
    for line in (records(lbr.universal_extract(data, "FILES")) or []):
        dest, _, module = line.decode("latin-1").partition("=")
        mod = mods[module]
        image = lbr.universal_extract(data, module)
        if mod["rtype"] == 2 and mod["ratt"] == 2:
            recs = records(image)
            image = b"".join(r + b"\n" for r in (recs or []))
        out[dest] = image
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build an RPM .PKG from a .RPM file.")
    ap.add_argument("rpm", nargs="?")
    ap.add_argument("-o", "--output", help="the .PKG to write")
    ap.add_argument("--lbr", help="path to lbr.py (with universal library support)")
    ap.add_argument("--file", action="append", default=[], metavar="NAME=PATH",
                    help="where a payload file is, by NAME.EXT")
    ap.add_argument("--search", action="append", default=[], metavar="DIR",
                    help="directory searched for payload files not given by --file")
    ap.add_argument("--version", default="", help="version, if the .RPM leaves it to @TASK")
    ap.add_argument("--origin", default="", help="the 'Package source is' note")
    ap.add_argument("--date", default="", help="build time, ISO 8601 "
                                              "(default SOURCE_DATE_EPOCH, else now)")
    ap.add_argument("--verify", metavar="PKG",
                    help="check a package for what RPM needs, instead of building one")
    ap.add_argument("--extract", metavar="DIR",
                    help="with --verify, write the files an install would write")
    ap.add_argument("--list", action="store_true",
                    help="print the package file name, then the payload files it needs")
    args = ap.parse_args(argv)

    try:
        if args.verify:
            lbr = load_lbr(args.lbr)
            problems = verify_package(args.verify, lbr)
            for problem in problems:
                sys.stderr.write("mkpkg: %s: %s\n" % (args.verify, problem))
            if not problems and args.extract:
                for dest, content in extract_files(args.verify, lbr).items():
                    name = split_spec(dest)[1] or dest
                    os.makedirs(args.extract, exist_ok=True)
                    with open(os.path.join(args.extract, name), "wb") as handle:
                        handle.write(content)
            if not problems:
                print("%s: ok" % args.verify)
            return 1 if problems else 0
        if not args.rpm:
            ap.error("an .rpm file is required")
        if args.list:
            pkg = read_rpm(args.rpm, args.version)
            print(pkg.filename)
            for name in pkg.inputs():
                print(name)
            return 0
        if not args.output:
            ap.error("-o is required")
        files: Dict[str, str] = {}
        for item in args.file:
            name, sep, path = item.partition("=")
            if not sep:
                ap.error("--file wants NAME=PATH, got %r" % item)
            files[name.upper()] = path
        if args.date:
            when = datetime.datetime.fromisoformat(args.date)
        elif os.environ.get("SOURCE_DATE_EPOCH"):
            when = datetime.datetime.fromtimestamp(int(os.environ["SOURCE_DATE_EPOCH"]), datetime.timezone.utc).replace(tzinfo=None)   # UTC: the same package in every time zone
        else:
            when = datetime.datetime.now().replace(microsecond=0)
        origin = args.origin or "CROSS::HOST:[%s]" % os.path.splitext(
            os.path.basename(args.rpm))[0].upper()
        pkg = build(args.rpm, args.output, args.lbr, files, args.search,
                    args.version, origin, when)
    except (RpmError, OSError) as exc:
        sys.stderr.write("mkpkg: %s\n" % exc)
        return 1
    print("%s: %s %s, %d files" % (args.output, pkg.name, pkg.version, len(pkg.files)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
