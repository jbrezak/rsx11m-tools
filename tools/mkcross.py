#!/usr/bin/env python3
"""Generate a GNU make makefile that cross-assembles an RSX-11M build
model with macro11.

mkegen.py turns rsx11m.build.json into an RSX-11M MKE file -- rules that
run MAC, TKB and LBR on the host.  This does the same walk of the same
model but emits a makefile for the cross toolchain: MAC becomes
macro11, TKB steps run link11 --tkb when --link11 is given (otherwise they are left out), and
LBR is used only to create model-defined local macro and object libraries.
Every RSX file specification has to be resolved to something the host can
open.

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
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_EXT = ".MAC"

# Sources with no cross toolchain (BASIC-PLUS-2, C, FORTRAN).  Their objects are
# not built; anything made from them is skipped, with a rule that does nothing.
NO_CROSS_EXTS = {".BAS", ".BP2", ".C", ".CPP", ".CC", ".CXX", ".FTN", ".FOR", ".F77", ".TOML"}


# The directory holding xgcc (--gcc, or RSXCC_GCC): with it C sources are built by rsxcc.py
# (see doc/gcc-rsx11m.md) and C targets link START.OBJ and GCC.OLB.
GCC_DIR = ""
GCC_RT_DIR = "gcc"          # under the build directory
CXX_RUNTIME = ("cxxrt", "newfail", "heapuse", "heapbqt", "heapdecc", "heapstat", "heapvmm", "tagbqt", "tagdecc", "tagstat", "tagvmm", "fail", "exec_rsx", "netres", "tty", "terminal", "args", "timer", "app", "ttyevents")   # rsxlib/cxx/*.cpp, in GCC.OLB for C++ targets
# What Tty (TerminalInput -> Reactor -> exec_rsx) stands on, also in GCC.OLB: object name, source under rsxlib, kind
CXX_RUNTIME_AST = (("rsxast", "ast/rsxast.mac", "mac"), ("ast", "ast/ast.cpp", "cxx"), ("rsxia", "eh/rsxia.c", "c"),
                   ("rsxbq", "dm/rsxbq.mac", "mac"), ("rsxrs", "net/rsxres.mac", "mac"))


GCC_C_EXTS = {".C"}
GCC_CXX_EXTS = {".CPP", ".CC", ".CXX"}


# A Rust crate is a source that names its Cargo.toml (doc/rust11-toolchain-design.md section 5.3).  The object stem is the node's
# "rust": {"name": ...} (the dict that follows the source), else the crate directory's name; rsxrustc.py builds it.
RUST_MANIFEST = "CARGO.TOML"
RUST_STEMS: Dict[str, str] = {}       # source -> object stem, filled from the model by emit_makefile
RUST_RT_DIR = "rust"                  # under the GCC runtime directory: the core subset's rmeta pair and its C
RUST_CORE_OBJ = "RSTCORE.OBJ"         # the core subset's C (panic lang items), linked once per task that has a crate

# The platform tiers mkcross builds beside core for a rust target.  Each is a
# lib crate under rust/ with a build.sh that emits an rmeta (into RUST_RT_DIR)
# and a C export (into a per-tier csources subdir).  "deps": the other tiers the
# tier consumes (the closure is built transitively); "obj": the object the
# tier's C export links as beside RUST_CORE_OBJ - None when the tier has no
# generated code (rsx11m-sys is extern declarations only; its SYSLIB thunks
# resolve from gcc.olb at link time, so its C export is preamble-only and there
# is nothing to compile or link).  An app's rust node declares the tiers it
# consumes with "rust": {"deps": [...]}; mkcross builds their transitive
# closure, passes each tier's --extern, and links each tier's object.
RUST_TIERS = {
    "rsx11m-rt":  {"deps": (),              "obj": "RSXRT.OBJ"},
    "rsx11m-sys": {"deps": (),              "obj": None},
    "rsx11m-tty": {"deps": ("rsx11m-sys",), "obj": "RSXTTY.OBJ"},
}


def rust_tier_closure(deps) -> List[str]:
    """The transitive closure of platform tiers: the given deps plus everything
    they (transitively) consume, in RUST_TIERS declaration order (deterministic)."""
    seen = set()
    stack = list(deps)
    while stack:
        t = str(stack.pop())
        if t in seen or t not in RUST_TIERS:
            continue
        seen.add(t)
        stack.extend(RUST_TIERS[t]["deps"])
    return [t for t in RUST_TIERS if t in seen]


def rust_tier_extern(tier: str) -> str:
    """The --extern crate name for a tier directory (rsx11m-rt -> rsx11m_rt)."""
    return tier.replace("-", "_")


def target_rust_deps(target: dict) -> List[str]:
    """The platform tiers a target's rust node(s) declare (union, declaration
    order).  Empty for a target with no rust source or no "deps"."""
    deps: List[str] = []
    for source, cfg in parse_sources(target.get("sources")):
        if is_rust_source(source):
            node = cfg.get("rust") if isinstance(cfg.get("rust"), dict) else {}
            for d in (node.get("deps") or []):
                if str(d) not in deps:
                    deps.append(str(d))
    return deps


def target_rust_tier_objs(target: dict) -> List[str]:
    """The link objects for the platform tiers in a target's rust closure that
    have generated code (a tier whose obj is None - rsx11m-sys - contributes
    none), in RUST_TIERS order."""
    objs: List[str] = []
    for t in rust_tier_closure(target_rust_deps(target)):
        o = RUST_TIERS[t]["obj"]
        if o:
            objs.append(o)
    return objs


def is_rust_source(source: str) -> bool:
    return os.path.basename(str(source).replace("\\", "/")).upper() == RUST_MANIFEST


def target_has_rust(target: dict) -> bool:
    return bool(GCC_DIR) and any(is_rust_source(src) for src, _ in parse_sources(target.get("sources")))


def no_cross(source: str) -> bool:
    if is_rust_source(source):
        return not GCC_DIR
    ext = os.path.splitext(str(source))[1].upper()
    if ext in GCC_C_EXTS | GCC_CXX_EXTS and GCC_DIR:
        return False
    return ext in NO_CROSS_EXTS


def _source_exts(target: dict) -> List[str]:
    return [os.path.splitext(str(src))[1].upper() for src, _ in parse_sources(target.get("sources"))]


def target_has_c(target: dict) -> bool:
    """A target with a C or C++ source (both link START.OBJ and GCC.OLB)."""
    return bool(GCC_DIR) and (any(e in GCC_C_EXTS | GCC_CXX_EXTS for e in _source_exts(target)) or target_has_rust(target))


def target_has_cxx(target: dict) -> bool:
    return bool(GCC_DIR) and any(e in GCC_CXX_EXTS for e in _source_exts(target))


def target_dec(target: dict) -> bool:
    """A C target that runs on DEC C's run-time library: "gcc": {"dec": true}.

    Its sources see rsxlib/dec/include, main becomes G$MAIN (rsxcc --dec-main), DECMAIN.OBJ replaces START.OBJ
    and the model's tkb.libs name CEISRSX (and whatever else DEC C needs, e.g. LB:[1,1]CEISRSX.OLB/LB:$PFCXF
    for FCS files)."""
    return bool(GCC_DIR) and bool((target.get("gcc") or {}).get("dec")) and target_has_c(target)


# C++ exceptions are the default for a C++ target (the compiler is the SJLJ one; doc/RSXTL-design.md): "gcc": {"exceptions": false} turns them off.
# The target's sources are compiled -fexceptions -fno-rtti, and the task links the throwing new (NEWTHROW), the C++ exception runtime of rsxlib/eh as objects
# before GCC.OLB, and RSXEH.OLB (the frame chain and SEH) in front of it.  Object name, source under rsxlib/eh (or cxx), kind.
EH_OBJECTS = (("NEWTHROW", "cxx/newthrow.cpp"), ("CXXEH", "eh/cxxeh.cpp"), ("UNWIND", "eh/unwind.c"), ("XFRAME", "eh/frame.c"),
              ("XLSDA", "eh/lsda.c"))
EH_LIB_MAC = ("rsxjmp", "rsxsst", "rsxinit", "rsxfatal")            # RSXEH.OLB: the macro modules ...
EH_LIB_C = (("eframe", "frame"), ("eseh", "seh"), ("esehx", "sehx"), ("elsda", "lsda"), ("ersxia", "rsxia"))     # ... and the C ones (object name, source)
EH_CFLAGS = "--cflag=-fexceptions --cflag=-fno-rtti"


def target_exceptions(target: dict) -> bool:
    """A C++ target is built with exceptions unless "gcc": {"exceptions": false}."""
    want = (target.get("gcc") or {}).get("exceptions")
    if want is None:
        return target_has_cxx(target)
    if want and not target_has_cxx(target):
        raise ValueError("target %s: gcc.exceptions needs a C++ source" % target.get("name"))
    return bool(want)


def gcc_switches(target: dict) -> str:
    """The rsxcc.py switches a target asks for: "gcc": {"opt": "O1", "cflags": ["-fno-defer-pop"]}."""
    spec = target.get("gcc") or {}
    out = []
    if spec.get("dec"):
        out += ["--dec-main", "--cflag=-std=gnu99", "--cflag=-fpermissive", "--cflag=-w"]
    if spec.get("opt"):
        out.append("-" + str(spec["opt"]).lstrip("-"))
    if target_exceptions(target):
        out += EH_CFLAGS.split()
    for flag in spec.get("cflags") or []:
        out.append("--cflag=%s" % shlex.quote(str(flag)))   # = form: a value that starts with "-" is not an argparse argument
    return " ".join(out)


# What operator new stands on: one heap backend (tools/rsxlib/cxx/heap_*.cpp, doc/RSXTL-user-guide.md), chosen per target with
# "gcc": {"heap": "bqt" | "decc" | "static" | "vmm"}; bqt is the default and lives in GCC.OLB, the others are objects linked before it.
HEAP_BACKENDS = ("bqt", "decc", "static", "vmm")
HEAP_OBJECTS = {"decc": "HEAPDECC", "static": "HEAPSTAT", "vmm": "HEAPVMM"}      # the default-heap binding objects (nine characters at most)
HEAP_DEFINES = {"decc": "RSX_HEAP_DECC", "static": "RSX_HEAP_STATIC", "vmm": "RSX_HEAP_VMM"}     # heapuse.cpp's switch
# bqt: BQTLIB's memory routines, and the two VMLIB modules they use, which link11 only finds in a small library of their own
# (VMDM.OLB, extracted from the model's VMLIB.OLB).  Searched after GCC.OLB.
CXX_HEAP_LIBS = ["LB:[1,1]BQTLIB/LB", "VMDM.OLB/LB"]
# decc: DEC C's malloc needs VEXTA (the table of language contexts at the end of the image), C$MLLD (its descriptor) and C$INIT.
DECC_HEAP_LIBS = ["LB:[1,1]CEISRSX.OLB/LB:VEXTA:C$MLLD:C$INIT", "LB:[1,1]CEISRSX.OLB/LB"]


def target_heap(target: dict) -> str:
    """The default heap backend of a C++ target (plain new/delete): "gcc": {"heap": "bqt"} (default), "decc", "static" or "vmm"."""
    heap = str((target.get("gcc") or {}).get("heap") or "bqt").lower()
    if heap not in HEAP_BACKENDS:
        raise ValueError("target %s: gcc.heap %r is not one of %s" % (target.get("name"), heap, ", ".join(HEAP_BACKENDS)))
    return heap


def target_heaps(target: dict) -> List[str]:
    """Every backend the target links: its default and the ones it names at the call, new (rsx::decc) T: "gcc": {"heaps": ["static"]}.
    decc and bqt cannot be in one task: both grow the task region from the end of the image, so their blocks would overlap."""
    spec = target.get("gcc") or {}
    out = [target_heap(target)]
    for h in spec.get("heaps") or []:
        h = str(h).lower()
        if h not in HEAP_BACKENDS:
            raise ValueError("target %s: gcc.heaps %r is not one of %s" % (target.get("name"), h, ", ".join(HEAP_BACKENDS)))
        if h not in out:
            out.append(h)
    if "bqt" in out and "decc" in out:
        raise ValueError("target %s: the bqt and decc heaps cannot be used in one task (both extend the task region from the end of the image)"
                         % target.get("name"))
    return out


def gcc_runtime(build_dir: str) -> List[str]:
    """The host-built pieces every C task links: startup, and GCC.OLB (SYSLIB adapters + C library)."""
    return ["%s/%s/START.OBJ" % (build_dir, GCC_RT_DIR), "%s/%s/GCC.OLB" % (build_dir, GCC_RT_DIR)]


def gcc_runtime_for(target: dict, build_dir: str) -> List[str]:
    """What a C target links besides its objects: START.OBJ, or DECMAIN.OBJ on DEC C's run-time, and GCC.OLB."""
    res = _gcc_runtime_for(target, build_dir)
    if target_has_rust(target):
        rt_dir = "%s/%s" % (build_dir, GCC_RT_DIR)
        at = res.index(gcc_runtime(build_dir)[1])
        res.insert(at, "%s/%s" % (rt_dir, RUST_CORE_OBJ))
        # the platform tiers the app's rust closure consumes (runtime + services;
        # rsx11m-sys has no code), each beside the core C and before GCC.OLB
        for o in target_rust_tier_objs(target):
            at += 1
            res.insert(at, "%s/%s" % (rt_dir, o))
    return res


def _gcc_runtime_for(target: dict, build_dir: str) -> List[str]:
    start, olb = gcc_runtime(build_dir)
    if target_dec(target):
        start = "%s/%s/DECMAIN.OBJ" % (build_dir, GCC_RT_DIR)
    if target_has_cxx(target):
        heap = target_heap(target)
        out = [start]
        if heap != "bqt":
            out.append("%s/%s/%s.OBJ" % (build_dir, GCC_RT_DIR, HEAP_OBJECTS[heap]))
        if target_exceptions(target):
            out += ["%s/%s/%s.OBJ" % (build_dir, GCC_RT_DIR, n) for n, _ in EH_OBJECTS]
            out.append("%s/%s/RSXEH.OLB" % (build_dir, GCC_RT_DIR))
        out.append(olb)
        if "bqt" in target_heaps(target):
            out.append("%s/%s/VMDM.OLB" % (build_dir, GCC_RT_DIR))
        return out
    return [start, olb]


def skip_rule(w, output: str, what: str) -> None:
    """A rule that stands in for something this host cannot build."""
    w("%s:" % output)
    w("\t@echo 'mkcross: skipped %s: no cross toolchain'" % what.replace("'", ""))
    w("\t@true")
    w("")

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
    # NAME.OLB/LB:MOD1:MOD2 (library with modules to take) is a file name and switches
    plain = re.fullmatch(r"([^:\]\[/]*\.\w+)/[A-Z]{1,4}(?::[\w$]+)*", spec)
    if plain:
        spec = plain.group(1)
    is_rsx_path = ":" in spec or "]" in spec
    if is_rsx_path:
        last = max(spec.rfind(":"), spec.rfind("]"))
        name = spec[last + 1:]
    else:
        parts = spec.replace("\\", "/").split("/")
        # NAME.OLB/LB: a trailing upper-case switch after a file name is not the name
        while (len(parts) > 1 and re.fullmatch(r"[A-Z]{1,4}(?:=.*)?", parts[-1])
               and "." in parts[-2]):
            parts.pop()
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
    if is_rust_source(source):
        stem = RUST_STEMS.get(source) or os.path.basename(os.path.dirname(os.path.abspath(source)))
        return "%s.OBJ" % re.sub(r"[^A-Z0-9$]", "", stem.upper())[:9]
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


def require_make_path(value: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_./+@=-]+", value):
        raise ValueError("path contains characters unsupported by the cross makefile: %r" % value)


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
                 search_roots: List[str], source_roots: Sequence[str] = ()):
        self.workspace_root = workspace_root
        self.maps = maps
        self.search_roots = search_roots
        self.source_roots = source_roots
        # One flat directory holding every library, symbol table and
        # resident-library file a link reads.  When set, it is the only
        # place link inputs are looked up and it is LB for every link.
        self.lib_dir: Optional[str] = None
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

    def resolve_flat(self, spec: RsxSpec, ext: str) -> Optional[str]:
        """Find a link input in the flat library directory.

        The order is link11's: LB/NAME, then LB/<uic>/NAME for a spec that
        names a UIC.  A name that is ambiguous -- the same file name under
        different UICs, like RSXVEC.STB -- is kept in UIC subdirectories
        (olb/003054/RSXVEC.STB, olb/005054/RSXVEC.STB) and left out of the
        flat directory, because a flat copy would win for every UIC."""
        if not self.lib_dir or not spec.name:
            return None
        ext = spec.ext or ext
        uic = uic_dir_key(spec)
        directories = [self.lib_dir] + ([os.path.join(self.lib_dir, uic)] if uic else [])
        for directory in directories:
            for name in (spec.name, spec.name.lower()):
                for suffix in (ext, ext.lower()):
                    candidate = os.path.join(directory, name + suffix)
                    if os.path.isfile(candidate):
                        return self._real_path(candidate)
        return None

    def resolve_link_input(self, spec: RsxSpec, ext: str) -> Optional[str]:
        if self.lib_dir:
            logical = (spec.device or "").rstrip(":").upper()
            if not logical or logical in ("LB", "SY") or (
                    logical not in self.maps and not os.environ.get(logical)):
                return self.resolve_flat(spec, ext)
            # a project logical (CRYPTO$LIB:CRYPTO) names a directory, not the system
        before = len(self.misses)
        resolved = self.resolve(spec, exts=[ext])
        if resolved is None:
            for root in filter(None, os.environ.get("OLBPATH", "").split(os.pathsep)):
                root = os.path.abspath(os.path.join(self.workspace_root or os.getcwd(), root))
                resolved = Resolver(None, {}, [root]).resolve(spec, exts=[ext])
                if resolved is not None:
                    break
        if resolved is not None:
            del self.misses[before:]
        return resolved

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
        if path is None:
            path = self.resolve_source_root(spec, exts)
        if path is not None:
            del self.misses[before:]
        return path

    def resolve_source_root(self, spec: RsxSpec, exts: Sequence[str]) -> Optional[str]:
        if spec.device not in (None, "LB:") or uic_dir_key(spec) != "011010":
            return None
        for root in self.source_roots:
            uic = uic_dir_key(spec)
            for directory in ([os.path.join(root, uic), root] if uic else [root]):
                for name in (spec.name, spec.name.lower()):
                    for ext in ([spec.ext] if spec.ext else exts):
                        for suffix in (ext, ext.lower()):
                            candidate = os.path.join(directory, name + suffix)
                            if os.path.isfile(candidate):
                                return self._real_path(candidate)
        return None


# ---------------------------------------------------------------------
# makefile
# ---------------------------------------------------------------------


def make_target_name(target: dict) -> str:
    return rsx_basename(str(target.get("name") or ""))


LIBRARY_RE = re.compile(r"(?im)^\s*\.LIBRARY\s+(.*)$")
LIBSPEC_RE = re.compile(r"/([^/]+)/")

# .INCLUDE /file/ and .INCLUDE "file" name the file the same way
INCLUDE_SPEC_RE = re.compile(r'/([^/]+)/|"([^"]+)"')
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
            for slash, quoted in INCLUDE_SPEC_RE.findall(match.group(1)):
                spec = slash or quoted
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


class NameIndex(dict):
    """The name index, remembering the root it was built from."""
    root: Optional[str] = None


def _drop_ignored(root: Optional[str], paths: List[str]) -> List[str]:
    """The paths git does not ignore; all of them if git cannot say."""
    if not root or not paths or not os.path.isdir(os.path.join(root, ".git")):
        return paths
    try:
        done = subprocess.run(["git", "-C", root, "check-ignore", "-z", "--stdin"],
                              input="\0".join(paths) + "\0", capture_output=True,
                              text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return paths
    if done.returncode not in (0, 1):
        return paths
    ignored = set(done.stdout.split("\0"))
    return [p for p in paths if p not in ignored]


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
    index: Dict[str, List[str]] = NameIndex()
    index.root = root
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
        if len(dirs) > 1:
            # a git-ignored copy (generated/, scratch) does not make the
            # name ambiguous; the tracked or untracked-but-wanted one wins
            names = {d: os.path.join(d, name + ext) for d in dirs}
            keep = set(_drop_ignored(getattr(index, "root", None), list(names.values())))
            dirs = {d for d, path in names.items() if path in keep} or dirs
        if len(dirs) == 1:
            return Resolver._real_path(
                os.path.join(dirs.pop(), name + ext))
    return None



# ---------------------------------------------------------------------
# TKB steps: link11 --tkb
#
# The same command file src/core/tkb.ts writes for the RSX-11M build is
# written here and handed to link11, the cross task builder (--tkb reads
# the TKB command file grammar: outputs=inputs, "/", options, "//").
# ---------------------------------------------------------------------


def _tkb_library_input(value: str) -> str:
    upper = value.upper()
    if "/" in upper:
        return upper
    if any(c in upper for c in ".:[]"):
        return upper + "/LB"
    return upper + ".OLB/LB"


def target_tkb(target: dict, config: str) -> dict:
    tkb = dict(target.get("tkb") or {})
    config_tkb = ((target.get("configs") or {}).get(config) or {}).get("tkb") or {}
    for key, value in config_tkb.items():
        if key in ("taskSwitches", "mapSwitches", "stbSwitches", "asg", "preLibs", "libs", "options"):
            tkb[key] = (tkb.get(key) or []) + (value or [])
        else:
            tkb[key] = value
    return tkb


def tkb_command_text(target: dict, config: str = "") -> str:
    """The TKB command file for a target and its selected configuration."""
    tkb = target_tkb(target, config)
    base = rsx_basename(str(target.get("output") or target.get("name") or "")).upper()
    task_switches = list(tkb.get("taskSwitches") or [])
    if tkb.get("idSpace"):
        # separate I and D space (link11 reads /ID); DEC C's run-time library is one flat space
        if target_dec(target):
            raise ValueError("target %s: idSpace cannot be combined with the DEC C run-time (gcc.dec)" % target.get("name"))
        if not any(str(sw).upper() == "ID" for sw in task_switches):
            task_switches.append("ID")
    sw = "/" + "/".join(task_switches).upper() if task_switches else ""
    map_switches = tkb.get("mapSwitches") or []
    msw = "/" + "/".join(map_switches) if map_switches else "/-SP"
    stb = ""
    if "stbSwitches" in tkb:
        st = tkb.get("stbSwitches") or []
        stb = ",%s.STB%s" % (base, "/" + "/".join(st).upper() if st else "")
    lines: List[str] = []
    overlay = tkb.get("overlay")
    if overlay and tkb.get("libs"):
        raise ValueError("target %s: overlay and tkb.libs are mutually exclusive" % target.get("name"))
    head = "%s.TSK%s,%s.MAP%s%s=" % (base, sw, base, msw, stb)
    if overlay:
        lines.append(head + rsx_basename(str(overlay)).upper() + "/MP")
    else:
        pre = [_tkb_library_input(e) for e in (tkb.get("preLibs") or []) if str(e).strip()]
        objs = [to_object_name(src) for src, _ in parse_sources(target.get("sources"))]
        olbs = [_tkb_library_input(l["output"]) for l in (target.get("libraries") or [])
                if isinstance(l, dict) and (l.get("type") or "").lower() == "olb" and l.get("output")]
        libs = [_tkb_library_input(l) for l in (tkb.get("libs") or []) if str(l).strip()]
        if target_has_c(target):
            if target_dec(target):
                objs = objs + ["DECMAIN.OBJ"]
            else:
                pre = ["START.OBJ"] + pre
            if target_has_rust(target):
                objs = objs + [RUST_CORE_OBJ] + target_rust_tier_objs(target)    # core subset C + platform tiers, before GCC.OLB
            if target_has_cxx(target) and target_heap(target) != "bqt":
                objs = objs + [HEAP_OBJECTS[target_heap(target)] + ".OBJ"]      # the backend object comes before GCC.OLB's heapbqt
            if target_exceptions(target):
                objs = objs + [n + ".OBJ" for n, _ in EH_OBJECTS]               # the throwing new replaces newfail's out_of_memory
                olbs = olbs + ["RSXEH.OLB/LB"]
            olbs = olbs + ["GCC.OLB/LB"]
            if target_has_cxx(target):
                heaps = target_heaps(target)
                if "bqt" in heaps:
                    olbs = olbs + CXX_HEAP_LIBS   # BQTLIB's ALLOC; INIDM and EXTSK come from VMDM.OLB
                if "decc" in heaps:
                    olbs = olbs + DECC_HEAP_LIBS
        inputs = dedupe(pre + objs + olbs + libs)
        cur = head
        for i, item in enumerate(inputs):
            part = item + ("" if i == len(inputs) - 1 else ",")
            if len(cur) + len(part) > 78:
                if not cur.endswith("=") and not cur.endswith(","):
                    cur += ","
                lines.append(cur)
                cur = part
            else:
                cur += part
        lines.append(cur)
    if tkb.get("task") or tkb.get("asg") or tkb.get("units") or tkb.get("uic") or tkb.get("options"):
        if not overlay:
            lines.append("/")
        if tkb.get("task"):
            t = str(tkb["task"]).upper()
            if not t.startswith("...") and len(t) <= 3:
                t = "..." + t
            lines.append("TASK=" + t)
        for a in tkb.get("asg") or []:
            lines.append("ASG=" + str(a).upper())
        if tkb.get("uic"):
            lines.append("UIC=" + str(tkb["uic"]).upper())
        if tkb.get("units"):
            lines.append("UNITS=%s" % tkb["units"])
        for o in tkb.get("options") or []:
            lines.append(str(o).upper())
    lines.append("//")
    return "\n".join(lines) + "\n"


LIBRARY_OPTIONS = ("RESSUP", "SUPLIB", "LIBR", "RESLIB", "COMMON", "RESCOM")


STRICT = False
_WARNED: set = set()


def _option_library(option: str) -> Tuple[str, str]:
    """The (device, name) a TKB library option names, or ("", "").

    RESSUP=CRYPTO$LIB:CRPSSH/SV:0 names CRPSSH through the logical
    CRYPTO$LIB; RESSUP=CRPTLS/SV:0 names it bare; SUPLIB=FCSFSL:SV has no
    slash, so its second field is an access, not a name."""
    key, sep, value = option.partition("=")
    if not sep or key.strip().upper() not in LIBRARY_OPTIONS:
        return "", ""
    head = value.strip().upper().split("/", 1)[0]
    # a [group,member] or [name] directory is part of the device spec, not the name
    head = re.sub(r"\[[^\]]*\]", "", head)
    parts = head.split(":")
    if len(parts) >= 2 and "/" not in value and parts[1] in ("RO", "RW", "SV"):
        return "", parts[0]
    if len(parts) >= 2 and parts[1]:
        return parts[0], parts[1]
    return "", parts[0]


def dedupe_pairs(pairs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for pair in pairs:
        if pair not in out:
            out.append(pair)
    return out


def command_file_stb(path: str) -> str:
    """The symbol file a hand-written TKB command file names (its third
    output), as NAME without type; "" when it names none."""
    try:
        with open(path, encoding="latin-1") as handle:
            text = handle.read()
    except OSError:
        return ""
    head = text.split("=", 1)[0].replace("\n", "").replace("\r", "")
    outs = head.split(",")
    if len(outs) < 3:
        return ""
    name = outs[2].split("/", 1)[0].strip()
    name = re.split(r"[\]:]", name)[-1]
    return name.split(".", 1)[0].upper()


def emit_task_links(w, targets: List[dict], resolver: "Resolver", build_dir: str,
                    libraries: Sequence[str] = (), config: str = "",
                    skipped: Optional[set] = None) -> List[str]:
    """Rules that write each task's TKB command file and run link11 on it.
    Returns the .TSK outputs."""
    outputs: List[str] = []
    base_env: Dict[str, str] = {}
    for key, value in resolver.maps.items():
        if not re.fullmatch(r"[A-Za-z0-9$._]+", key):
            raise ValueError("invalid RSX logical name %r" % key)
        require_make_path(os.path.abspath(value))
        base_env[key] = os.path.abspath(value)
    if resolver.lib_dir:
        require_make_path(os.path.abspath(resolver.lib_dir))
        base_env["LB"] = os.path.abspath(resolver.lib_dir)
    # the tasks this run builds, by the name another task's TKB options use
    producers: Dict[str, str] = {}
    for other in targets:
        if other.get("tkb") is not None and (other.get("type") or "task").lower() in ("task", "common"):
            other_base = rsx_basename(str(other.get("output") or other.get("name") or "")).upper()
            producers[other_base] = "%s/%s" % (build_dir, make_target_name(other))
    by_target_name = {str(t.get("name") or "").lower(): t for t in targets}
    # Who writes the symbol file a consumer links against.  Usually the task
    # of the same name; a command file can send it elsewhere (X11RESV.TKB
    # writes X11RES.STB, the vector table clients link, and X11RES.TKB
    # writes X11RESL.STB).
    stb_producers: Dict[str, str] = {}
    for other in targets:
        other_tkb = other.get("tkb") or {}
        if other_tkb.get("commandFile") and (other.get("type") or "task").lower() in ("task", "common"):
            cf_path = resolve_project_path(resolver, str(other_tkb["commandFile"]))
            stb_name = command_file_stb(cf_path) if cf_path else ""
            if stb_name:
                stb_producers[stb_name] = "%s/%s" % (build_dir, make_target_name(other))
    uics_by_input: Dict[str, Dict[str, str]] = {}
    for target in targets:
        if target.get("tkb") is None or (target.get("type") or "task").lower() not in ("task", "common"):
            continue
        name = make_target_name(target)
        base = rsx_basename(str(target.get("output") or target.get("name") or "")).upper()
        objdir = "%s/%s" % (build_dir, name)
        tkbfile = "%s/%s.TKB" % (objdir, base)
        tsk = "%s/%s.TSK" % (objdir, base)
        objs = ["%s/%s" % (objdir, to_object_name(src)) for src, _ in parse_sources(target.get("sources"))]
        if skipped is not None and any(o in skipped for o in objs):
            skipped.add(tsk)
            w("# task %s: skipped" % name)
            skip_rule(w, tsk, name)
            outputs.append(tsk)
            continue
        tkb = target_tkb(target, config)
        references = (tkb.get("libs") or []) + (tkb.get("preLibs") or [])
        references += [str(l["output"]) for l in (target.get("libraries") or [])
                       if isinstance(l, dict) and (l.get("type") or "").lower() == "olb" and l.get("output")]
        stems = {rsx_basename(str(value)) for value in references}
        command_file = tkb.get("commandFile")
        odl = tkb.get("overlay")
        used_libraries = [lib for lib in libraries
                          if command_file or odl or rsx_basename(lib) in stems]
        built_stems = {rsx_basename(lib) for lib in used_libraries}
        for ref in references:
            if rsx_basename(str(ref)) in built_stems:
                continue
            spec = RsxSpec(str(ref))
            ext = ".STB" if re.search(r"(?i)/SS(?:/|$)", str(ref)) else ".OLB"
            resolved = resolver.resolve_link_input(spec, ext)
            if resolved is None:
                raise ValueError("target %s: cannot resolve link input %r" % (name, ref))
            if resolver.lib_dir and uic_dir_key(spec):
                seen = uics_by_input.setdefault(resolved, {})
                seen.setdefault(uic_dir_key(spec), name)
                if len(seen) > 1:
                    sys.stderr.write(
                        "mkcross: warning: %s is named under UICs %s but is one file; "
                        "keep one copy per UIC in %s/<uic>/ and remove the flat one\n"
                        % (os.path.basename(resolved), ", ".join(sorted(seen)), resolver.lib_dir))
            used_libraries.append(resolved)
        if target_has_c(target):
            used_libraries += gcc_runtime_for(target, build_dir)
        used_libraries = dedupe(used_libraries)
        by_name = {}
        for lib in used_libraries:
            key = os.path.basename(lib).upper()
            if key in by_name and by_name[key] != lib:
                raise ValueError("target %s: conflicting link inputs named %s" % (name, key))
            by_name[key] = lib
        extra = []
        command_output = ""
        command_odls: List[str] = []
        if command_file:
            command_path = resolve_project_path(resolver, str(command_file))
            if command_path is None:
                raise ValueError("target %s: cannot resolve TKB command file %r" % (name, command_file))
            extra.append(command_path)
            with open(command_path, encoding="latin-1") as handle:
                command_text = handle.read()
            # the task the command file names is the one it produces
            first = re.match(r"\s*(?:[^\s,=/\[]*[:\]])?([A-Za-z0-9$_]+)", command_text)
            if first and first.group(1).upper() != base:
                command_output = first.group(1).upper()
            # overlay descriptions it names, found beside it or in the model
            for odl_name in sorted(set(re.findall(r"(?i)@?([A-Za-z0-9$_]+)\.ODL", command_text))):
                for cand in (odl_name.lower() + ".odl", odl_name.upper() + ".ODL"):
                    found = os.path.join(os.path.dirname(command_path), cand)
                    if os.path.isfile(found):
                        command_odls.append(found)
                        extra.append(found)
                        break
        if odl:
            odl_path = resolve_project_path(resolver, str(odl))
            if odl_path is None:
                # a bare name (X11POCV) names an .ODL listed with the target's files
                for listed in (target.get("includeFiles") or []) + (target.get("additionalFiles") or []):
                    if os.path.basename(str(listed)).lower() == str(odl).lower() + ".odl":
                        odl_path = resolve_project_path(resolver, str(listed))
                        break
            if odl_path is None:
                raise ValueError("target %s: cannot resolve overlay %r" % (name, odl))
            extra.append(odl_path)
        # A resident library, supervisor library or common this run builds
        # is a prerequisite.  Named without a device, link11 looks beside
        # the task, so its .TSK and .STB are linked in; named through a
        # logical, the logical is set to the producer's directory.
        env = dict(base_env)
        dep_links: List[Tuple[str, str]] = []
        if (odl or command_file) and "SY" not in env:
            # an overlay description or command file names its modules as
            # SY:NAME.  They are the task's own objects, staged in its build
            # directory, and the members of the model's libraries, which
            # are built in theirs.  link11 reads a logical as a PATH-style list.
            sy = ["$(CURDIR)/" + objdir]
            # the objects of the tasks this one depends on (RTSETC.OBJ of
            # RSXTERM is an overlay segment of RSXVT)
            for dep_name in target.get("dependsOn") or []:
                dep = by_target_name.get(str(dep_name).lower())
                if (dep is not None and dep is not target and dep.get("tkb") is not None
                        and (dep.get("type") or "task").lower() in ("task", "common")):
                    dep_dir = "%s/%s" % (build_dir, make_target_name(dep))
                    sy.append("$(CURDIR)/" + dep_dir)
                    dep_objs = ["%s/%s" % (dep_dir, to_object_name(src))
                                for src, _ in parse_sources(dep.get("sources"))]
                    extra.extend(dep_objs)
                    dep_links.extend((o, "%s/%s" % (objdir, os.path.basename(o))) for o in dep_objs)
            for lib in used_libraries:
                lib_dir = os.path.dirname(lib)
                lib_dir = lib_dir if os.path.isabs(lib_dir) else "$(CURDIR)/" + lib_dir
                if lib.startswith(build_dir + "/") and lib_dir not in sy:
                    sy.append(lib_dir)
            env["SY"] = ":".join(sy)
        produced: List[str] = []
        produced_links: List[Tuple[str, str]] = []
        options = list(tkb.get("options") or [])
        if command_file:
            # the library options a hand-written command file carries
            with open(command_path, encoding="latin-1") as handle:
                options += [ln.strip() for ln in handle.read().splitlines()
                            if _option_library(ln.strip())[1]]
        for option in options:
            device, ref_name = _option_library(str(option))
            producer = producers.get(ref_name) if ref_name else None
            if producer is None or producer == objdir:
                continue
            produced.append("%s/%s.TSK" % (producer, ref_name))
            if device and device not in ("LB", "SY"):
                if device not in env:
                    env[device] = "$(CURDIR)/" + producer
            else:
                for ext in (".TSK", ".STB"):
                    where = producer
                    if ext == ".STB" and ref_name in stb_producers:
                        where = stb_producers[ref_name]
                        if where != objdir:
                            produced.append("%s/%s.TSK" % (where, os.path.basename(where).upper()))
                    produced_links.append(("$(CURDIR)/%s/%s%s" % (where, ref_name, ext),
                                           "%s/%s%s" % (objdir, ref_name, ext)))
        env_text = " ".join("'%s'=%s" % (k.replace("$", "$$"), v) for k, v in sorted(env.items()))
        if skipped is not None and any(n in skipped for n in used_libraries + produced):
            skipped.add(tsk)
            w("# task %s: skipped" % name)
            skip_rule(w, tsk, name)
            outputs.append(tsk)
            continue
        try:
            text = tkb_command_text(target, config)
        except ValueError as exc:
            if STRICT:
                raise
            # an invalid TKB description costs this task, not the whole build
            if str(exc) not in _WARNED:
                _WARNED.add(str(exc))
                print("mkcross: skipped task %s: %s" % (name, exc), file=sys.stderr)
            if skipped is not None:
                skipped.add(tsk)
            w("# task %s: skipped (%s)" % (name, str(exc).replace("\n", " ")))
            skip_rule(w, tsk, name)
            outputs.append(tsk)
            continue
        w("# task %s: link with link11" % name)
        for value in [name, base, tsk] + objs + used_libraries + extra + produced:
            require_make_path(value)
        w("%s: %s $(firstword $(MAKEFILE_LIST))" % (tsk, " ".join(dedupe(objs + used_libraries + produced + extra))))
        w("\t@mkdir -p %s" % objdir)
        # the object libraries the model builds are looked up beside the objects
        for lib in used_libraries:
            source = lib if os.path.isabs(lib) else "$(CURDIR)/" + lib
            w("\t@[ %s/%s -ef %s ] || ln -sf %s %s/%s" %
              (objdir, os.path.basename(lib), lib, source, objdir, os.path.basename(lib)))
        own = {os.path.basename(o) for o in objs}
        for source, link in dedupe_pairs([(src_, dst) for src_, dst in dep_links
                                          if os.path.basename(dst) not in own]):
            w("\t@[ -e %s ] || ln -sf $(CURDIR)/%s %s" % (link, source, link))
        for source, link in dedupe_pairs(produced_links):
            w("\t@[ %s -ef %s ] || ln -sf %s %s" % (link, source, source, link))
        if command_file:
            w("\tcp %s %s" % (command_path, tkbfile))
        else:
            w("\t@printf '%%s\\n' %s > %s" %
              (" ".join(_shell_quote(line) for line in text.splitlines()), tkbfile))
        if odl:
            w("\t@cp -p %s %s/%s" % (odl_path, objdir, rsx_basename(odl_path).upper() + ".ODL"))
        for found in command_odls:
            w("\t@cp -p %s %s/%s" % (found, objdir, rsx_basename(found).upper() + ".ODL"))
        w("\t@rm -f %s" % tsk)
        w("\tcd %s && env %s $(LINK11) --tkb %s.TKB" % (objdir, env_text, base))
        # link11 writes lower-case task, map and symbol file names in TKB mode (RSX names have no case); this makefile and the packages name
        # them in upper case, which a case-sensitive host (Linux) tells apart: give the files their upper-case names
        w("\t@cd %s && for n in %s.TSK %s.MAP %s.STB; do l=$$(printf %%s $$n | tr A-Z a-z); "
          "if [ \"$$l\" != \"$$n\" ] && ls -1 | grep -qxF $$l; then mv -f $$l $$n; fi; done" % (objdir, base, base, base))
        if command_output:
            w("\t@[ ! -f %s/%s.TSK ] || cp -p %s/%s.TSK %s" % (objdir, command_output, objdir, command_output, tsk))
        w("\t@test -f %s || { echo 'link11 did not produce %s' >&2; exit 1; }" % (tsk, tsk))
        w("")
        outputs.append(tsk)
    return outputs


def _shell_quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''").replace("$", "$$") + "'"


def emit_packages(w, targets: List[dict], resolver: "Resolver", build_dir: str,
                  task_outputs: Sequence[str], library_outputs: Sequence[str],
                  skipped: set, lbr: str, mkpkg: str) -> List[str]:
    """Rules that make an RPM .PKG from each .rpm a bundle target lists.

    The package is a universal library, written by mkpkg.py with lbr.py
    from the same .rpm files MKRPM reads on the target.  Its payload is
    what this makefile builds -- tasks, libraries, symbol tables -- and
    files from the source tree."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        import mkpkg as mkpkg_module
    finally:
        sys.path.pop(0)
    built: Dict[str, str] = {}
    for path in list(task_outputs) + list(library_outputs):
        built.setdefault(os.path.basename(path).upper(), path)
    # the symbol files tasks write: named by a command file, or the task's
    # own name when the model asks for one
    for target in targets:
        tkb = target.get("tkb") or {}
        if (target.get("type") or "task").lower() not in ("task", "common") or not tkb:
            continue
        objdir = "%s/%s" % (build_dir, make_target_name(target))
        if tkb.get("commandFile"):
            cf = resolve_project_path(resolver, str(tkb["commandFile"]))
            stb = command_file_stb(cf) if cf else ""
        elif "stbSwitches" in tkb:
            stb = rsx_basename(str(target.get("output") or target.get("name") or "")).upper()
        else:
            stb = ""
        if stb:
            built.setdefault(stb + ".STB", "%s/%s.STB" % (objdir, stb))
    lbr_py = next((t for t in reversed(shlex.split(lbr)) if t.endswith(".py")), "")
    outputs: List[str] = []
    has_universal = bool(lbr_py) and os.path.isfile(lbr_py) and \
        "def create_universal" in open(lbr_py, encoding="utf-8", errors="replace").read()
    for target in targets:
        for source, _ in parse_sources(target.get("sources")):
            if not source.lower().endswith(".rpm"):
                continue
            if not has_universal:
                sys.stderr.write("mkcross: %s: no package built -- the librarian (%s) "
                                 "cannot write universal libraries\n" % (source, lbr_py or lbr))
                continue
            rpm = resolve_project_path(resolver, source)
            if rpm is None:
                continue
            pkg = mkpkg_module.read_rpm(rpm, "")
            out = "%s/pkg/%s" % (build_dir, pkg.filename)
            names = pkg.inputs()
            if any(built.get(n.upper()) in skipped for n in names):
                w("# package %s: skipped" % pkg.name)
                skip_rule(w, out, pkg.name)
                outputs.append(out)
                continue
            deps = [built[n.upper()] for n in names
                    if n.upper() in built and not n.upper().endswith(".STB")]
            for value in [out, rpm] + deps:
                require_make_path(value)
            cmd = ["python3", "-I", mkpkg, rpm, "-o", out]
            if lbr_py:
                cmd += ["--lbr", lbr_py]
            cmd += ["--file %s=%s" % (n, built[n.upper()]) for n in names if n.upper() in built]
            cmd += ["--search %s" % build_dir, "--search %s" % resolver.workspace_root]
            # files of another project (its package's libraries) sit in the directories its logicals map to
            for mapped in dict.fromkeys(v for _, v in sorted(resolver.maps.items()) if v and os.path.isdir(v)):
                require_make_path(mapped)
                cmd.append("--search %s" % mapped)
            w("# package %s: RPM package from %s" % (pkg.name, os.path.basename(rpm)))
            w("%s: %s %s $(TASKS) $(firstword $(MAKEFILE_LIST))" %
              (out, rpm, " ".join(dedupe(deps))))
            w("\t@mkdir -p %s/pkg" % build_dir)
            w("\t%s" % " ".join(cmd))
            verify = ["python3", "-I", mkpkg, "--verify", out] + (["--lbr", lbr_py] if lbr_py else [])
            w("\t@%s || { rm -f %s; exit 1; }" % (" ".join(verify), out))
            w("")
            outputs.append(out)
    return outputs


def emit_makefile(model: dict, resolver: Resolver, macro11: str,
                  build_dir: str, only: Optional[List[str]] = None,
                  syslib: Sequence[str] = (), lbr: str = "lbr.py",
                  link11: Optional[str] = None, config: str = "",
                  mkpkg: str = "") -> str:
    mkpkg = mkpkg or os.path.join(os.path.dirname(os.path.realpath(__file__)), "mkpkg.py")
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
    w("BP2C ?= python3 %s" % os.path.join(os.path.dirname(os.path.realpath(__file__)), "bp2c.py"))
    if GCC_DIR:
        here = os.path.dirname(os.path.realpath(__file__))
        w("RSXRUST = %s" % os.path.normpath(os.path.join(here, "..", "rust")))
        w("RSXRUSTC ?= python3 %s" % os.path.join(here, "rsxrustc.py"))
        w("RUSTC_RSX ?= rustup run rustic rustc")
        w("RSXCC ?= python3 %s --gcc %s" % (os.path.join(here, "rsxcc.py"), shlex.quote(GCC_DIR)))
        w("MKADAPT ?= python3 %s" % os.path.join(here, "mkadapt.py"))
        w("RSXLIB = %s" % os.path.join(here, "rsxlib"))
        w("RSXADAPT = %s %s %s" % (os.path.join(here, "mkadapt.py"), os.path.join(here, "rsxadapt.json"),
                               os.path.join(here, "rsxdec.json")))
    w("LINT11SRC = %s" % os.path.join(os.path.dirname(os.path.realpath(__file__)), "lint11.py"))
    w("LINT11 ?= python3 $(LINT11SRC)")
    w("LINTREPORT ?= python3 %s" % os.path.join(os.path.dirname(os.path.realpath(__file__)), "lintreport.py"))
    w("LINTIGNORE ?= $(wildcard lint11.ignore)")
    if link11:
        w("LINK11 ?= %s" % link11)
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
    owned_mlbs: Dict[str, List[str]] = {}
    owned_olbs: Dict[str, List[Tuple[str, List[str]]]] = {}
    for target in all_targets:
        owner = make_target_name(target)
        if (target.get("type") or "").lower() == "mlb":
            nested = next((lib for lib in (target.get("libraries") or [])
                           if isinstance(lib, dict) and (lib.get("type") or "").lower() == "mlb"), {})
            stem = rsx_basename(str(target.get("output") or nested.get("output") or target.get("name") or ""))
            srcs = [source for source, _ in parse_sources(target.get("sources"))]
            if stem and srcs:
                built_mlbs[stem] = srcs
                owned_mlbs.setdefault(owner, []).append(stem)
            continue
        if (target.get("type") or "").lower() == "olb":
            output = str(target.get("output") or "").strip()
            srcs = [source for source, _ in parse_sources(target.get("sources"))]
            if output and srcs:
                owned_olbs.setdefault(owner, []).append(
                    (rsx_basename(output), srcs))
        for lib in (target.get("libraries") or []):
            if not isinstance(lib, dict):
                continue
            library_type = (lib.get("type") or "").lower()
            if library_type == "olb":
                output = str(lib.get("output") or "").strip()
                srcs = [source for source, _ in parse_sources(lib.get("sources"))]
                if output and srcs:
                    owned_olbs.setdefault(owner, []).append(
                        (rsx_basename(output), srcs))
                continue
            if library_type != "mlb":
                continue
            output = str(lib.get("output") or "").strip()
            if not output:
                continue
            stem = output.rsplit(".", 1)[0].upper()
            srcs = [str(s).strip() for s in (lib.get("sources") or [])
                    if str(s).strip()]
            if srcs:
                built_mlbs[stem] = srcs
                owned_mlbs.setdefault(owner, []).append(stem)

    units: List[Tuple[str, str, List[str], List[str], List[str]]] = []
    unit_variant: Dict[Tuple[str, str], int] = {}
    unit_rust: Dict[Tuple[str, str], dict] = {}
    RUST_STEMS.clear()

    def bp2_variant(target: dict, cfg: dict) -> int:
        """the /VARIANT:n a BP2 source is compiled with: its own flag, else the target's"""
        flags = list(cfg.get("flags") or []) + [(target.get("toolchainFlags") or {}).get("BP2", "")]
        for flag in flags:
            m = re.match(r"VARIANT:(\d+)$", str(flag).strip(), re.I)
            if m:
                return int(m.group(1))
        return 0

    for target in targets:
        ttype = (target.get("type") or "task").lower()
        if ttype in ("bundle", "mlb"):
            continue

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
            unit_variant[(name, source)] = bp2_variant(target, cfg)
            if is_rust_source(source):
                node = cfg.get("rust") if isinstance(cfg.get("rust"), dict) else {}
                unit_rust[(name, source)] = node
                if node.get("name"):
                    RUST_STEMS[source] = str(node["name"])
        for library in target.get("libraries") or []:
            if not isinstance(library, dict) or (library.get("type") or "").lower() != "olb":
                continue
            library_includes = dedupe(includes + [
                str(item).strip() for item in (library.get("includeFiles") or [])
                if str(item).strip()
            ])
            for source, cfg in parse_sources(library.get("sources")):
                extra = target_extra + [
                    str(item).strip() for item in (cfg.get("additionalFiles") or [])
                    if str(item).strip()
                ]
                units.append((name, source, extra, library_includes, libraries))
                unit_variant[(name, source)] = bp2_variant(target, cfg) or bp2_variant(library, cfg)

    # Resolve everything up front so a missing file is reported once,
    # with the target that asked for it, rather than at build time.
    resolved_units = []
    skipped_units: List[Tuple[str, str]] = []
    for name, source, extra, includes, libraries in units:
        if no_cross(source):
            skipped_units.append((name, source))
            continue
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

        def add_libraries(wanted):
            for lib in wanted:
                # A library the model builds is a make rule, not a file to
                # find.  Check for it before the resolver so CRYPTO, which
                # exists only once CRYPTOMAC has run, is not reported as a
                # miss.
                stem = RsxSpec(lib).name.upper()
                if stem in built_mlbs:
                    libout = "%s/%s.MLB" % (build_dir, stem.upper())
                    if libout not in libpaths:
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
                if lp not in libpaths:
                    libpaths.append(lp)

        add_libraries(want)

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
                ip = resolver.resolve_in_tree(bare, name_index, exts)
            if ip is None:
                sys.stderr.write("mkcross: target %s: cannot resolve include "
                                 "%r\n" % (name, spec))
                continue
            ip = Resolver._real_path(ip)
            incpaths.append((spec, ip))
            deps.append(ip)
            pending.extend(declared_includes([ip]))

        # The .LIBRARY directives of the includes the sources actually reach
        # (tlsdef.inc names BQTMAC and IPMAC) are as much the unit's as its own.
        add_libraries([lib for lib in declared_libraries([p for _, p in incpaths])
                       if lib not in want])

        resolved_units.append((name, source, src_path, pre, deps, libpaths,
                               incpaths))

    selected_libraries = {stem for target in targets
                          for stem in owned_mlbs.get(make_target_name(target), [])}
    olb_outputs = [
        ("%s/%s/%s.OLB" % (build_dir, make_target_name(target), stem),
         make_target_name(target), sources)
        for target in targets
        for stem, sources in owned_olbs.get(make_target_name(target), [])
    ]
    if not resolved_units and not skipped_units and not selected_libraries and not olb_outputs:
        sys.stderr.write("mkcross: no buildable targets\n")
        return ""

    for lib in syslib_paths:
        require_make_path(lib)
    for name, source, src_path, pre, deps, libpaths, incpaths in resolved_units:
        for value in [name, rsx_basename(source), src_path] + deps + libpaths:
            require_make_path(value)
        for spec, include_path in incpaths:
            require_make_path(stage_name(spec))
            require_make_path(include_path)

    # Each target gets its own subdirectory.  RSX does the same -- every
    # target is a directory on its own remoteRoot -- and it is what makes
    # a shared source safe: base64.mac is compiled by ssh, testhand and
    # sshkeygen, and without per-target directories those three would
    # all write build/BASE64.OBJ and make would see three rules for one
    # target.
    all_objs: List[str] = []
    for name, source, src_path, pre, deps, libpaths, incpaths in resolved_units:
        all_objs.append("%s/%s/%s" % (build_dir, name, to_object_name(source)))
    skipped: set = set()
    for name, source in skipped_units:
        skipped_obj = "%s/%s/%s" % (build_dir, name, to_object_name(source))
        require_make_path(skipped_obj)
        all_objs.append(skipped_obj)
        skipped.add(skipped_obj)

    w("OBJECTS = %s" % " ".join(dedupe(all_objs)))
    w("")
    library_outputs = ["%s/%s.MLB" % (build_dir, stem) for stem in sorted(selected_libraries)]
    task_outputs: List[str] = []
    w("all: %s" % " ".join(dedupe(
        all_objs + library_outputs + [output for output, _, _ in olb_outputs])))
    w("")
    w(".PHONY: all")
    w(".DELETE_ON_ERROR:")
    w("")

    # The libraries the model builds.  -P matters: a source is a set of
    # .MACRO definitions, and .MCALL resolves a name against the module
    # table, never against a module body.  One module named MATH32 would
    # resolve none of the fifteen macros inside it, so the sources have
    # to be split one module per .MACRO the way rsxmac.sml already is.
    used_libraries = {os.path.basename(lib).rsplit(".", 1)[0].upper()
                      for _, _, _, _, _, libs, _ in resolved_units for lib in libs
                      if lib.startswith(build_dir + "/")}
    used_libraries.update(selected_libraries)
    for stem in sorted(used_libraries):
        require_make_path(stem)
        srcs = []
        for s in built_mlbs[stem]:
            sp = resolve_project_path(resolver, s)
            if sp:
                require_make_path(sp)
                srcs.append(sp)
        libout = "%s/%s.MLB" % (build_dir, stem.upper())
        w("# macro library %s, built by the model" % stem)
        w("%s: %s $(firstword $(MAKEFILE_LIST))" % (libout, " ".join(srcs)))
        w("\t@mkdir -p %s" % build_dir)
        w("\t$(LBR) create -P %s %s" % (libout, " ".join(srcs)))
        w("")

    for name, source in skipped_units:
        w("# target %s: source %s is skipped" % (name, source))
        skip_rule(w, "%s/%s/%s" % (build_dir, name, to_object_name(source)), source)

    for libout, owner, sources in olb_outputs:
        objects = dedupe([
            "%s/%s/%s" % (build_dir, owner, to_object_name(source))
            for source in sources
        ])
        for value in [libout, owner] + objects:
            require_make_path(value)
        if any(o in skipped for o in objects):
            skipped.add(libout)
            w("# object library %s, skipped" % os.path.basename(libout))
            skip_rule(w, libout, os.path.basename(libout))
            continue
        w("# object library %s, built by the model" % os.path.basename(libout))
        w("%s: %s $(firstword $(MAKEFILE_LIST))" % (libout, " ".join(objects)))
        w("\t@mkdir -p %s/%s" % (build_dir, owner))
        w("\t$(LBR) create-olb %s %s" % (libout, " ".join(objects)))
        w("")

    # Staged include files, keyed by the path they are staged to.  Two
    # specs can name the same file -- /crypto.inc/ and /CRYPTO.INC/ are
    # both in the tree -- and those still have to become one copy, not
    # two racing ones, so the key is the destination and not the spec.
    if link11:
        while True:   # a task can need another task that is skipped; settle first
            before = len(skipped)
            emit_task_links(lambda _text: None, targets, resolver, build_dir,
                            [o for o, _, _ in olb_outputs], config, skipped)
            if len(skipped) == before:
                break
        task_outputs = emit_task_links(w, targets, resolver, build_dir,
                                       [o for o, _, _ in olb_outputs], config, skipped)
        w("TASKS = %s" % " ".join(task_outputs))
        w("all: $(TASKS)")
        w("")
        package_outputs = emit_packages(w, targets, resolver, build_dir, task_outputs,
                                        library_outputs + [o for o, _, _ in olb_outputs],
                                        skipped, lbr, mkpkg)
        if package_outputs:
            w("PACKAGES = %s" % " ".join(package_outputs))
            w("all: $(PACKAGES)")
            w("")

    emitted_stamps = set()
    include_destinations = {
        ("%s/%s/%s" % (build_dir, name, stage_name(spec))).upper()
        for name, _, _, _, _, _, incpaths in resolved_units
        for spec, _ in incpaths
    }

    lint_jsons: List[str] = []
    for name, source, src_path, pre, deps, libpaths, incpaths in resolved_units:
        base = rsx_basename(source)
        objdir = "%s/%s" % (build_dir, name)
        obj = "%s/%s" % (objdir, to_object_name(source))
        lst = "%s/%s.lst" % (objdir, base)
        stage = "%s/%s" % (objdir, os.path.basename(src_path))
        is_b2s = os.path.splitext(source)[1].upper() == ".B2S"
        if is_b2s:
            stage = "%s/%s.mac" % (objdir, base)
        isolated = stage.upper() in include_destinations and not is_b2s
        if isolated:
            stage = "%s/.source/%s/%s" % (objdir, base, os.path.basename(src_path))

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
            w("# rsx11m-diagnostic-map " + json.dumps({
                "generated": dest,
                "segments": [{"file": ip, "start": 1}]
            }))
            w("# Staged once for every rule that wants it.  Several units of")
            w("# one target share an include, and under -j their cp -p lines")
            w("# used to run at the same time into the same path: cp opens")
            w("# with O_TRUNC, so an assembly that started mid-copy read a")
            w("# prefix of the file.  CRPSSH staged crypto.inc from 17 rules")
            w("# and SHA256 came out 133 listing lines short of DEC's, with")
            w("# the source stopping at line 118 of 251.  The copy is not")
            w("# atomic and cannot be made so; making it happen once is.")
            w("")
            w("%s: %s $(firstword $(MAKEFILE_LIST))" % (stamp, ip))
            w("\t@mkdir -p %s" % objdir)
            w("\tcp -p %s %s" % (ip, dest))
            w("\t@touch %s" % stamp)
            w("")

        w("# target %s: source %s" % (name, source))
        src_ext = os.path.splitext(source)[1].upper()
        if is_rust_source(source):
            crate_dir = os.path.dirname(src_path)
            node = unit_rust.get((name, source)) or {}
            gd = "%s/%s" % (build_dir, GCC_RT_DIR)
            rtd = "%s/%s" % (gd, RUST_RT_DIR)
            # The platform tiers this app consumes (declared in the rust node's
            # "deps") and their transitive closure.  Each tier contributes an
            # --extern; the closure's rmetas all land in rtd, so one
            # -Ldependency there resolves every tier's own deps too (rustc
            # resolves a dependency's deps through the search paths, not
            # --extern - the cguprobe precedent).  The tier rmetas are
            # prerequisites, so the app builds after them.
            tiers = rust_tier_closure(node.get("deps") or [])
            # --rustflag=VALUE (equals form, the cguprobe precedent): the
            # space form breaks argparse when VALUE starts with - or --
            # (it reads the value as a new option), which --extern= and
            # -Ldependency= both do.
            flags = "".join(" --rustflag=%s" % shlex.quote(str(f)) for f in node.get("rustflags") or [])
            tier_prereqs = ""
            for t in tiers:
                ext = rust_tier_extern(t)
                flags += " --rustflag=%s" % shlex.quote("--extern=%s=%s/lib%s.rmeta" % (ext, rtd, ext))
                tier_prereqs += " %s/lib%s.rmeta" % (rtd, ext)
            if tiers:
                flags += " --rustflag=%s" % shlex.quote("-Ldependency=%s" % rtd)
            rsrcs = "$(shell find %s -type f \\( -name '*.rs' -o -name Cargo.toml \\))" % shlex.quote(crate_dir)
            w("%s: %s %s/libcore.rmeta%s %s $(firstword $(MAKEFILE_LIST))" % (obj, src_path, rtd, tier_prereqs, rsrcs))
            w("\t@mkdir -p %s" % objdir)
            w("\t$(RSXRUSTC) %s --emit-obj %s --core-dir %s --name %s --gcc %s --macro11 $(MACRO11) --rustc \"$(RUSTC_RSX)\"%s"
              % (src_path, objdir, rtd, os.path.splitext(os.path.basename(obj))[0], shlex.quote(GCC_DIR), flags))
            w("")
            continue
        if src_ext in GCC_C_EXTS | GCC_CXX_EXTS:
            incs = dedupe([os.path.dirname(os.path.abspath(src_path))] +
                          [os.path.dirname(os.path.abspath(p)) for p in deps if p] +
                          [d for fn, dirs in name_index.items() if fn.endswith((".H", ".HPP")) for d in dirs])
            rt = gcc_runtime(build_dir)[1]
            cxx_inc = "-I $(RSXLIB)/cxx/include " if src_ext in GCC_CXX_EXTS else ""
            tgt = [t for t in targets if str(t.get("name") or "").lower() == str(name).lower()]
            switches = gcc_switches(tgt[0]) if tgt else ""
            # DEC C's own headers come first, as DEC C sources expect them
            dec_inc = "-I $(RSXLIB)/dec/include " if tgt and target_dec(tgt[0]) else ""
            if tgt and target_exceptions(tgt[0]):
                cxx_inc += "-I $(RSXLIB)/eh/include "
            w("%s: %s %s $(firstword $(MAKEFILE_LIST))" % (obj, src_path, rt))
            w("\t@mkdir -p %s" % objdir)
            # the headers the compiler read are dependencies too (gcc -MMD, rsxcc --deps): a changed class layout rebuilds every object that includes it
            w("\t$(RSXCC) %s%s-I %s/%s/adapt -I $(RSXLIB)/include %s%s --deps %s.d -o %s %s" % (
                switches + " " if switches else "", dec_inc, build_dir, GCC_RT_DIR, cxx_inc,
                " ".join("-I %s" % shlex.quote(d) for d in incs), obj, obj, src_path))
            w("-include %s.d" % obj)
            w("")
            continue
        if is_b2s:
            incs = dedupe([os.path.dirname(os.path.abspath(src_path))] +
                          [os.path.dirname(os.path.abspath(p)) for p in deps if p] +
                          [d for fn, dirs in name_index.items() if fn.endswith((".INC", ".B2S"))
                           for d in dirs])
            variant = unit_variant.get((name, source), 0)
            w("%s: %s $(firstword $(MAKEFILE_LIST))" % (obj, " ".join(dedupe([d for d in deps if d] + syslib_paths))))
            w("\t@mkdir -p %s" % objdir)
            w("\t$(BP2C) %s %s --variant %d -o %s" % (
                src_path, " ".join("-I %s" % shlex.quote(d) for d in incs), variant, stage))
            flags = []
            for lib in syslib_paths:
                flags += ["-s", lib]
            w("\t@$(MACRO11) -yus %s -o %s -l %s %s 2>&1 | tee %s.log; "
              "if [ ! -f %s ] || grep -qi '\\*\\*\\*ERROR' %s.log; then rm -f %s; "
              "echo 'macro11 failed on the BP2 output' >&2; exit 1; fi"
              % (" ".join(flags), obj, lst, stage, obj, obj, obj, obj))
            w("")
            continue
        segments = []
        line = 1
        for original in [p for _, p in pre] + [src_path]:
            with open(original, "rb") as fp:
                content = fp.read()
            count = content.count(b"\n")
            segments.append({"file": original, "start": line})
            line += count + (1 if content and not content.endswith(b"\n") else 0)
        w("# rsx11m-diagnostic-map " + json.dumps({
            "generated": stage, "segments": segments
        }))
        w("%s: %s $(firstword $(MAKEFILE_LIST))" % (obj, " ".join(
            dedupe([d for d in deps if d] + stamps + syslib_paths))))
        w("\t@mkdir -p %s" % objdir)
        if isolated:
            w("\t@mkdir -p %s/.source/%s" % (objdir, base))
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
            commands = []
            for original in [p for _, p in pre] + [src_path]:
                commands.append("cat %s || exit $$?; "
                                "if [ -s %s ] && [ \"$$(tail -c 1 %s | wc -l)\" -eq 0 ]; "
                                "then printf '\\n'; fi" % (original, original, original))
            w("\t@{ %s; } > %s" % ("; ".join(commands), stage))
        else:
            w("\tcp %s %s" % (src_path, stage))
        flags = []
        if isolated:
            flags += ["-I", objdir]
        for lib in libpaths:
            flags += ["-m", lib]
        for lib in syslib_paths:
            flags += ["-s", lib]
        w("\t@( $(MACRO11) %s -o %s -l %s %s; echo $$? > %s.status ) 2>&1 | tee %s.log; "
          "status=$$(cat %s.status); rm -f %s.status; "
          "if [ \"$$status\" != 0 ] || grep -qi '\\*\\*\\*ERROR' %s.log || "
          "[ ! -f %s ] || [ ! -f %s ]; then "
          "rm -f %s %s; echo 'macro11 failed or did not produce both outputs' >&2; exit 1; fi"
          % (stage, obj, lst, " ".join(flags), obj, obj, obj, obj, obj, obj, lst, obj, lst))
        for spec, path in pre:
            if spec.passno:
                w("# /PA:%d on %s -- macro11 has no pass-restriction option;"
                  % (spec.passno, spec.raw))
                w("# the file is assembled in both passes.  It emits no code")
                w("# in this model, so only the listing differs.")
        w("")
        if not is_b2s:
            # lint11 over the listing (exact addresses) and the staged source.  The task's link
            # map, when the task has been linked, lets lint11 judge exported symbols.
            lj = "%s/lint/%s.json" % (objdir, base)
            lint_jsons.append(lj)
            w("%s: %s %s $(LINT11SRC)" % (lj, lst, stage))
            w("\t@mkdir -p %s/lint" % objdir)
            w("\t@$(LINT11) %s --source %s --advisory --json --macro-lst %s "
              "$(addprefix --map ,$(firstword $(wildcard %s/*.map %s/*.MAP))) > $@.tmp && mv $@.tmp $@ "
              "|| { rm -f $@.tmp; echo 'lint11 failed on %s' >&2; exit 1; }"
              % (lst, stage, objdir, objdir, objdir, stage))
            w("")

    if GCC_DIR and any(target_has_c(t) for t in targets):
        start, olb = gcc_runtime(build_dir)
        gd = "%s/%s" % (build_dir, GCC_RT_DIR)
        w("# GCC runtime: GCC.OLB holds the SYSLIB adapters and the C library; START.OBJ is the startup module")
        libobjs = ["%s/lib_%s.obj" % (gd, n) for n in ("stdio", "string", "libgcc")]
        cxx = any(target_has_cxx(t) for t in targets)
        cxxobjs = ["%s/lib_%s.obj" % (gd, n) for n in CXX_RUNTIME + tuple(a[0] for a in CXX_RUNTIME_AST)] if cxx else []
        dec = any(target_dec(t) for t in targets)
        decobjs = ["%s/lib_vfmt.obj" % gd] if dec else []     # the va_list translation of DEC C's vprintf family
        w("%s: $(RSXADAPT) $(RSXLIB)/stdio.c $(RSXLIB)/string.c $(RSXLIB)/libgcc.c $(RSXLIB)/include/stdio.h "
          "$(RSXLIB)/include/string.h %s%s$(firstword $(MAKEFILE_LIST))"
          % (olb, ("".join("$(RSXLIB)/cxx/%s.cpp " % n for n in CXX_RUNTIME)
                   + "".join("$(RSXLIB)/%s " % a[1] for a in CXX_RUNTIME_AST)) if cxx else "",
             "$(RSXLIB)/dec/vfmt.c " if dec else ""))
        w("\t@mkdir -p %s/adapt" % gd)
        w("\t@$(MKADAPT) --out %s/adapt >/dev/null" % gd)
        w("\t@for f in %s/adapt/G*.mac; do $(MACRO11) -yus -o $${f%%.mac}.obj $$f || exit 1; done" % gd)
        for n, o in zip(("stdio", "string", "libgcc"), libobjs):
            w("\t@$(RSXCC) -I %s/adapt -I $(RSXLIB)/include $(RSXLIB)/%s.c -o %s" % (gd, n, o))
        for n, o in zip(CXX_RUNTIME, cxxobjs):
            w("\t@$(RSXCC) -I %s/adapt -I $(RSXLIB)/include -I $(RSXLIB)/cxx/include $(RSXLIB)/cxx/%s.cpp -o %s"
              % (gd, n, o))
        # rsxast.mac needs the executive macros (DSAR$S, QIO$S ...): the system macro libraries of the model, else RSXMAC
        asm_libs = list(syslib_paths)
        if cxx and not asm_libs:
            lp = resolver.resolve(RsxSpec("RSXMAC"), exts=(".SML", ".MLB"))
            if lp is None:
                sys.stderr.write("mkcross: cannot resolve RSXMAC for the AST support (rsxast.mac) of the C++ run-time\n")
            else:
                asm_libs.append(lp)
        for (n, src, kind), o in zip(CXX_RUNTIME_AST, cxxobjs[len(CXX_RUNTIME):]) if cxx else ():
            if kind == "mac":
                w("\t@$(MACRO11) -yus %s -o %s $(RSXLIB)/%s" % (" ".join("-s %s" % p for p in asm_libs), o, src))
            else:
                w("\t@$(RSXCC) -I %s/adapt -I $(RSXLIB)/include -I $(RSXLIB)/cxx/include -I $(RSXLIB)/eh/include $(RSXLIB)/%s -o %s"
                  % (gd, src, o))
        if dec:
            w("\t@$(RSXCC) -I %s/adapt $(RSXLIB)/dec/vfmt.c -o %s/lib_vfmt.obj" % (gd, gd))
        w("\t@$(RM) $@; $(LBR) create-olb $@ %s/adapt/G*.obj %s" % (gd, " ".join(libobjs + cxxobjs + decobjs)))
        w("")
        for heap in sorted({target_heap(t) for t in targets if target_has_cxx(t)} - {"bqt"}):
            w("%s/%s.OBJ: $(RSXLIB)/cxx/heapuse.cpp $(RSXLIB)/cxx/include/rsx/heap.h" % (gd, HEAP_OBJECTS[heap]))
            w("\t@mkdir -p %s/adapt" % gd)
            w("\t@$(RSXCC) -I %s/adapt -I $(RSXLIB)/include -I $(RSXLIB)/cxx/include --cflag=-D%s $< -o $@" % (gd, HEAP_DEFINES[heap]))
            w("")
        if any("bqt" in target_heaps(t) for t in targets if target_has_cxx(t)):
            # INIDM and EXTSK, the dynamic memory modules of VMLIB that BQTLIB's ALLOC calls
            vm = resolver.resolve_link_input(RsxSpec("VMLIB"), ".OLB")     # the flat library directory first, as for any link input
            if vm is None:
                sys.stderr.write("mkcross: cannot resolve VMLIB.OLB for the C++ heap (INIDM, EXTSK)\n")
            else:
                w("%s/VMDM.OLB: %s" % (gd, vm))
                w("\t@mkdir -p %s/vmdm" % gd)
                w("\t@$(LBR) extract -o %s/vmdm %s INIDM EXTSK >/dev/null" % (gd, vm))
                w("\t@$(RM) $@; $(LBR) create-olb $@ %s/vmdm/INIDM.OBJ %s/vmdm/EXTSK.OBJ >/dev/null" % (gd, gd))
                w("")
        if any(target_exceptions(t) for t in targets):
            ehinc = "-I %s/adapt -I $(RSXLIB)/include -I $(RSXLIB)/cxx/include -I $(RSXLIB)/eh/include" % gd
            for n, src in EH_OBJECTS:
                w("%s/%s.OBJ: $(RSXLIB)/%s $(RSXLIB)/cxx/include/rsx/new.h" % (gd, n, src))
                w("\t@mkdir -p %s/adapt" % gd)
                w("\t@$(RSXCC) %s %s $< -o $@" % (ehinc, EH_CFLAGS))
                w("")
            mods = ["%s/eh_%s.obj" % (gd, m) for m in EH_LIB_MAC] + ["%s/eh_%s.obj" % (gd, o) for o, _ in EH_LIB_C]
            w("%s/RSXEH.OLB: %s $(firstword $(MAKEFILE_LIST))" % (gd, " ".join(
                ["$(RSXLIB)/eh/%s.mac" % m for m in EH_LIB_MAC] + ["$(RSXLIB)/eh/%s.c" % c for _, c in EH_LIB_C])))
            w("\t@mkdir -p %s/adapt" % gd)
            for m in EH_LIB_MAC:
                w("\t@$(MACRO11) -yus %s -o %s/eh_%s.obj $(RSXLIB)/eh/%s.mac" % (" ".join("-s %s" % p for p in asm_libs), gd, m, m))
            for o, c in EH_LIB_C:
                w("\t@$(RSXCC) -I %s/adapt -I $(RSXLIB)/include -I $(RSXLIB)/eh/include $(RSXLIB)/eh/%s.c -o %s/eh_%s.obj" % (gd, c, gd, o))
            w("\t@$(RM) $@; $(LBR) create-olb $@ %s" % " ".join(mods))
            w("")
        if any(target_has_rust(t) for t in targets):
            rtd = "%s/%s" % (gd, RUST_RT_DIR)
            w("# Rust: the core subset (rmeta pair + the C of its panic lang items), once for every crate")
            w("%s/libcore.rmeta: $(shell find $(RSXRUST)/core $(RSXRUST)/builtins -type f -name '*.rs') $(RSXRUST)/target.json $(firstword $(MAKEFILE_LIST))" % rtd)
            w("\t@mkdir -p %s/core_cs" % rtd)
            w("\tRUSTC_RSX=\"$(RUSTC_RSX)\" RUSTC_CSOURCES_DIR=%s/core_cs sh $(RSXRUST)/core/build.sh %s" % (rtd, rtd))
            w("%s/%s: %s/libcore.rmeta %s" % (gd, RUST_CORE_OBJ, rtd, olb))
            w("\t@$(RSXCC) -I %s/adapt -I $(RSXLIB)/include %s/core_cs/core_*.c -o $@" % (gd, rtd))
            w("")
            # The platform tiers an app consumes (rsx11m-rt runtime, rsx11m-sys
            # raw adapters, rsx11m-tty safe services): each tier's rmeta builds
            # beside core's (reusing it via RSX_CORE_DIR; tty also reuses sys via
            # RSX_SYS_DIR), and a tier with generated code compiles its C export
            # to an object beside RSTCORE.OBJ.  rsx11m-sys has no code (extern
            # declarations only - its SYSLIB thunks resolve from gcc.olb at
            # link time), so it gets an rmeta rule but no object rule.
            for t in RUST_TIERS:
                ext = rust_tier_extern(t)
                tdeps = "".join(" %s/lib%s.rmeta" % (rtd, rust_tier_extern(d)) for d in RUST_TIERS[t]["deps"])
                tsrc = "$(shell find $(RSXRUST)/%s -type f -name '*.rs')" % t
                w("# Rust tier %s" % t)
                w("%s/lib%s.rmeta:%s %s $(RSXRUST)/target.json $(firstword $(MAKEFILE_LIST))" % (rtd, ext, tdeps, tsrc))
                w("\t@mkdir -p %s/%s_cs" % (rtd, ext))
                w("\tRSX_CORE_DIR=%s RSX_SYS_DIR=%s RUSTC_RSX=\"$(RUSTC_RSX)\" RUSTC_CSOURCES_DIR=%s/%s_cs sh $(RSXRUST)/%s/build.sh %s"
                  % (rtd, rtd, rtd, ext, t, rtd))
                tobj = RUST_TIERS[t]["obj"]
                if tobj:
                    w("%s/%s: %s/lib%s.rmeta %s" % (gd, tobj, rtd, ext, olb))
                    w("\t@$(RSXCC) -I %s/adapt -I $(RSXLIB)/include %s/%s_cs/%s_*.c -o $@" % (gd, rtd, ext, ext))
                w("")
        w("%s: $(RSXLIB)/start.mac" % start)
        w("\t@mkdir -p %s" % gd)
        w("\t@$(MACRO11) -yus -o $@ $<")
        w("")
        if any(target_dec(t) for t in targets):
            w("%s/DECMAIN.OBJ: $(RSXLIB)/decmain.mac" % gd)
            w("\t@mkdir -p %s" % gd)
            w("\t@$(MACRO11) -yus -o $@ $<")
            w("")

    if lint_jsons:
        w("# lint11: one JSON per module and target, merged into a report.  Run `make lint`.")
        w("LINT_JSONS = %s" % " ".join(lint_jsons))
        w("lint-json: $(LINT_JSONS)")
        w("$(BUILDDIR)/lint-report.md: $(LINT_JSONS)")
        w("\t@$(LINTREPORT) $(if $(LINTIGNORE),--ignore $(LINTIGNORE)) -o $@ --json $(BUILDDIR)/lint-report.json "
          "$(BUILDDIR)")
        w("lint-report: $(BUILDDIR)/lint-report.md")
        w("lint:")
        w("\t@$(MAKE) --no-print-directory all")
        w("\t@$(MAKE) --no-print-directory lint-report")
        w(".PHONY: lint lint-json lint-report")
        w("")

    if resolver.misses:
        w("# Unresolved specs (build will fail on them):")
        for m in dedupe(resolver.misses):
            w("#   %s" % m)
        w("")

    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    global STRICT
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
    ap.add_argument("--lib-dir", metavar="DIR",
                    help="One flat directory of libraries, symbol tables and "
                         "resident libraries.  Link inputs are taken from it "
                         "and LB names it in every link.")
    ap.add_argument("--mlb-root", action="append", default=[], metavar="DIR",
                    help="Directory searched for macro libraries.  Repeatable.")
    ap.add_argument("--syslib-root", action="append", default=[], metavar="DIR",
                    help="System macro library root; defaults to $MACRO11_SYSLIB")
    ap.add_argument("--source-root", action="append", default=[], metavar="DIR",
                    help="Directory searched for additional and include source files")
    ap.add_argument("--lbr", default="lbr.py", help="lbr.py command, used to "
                                                    "build model-defined macro "
                                                    "and object libraries")
    ap.add_argument("--mkpkg", default="", help="mkpkg.py, which builds the RPM "
                                                "packages named by .rpm bundle sources")
    ap.add_argument("--syslib", action="append", default=[], metavar="NAME",
                    help="System macro library, passed to macro11 as -s and "
                         "searched after the -m libraries per LR 7.8.  "
                         "Repeatable.")
    ap.add_argument("--link11", metavar="CMD",
                    help="link11 command: tasks (targets with a tkb entry) are linked "
                         "with link11 --tkb; the --map logicals become its environment")
    ap.add_argument("--gcc", metavar="DIR", default=os.environ.get("RSXCC_GCC", ""),
                    help="directory with xgcc (pdp11-aout GCC): .C sources are built by rsxcc.py and C "
                         "targets link the GCC runtime (default: $RSXCC_GCC; without it C is skipped)")
    ap.add_argument("--config", default="", help="Build configuration used for TKB switches")
    ap.add_argument("--target", action="append", default=[], metavar="NAME",
                    help="Limit to one target.  Repeatable.")
    ap.add_argument("--stdout", action="store_true", help="Write to stdout")
    ap.add_argument("--output", help="Write the makefile here")
    ap.add_argument("--strict", action="store_true",
                    help="Fail rather than write a makefile with unresolved inputs")
    args = ap.parse_args(argv)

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

    resolver = Resolver(root, maps, search_roots, args.source_root)
    # Without the libraries named, use the system libraries tools/systemlibs.py finds (RSX_SYSTEM, tools/system, the root's harvest)
    if not (args.lib_dir or args.mlb_root or args.source_root):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import systemlibs
        found = systemlibs.find(root=os.environ.get("RSX_ROOT") or None)
        if found is not None:
            args.lib_dir = str(found / "olb")
            if (found / "mlb").is_dir():
                args.mlb_root = [str(found / "mlb")]
            if (found / "sources").is_dir():
                args.source_root = [str(found / "sources")]
    if args.lib_dir:
        resolver.lib_dir = os.path.abspath(args.lib_dir)
    STRICT = bool(args.strict)
    global GCC_DIR
    GCC_DIR = os.path.abspath(args.gcc) if args.gcc else ""
    text = emit_makefile(model, resolver, args.macro11, args.build_dir,
                         args.target or None, args.syslib, args.lbr, args.link11, args.config,
                         args.mkpkg)
    if not text:
        return 1
    if args.strict and resolver.misses:
        sys.stderr.write("mkcross: %d unresolved spec(s)\n"
                         % len(dedupe(resolver.misses)))
        return 1

    if args.stdout:
        sys.stdout.write(text)
    else:
        out = args.output or "makefile.cross"
        old_text = None
        if os.path.isfile(out):
            with open(out, "r", encoding="utf-8") as fp:
                old_text = fp.read()
        if text != old_text:
            with open(out, "w", encoding="utf-8") as fp:
                fp.write(text)
        sys.stderr.write("mkcross: wrote %s\n" % out)

    if resolver.misses:
        sys.stderr.write("mkcross: %d unresolved spec(s): %s\n"
                         % (len(dedupe(resolver.misses)), ", ".join(str(m) for m in dedupe(resolver.misses))))
    return 0


if __name__ == "__main__":
    sys.exit(main())