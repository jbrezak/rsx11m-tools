#!/usr/bin/env python3
"""Run one RSX-11M workspace through the cross toolchain and KAT it.

This is the driver that ties mkcross.py, lbr.py and katcmp.py together for
a whole workspace, so that "does macro11 still assemble this project the
way DEC's MACRO does" is one command rather than a dozen hand-typed ones.

The shape of a workspace
------------------------

A workspace is a directory holding rsx11m.build.json and src/, and a
.vscode/ tree the rsx11m extension fills in:

    .vscode/settings.json                       rsx11m.target.host/port
    .vscode/rsx11m/targets/<host>_<port>/       what came down from the
                                                target over FTP/Telnet
        mlb/            the target's macro libraries
        macro-libs.json the macro names each library declares
        debug/          the target's own .LST listings, made by DEC MACRO
    .vscode/rsx11m/targets/local/               created here

<host>_<port> is how the extension names a target directory (host
target.example, port 21: target.example_21).  Both halves are read out of
.vscode/settings.json rather than assumed, because nothing else in the
tree records them.

Where the macro libraries come from
-----------------------------------

targets/<label>/mlb/ holds the libraries the target itself carries, which
is what a build on the target would search.  They are not in the form
macro11 reads, so this converts them first.

Seven of the eight are plain text -- CRLF lines of .MACRO/.ENDM bodies,
one file per library.  macro11's -m wants an RT-11 LBR library (src/mlb.c),
and .MCALL resolves a name against the library's *module table*, never
against a module body, so the text has to become one module per .MACRO.
That is lbr.py create -P, and it is faithful: converted against
rsx11m-tools/mlb, the module names and counts line up file for file.

Two names come out shorter than macro-libs.json declares them --
$CNTARG becomes $CNTAR, $BUFFER becomes $BUFFE.  That is not this script
dropping them.  A module name is six RAD50 characters and these macros
are named longer than that, and the DEC libraries truncate the same way:
the macro11 test libraries' bqtmac.mlb holds $CNTAR and $PUSHN too.

RSXMAC.SML is the exception.  It is binary -- the RT-11 header 01 02 3C C1
-- and neither lbr.py nor macro11 can open it, so it is reported as
skipped rather than quietly passed to macro11.  The known-good copy is
rsx11m-tools/mlb/rsxmac.sml; pass --syslib-root to reach it.

What the KAT compares
---------------------

macro11 writes build/<target>/<SOURCE>.lst and DEC wrote
targets/<label>/debug/<SOURCE>.LST.  Both are named for the source
module, not the target -- TSTAES assembles test/tstaesall.mac and both
listings are called TSTAESALL -- so the pairing is by base name across
every target directory, not by target.

The comparison itself is katcmp.py's, and it is one-sided on purpose: the
reference is DEC, the actual is macro11.  See that module for why a
whole-listing diff is meaningless here.

Usage
-----

    crosskat.py --workspace ../crypto
    crosskat.py --workspace ../ssh --target tstaes --target tsts256
    crosskat.py --workspace ../crypto --no-build      # KAT only

Exit status is 0 when every comparison that ran agreed, 1 when any
disagreed, and 2 when the build itself failed or a workspace could not be
read.
"""

import argparse
import collections
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent

sys.path.insert(0, str(TOOLS))
import katcmp                                             # noqa: E402
REPO = TOOLS.parent

# Where the RSX system libraries live when they have been gathered up.
# rsx11m-tools/README.md is the record of what is in there and where each
# file came from; it is the copy to reach for when a workspace's own
# download is unusable, as RSXMAC.SML is.
DEFAULT_SYSLIB = Path.home() / "Source" / "rsx11m-tools" / "mlb"

# A text macro library is nothing but source lines.  A binary one carries
# an RMS record header and arbitrary bytes, so the share of bytes that
# could be source text separates them with room to spare.
TEXT_FRACTION = 0.95


def run(cmd, cwd=None, capture=False):
    """One subprocess.  Returns (rc, stdout) with stdout empty unless
    capture asked for it."""
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.STDOUT if capture else None,
                          text=True)
    return proc.returncode, (proc.stdout or "")


def is_text_library(path):
    with open(path, "rb") as fp:
        head = fp.read(8192)
    if not head:
        return False
    ok = sum(1 for c in head if 32 <= c < 127 or c in (9, 10, 13))
    return ok / float(len(head)) >= TEXT_FRACTION


def target_label(workspace):
    """The extension's name for the current target: <host>_<port>."""
    settings = workspace / ".vscode" / "settings.json"
    if not settings.is_file():
        raise SystemExit("crosskat: no %s" % settings)
    with open(settings, "r", encoding="utf-8") as fp:
        cfg = json.load(fp)
    host = cfg.get("rsx11m.target.host")
    port = cfg.get("rsx11m.target.port")
    if not host or port is None:
        raise SystemExit("crosskat: %s has no rsx11m.target.host/port"
                         % settings)
    return "%s_%s" % (host, port)


def convert_macro_libraries(src_dir, out_dir, lbr_cmd, log):
    """The target's macro libraries, in the form macro11 can open.

    Returns (paths, skipped).  A library is rebuilt only when the source
    is newer than the output, so a second run over an unchanged workspace
    does not re-split 500 modules for nothing.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    skipped = []
    srcs = sorted(src_dir.glob("*.SML")) + sorted(src_dir.glob("*.MLB"))
    for src in srcs:
        stem = src.stem.upper()
        dst = out_dir / ("%s.MLB" % stem)
        fresh = dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime
        if fresh:
            paths.append(dst)
            log("mlb     %-10s up to date" % stem)
            continue
        # .MLB is already the RT-11 form; .SML comes down as text on
        # some targets and as the binary on others, which is the only
        # thing the extension's download decides.
        if src.suffix.upper() == ".MLB":
            shutil.copyfile(str(src), str(dst))
            paths.append(dst)
            log("mlb     %-10s copied" % stem)
        elif not is_text_library(src):
            skipped.append((src.name, "binary, macro11 cannot open it"))
            log("mlb     %-10s SKIPPED  binary library" % stem)
            continue
        rc, out = run(lbr_cmd + ["create", "-P", str(dst), str(src)],
                      capture=True)
        if rc != 0:
            skipped.append((src.name, out.strip().splitlines()[-1]
                            if out.strip() else "conversion failed"))
            log("mlb     %-10s SKIPPED  %s" % (stem, skipped[-1][1]))
            if dst.exists():
                dst.unlink()
            continue
        paths.append(dst)
        log("mlb     %-10s %s" % (stem, out.strip()))
    return paths, skipped


def find_syslib_roots(target_mlb, extra):
    """Where to look for a macro library, best first.

    $MACRO11_SYSLIB, then whatever --syslib-root named, then
    rsx11m-tools/, then the target's own mlb/.  mkcross tries search
    roots in the order given and takes the first hit, so this order is
    the whole policy.

    The target's mlb/ is last rather than first, and that ordering is
    not arbitrary.  mkcross puts --mlb-root ahead of --syslib-root, so
    the libraries converted out of that directory already win for -m.
    What is left for this root is the material that is not a library:
    rsxmc.mac and ttmac.mac, the RSX macro preludes that sources ask
    for as LB:[11,10]RSXMC and LB:[11,10]TTMAC and that are prepended
    to a source stream rather than .MCALLed.

    Putting it ahead of rsx11m-tools/ would be wrong for a second
    reason: RSXMAC.SML in there is binary and mangled, and a search
    that reached it first would hand macro11 a system library it cannot
    open.  rsx11m-tools/mlb carries the readable rsxmac.sml.
    """
    roots = []
    env = os.environ.get("MACRO11_SYSLIB")
    if env:
        roots += [p for p in env.split(os.pathsep) if p]
    roots += list(extra)
    if DEFAULT_SYSLIB.is_dir() and str(DEFAULT_SYSLIB) not in roots:
        roots.append(str(DEFAULT_SYSLIB))
    if target_mlb.is_dir() and str(target_mlb) not in roots:
        roots.append(str(target_mlb))
    return roots


def generate_makefile(args, workspace, local, mlb_paths, sysmlb_dir, log):
    model = workspace / "rsx11m.build.json"
    if not model.is_file():
        raise SystemExit("crosskat: no %s" % model)

    cmd = [sys.executable, "-I", str(TOOLS / "mkcross.py"),
           "--model", str(model),
           "--workspace-root", str(workspace),
           "--build-dir", "build",
           "--macro11", args.macro11,
           "--lbr", "%s -I %s" % (sys.executable, TOOLS / "lbr.py")]
    # Every converted library lands in the one directory, so it is one
    # search root rather than one per library.
    if mlb_paths:
        cmd += ["--mlb-root", str(mlb_paths[0].parent)]
    for r in find_syslib_roots(sysmlb_dir, args.syslib_root):
        cmd += ["--syslib-root", r]
    for m in args.map:
        cmd += ["--map", m]
    for name in args.syslib:
        cmd += ["--syslib", name]
    for name in args.target:
        cmd += ["--target", name]
    cmd += ["--output", str(local / "makefile")]

    rc, out = run(cmd, capture=True)
    if rc != 0:
        sys.stderr.write(out)
        raise SystemExit("crosskat: mkcross failed (%d)" % rc)
    for line in out.splitlines():
        if line.strip():
            log("mkcross %s" % line.strip())
    return local / "makefile"


def kat_pairs(local, debug_dir):
    """DEC listing -> the macro11 listings that claim its name.

    Each target directory is walked rather than the model, because the
    listings that exist are the ones that were assembled and a target
    with no reference listing contributes nothing to a KAT.

    A name is not a module.  The same source is routinely built into
    several targets -- crypto builds VERIFY 24 times and HEXENCOD 27 --
    and different sources collide on one name: ssh builds ssh/sshkex.mac
    into target SSH and sshd/sshddef.mac + sshd/sshkex.mac into SSHD, and
    both listings are called SSHKEX.lst while the target kept one
    SSHKEX.LST.  Pairing by listing therefore compares unrelated modules
    against a reference that was never theirs.  One project scored that
    way: SSH/SSHKEX.lst reported 236 missing lines and TESTHAND/SHWCRE.lst
    14, while SSHD/SSHKEX.lst and SSHD/SHWCRE.lst -- the two the
    references are actually for -- match byte for byte.

    So the reference is the unit and the listings are its candidates.
    kat_verdict below decides what a candidate set means.
    """
    by_ref = collections.OrderedDict()
    if not debug_dir.is_dir():
        return by_ref
    build = local / "build"
    for lst in sorted(build.glob("*/*.lst")):
        ref = debug_dir / (lst.stem.upper() + ".LST")
        if ref.is_file():
            by_ref.setdefault(ref, []).append(lst)
    return by_ref


DEC_DATE = re.compile(r'MACRO V[\d.]+\s+(.+?)\s+Page\b')


VTB_DATE = re.compile(
    r'(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)?'
    r'\s*(\d{1,2})-([A-Z]{3})-(\d{2})\s+(\d{1,2}):(\d{2})\s*$')

MONTHS = {m: i + 1 for i, m in enumerate(
    'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split())}


def parse_vtb_date(text):
    """"Sunday 25-OCT-26 20:23" -> datetime, or None if it is not one.

    The two-digit year is a VAX/VMS one, so 26 is 2026.  Anything
    outside 1970..2069 is treated as unusable rather than guessed at.
    """
    if not text:
        return None
    m = VTB_DATE.search(text)
    if m is None:
        return None
    day, mon, yr = int(m.group(1)), MONTHS.get(m.group(2)), int(m.group(3))
    if mon is None or not 1 <= day <= 31:
        return None
    year = 2000 + yr if yr < 70 else 1900 + yr
    if not 1970 <= year <= 2069:
        return None
    return datetime.datetime(year, mon, day, int(m.group(4)), int(m.group(5)))


def source_first_commit(workspace, ref):
    """When the source behind a reference listing first entered git.

    Returns (path, iso_date) or None.  The listing is named for the
    source module, so the stem is the lookup; a stem that matches more
    than one file, or none, is not worth guessing about and returns None.
    """
    stem = ref.stem.lower()
    hits = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file() or path.suffix.lower() != ".mac":
            continue
        if "build" in path.parts or ".vscode" in path.parts:
            continue
        if path.stem.lower() == stem:
            hits.append(path)
    if len(hits) != 1:
        return None
    rel = hits[0].relative_to(workspace)
    rc, out = run(["git", "log", "--diff-filter=A", "--follow",
                   "--format=%ad", "--date=iso-strict", "--", str(rel)],
                  cwd=workspace, capture=True)
    if rc != 0:
        return None
    dates = [ln for ln in out.splitlines() if ln.strip()]
    if not dates:
        return None
    return str(rel), dates[-1]           # oldest is the last one printed


def staleness(workspace, ref):
    """One line saying whether this reference can be compared at all.

    A difference is only a macro11 bug if the two listings were made
    from the same source.  When DEC ran before the source file first
    entered git, it cannot have been: the version it assembled was never
    committed, so the listing describes a file that no longer exists and
    nothing macro11 does can agree with it.  That is a different finding
    from "macro11 is wrong", and it is worth separating automatically
    rather than leaving to be re-derived by hand every time.
    """
    when = listing_date(ref)
    ran = parse_vtb_date(when) if when else None
    added = source_first_commit(workspace, ref)
    if added is None:
        return ("reference ran %s; source not in git, so the two cannot be "
                "dated against each other" % (when or "unknown"))
    path, iso = added
    first = None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S %z"):
        try:
            first = datetime.datetime.strptime(iso.strip(), fmt)
            break
        except ValueError:
            continue
    if ran is None or first is None:
        return "reference ran %s; %s first committed %s" % (when, path, iso)
    if ran.tzinfo is None:
        ran = ran.replace(tzinfo=first.tzinfo)
    delta = (first - ran).total_seconds()
    if delta <= 0:
        return ("reference ran %s, after %s was first committed %s; the "
                "sources should agree and this difference is a real one"
                % (when, path, iso))
    mins = delta / 60.0
    return ("reference ran %s, %.0f minutes before %s was first committed "
            "%s; it assembled a source that was never committed, so it "
            "cannot be compared with the tree as it stands.  DEC's clock "
            "and the commit's are read as the same zone, which a margin "
            "this small does not survive being wrong about"
            % (when, mins, path, iso))


def listing_date(path):
    """When DEC ran, read off the listing's own page header.

    " TSTPBK2 - SHA-1 and PBKDF2-HMAC<TAB>MACRO V05.05  Sunday 25-OCT-26
    20:41  Page 1", with a form feed in front of the very first one.

    Reported next to a difference, and compared against
    source_first_commit below, because it is usually the whole
    explanation.  The the target harvest and the source edits were racing each
    other in October.
    """
    try:
        with open(str(path), 'r', encoding='latin-1') as fp:
            for _ in range(40):
                line = fp.readline()
                if not line:
                    break
                m = DEC_DATE.search(line)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return None


def kat_verdict(ref, candidates, context=6):
    """Whether a reference is covered, and by which of its candidates.

    Returns (matched, best, results).  A reference is covered when any
    candidate reproduces it; that is the question the KAT asks, since the
    reference is one listing and only one module can be it.  A candidate
    that does not match is not therefore a regression -- it is another
    module that shares the name -- but it is reported anyway, because
    "one of four matched" is not the same news as "one of one matched".

    results is every candidate's verdict, best first, so the caller can
    say which matched and how many did not.
    """
    results = []
    for actual in candidates:
        rc, mis, misg, lines = katcmp.summarize(str(actual), str(ref), context)
        results.append((rc, (mis, misg), actual, lines))

    # A match first, then the fewest lines assembled differently, then the
    # fewest missing.  Only used to pick what to report when nothing
    # matches, where the reader wants the closest thing to an explanation.
    results.sort(key=lambda r: (r[0], r[1]))
    return results[0][0] == 0, results[0], results


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Cross-assemble an RSX-11M workspace with macro11 and "
                    "compare the listings against the target's own.")
    ap.add_argument("--workspace", required=True,
                    help="Project root, the directory holding "
                         "rsx11m.build.json")
    ap.add_argument("--target", action="append", default=[], metavar="NAME",
                    help="Limit to one target.  Repeatable.")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1,
                    help="make -j (default: %d)" % (os.cpu_count() or 1))
    ap.add_argument("--macro11", default=str(REPO / "src" / "macro11"),
                    help="The assembler under test "
                         "(default: %s)" % (REPO / "src" / "macro11"))
    ap.add_argument("--syslib", action="append", default=None, metavar="NAME",
                    help="System macro library passed to macro11 as -s. "
                         "Repeatable.  Default: rsxmac, which is what "
                         "every RSX-11M source needs its $-macros from.")
    ap.add_argument("--no-syslib", action="store_true",
                    help="Pass no -s at all, rather than the default rsxmac")
    ap.add_argument("--syslib-root", action="append", default=[],
                    metavar="DIR", help="Extra directory searched for it.")
    ap.add_argument("--map", action="append", default=[],
                    metavar="LOGICAL=DIR",
                    help="Map an RSX logical to a host directory, for a "
                         "source that names one mkcross cannot work out "
                         "for itself (CRYPTO$LIB=../crypto/src). "
                         "Repeatable.")
    ap.add_argument("--no-build", action="store_true",
                    help="Skip mkcross and make; KAT what is already there")
    ap.add_argument("--no-kat", action="store_true",
                    help="Build only, do not compare")
    ap.add_argument("--clean", action="store_true",
                    help="Remove targets/local first")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="Show every comparison, not just the failures")
    args = ap.parse_args(argv)
    if args.no_syslib:
        args.syslib = []
    elif args.syslib is None:
        args.syslib = ["rsxmac"]

    def log(msg):
        sys.stderr.write(msg + "\n")

    workspace = Path(args.workspace).resolve()
    if not workspace.is_dir():
        raise SystemExit("crosskat: %s is not a directory" % workspace)

    label = target_label(workspace)
    targets_dir = workspace / ".vscode" / "rsx11m" / "targets"
    sysmlb_dir = targets_dir / label / "mlb"
    debug_dir = targets_dir / label / "debug"
    local = targets_dir / "local"

    log("crosskat: workspace %s, target %s" % (workspace, label))
    if not sysmlb_dir.is_dir():
        log("crosskat: no macro libraries in %s" % sysmlb_dir)
    if not debug_dir.is_dir():
        log("crosskat: no reference listings in %s" % debug_dir)

    if args.clean and local.exists():
        shutil.rmtree(str(local))

    mlb_paths = []
    skipped = []
    build_rc = 0
    if not args.no_build:
        local.mkdir(parents=True, exist_ok=True)
        mlb_paths, skipped = convert_macro_libraries(
            sysmlb_dir, local / "mlb",
            [sys.executable, "-I", str(TOOLS / "lbr.py")], log)
        generate_makefile(args, workspace, local, mlb_paths, sysmlb_dir, log)
        # -k, not just -j.  One target that cannot assemble is the
        # ordinary result of a cross toolchain meeting an RSX source --
        # RNDRV wants a macro from RSXMC.mac, which is not on this disk
        # -- and stopping there would report the whole workspace as
        # untested because of it.  Keep going, compare what came out,
        # and let the report say which targets produced nothing.
        log("make  -C %s -k -j %d" % (local, args.jobs))
        rc, out = run(["make", "-C", str(local), "-k", "-j", str(args.jobs),
                       "--no-print-directory"], capture=True)
        buildlog = local / "build.log"
        with open(buildlog, "w", encoding="utf-8") as fp:
            fp.write(out)
        # Parallel make interleaves, so the interesting lines are the
        # ones that say something rather than the last ones.
        noisy = [l for l in out.splitlines()
                 if re.search(r"(?i)error|warning|not found|nothing to be "
                              r"done|^make(\[\d+\])?:", l)]
        for line in noisy[:60]:
            log("make  %s" % line)
        if len(noisy) > 60:
            log("make  ... %d more, full output in %s"
                % (len(noisy) - 60, buildlog))
        if rc != 0:
            build_rc = rc
            log("crosskat: make returned %d; comparing what it produced "
                "anyway" % rc)
    elif not local.is_dir():
        raise SystemExit("crosskat: --no-build but %s does not exist" % local)

    if args.no_kat:
        return build_rc

    # A target directory with no .lst in it is a target macro11 could not
    # assemble, and it is worth saying so: without it a low comparison
    # count reads like a missing reference rather than a failed build.
    if (local / "build").is_dir():
        built = {d.name for d in (local / "build").iterdir() if d.is_dir()}
        produced = {d.name for d in (local / "build").iterdir()
                    if d.is_dir() and any(d.glob("*.lst"))}
        failed = sorted(built - produced)
        if failed:
            log("crosskat: %d target(s) produced no listing: %s"
                % (len(failed), ", ".join(failed)))

    by_ref = kat_pairs(local, debug_dir)
    if not by_ref:
        log("crosskat: nothing to compare -- no macro11 listing has a "
            "reference in %s" % debug_dir)
        return build_rc or 1

    matched = 0
    listings = 0
    listings_ok = 0
    bad = []
    shared = []
    for ref, candidates in by_ref.items():
        ok, best, results = kat_verdict(ref, candidates)
        listings += len(candidates)
        listings_ok += sum(1 for r in results if r[0] == 0)
        if len(candidates) > 1:
            shared.append((ref, candidates, results))
        if ok:
            matched += 1
        else:
            bad.append((best[2], ref, "\n".join(best[3])))
            log("kat     %s" % best[3][0])

    log("")
    log("crosskat: %d references compared, %d matched, %d differed"
        % (len(by_ref), matched, len(bad)))
    log("crosskat: %d macro11 listings went into that, %d of them matched"
        % (listings, listings_ok))
    refs = {r.name.upper() for r in debug_dir.glob("*.LST")}
    log("crosskat: %d reference listings, %d covered by a macro11 build"
        % (len(refs), len(by_ref)))
    # A build the target never listed has nothing to be right against, so
    # it is out of the comparison entirely.  Saying so keeps "326 listings
    # went into that" from looking like every listing that exists.
    built = len(list((local / "build").glob("*/*.lst")))
    if built != listings:
        log("crosskat: %d further macro11 listings have no reference of "
            "their name and were not compared" % (built - listings))
    for ref, candidates, results in shared:
        ok = sum(1 for r in results if r[0] == 0)
        log("crosskat: %s is built %d times under that name; %d of them "
            "match%s" % (ref.name, len(candidates), ok,
                         "" if ok == len(candidates)
                         else ", %d of them do not"
                              % (len(candidates) - ok)))
    if skipped:
        log("crosskat: macro libraries not used: %s"
            % ", ".join("%s (%s)" % s for s in skipped))

    report = local / "kat-report.txt"
    with open(report, "w", encoding="utf-8") as fp:
        fp.write("workspace %s\ntarget %s\n" % (workspace, label))
        fp.write("references compared %d, matched %d, differed %d\n\n"
                 % (len(by_ref), matched, len(bad)))
        for actual, ref, out in bad:
            fp.write("%s\n    reference %s\n" % (out, ref))
            fp.write("    %s\n\n" % staleness(workspace, ref))
        for ref, candidates, results in shared:
            fp.write("%s: %d macro11 listings share this name\n"
                     % (ref, len(candidates)))
            for rc, _, actual, lines in results:
                fp.write("    %s\n" % ("MATCH  " if rc == 0 else "DIFFERS"))
                fp.write("        %s\n" % actual)
            fp.write("\n")
    log("crosskat: details in %s" % report)

    return 1 if bad else build_rc


if __name__ == "__main__":
    sys.exit(main())