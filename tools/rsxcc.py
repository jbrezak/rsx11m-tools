#!/usr/bin/env python3
"""rsxcc.py - compile C with GCC (pdp11-aout) to a MACRO-11 object for link11.

  rsxcc.py [--gcc DIR] [--macro11 PATH] [-I dir] [-o out.obj] [--keep] file.c

Steps: xgcc -S -mdec-asm, rewrite the assembly for macro11 (external names
mapped as DEC C does: upper case, '_'->'.', first 6 chars; two C names with the
same object name are an error; compiler helper names come from rsxnames.def;
psect names mapped to DEC C's), then macro11.  Exits non-zero on any problem.
"""
import argparse, hashlib, os, re, subprocess, sys

import dwarfmac

HERE = os.path.dirname(os.path.abspath(__file__))
GCC_FLAGS = ["-mdec-asm", "-m45", "-mint16", "-msoft-float", "-Os",
             "-ffreestanding", "-fno-builtin"]
# C++: no exceptions, run-time type information or thread-safe statics (no run-time to support them)
CXX_FLAGS = GCC_FLAGS + ["-fno-exceptions", "-fno-rtti", "-fno-threadsafe-statics", "-fno-use-cxa-atexit",
                         "-fno-use-cxa-get-exception-ptr"]
CXX_SUFFIXES = (".cc", ".cpp", ".cxx", ".C")
PSECTS = {
    "code": "$CODEI,RO,I,LCL,REL,CON",
    "data": "$READW,RW,D,GBL,REL,CON,SAV",
    "bss": "$READW,RW,D,GBL,REL,CON,SAV",
    "rodata": "$READO,RO,D,GBL,REL,CON,SAV",
    "strings": "$CONST,RO,D,LCL,REL,CON",
    ".gcc_except_table": "$LSDA,RO,D,LCL,REL,CON",      # SJLJ call-site and action tables (-fexceptions)
}
OBJ_OK = re.compile(r"^[A-Z0-9$.]{1,6}$")
TOKEN = re.compile(r"[A-Za-z_.$][A-Za-z0-9_.$]*")


class CompileError(Exception):
    pass


def dec_name(name):
    return name.upper().replace("_", ".")[:6]


B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MANGLED = re.compile(r"_Z[A-Za-z0-9_]*|_GLOBAL__[A-Za-z0-9_]*")
# Rust v0 mangled names (RFC 2603): _RNv... normal items, _RINv... generic
# instantiations.  Like C++ mangled names they exceed the six-character
# RAD50 global space, and dec_name truncation would collide them (.RNVC...
# prefixes share their first six characters), so they get the same
# Z+5 base-36 hash treatment (handoff 4.1: reuse/generalize the C++
# scheme; deterministic resolution or hard failure, never silently alias).
RUST_MANGLED = re.compile(r"_R[NI][A-Za-z0-9_]*")


def cxx_name(name):
    """Object name of a mangled C++/Rust symbol: Z + five base-36 digits of its hash.

    Object names are six RAD50 characters, so mangled names cannot be truncated
    (_ZN4Base1fEi and _ZN4BaseD1Ev would both become _ZN4Ba).  The name depends
    only on the symbol, so every module that uses it computes the same one."""
    n = int.from_bytes(hashlib.blake2b(name.encode(), digest_size=8).digest(), "big")
    digits = ""
    for _ in range(5):
        n, r = divmod(n, 36)
        digits += B36[r]
    return "Z" + digits


def load_names(path):
    table = {}
    if os.path.exists(path):
        for ln in open(path):
            ln = ln.split("#")[0].split()
            if len(ln) == 2:
                if not OBJ_OK.match(ln[1]):
                    raise CompileError("rsxnames.def: bad object name %s" % ln[1])
                table[ln[0]] = ln[1]
    return table


def split_code(line):
    """Yield (is_code, text) pieces: strings and comments are not code."""
    out, i, cur = [], 0, ""
    while i < len(line):
        c = line[i]
        if c == ";":
            out.append((True, cur)); out.append((False, line[i:])); return out
        if c in "\"'" :
            out.append((True, cur)); cur = ""
            j = i + 1
            while j < len(line) and line[j] != c:
                j += 1
            out.append((False, line[i:j + 1])); i = j + 1
            continue
        cur += c; i += 1
    out.append((True, cur))
    return out


def transform(text, names, title="MOD", dec_main=False, cxx=False):
    """Rewrite GCC -mdec-asm output for macro11.  Returns new text."""
    # The compiler writes the empty string "" as `.asciz` with no operand (pdp11.cc output_ascii: the terminating NUL is dropped from the
    # size and nothing is left to print), which assembles to no byte at all: the literal then reads whatever follows it.  It is one NUL.
    lines = ["\t.byte\t0" if re.match(r"\s*\.asciz\s*$", ln) else ln for ln in text.splitlines()]
    globs = []
    for ln in lines:
        m = re.match(r"\s*\.globl\s+\*?(\S+)", ln)
        if m and m.group(1) not in globs:
            globs.append(m.group(1))
    mapping, back = {}, {}
    mangled = []
    # mangled names (global or local) get hashed object names: the C++
    # Itanium forms only in --cxx mode, the Rust v0 forms always (they
    # are unambiguously compiler-generated and no C identifier in this
    # pipeline starts with _RN/_RI)
    pats = [RUST_MANGLED] + ([MANGLED] if cxx else [])
    for ln in lines:
        for code, piece in split_code(ln):
            if code:
                for pat in pats:
                    for s in pat.findall(piece):
                        if s not in mangled:
                            mangled.append(s)
    for g in mangled:
        o = cxx_name(g)
        if o in back and back[o] != g:
            raise CompileError("C++ names %s and %s both map to object name %s" % (back[o], g, o))
        back[o] = g
        mapping[g] = o
    for g in globs:
        if g == "__main" or g in mapping:
            continue
        o = names.get(g) or dec_name(g)
        if not OBJ_OK.match(o):
            raise CompileError("name %s maps to %r which is not a valid object name" % (g, o))
        if o in back and back[o] != g:
            raise CompileError("C names %s and %s both map to object name %s"
                               % (back[o], g, o))
        back[o] = g
        mapping[g] = o

    for g, o in names.items():          # helpers the compiler calls implicitly
        mapping.setdefault(g, o)

    def sub(m):
        t = m.group(0)
        if t in mapping:
            return mapping[t]
        base, dot, tail = t.partition(".")       # a clone of a mangled function (f.constprop.0, f.isra.1, f.part.2): its own name
        if dot and base in mapping:
            return mapping[base] + "." + tail
        return t

    if dec_main and "main" in globs:
        mapping["main"] = "G$MAIN"
        back["G$MAIN"] = "main"
    out = [".TITLE\t%s" % title[:6].upper(), ".IDENT\t/V1.0  /"]
    if dec_main and "main" in globs:
        out.append("\t.GLOBL\tC$MAIN")       # makes the linker pull DEC's startup out of CEISRSX (C$MAI would pass no argc/argv)
    ctors = [g for g in mangled if g.startswith("_GLOBAL__I_")]
    dtors = [g for g in mangled if g.startswith("_GLOBAL__D_")]
    for g in mangled:
        out.append("; %s = %s" % (mapping[g], g))
    debug = None                       # (section, lines) while inside a GCC .debug_* section
    def flush_debug():
        nonlocal debug
        if debug:
            out.extend(dwarfmac.encode_section(*debug))
        debug = None
    for ln in lines:
        m = re.match(r"\s*\.psect\s+(\.debug_\w+)", ln)
        if m:
            flush_debug()
            debug = (m.group(1), [])
            continue
        if debug is not None:
            if re.match(r"\s*\.psect\b", ln) or re.match(r"\s*\.end\b", ln):
                flush_debug()           # fall through: ordinary psect switch or the end
            else:
                if ln.strip():
                    debug[1].append("".join(TOKEN.sub(sub, t) if code else t for code, t in split_code(ln)))
                continue
        if re.match(r"\s*\.title\b", ln):
            continue
        if re.match(r"\s*jsr\s+pc,__main\b", ln):
            continue
        m = re.match(r"\s*\.globl\s+\*?(\S+)", ln)
        if m:
            if m.group(1) in mapping:
                out.append("\t.globl\t%s" % mapping[m.group(1)])
            continue
        m = re.match(r"(\s*)\.psect\s+([\w.]+)(.*)$", ln)
        if m:
            if m.group(2) not in PSECTS:
                raise CompileError("unknown psect %r" % m.group(2))
            out.append("\t.even")          # the task builder joins a psect's pieces byte by byte: keep each piece even
            out.append("\t.psect\t%s" % PSECTS[m.group(2)])
            continue
        if re.match(r"\s*\.end\b", ln):
            out.append("\t.even")
        out.append("".join(TOKEN.sub(sub, t) if code else t
                           for code, t in split_code(ln)))
    flush_debug()
    if not any(re.match(r"\s*\.end\b", ln) for ln in lines):
        out.append("\t.even")
    if ctors or dtors:       # START walks $CTORA..$CTORZ and calls each module's static constructors
        table = ["\t.psect\t$CTORS,RO,D,GBL,REL,CON"] + ["\t.word\t%s" % mapping[g] for g in ctors]
        if dtors:
            table += ["\t.psect\t$DTORS,RO,D,GBL,REL,CON"] + ["\t.word\t%s" % mapping[g] for g in dtors]
        end = [i for i, ln in enumerate(out) if re.match(r"\s*\.end\b", ln)]
        if end:
            out[end[-1]:end[-1]] = table
        else:
            out.extend(table)
    return "\n".join(out) + "\n"


def is_cxx(src):
    return src.endswith(CXX_SUFFIXES)


def driver_for(src):
    return "xg++" if is_cxx(src) else "xgcc"


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    return r


def compile_file(src, obj, gcc_dir, macro11, incs, keep=False, flags=None, dec_main=False, deps=None):
    base = os.path.splitext(os.path.basename(src))[0]
    mac = os.path.splitext(obj)[0] + ".mac"
    cxx = is_cxx(src)
    if flags is None:
        flags = CXX_FLAGS if cxx else GCC_FLAGS
    r = run([os.path.join(gcc_dir, driver_for(src)), "-B" + gcc_dir + "/"] + flags
            + ["-I" + i for i in incs]
            + (["-MMD", "-MP", "-MF", deps, "-MT", obj] if deps else [])      # a make dependency file naming the object
            + ["-S", src, "-o", mac + ".gcc"])
    if r.returncode:
        raise CompileError("gcc failed:\n" + r.stderr)
    names = load_names(os.path.join(HERE, "rsxnames.def"))
    with open(mac + ".gcc") as f:
        text = transform(f.read(), names, base, dec_main, cxx=cxx)
    with open(mac, "w") as f:
        f.write(text)
    r = run([macro11, "-yus", "-ysl", "31", "-o", obj, "-l", os.path.splitext(obj)[0] + ".lst", mac])
    if r.returncode or "***ERROR" in r.stdout + r.stderr:
        raise CompileError("macro11 failed:\n" + r.stdout + r.stderr)
    if not keep:
        os.unlink(mac + ".gcc")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("src")
    p.add_argument("-o", dest="obj")
    p.add_argument("-I", dest="incs", action="append", default=[])
    p.add_argument("--gcc", default=os.environ.get("RSXCC_GCC"), help="dir with xgcc (or RSXCC_GCC)")
    p.add_argument("--macro11", default=os.environ.get("MACRO11", "macro11"))
    p.add_argument("--keep", action="store_true")
    p.add_argument("--dec-main", action="store_true",
                   help="program runs on DEC C's runtime: main becomes G$MAIN (called by the MAIN shim in GCC.OLB)"
                        " and the module references C$MAIN so DEC's startup (with argc/argv) is linked")
    p.add_argument("--deps", metavar="FILE", help="also write a make dependency file (gcc -MMD) for the object")
    p.add_argument("--cflag", action="append", default=[], metavar="FLAG",
                   help="extra compiler flag (repeatable), e.g. --cflag=-std=gnu89 for K&R sources")
    p.add_argument("-O", dest="opt", default="s", help="optimization level (default s)")
    a = p.parse_args(argv)
    if not a.gcc:
        p.error("--gcc or RSXCC_GCC required")
    obj = a.obj or os.path.splitext(a.src)[0] + ".obj"
    try:
        compile_file(a.src, obj, a.gcc, a.macro11, a.incs, a.keep,
                     flags=[f for f in (CXX_FLAGS if is_cxx(a.src) else GCC_FLAGS) if f != "-Os"] + ["-O" + a.opt] + a.cflag, dec_main=a.dec_main, deps=a.deps)
    except CompileError as e:
        print("rsxcc: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
