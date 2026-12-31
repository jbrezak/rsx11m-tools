#!/usr/bin/env python3
"""rsxrustc.py - a #![no_std] Cargo crate to RSX object module(s) + manifest.

  rsxrustc.py [--emit-obj DIR] [--core-dir DIR] [--keep] [--emit-c]
              [--gcc DIR] [--macro11 PROG] [--rustc CMD] [--name NAME]
              [-I dir]... [--rustflag FLAG]...
              CRATE            (a Cargo.toml, or a crate directory)

The handoff 4.2 driver: call the backend export, record flags/source/
dependencies, normalize names jointly with rsxcc, compile the C units,
emit a manifest and the object paths.  Linking (TKB + link11, START and
GCC.OLB) stays with the caller's build script - the mkcross Rust node
(handoff: extend the build model after the manual driver works) is the
later increment that absorbs it.

Steps:
  1. read the package manifest (tomllib): [package] name + edition, the
     bin target's src (default src/main.rs - bin crates only for now).
  2. the core subset: --core-dir names a directory holding
     libcore.rmeta + libcompiler_builtins.rmeta (build with
     rust/core/build.sh [dir]); without it the driver builds them into
     its work dir (and exports the core's C beside them, for callers
     that link core_*.c - recorded in the manifest).
  3. rustc with the qualified M1 profile (handoff 3.1): the RSX target
     spec, --extern core/compiler_builtins, --crate-type bin,
     -Cpanic=abort, -Coverflow-checks=off, the package's edition, and
     -D unnecessary-transmutes (the real builtin name; word-order
     contract enforcement, re-validated 2026-12-29 - the
     underscore-singular form was inert; tracked in rust/README.md).
     The backend exports one C file per CGU into
     RUSTC_CSOURCES_DIR.
  4. each exported C unit -> rsxcc.compile_file (xgcc -mdec-asm ->
     name mapping -> macro11).  Object names come from the package name
     (upper, alphanumerics, truncated to the 8-character filer limit;
     extra CGUs get a numeric suffix); the MACRO-11 module title stays
     rsxcc's (the C base's first six characters).
  5. manifest <emit-dir>/rsxrustc.json: the rustc command line, the
     dependency rmeta paths, per unit the C source, object path, module
     title and the symbol map - every defined global as rustc's name ->
     its RSX object name, normalized jointly with rsxcc (its dec_name /
     cxx_name / rsxnames.def tables, handoff 4.1: deterministic
     resolution or hard failure, never silently alias).

Output policy: on success the work dir (C export, .mac, .lst) is
removed unless --keep; --emit-c additionally copies the generated C to
<emit-dir>/csources/.  On any error the partial build products of this
run are deleted (handoff 4.2).

Needs: RSXCC_GCC (dir with xgcc), MACRO11, and the Rustic toolchain on
PATH (rustup-linked `rustic`; override the rustc command with --rustc
or RUSTC_RSX).
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib

import rsxcc

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS_ROOT = os.path.dirname(HERE)                  # rsx11m-tools/
TARGET_JSON = os.path.join(TOOLS_ROOT, "rust", "target.json")
CORE_BUILD_SH = os.path.join(TOOLS_ROOT, "rust", "core", "build.sh")
NAME_OK = re.compile(r"[^A-Z0-9]")


class DriverError(Exception):
    pass


def read_manifest(path):
    """(package name, edition, bin src) from a Cargo.toml or crate dir."""
    if os.path.isdir(path):
        path = os.path.join(path, "Cargo.toml")
    if not os.path.exists(path):
        raise DriverError("no Cargo.toml at %s" % path)
    with open(path, "rb") as f:
        data = tomllib.load(f)
    pkg = data.get("package", {})
    name = pkg.get("name")
    if not name:
        raise DriverError("%s: [package] name is required" % path)
    edition = str(pkg.get("edition", "2015"))
    # bin targets: the package name or an explicit [[bin]] path; the
    # default layout (src/main.rs) is what the M1 crate uses
    src = os.path.join(os.path.dirname(path), "src", "main.rs")
    for b in data.get("bin", []):
        p = b.get("path")
        if p and (b.get("name") == name or len(data.get("bin", [])) == 1):
            src = os.path.join(os.path.dirname(path), p)
            break
    if not os.path.exists(src):
        raise DriverError("%s: bin source %s not found" % (path, src))
    return name, edition, src, os.path.dirname(path)


def unit_names(pkg_name, count):
    """RSX object file stems: the package name uppercased to the 8-char
    filer limit; extra CGUs get a numeric suffix that keeps the total
    within the limit."""
    base = NAME_OK.sub("", pkg_name.upper())[:8] or "RUST"
    if count == 1:
        return [base]
    names = []
    for i in range(count):
        suffix = str(i + 1)
        stem = (base[: 8 - len(suffix)] + suffix)
        names.append(stem)
    return names


def rustc_command(rustc, crate_src, target_json, core_dir, out_dir, edition,
                  extra):
    return shlex.split(rustc) + [
        "--target", target_json,
        "--extern", "core=%s" % os.path.join(core_dir, "libcore.rmeta"),
        "--extern", "compiler_builtins=%s" % os.path.join(
            core_dir, "libcompiler_builtins.rmeta"),
        "--crate-type", "bin",
        "--out-dir", out_dir,
        "-Cpanic=abort",
        "-Coverflow-checks=off",
        "--edition", edition,
        "-D", "unnecessary-transmutes",
    ] + extra + [crate_src]


def symbol_map(c_text):
    """The unit's defined globals: rustc name -> RSX object name, using
    rsxcc's own tables and normalization (handoff 4.1).  Collisions are
    hard failures, never silent aliases."""
    names = rsxcc.load_names(os.path.join(rsxcc.HERE, "rsxnames.def"))
    globs = []
    for ln in c_text.splitlines():
        m = re.match(r"\s*\.globl\s+\*?(\S+)", ln)
        if m and m.group(1) not in globs:
            globs.append(m.group(1))
    mangled = []
    for ln in c_text.splitlines():
        for code, piece in rsxcc.split_code(ln):
            if code:
                for s in rsxcc.RUST_MANGLED.findall(piece):
                    if s not in mangled:
                        mangled.append(s)
    mapping, back = {}, {}
    for g in mangled:
        o = rsxcc.cxx_name(g)
        if o in back and back[o] != g:
            raise DriverError("names %s and %s both map to object name %s"
                              % (back[o], g, o))
        back[o] = g
        mapping[g] = o
    for g in globs:
        if g == "__main" or g in mapping:
            continue
        o = names.get(g) or rsxcc.dec_name(g)
        if not rsxcc.OBJ_OK.match(o):
            raise DriverError("name %s maps to %r which is not a valid "
                              "object name" % (g, o))
        if o in back and back[o] != g:
            raise DriverError("names %s and %s both map to object name %s"
                              % (back[o], g, o))
        back[o] = g
        mapping[g] = o
    return mapping


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode:
        raise DriverError("command failed (%d): %s\n%s"
                          % (r.returncode, " ".join(cmd), r.stderr or r.stdout))
    return r


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("crate", help="the crate's Cargo.toml, or the crate directory")
    p.add_argument("--emit-obj", dest="emit", default=".",
                   help="output directory: objects + rsxrustc.json (default .)")
    p.add_argument("--core-dir", dest="core",
                   help="directory with libcore.rmeta + libcompiler_builtins"
                        ".rmeta (rust/core/build.sh [dir]); built into the "
                        "work dir when omitted")
    p.add_argument("--keep", action="store_true",
                   help="keep the work dir (C export, .mac, .lst) on success")
    p.add_argument("--emit-c", dest="emit_c", action="store_true",
                   help="copy the generated C to <emit-obj>/csources/")
    p.add_argument("--gcc", default=os.environ.get("RSXCC_GCC"),
                   help="dir with xgcc (or RSXCC_GCC)")
    p.add_argument("--macro11", default=os.environ.get("MACRO11", "macro11"),
                   help="macro11 program (or MACRO11)")
    p.add_argument("--rustc", default=os.environ.get("RUSTC_RSX"),
                   help="rustc command (or RUSTC_RSX; default: rustup run "
                        "rustic rustc)")
    p.add_argument("--name", help="object name base (default: the package "
                                  "name, uppercased, max 8 characters)")
    p.add_argument("-I", dest="incs", action="append", default=[],
                   help="include dir for the C units (repeatable)")
    p.add_argument("--rustflag", action="append", default=[], metavar="FLAG",
                   help="extra rustc flag after the M1 profile (repeatable)")
    a = p.parse_args(argv)
    if not a.gcc:
        p.error("--gcc or RSXCC_GCC required")
    rustc = a.rustc or "rustup run rustic rustc"

    try:
        pkg_name, edition, crate_src, crate_dir = read_manifest(a.crate)
    except (DriverError, tomllib.TOMLDecodeError, OSError) as e:
        print("rsxrustc: %s" % e, file=sys.stderr)
        return 1
    emit = os.path.abspath(a.emit)
    os.makedirs(emit, exist_ok=True)
    work = os.path.join(emit, "work")
    csources = os.path.join(work, "csources")

    # partial-product tracking: everything this run creates is removed
    # on error (handoff 4.2)
    made = []

    def cleanup():
        shutil.rmtree(work, ignore_errors=True)
        for f in made:
            try:
                os.unlink(f)
            except OSError:
                pass

    try:
        # --- core subset ---
        if a.core:
            core_dir = os.path.abspath(a.core)
            for rmeta in ("libcore.rmeta", "libcompiler_builtins.rmeta"):
                if not os.path.exists(os.path.join(core_dir, rmeta)):
                    raise DriverError("--core-dir %s lacks %s" % (core_dir, rmeta))
        else:
            core_dir = os.path.join(work, "core")
            os.makedirs(core_dir, exist_ok=True)
            env = dict(os.environ)
            env["RUSTC_CSOURCES_DIR"] = os.path.join(work, "core_cs")
            os.makedirs(env["RUSTC_CSOURCES_DIR"], exist_ok=True)
            run(["sh", CORE_BUILD_SH, core_dir], env=env)

        # --- backend export ---
        os.makedirs(csources, exist_ok=True)
        env = dict(os.environ)
        env["RUSTC_CSOURCES_DIR"] = csources
        cmd = rustc_command(rustc, crate_src, TARGET_JSON, core_dir, work,
                            edition, a.rustflag)
        r = run(cmd, env=env)
        if r.stderr.strip():
            sys.stderr.write(r.stderr)     # rustc warnings (incl. E0602)
        units = sorted(f for f in os.listdir(csources) if f.endswith(".c"))
        if not units:
            raise DriverError("the backend exported no C files "
                              "(RUSTC_CSOURCES_DIR=%s)" % csources)

        # --- C units -> objects (rsxcc) ---
        stems = unit_names(a.name or pkg_name, len(units))
        out_units = []
        for stem, c in zip(stems, units):
            c_path = os.path.join(csources, c)
            obj = os.path.join(emit, stem + ".OBJ")
            made.append(obj)
            made.append(os.path.join(emit, stem + ".mac"))
            made.append(os.path.join(emit, stem + ".lst"))
            # rsxcc writes <obj stem>.mac/.lst beside the object; keep
            # them in the work dir so a clean run leaves only the
            # objects + manifest (keep=False: the .gcc intermediate is
            # deleted, as in a bare rsxcc run)
            mac = os.path.join(work, stem + ".mac")
            lst = os.path.join(work, stem + ".lst")
            rsxcc.compile_file(c_path, obj, a.gcc, a.macro11, a.incs,
                               keep=False)
            # compile_file derives .mac/.lst names from the obj path;
            # move them into the work dir (the object stays in emit)
            for src_f, dst_f in ((os.path.splitext(obj)[0] + ".mac", mac),
                                 (os.path.splitext(obj)[0] + ".lst", lst)):
                if os.path.exists(src_f):
                    shutil.move(src_f, dst_f)
            with open(c_path) as f:
                syms = symbol_map(f.read())
            out_units.append({
                "c": c_path,
                "obj": obj,
                "title": os.path.splitext(c)[0][:6].upper(),
                "symbols": dict(sorted(syms.items())),
            })

        # --- manifest ---
        manifest = {
            "crate": {"name": pkg_name, "edition": edition, "src": crate_src,
                      "dir": crate_dir},
            "rustc": cmd,
            "tools": {"gcc": a.gcc, "macro11": a.macro11, "rustc": rustc},
            "deps": {
                "core": os.path.join(core_dir, "libcore.rmeta"),
                "compiler_builtins": os.path.join(
                    core_dir, "libcompiler_builtins.rmeta"),
            },
            "units": out_units,
        }
        mpath = os.path.join(emit, "rsxrustc.json")
        made.append(mpath)
        with open(mpath, "w") as f:
            json.dump(manifest, f, indent=1, sort_keys=True)
            f.write("\n")

        # --- output policy ---
        if a.emit_c:
            dst = os.path.join(emit, "csources")
            os.makedirs(dst, exist_ok=True)
            for u in units:
                shutil.copy2(os.path.join(csources, u), os.path.join(dst, u))
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    except DriverError as e:
        cleanup()
        print("rsxrustc: %s" % e, file=sys.stderr)
        return 1
    except rsxcc.CompileError as e:
        cleanup()
        print("rsxrustc: %s" % e, file=sys.stderr)
        return 1

    print("rsxrustc: %d unit(s): %s" % (len(out_units),
          ", ".join(os.path.basename(u["obj"]) for u in out_units)))
    print("rsxrustc: manifest %s" % mpath)
    return 0


if __name__ == "__main__":
    sys.exit(main())