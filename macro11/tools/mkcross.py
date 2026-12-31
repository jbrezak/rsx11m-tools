#!/usr/bin/env python3
"""Generate a GNU make makefile that cross-assembles an RSX-11M build
model with macro11.

mkegen.py turns rsx11m.build.json into an RSX-11M MKE file -- rules that
run MAC, TKB and LBR on the host.  This does the same walk of the same
model but emits a makefile for the cross toolchain: MAC becomes
macro11, TKB and LBR steps are left out (there is no cross linker here
yet), and every RSX file specification has to be resolved to something
the host can open.

Why the concatenation matters
-----------------------------

MAC does not take a list of sources and assemble each one.  It takes

    MAC OUT,OUT=LIB/ML,PREFIX1,PREFIX2,SOURCE

and assembles LIB (a macro library, searched, not assembled) plus
PREFIX1, PREFIX2 and SOURCE as ONE source stream.  The rsx11m model
mirrors that: "sources" is a list of compilation units, each producing
its own .OBJ, and "additionalFiles" -- at target level, or attached to
an individual entry by parse_sources() -- are prepended to that unit.

macro11 does not concatenate.  Given two input files it reads them as
two separate streams: statement numbers restart at 1 for the second
file, which is not what MAC produces and would make every listing
comparison wrong.  So each rule cats the resolved additionalFiles and
the source into one staging file and assembles that.

RSX file specifications
-----------------------

A spec is DEVICE:[GROUP,MEMBER]NAME.EXT;VERSION/switch.  Two rules from
RMS apply and are implemented here:

  * A component left off is inherited from the spec to its left, so a
    list of specs is read as a sequence, not independently.  With no
    preceding spec the device and directory default to the current
    location.
  * A name with no extension means the default type, .MAC for these.

Resolution order for a resolved spec, highest priority first:

  1. --map LOGICAL=DIR, repeated
  2. the environment variable named by the logical (CRYPTO$LIB)
  3. the directory named by the spec, under --workspace-root
  4. the bare name, under --workspace-root
  5. each --mlb-root / --syslib-root

/PA:n is parsed and carried, but macro11 has no pass-restriction
option, so it is emitted as a comment rather than silently dropped.
See the note on RSXMC in --help.
"""

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_EXT = ".MAC"

# ---------------------------------------------------------------------
# model helpers, mirroring vscode-rsx11m/tools/mkegen.py
#
# Duplicated rather than imported: mkcross.py lives in the macro11 tree
# and mkegen.py in the extension's, and neither is installed.  Keep the
# two in step if mkegen changes.
# ---------------------------------------------------------------------


def strip_switches(value: str) -> str:
    slash = value.find("/")
    return value[:slash] if slash >= 0 else value


def rsx_basename(spec: str) -> str:
    if not spec:
        return ""
    is_rsx_path = ":" in spec or "]" in spec
    if is_rsx_path:
        last = max(spec.rfind(":"), spec.rfind("]"))
        name = spec[last + 1:]
    else:
        parts = spec.replace("\\", "/").split("/")
        name = parts[-1] if parts else spec
    slash = name.find("/")
    if slash >= 0:
        name = name[:slash]
    semi = name.find(";")
    if semi >= 0:
        name = name[:semi]
    dot = name.rfind(".")
    if dot > 0 and name[:dot].replace(".", ""):
        name = name[:dot]
    return name.strip().upper()


def normalize_ext(ext: Optional[str], fallback: str = DEFAULT_EXT) -> str:
    value = (ext.strip().upper() if ext and ext.strip() else fallback.upper())
    return value if value.startswith(".") else ".%s" % value


def to_source_name(source: str, default_ext: str = DEFAULT_EXT) -> str:
    cleaned = strip_switches(Path(source).name)
    ext = Path(cleaned).suffix
    base = rsx_basename(cleaned)
    return "%s%s" % (base.upper(), normalize_ext(ext, default_ext))


def to_object_name(source: str) -> str:
    return "%s.OBJ" % rsx_basename(source).upper()


def parse_sources(sources) -> List[Tuple[str, dict]]:
    """Pair each source with the additionalFiles entry that follows it.

    A bare dict with no source before it is skipped, which is what the
    ssh model's trailing entries do.
    """
    if not sources:
        return []
    parsed: List[Tuple[str, dict]] = []
    idx = 0
    while idx < len(sources):
        cur = sources[idx]
        if isinstance(cur, str):
            nxt = sources[idx + 1] if idx + 1 < len(sources) else None
            if isinstance(nxt, dict):
                parsed.append((cur, nxt))
                idx += 2
            else:
                parsed.append((cur, {}))
                idx += 1
        else:
            idx += 1
    return parsed


def dedupe(values: List[str]) -> List[str]:
    """Drop repeats, comparing case-insensitively but keeping the first
    spelling.  These are host paths as often as RSX names, and upper
    casing a path breaks it on any case-sensitive file system."""
    seen = set()
    ordered: List[str] = []
    for value in values:
        value = value.strip()
        key = value.upper()
        if key and key not in seen:
            seen.add(key)
            ordered.append(value)
    return ordered


# ---------------------------------------------------------------------
# RSX file specifications
# ---------------------------------------------------------------------

SPEC = re.compile(
    r"""^
    (?P<device>[A-Z0-9_$]+:)?           # device or logical, e.g. LB: CRYPTO$LIB:
    (?:\[(?P<dir>[^\]]+)\])?            # [GROUP,MEMBER] or [NAME]
    (?P<name>[^/;.]*)                   # file name, no extension
    (?:\.(?P<ext>[^;/]*))?              # extension
    (?:;(?P<version>[0-9]+))?           # version
    (?P<switches>(?:/[^/]*)*)           # /PA:1 and friends
    $""",
    re.IGNORECASE | re.VERBOSE,
)


class RsxSpec(object):
    """One parsed RSX file specification, with inheritance applied."""

    def __init__(self, raw: str, device: Optional[str] = None,
                 directory: Optional[str] = None):
        self.raw = raw
        self.switches = ""
        self.passno = None

        cleaned = raw.strip()
        if not cleaned:
            self.name = ""
            self.ext = ""
            return

        # Switches are trailing and may contain characters the rest of
        # the spec forbids, so peel them off before parsing.
        slash = cleaned.find("/")
        if slash >= 0:
            head, tail = cleaned[:slash], cleaned[slash:]
            for sw in tail.split("/"):
                if not sw:
                    continue
                m = re.match(r"(?i)^pa(?:ss)?:([12])$", sw)
                if m:
                    self.passno = int(m.group(1))
                else:
                    self.switches += "/" + sw
            cleaned = head

        m = SPEC.match(cleaned.upper())
        if m is None:
            self.name = rsx_basename(cleaned)
            self.ext = ""
            self.device = device
            self.directory = directory
            return

        # RMS: a component left off is inherited from the spec to the
        # left.  With nothing to the left it is the current location,
        # represented here as None so the resolver can say so.
        self.device = m.group("device") or device
        self.directory = m.group("dir") or directory
        self.name = (m.group("name") or "").upper()
        self.ext = normalize_ext(m.group("ext")) if m.group("ext") else ""
        self.version = m.group("version")

    @property
    def has_own_dir(self) -> bool:
        return self.directory is not None


def spec_dir_key(spec: RsxSpec) -> str:
    """The directory a spec names, in a form the resolver can match."""
    if not spec.directory:
        return ""
    return spec.directory.strip().upper().lstrip("[") .rstrip("]")


def uic_dir_key(spec: "RsxSpec") -> str:
    """The directory a [group,member] clause names, if it names one.

    RSX-11M has UICs rather than directories, so there is no correct
    host rendering of LB:[11,10]RSXMC -- that is the caller's business,
    and --map says where the device root is.  What this adds is the
    subdirectory: the share this corpus is mirrored from names each
    account directory after its UIC, the two octal fields each padded
    to three digits, so [11,10] -> 011010 and [1,1] -> 001001.

    The fields are already written in octal and are only zero-padded,
    not parsed -- [11,10] is group eleven and member ten as digits, and
    re-reading them through an integer would silently accept a 9 that
    no RSX UIC can hold.
    """
    if not spec.directory:
        return ""
    parts = spec.directory.strip().strip("[]").split(",")
    if len(parts) != 2:
        return ""
    out = []
    for part in parts:
        part = part.strip()
        if not part or any(c not in "01234567" for c in part):
            return ""
        out.append(part.zfill(3))
    return "".join(out)


# ---------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------


class Resolver(object):
    """Turn an RSX spec into a host path, or None if nothing matches."""

    def __init__(self, workspace_root: Optional[str], maps: Dict[str, str],
                 search_roots: List[str]):
        self.workspace_root = workspace_root
        self.maps = maps
        self.search_roots = search_roots
        self.misses: List[str] = []

    def _candidates(self, spec: RsxSpec,
                    exts: Optional[List[str]] = None) -> List[str]:
        out: List[str] = []
        name = spec.name
        if spec.ext:
            exts = [spec.ext]
        elif exts is None:
            exts = [DEFAULT_EXT, ".MACRO", ".MLB"]

        # The extension needs the same treatment as the base name.  An
        # RSX spec with no extension gets the default appended, and the
        # share this corpus came from spells that in lower case
        # (rsxmc.mac, not RSXMC.MAC) -- so a case-sensitive mount needs
        # both, or the one candidate that matches is never tried.
        ext_variants: List[str] = []
        for ext in exts:
            for variant in (ext, ext.lower()):
                if variant not in ext_variants:
                    ext_variants.append(variant)

        def add(directory: Optional[str]):
            # RSX names are upper case and the host copies usually are
            # not -- the macro libraries are bqtmac.mlb, not BQTMAC.MLB.
            # A case-insensitive file system does not notice; a
            # case-sensitive one would, so try both spellings.
            for base_name in (name, name.lower()):
                for ext in ext_variants:
                    base = "%s%s" % (base_name, ext)
                    if directory:
                        out.append(os.path.join(directory, base))
                    if self.workspace_root:
                        out.append(os.path.join(self.workspace_root, base))
                        if spec.directory:
                            out.append(os.path.join(
                                self.workspace_root, spec_dir_key(spec), base))

        # 1 and 2: an explicit map, then the environment variable the
        # logical names.  A spec with a device but no directory is the
        # common shape for these (CRYPTO$LIB:RNPRE).
        if spec.device:
            logical = spec.device.rstrip(":").upper()
            if logical in self.maps:
                add(self.maps[logical])
                # A device map gives the root; the UIC still says which
                # directory under it.  RSX has no directories of its
                # own, only UICs, so without this LB:[11,10]RSXMC maps
                # to <root>/RSXMC.mac and there is nothing there.
                u = uic_dir_key(spec)
                if u:
                    add(os.path.join(self.maps[logical], u))
            env = os.environ.get(logical) or os.environ.get(logical.lower())
            if env:
                add(env)
                u = uic_dir_key(spec)
                if u:
                    add(os.path.join(env, u))

        # 3 and 4: the directory the spec names, then the bare name.
        if spec.directory:
            d = spec_dir_key(spec)
            add(d)
            add(uic_dir_key(spec))
            if self.workspace_root:
                out.append(os.path.join(self.workspace_root, d, name + (spec.ext or DEFAULT_EXT)))
        add(None)

        # 5: the library roots.
        for root in self.search_roots:
            add(root)
        return out

    @staticmethod
    def _real_path(path: str) -> str:
        """The path as the file system actually spells it.

        A candidate is built from an RSX name, which is upper case,
        while the tree usually is not -- SY:[SSHD]sshddef becomes
        <root>/SSHD/sshddef.mac when the directory is really sshd.
        os.path.isfile answers yes on a case-insensitive file system
        and hands back the spelling we constructed, so the makefile
        would carry a path that only assembles here.  Every component
        is looked up in its parent, working down from the root.
        """
        real = os.sep
        for part in [p for p in os.path.abspath(path).split(os.sep) if p]:
            try:
                entries = os.listdir(real)
            except OSError:
                real = os.path.join(real, part)
                continue
            match = None
            for entry in entries:
                if entry.upper() == part.upper():
                    match = entry
                    break
            real = os.path.join(real, match if match else part)
        return real

    def resolve(self, spec: RsxSpec,
                exts: Optional[List[str]] = None) -> Optional[str]:
        for path in self._candidates(spec, exts):
            if os.path.isfile(path):
                return self._real_path(path)
        self.misses.append(spec.raw)
        return None

    def resolve_in_tree(self, spec: RsxSpec, index: Dict[str, List[str]],
                        exts: Optional[List[str]] = None) -> Optional[str]:
        """resolve(), and if nothing matched, look the name up in the tree.

        A device is a logical on the target and says nothing about a host
        directory, so CRYPTO$LIB:RNPRE has no candidate that names
        rndrv/rnpre.mac.  The model spells that path elsewhere -- the
        same target lists rndrv/rnpre.mac under includeFiles -- so the
        file is here and only its route to it is missing.

        The miss is taken back if the search finds it.  resolve() records
        one before returning None, and misses is what the makefile prints
        as "build will fail on them"; leaving the entry in would report
        a file that resolved as a file that did not.
        """
        if exts is None:
            exts = [DEFAULT_EXT, ".MACRO", ".MLB"]
        before = len(self.misses)
        path = self.resolve(spec, exts)
        if path is None:
            path = find_by_name(index, spec.name, exts)
            if path is not None:
                del self.misses[before:]
        return path


# ---------------------------------------------------------------------
# makefile
# ---------------------------------------------------------------------


def make_target_name(target: dict) -> str:
    return rsx_basename(str(target.get("name") or ""))


LIBRARY_RE = re.compile(r"(?im)^\s*\.LIBRARY\s+(.*)$")
LIBSPEC_RE = re.compile(r"/([^/]+)/")

INCLUDE_RE = re.compile(r"(?im)^\s*\.INCLUDE\s+(.*)$")


def declared_libraries(paths: List[str]) -> List[str]:
    """The .LIBRARY names a set of source files asks for.

    macro11 takes its macro libraries from -m and only checks .LIBRARY
    against what -m registered -- it has nowhere to point the search, so
    the directive is validated rather than acted on.  RSX-11M uses the
    directive to say where to look, which means a library named only in
    a source never reaches the cross build unless it is read here: the
    sshd sources ask for LB:[1,1]EXEMC while the model lists only
    BQTMAC, and without EXEMC every .MCALL that needs it fails.
    """
    out: List[str] = []
    for path in paths:
        try:
            with open(path, "r", encoding="latin-1") as fp:
                text = fp.read()
        except OSError:
            continue
        for match in LIBRARY_RE.finditer(text):
            for spec in LIBSPEC_RE.findall(match.group(1)):
                out.append(spec.strip().upper())
    return dedupe(out)


def declared_includes(paths: List[str]) -> List[str]:
    """The .INCLUDE specs a set of source files ask for.

    Unlike .LIBRARY this one macro11 acts on, but it acts on it from the
    staging directory.  dec_filename searches the directory of the file
    the directive came from, and after the concatenation above that is
    build/<TARGET>/ rather than the directory the source really lives
    in -- so an include that sits beside its source, /SSHDDEF/ next to
    sshkex.mac, is invisible.  RSX-11M does not have this problem
    because it assembles in the target's own directory.

    Reading the specs here lets the build put them where macro11 will
    find them, which is the same thing RSX gets for free.
    """
    out: List[Tuple[str, str]] = []
    for path in paths:
        try:
            with open(path, "r", encoding="latin-1") as fp:
                text = fp.read()
        except OSError:
            continue
        for match in INCLUDE_RE.finditer(text):
            for spec in LIBSPEC_RE.findall(match.group(1)):
                # The directory travels with the spec, because the spec
                # is only meaningful relative to the file that wrote
                # it.  rnpre.mac in rndrv/ says .INCLUDE /RNENT.INC/
                # and means rndrv/rnent.inc, not anything beside
                # whatever module happened to .INCLUDE rnpre.
                out.append((spec.strip().upper(), os.path.dirname(path)))
    seen = set()
    uniq = []
    for spec, dirn in out:
        if (spec, dirn) in seen:
            continue
        seen.add((spec, dirn))
        uniq.append((spec, dirn))
    return uniq


def stage_name(spec_raw: str) -> str:
    """The file name a source's .INCLUDE spec asks the file system for.

    This has to mirror dec_filename on the macro11 side, because the
    staged copy is found by exactly that rule: strip the device, strip
    the [group,member] clause, and take whatever is left -- colon and
    all.  So /LB:[11,10]RSXMC/ wants a file called RSXMC and
    /CRYPTO$LIB:CRYPTO.INC/ wants CRYPTO.INC.

    Copying the include under its own host name is not enough.  The
    source directory holds rsxmc.mac and sshddef.mac, the specs carry
    no extension at all, and macro11 stats the bare name it was given;
    nothing on disk is ever called RSXMC.
    """
    inner = spec_raw.strip()
    if ":" in inner:
        # Everything after the first colon is the file part; the device
        # in front of it says which volume, not which name.
        inner = inner.split(":", 1)[1]
    if "[" in inner and "]" in inner:
        before, rest = inner.split("[", 1)
        inner = before + rest.split("]", 1)[1]
    return inner.strip()


def resolve_project_path(resolver: "Resolver", spec_raw: str) -> Optional[str]:
    """Resolve something the model wrote as a project path.

    "sources" and "includeFiles" name files in the tree (sshd/sshd.mac,
    src/crypto.inc), where the directory is host layout and must not be
    run through RSX spec parsing -- that would turn sshd/sshd.mac into
    SSHD.MAC and lose the directory.  Only when that path is absent is
    the entry treated as an RSX specification.
    """
    if resolver.workspace_root:
        cand = os.path.join(resolver.workspace_root, spec_raw)
        if os.path.isfile(cand):
            return Resolver._real_path(cand)
    return resolver.resolve(RsxSpec(spec_raw))


# Directories a bare .INCLUDE is never searched in.  .vscode holds what
# the extension downloaded from the target -- listings, macro libraries
# -- and none of it is a source directory a .INCLUDE means.
NO_SEARCH = {".vscode", ".git", "build", "node_modules", "__pycache__"}


def workspace_name_index(root: Optional[str]) -> Dict[str, List[str]]:
    """Uppercase basename -> the directories under root that hold it.

    Built once per run.  A bare .INCLUDE is resolved beside the module
    that writes it, and that misses whenever the file lives in a
    sibling: sshd/sshdscr.inc is asked for by a test in test/, and
    src/crypto.inc by one in test/ as well.  Rather than guess a
    convention, this answers "where does a file of this name live", and
    the caller only trusts the answer when exactly one directory gives
    it -- two crypto.inc files under one workspace is a question for the
    build, not for a search path.
    """
    index: Dict[str, List[str]] = {}
    if not root or not os.path.isdir(root):
        return index
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in NO_SEARCH]
        for fn in filenames:
            index.setdefault(fn.upper(), []).append(dirpath)
    return index


def find_by_name(index: Dict[str, List[str]], name: str,
                 exts: Sequence[str]) -> Optional[str]:
    """One unambiguous file of that name, wherever it is in the tree."""
    for ext in exts:
        dirs = set(index.get((name + ext).upper(), []))
        if len(dirs) == 1:
            return Resolver._real_path(
                os.path.join(dirs.pop(), name + ext))
    return None


def emit_makefile(model: dict, resolver: Resolver, macro11: str,
                  build_dir: str, only: Optional[List[str]] = None,
                  syslib: Sequence[str] = (), lbr: str = "lbr.py") -> str:
    lines: List[str] = []
    w = lines.append

    # Where a bare .INCLUDE that is not beside its module can be found.
    # One walk per run, not per include.
    name_index = workspace_name_index(resolver.workspace_root)

    w("# Generated by mkcross.py -- cross-assemble an RSX-11M build model")
    w("# with macro11.  Do not edit; regenerate from rsx11m.build.json.")
    w("")
    w("MACRO11 ?= %s" % macro11)
    w("LBR ?= %s" % lbr)
    w("BUILDDIR ?= %s" % build_dir)

    # The system macro library goes on -s, not -m.  LR 7.8 searches it
    # last and separately from the -m list, and mlb.c keeps sysmlbs out
    # of the reverse order the -m files get for exactly that reason.
    # Passing RSXMAC through -m would put it in that rotation, so a
    # project library that happened to define the same macro would
    # shadow it instead of the other way round.
    syslib_paths = []
    for lib in syslib:
        lp = resolver.resolve(RsxSpec(lib), exts=(".SML", ".MLB"))
        if lp is None:
            sys.stderr.write("mkcross: cannot resolve system macro library "
                             "%r\n" % lib)
            continue
        syslib_paths.append(lp)
    w("")

    all_targets = [t for t in (model.get("targets") or []) if isinstance(t, dict)]
    targets = all_targets
    if only:
        wanted = {n.upper() for n in only}
        targets = [t for t in targets
                   if make_target_name(t) in wanted]

    # Macro libraries the model says to build.  The crypto model's
    # CRYPTOMAC entry produces CRYPTO.MLB out of src/math32.mac and
    # src/digest.mac, and a dozen test modules say .LIBRARY /CRYPTO/ --
    # so the library is not something to find on disk, it is a rule to
    # generate first.  Keyed by the output's stem, which is what the
    # .LIBRARY spec names, since neither carries an extension.
    #
    # Walked over every target, not the --target selection.  The library
    # a selected target needs is usually declared by a target that is
    # not selected: "crypto" builds CRYPTO.MLB and TSTAES does not ask
    # for it, yet TSTS256 says .LIBRARY /CRYPTO/ and cannot resolve the
    # name without the rule.  Filtering here cost every --target run its
    # libraries.  Building one nobody asked for costs an lbr invocation.
    built_mlbs: Dict[str, List[str]] = {}
    for target in all_targets:
        for lib in (target.get("libraries") or []):
            if not isinstance(lib, dict):
                continue
            if (lib.get("type") or "").lower() != "mlb":
                continue
            output = str(lib.get("output") or "").strip()
            if not output:
                continue
            stem = output.rsplit(".", 1)[0].upper()
            srcs = [str(s).strip() for s in (lib.get("sources") or [])
                    if str(s).strip()]
            if srcs:
                built_mlbs[stem] = srcs

    units: List[Tuple[str, str, List[str], List[str], List[str]]] = []

    for target in targets:
        ttype = (target.get("type") or "task").lower()
        if ttype == "bundle":
            continue                      # stages files, builds nothing

        name = make_target_name(target)
        if not name:
            continue

        libraries = [str(l).strip().upper()
                     for l in (target.get("macroLibraries") or []) if str(l).strip()]
        includes = [str(i).strip() for i in (target.get("includeFiles") or []) if str(i).strip()]
        target_extra = [str(a).strip() for a in (target.get("additionalFiles") or []) if str(a).strip()]

        for source, cfg in parse_sources(target.get("sources")):
            extra = target_extra + [str(a).strip()
                                    for a in (cfg.get("additionalFiles") or [])
                                    if str(a).strip()]
            # libraries travels with the unit: several targets share a
            # source (base64.mac is in ssh, testhand and sshkeygen) and
            # each brings its own macroLibraries.  Leaving it out of the
            # tuple meant every rule picked up whichever target was
            # walked last.
            units.append((name, source, extra, includes, libraries))

    # Resolve everything up front so a missing file is reported once,
    # with the target that asked for it, rather than at build time.
    resolved_units = []
    for name, source, extra, includes, libraries in units:
        src_path = resolve_project_path(resolver, source)
        if src_path is None:
            sys.stderr.write("mkcross: cannot resolve source %r for target %s\n"
                             % (source, name))
            continue
        pre = []
        for spec_raw in extra:
            spec = RsxSpec(spec_raw)
            # The same sibling-directory problem a bare .INCLUDE has, in
            # the model's own additionalFiles.
            exts = [spec.ext or DEFAULT_EXT,
                    (spec.ext or DEFAULT_EXT).lower()]
            path = resolver.resolve_in_tree(spec, name_index, exts)
            if path is None:
                sys.stderr.write("mkcross: target %s: cannot resolve "
                                 "additionalFile %r\n" % (name, spec_raw))
                continue
            pre.append((spec, path))
        deps = [src_path] + [p for _, p in pre]

        inc_files: List[str] = []
        for inc in includes:
            ip = resolve_project_path(resolver, inc)
            if ip:
                deps.append(ip)
                inc_files.append(ip)

        # macro11's -m wants a host path to an .MLB, not "LB:[1,1]BQTMAC".
        # The sources may also ask for libraries the model never lists,
        # so take the union of what the target declares and what the
        # files being assembled actually request.
        #
        # The include files are read for this.  tstpbk2l.mac takes every
        # macro it uses from a test/tstpbk2.mac that the model lists
        # under includeFiles rather than under additionalFiles, and the
        # .LIBRARY directives that make those macros findable are in
        # that file and not in the source.  Scanning the source and
        # additionalFiles alone left the target with no -m at all and
        # three "MACRO not found" errors.
        #
        # declared_includes is deliberately left on the narrower list.
        # Widening it to the include files too changes which files the
        # rule concatenates -- rnpre.mac drops out of the RNDRV cat --
        # because an include that names another include changes how the
        # unit is classified.  That is a separate question from where
        # the macro libraries come from, and the .LIBRARY scan is
        # harmless in a way the .INCLUDE scan is not.
        want = dedupe(libraries + declared_libraries(
            [src_path] + [p for _, p in pre] + inc_files))
        libpaths = []
        for lib in want:
            # A library the model builds is a make rule, not a file to
            # find.  Check for it before the resolver so CRYPTO, which
            # exists only once CRYPTOMAC has run, is not reported as a
            # miss.
            stem = RsxSpec(lib).name.upper()
            if stem in built_mlbs:
                libout = "%s/%s.MLB" % (build_dir, stem.upper())
                libpaths.append(libout)
                # -m reads this at run time, so the rule has to depend
                # on it being built, not merely mention it.
                deps.append(libout)
                continue
            lp = resolver.resolve(RsxSpec(lib), exts=(".MLB", ".SML"))
            if lp is None:
                sys.stderr.write("mkcross: target %s: cannot resolve macro "
                                 "library %r\n" % (name, lib))
                continue
            libpaths.append(lp)

        # The .INCLUDE specs the assembled files carry.  These have to
        # be copied next to the staged source, not just listed as
        # dependencies: macro11 looks for them in the directory of the
        # file the directive came from, which after staging is
        # build/<TARGET>/.
        incpaths: List[Tuple[str, str]] = []
        seen_spec = set()
        pending = declared_includes([src_path] + [p for _, p in pre])

        # Transitive.  An include is a source too, and it may include
        # something else: tstdcha.mac says .INCLUDE /RNPRE.MAC/ and
        # rnpre.mac says .INCLUDE /RNENT.INC/.  Stopping at the first
        # level stages rnpre.mac and leaves rnent.inc for macro11 to
        # fail on from inside a file that is now in the staging
        # directory, where its own directory no longer helps.
        while pending:
            spec, srcdir = pending.pop(0)
            if spec in seen_spec:
                continue
            seen_spec.add(spec)

            # The directory of the file that wrote the directive first.
            # A bare .INCLUDE /SSHDDEF/ is written relative to the module
            # that names it, and that is the only reading available once
            # the modules are concatenated elsewhere -- mirroring what
            # dec_filename does on the macro11 side.
            ip = None
            bare = RsxSpec(spec)
            exts = [bare.ext or DEFAULT_EXT, (bare.ext or DEFAULT_EXT).lower()]
            for ext in exts:
                cand = os.path.join(srcdir, bare.name.lower() + ext)
                if os.path.isfile(cand):
                    ip = cand
                    break
            if ip is None:
                # The model already said which include files this target
                # needs, and they are not always beside the module that
                # names them: test/tstaesall.mac says .INCLUDE
                # /crypto.inc/ and crypto.inc is in src/.
                for declared in inc_files:
                    dd = os.path.dirname(declared)
                    for ext in exts:
                        cand = os.path.join(dd, bare.name.lower() + ext)
                        if os.path.isfile(cand):
                            ip = cand
                            break
                    if ip:
                        break
            if ip is None:
                # Nothing beside it, nothing the model declared for it.
                # sshd/sshdscr.inc is asked for by a module in test/ and
                # is not in that target's includeFiles either.
                ip = find_by_name(name_index, bare.name.lower(), exts)
            if ip is None:
                ip = resolver.resolve(bare)
            if ip is None:
                sys.stderr.write("mkcross: target %s: cannot resolve include "
                                 "%r\n" % (name, spec))
                continue
            incpaths.append((spec, ip))
            deps.append(ip)
            pending.extend(declared_includes([ip]))

        resolved_units.append((name, source, src_path, pre, deps, libpaths,
                               incpaths))

    if not resolved_units:
        sys.stderr.write("mkcross: no buildable targets\n")
        return ""

    # Each target gets its own subdirectory.  RSX does the same -- every
    # target is a directory on its own remoteRoot -- and it is what makes
    # a shared source safe: base64.mac is compiled by ssh, testhand and
    # sshkeygen, and without per-target directories those three would
    # all write build/BASE64.OBJ and make would see three rules for one
    # target.
    all_objs: List[str] = []
    for name, source, src_path, pre, deps, libpaths, incpaths in resolved_units:
        all_objs.append("%s/%s/%s" % (build_dir, name, to_object_name(source)))

    w("OBJECTS = %s" % " ".join(dedupe(all_objs)))
    w("")
    w("all: %s" % " ".join(dedupe(all_objs)))
    w("")
    w(".PHONY: all")
    w("")

    # The libraries the model builds.  -P matters: a source is a set of
    # .MACRO definitions, and .MCALL resolves a name against the module
    # table, never against a module body.  One module named MATH32 would
    # resolve none of the fifteen macros inside it, so the sources have
    # to be split one module per .MACRO the way rsxmac.sml already is.
    for stem in sorted(built_mlbs):
        srcs = []
        for s in built_mlbs[stem]:
            sp = resolve_project_path(resolver, s)
            if sp:
                srcs.append(sp)
        libout = "%s/%s.MLB" % (build_dir, stem.upper())
        w("# macro library %s, built by the model" % stem)
        w("%s: %s" % (libout, " ".join(srcs)))
        w("\t@mkdir -p %s" % build_dir)
        w("\t$(LBR) create -P %s %s" % (libout, " ".join(srcs)))
        w("")

    # Staged include files, keyed by the path they are staged to.  Two
    # specs can name the same file -- /crypto.inc/ and /CRYPTO.INC/ are
    # both in the tree -- and those still have to become one copy, not
    # two racing ones, so the key is the destination and not the spec.
    emitted_stamps = set()

    for name, source, src_path, pre, deps, libpaths, incpaths in resolved_units:
        base = rsx_basename(source)
        objdir = "%s/%s" % (build_dir, name)
        obj = "%s/%s" % (objdir, to_object_name(source))
        lst = "%s/%s.lst" % (objdir, base)
        stage = "%s/%s.cat%s" % (objdir, base, DEFAULT_EXT.lower())

        # The includes this unit needs, staged beside it.  Each one gets
        # a rule of its own that runs once, and every unit that needs it
        # depends on the rule rather than copying it again -- see the
        # note where the stamp rules are emitted.
        stamps = []
        seen_inc = set()
        for spec, ip in incpaths:
            if spec in seen_inc:
                continue
            seen_inc.add(spec)
            dest = "%s/%s" % (objdir, stage_name(spec))
            stamp = "%s.stamp" % dest
            stamps.append(stamp)
            if stamp in emitted_stamps:
                continue
            emitted_stamps.add(stamp)
            w("# Staged once for every rule that wants it.  Several units of")
            w("# one target share an include, and under -j their cp -p lines")
            w("# used to run at the same time into the same path: cp opens")
            w("# with O_TRUNC, so an assembly that started mid-copy read a")
            w("# prefix of the file.  CRPSSH staged crypto.inc from 17 rules")
            w("# and SHA256 came out 133 listing lines short of DEC's, with")
            w("# the source stopping at line 118 of 251.  The copy is not")
            w("# atomic and cannot be made so; making it happen once is.")
            w("")
            w("%s: %s" % (stamp, ip))
            w("\t@mkdir -p %s" % objdir)
            w("\tcp -p %s %s" % (ip, dest))
            w("\t@touch %s" % stamp)
            w("")

        w("# target %s: source %s" % (name, source))
        w("%s: %s" % (obj, " ".join(
            dedupe([d for d in deps if d] + stamps))))
        w("\t@mkdir -p %s" % objdir)
        # Put the includes macro11 will look for into the staging
        # directory.  -p preserves the host timestamp; the copy is
        # there because macro11 searches the directory of the file the
        # directive came from, and after staging that is here.
        #
        # macro11 has an -I search path and it is tempting to hand it
        # the source directories instead of copying.  Do not.  -I
        # supplies a directory, and dec_filename still stats the name
        # the spec asked for inside it, so two things staging does are
        # left undone:
        #
        #   The name is not the host name.  /LB:[11,10]RSXMC/ asks for
        #   RSXMC with the extension stripped, and the tree holds
        #   rsxmc.mac -- nothing on disk is ever called RSXMC.  TESTENTR
        #   stages it under that name for exactly this reason, and no
        #   directory handed to -I contains it.
        #
        #   The case is the spec's, not the tree's.  The sources say
        #   both /crypto.inc/ and /CRYPTO.INC/ for the one file, and
        #   stage_name keeps whichever case the spec used.  stat against
        #   the source directory would be betting on a case-insensitive
        #   file system.
        #
        # Copying also keeps the transitive case working, which is the
        # other half of it: rnpre.mac says .INCLUDE /RNENT.INC/, and
        # once rnpre.mac is in the staging directory the directive's own
        # directory is there too.  An include found through -I would be
        # read from the source tree, where the next level is one
        # directory closer to the same problem.
        if pre:
            w("\tcat %s %s > %s"
              % (" ".join(p for _, p in pre), src_path, stage))
        else:
            w("\tcp %s %s" % (src_path, stage))
        flags = []
        for lib in libpaths:
            flags += ["-m", lib]
        for lib in syslib_paths:
            flags += ["-s", lib]
        w("\t$(MACRO11) %s -o %s -l %s %s" % (stage, obj, lst, " ".join(flags)))
        for spec, path in pre:
            if spec.passno:
                w("# /PA:%d on %s -- macro11 has no pass-restriction option;"
                  % (spec.passno, spec.raw))
                w("# the file is assembled in both passes.  It emits no code")
                w("# in this model, so only the listing differs.")
        w("")

    if resolver.misses:
        w("# Unresolved specs (build will fail on them):")
        for m in dedupe(resolver.misses):
            w("#   %s" % m)
        w("")

    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Generate a GNU make makefile that cross-assembles an "
                    "RSX-11M build model with macro11.")
    ap.add_argument("--model", required=True, help="Path to rsx11m.build.json")
    ap.add_argument("--workspace-root", help="Project root the sources are "
                                             "relative to (default: the model's directory)")
    ap.add_argument("--build-dir", default="build", help="Staging directory "
                                                         "in the makefile (default: build)")
    ap.add_argument("--macro11", default="macro11", help="macro11 command")
    ap.add_argument("--map", action="append", default=[], metavar="LOGICAL=DIR",
                    help="Map a logical name to a host directory.  Repeatable.")
    ap.add_argument("--mlb-root", action="append", default=[], metavar="DIR",
                    help="Directory searched for macro libraries.  Repeatable.")
    ap.add_argument("--syslib-root", action="append", default=[], metavar="DIR",
                    help="System macro library root; defaults to $MACRO11_SYSLIB")
    ap.add_argument("--lbr", default="lbr.py", help="lbr.py command, used to "
                                                    "build the macro libraries "
                                                    "the model says to build")
    ap.add_argument("--syslib", action="append", default=[], metavar="NAME",
                    help="System macro library, passed to macro11 as -s and "
                         "searched after the -m libraries per LR 7.8.  "
                         "Repeatable.")
    ap.add_argument("--target", action="append", default=[], metavar="NAME",
                    help="Limit to one target.  Repeatable.")
    ap.add_argument("--stdout", action="store_true", help="Write to stdout")
    ap.add_argument("--output", help="Write the makefile here")
    args = ap.parse_args(argv)

    import json
    with open(args.model, "r", encoding="utf-8") as fp:
        model = json.load(fp)

    root = args.workspace_root or os.path.dirname(os.path.abspath(args.model))

    maps: Dict[str, str] = {}
    for entry in args.map:
        if "=" not in entry:
            sys.stderr.write("mkcross: --map wants LOGICAL=DIR, got %r\n" % entry)
            return 2
        key, val = entry.split("=", 1)
        maps[key.strip().upper()] = val.strip()

    search_roots = list(args.mlb_root)
    syslib = os.environ.get("MACRO11_SYSLIB")
    if syslib:
        search_roots += [p for p in syslib.split(os.pathsep) if p]
    search_roots += list(args.syslib_root)

    resolver = Resolver(root, maps, search_roots)
    text = emit_makefile(model, resolver, args.macro11, args.build_dir,
                         args.target or None, args.syslib, args.lbr)
    if not text:
        return 1

    if args.stdout:
        sys.stdout.write(text)
    else:
        out = args.output or "makefile.cross"
        with open(out, "w", encoding="utf-8") as fp:
            fp.write(text)
        sys.stderr.write("mkcross: wrote %s\n" % out)

    if resolver.misses:
        sys.stderr.write("mkcross: %d unresolved spec(s)\n"
                         % len(dedupe(resolver.misses)))
    return 0


if __name__ == "__main__":
    sys.exit(main())