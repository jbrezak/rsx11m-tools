#!/usr/bin/env python3
"""mke2make: run an mkegen makefile with the cross tools.

mkegen writes MKE makefiles for the target (MAC, TKB, LBR commands). The same
file, in the same directory of the build tree, is translated here into a GNU
make file that runs macro11, link11 and lbr.py in place:

    MAC o,l=[lib/ML,][pre/PA:1,]src  ->  macro11 -o o -l l -m lib [-s sys] pre src
    TKB @x.TKB                       ->  link11 --tkb x.tkb      (cwd = the directory)
    LBR x.OLB/CR + /RP=m ...         ->  lbr.py create-olb x.olb m.obj ...
    LBR x.MLB/CR::::MAC + /RP=f.MAC  ->  lbr.py create -P x.mlb f.mac ...
    -PIP *.OBJ;*/DE                  ->  -rm -f *.obj
    CC x.C                           ->  rsxcc.py --deps x.d -I . [-I PDP11C$INCLUDE] -o x.obj x.c   (-include x.d)

All file names become lower case (the host tree is lower case). BP2/OLD/COMPILE
(BASIC-PLUS-2) have no cross tool: their rules are kept, with a recipe that says so.

    mke2make.py makefile -o xmake.mk --volume ROOT [--map LOGICAL=DIR]
        [--mlb-root DIR] [--source-root DIR] [--syslib FILE] [--lib-dir DIR]
        [--macro11 CMD] [--link11 CMD] [--lbr CMD]
        [--rsxcc "python3 rsxcc.py --gcc DIR"] [--c-flags "--dec-main ..."] [--c-inc DIR]

Without --rsxcc a CC rule has no cross tool: like BP2, it and everything made from it is skipped. The logical
PDP11C$INCLUDE (--map PDP11C$INCLUDE=DIR[:DIR]) names DEC C's include directories and becomes -I.
"""
import argparse
import os
import re
import sys
from typing import Dict, List, Optional, Tuple


class Rule:
    def __init__(self, targets: str, deps: str):
        self.targets, self.deps, self.commands = targets, deps, []   # commands: list of list[str] (input lines)


def parse(text: str):
    """-> items: ('raw', line) | ('rule', Rule)"""
    lines = text.replace("\r", "").split("\n")
    items, i = [], 0
    rule: Optional[Rule] = None
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.startswith("\t"):
            cmd = [line[1:]]
            if re.match(r"\s*(MAC|TKB|LBR)\s+@\s*$", cmd[0]) or cmd[0].strip() == "MAC @":
                while i < len(lines):          # input lines up to ^Z
                    nxt = lines[i].lstrip("\t")
                    i += 1
                    if nxt.strip() == "^Z":
                        break
                    cmd.append(nxt)
            if rule is not None:
                rule.commands.append(cmd)
            continue
        while line.rstrip().endswith("\\") and i < len(lines):
            line = line.rstrip()[:-1] + " " + lines[i].strip()
            i += 1
        if re.match(r"^[A-Za-z0-9_$.\-\s]+:(?!=)", line) and "=" not in line.split(":")[0]:
            t, _, d = line.partition(":")
            rule = Rule(t.strip(), d.strip())
            items.append(("rule", rule))
        else:
            rule = None
            items.append(("raw", line))
    return items


def low(s: str) -> str:
    """lower-case file names, keep $(VARIABLE) references; NAME. (empty extension) is the file NAME"""
    s = re.sub(r"(?<=[\w$)])\.(?=\s|$)", "", s)
    return re.sub(r"(\$\([^)]*\))|([^$]+)|(\$)", lambda m: m.group(1) or (m.group(2).lower() if m.group(2) else m.group(3)), s)


def split_commas(s: str) -> List[str]:
    """split on commas outside [ ] (a directory is [1,1])"""
    out, cur, depth = [], "", 0
    for c in s:
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
        if c == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
    return out + [cur]


class Tr:
    def __init__(self, a):
        self.a = a
        self.maps = dict(m.split("=", 1) for m in a.map)
        self.warn: List[str] = []
        self.targets = set()
        self.skipped = set()
        self.extra_deps: List[str] = []
        self.after: List[str] = []         # lines that follow the rule being written (-include of dependency files)

    def find(self, dirs, name, exts) -> Optional[str]:
        for d in dirs:
            if not os.path.isdir(d):
                continue
            listing = {f.lower(): f for f in os.listdir(d)}
            for e in exts:
                for cand in (name + e):
                    pass
                f = listing.get((name + e).lower())
                if f:
                    return os.path.join(d, f)
        return None

    def include_dirs(self) -> List[str]:
        """where .INCLUDE /LB:[11,10]NAME/ and friends are searched: the system sources"""
        root = self.a.source_root
        if not root or not os.path.isdir(root):
            return []
        return [os.path.join(root, d) for d in sorted(os.listdir(root))
                if os.path.isdir(os.path.join(root, d))] + [root]

    def declared_libraries(self, files: List[str]) -> List[Tuple[str, str, str]]:
        """.LIBRARY names in the sources and what they .INCLUDE (same directory)"""
        seen, names, todo = set(), [], list(files)
        while todo:
            f = todo.pop()
            if f in seen or not os.path.isfile(f):
                continue
            seen.add(f)
            try:
                text = open(f, encoding="latin-1").read()
            except OSError:
                continue
            for m in re.finditer(r"^\s*\.LIBRARY\s+/?[\"']?(?:([\w$]+):)?(?:\[([^\]]*)\])?([\w$]+)", text, re.I | re.M):
                names.append((m.group(3).lower(), (m.group(1) or "").upper(), (m.group(2) or "").lower()))
            for m in re.finditer(r"^\s*\.INCLUDE\s+[/\"']([^/\"']+)", text, re.I | re.M):
                inc = (m.group(1).split(":")[-1].split("]")[-1]).lower()
                q = self.find([os.path.dirname(f) or "."], inc, [""])
                if q:
                    todo.append(q)
        return names

    def spec(self, raw: str) -> Tuple[str, str, str, str]:
        """DEV:[dir]name.ext/switch -> (device, dir, name, ext, switch) pieces"""
        sw = ""
        if "/" in raw:
            raw, sw = raw.split("/", 1)
        dev = d = ""
        if ":" in raw:
            dev, raw = raw.split(":", 1)
        m = re.match(r"\[([^\]]*)\](.*)", raw)
        if m:
            d, raw = m.group(1), m.group(2)
        name, ext = (raw.rsplit(".", 1) + [""])[:2] if "." in raw else (raw, "")
        return dev.upper(), d.lower(), name.lower(), ("." + ext.lower()) if ext else "", sw.upper()

    def where(self, dev: str, d: str) -> List[str]:
        """host directories a device:[dir] names"""
        m = re.match(r"(\d+),(\d+)$", d)
        if dev in ("LB", "") and m:
            uic = "%03d%03d" % (int(m.group(1)), int(m.group(2)))
            return [os.path.join(r, u) for r in (self.a.mlb_root, self.a.source_root, self.a.lib_dir)
                    for u in (uic, "")]
        if dev in self.maps:
            return [self.maps[dev]] + ([os.path.join(self.maps[dev], d)] if d else [])
        if dev in ("SY", "LB", ""):
            if d:
                m = re.match(r"(\d+),(\d+)$", d)
                sub = "%03d%03d" % (int(m.group(1)), int(m.group(2))) if m else d
                return [os.path.join(self.a.volume, sub)]
            return ["."]
        return ["."]

    def bp2(self, r) -> List[str]:
        """BP2 / OLD / COMPILE of one rule: compile the .B2S dependency with bp2c, then assemble"""
        deps = low(r.deps).split()
        src = next((d for d in deps if d.endswith(".b2s")), None)
        target = low(r.targets).split()[0]
        stem = target.rsplit(".", 1)[0]
        variant = 0
        for c in r.commands:
            m = re.search(r"/VARIANT:(\d+)", " ".join(c), re.I)
            if m:
                variant = int(m.group(1))
        if src is None:
            return ["\t@echo 'BP2: no .B2S dependency for %s'; false" % target]
        incs = " ".join("-I %s" % d for d in ["."] + list(getattr(self.a, "bp2_inc", []) or []))
        return ["\t$(BP2C) %s %s --variant %d -o %s.mac" % (src, incs, variant, stem),
                "\t$(MACRO11) -yus -o %s -l %s.lst %s.mac" % (target, stem, stem)]

    def cc(self, r: Rule, cmd: List[str]) -> List[str]:
        """CC src.C: compile with rsxcc.py; the compiler writes a dependency file that the makefile includes"""
        words = [w for w in re.sub(r"^CC\b", "", cmd[0].strip()).split() if not w.startswith("/")]
        words = [w.split("/")[0] for w in words]
        target = next((t for t in low(r.targets).split() if t.endswith(".obj")), None)
        src = low(words[0]) if words else ""
        if not src:
            return ["\t@echo 'CC: no source in %s'; false" % cmd[0].strip().replace("'", "")]
        if "." not in src:
            src += ".c"
        obj = target or src.rsplit(".", 1)[0] + ".obj"
        dep = obj.rsplit(".", 1)[0] + ".d"
        incs = ["."] + [d for d in self.maps.get("PDP11C$INCLUDE", "").split(":") if d] + list(getattr(self.a, "c_inc", []) or [])
        flags = getattr(self.a, "c_flags", "")
        self.after.append("-include " + dep)
        return ["\t$(RSXCC) %s--deps %s %s -o %s %s" % (flags + " " if flags else "", dep,
                                                      " ".join("-I " + d for d in incs), obj, src)]

    def mac(self, cmd: List[str]) -> str:
        text = " ".join(l.strip().rstrip("-").strip() for l in cmd).strip()
        text = re.sub(r"^MAC\s+@?\s*", "", text)
        out, _, rhs = text.partition("=")
        outs = [o for o in split_commas(out) if o]
        obj = (outs[0].split("/")[0] + ".obj").lower() if outs else "a.obj"
        lst = (outs[1].split("/")[0] + ".lst").lower() if len(outs) > 1 else None
        libs, inputs = [], []
        for item in [i for i in split_commas(rhs) if i]:
            dev, d, name, ext, sw = self.spec(item)
            if sw.startswith("ML"):
                p = self.find(self.where(dev, d), name, [ext or ".mlb", ".sml", ".mlb"])
                if p:
                    libs.append(p)
                else:
                    self.warn.append("macro library not found: " + item)
            else:
                p = self.find(self.where(dev, d), name, [ext or ".mac", ".mac", ".inc"])
                inputs.append(p or (name + (ext or ".mac")))
                if not p:
                    self.warn.append("source not found: " + item)
        for n, ldev, ldir in self.declared_libraries([i for i in inputs if os.path.isfile(i)]):
            q = self.find([self.a.mlb_root], n, [".mlb", ".sml"])
            if q is None and (n + ".mlb") in self.targets:
                q = n + ".mlb"                    # built by this makefile: a prerequisite too
                self.extra_deps.append(q)
            if q is None and ldev in self.maps:
                q = self.find(self.where(ldev, ldir), n, [".mlb", ".sml"])    # a producer's library (CRYPTO$LIB:CRYPTO)
            if q is None and ldir and ldev in ("SY", "LB", ""):
                # a library another makefile of the build tree produces (SY:[X11]X11.MLB)
                for d in self.where(ldev, ldir):
                    if os.path.isdir(d):
                        q = os.path.relpath(os.path.join(d, n + ".mlb"))
                        self.extra_deps.append(q)
                        break
            if q and q not in libs:
                libs.append(q)
        flags = " ".join(["-m " + l for l in libs] + (["-s " + self.a.syslib] if self.a.syslib else []))
        lflag = " -l " + lst if lst else ""
        incs = self.include_dirs()
        if incs:
            flags += " -I " + ":".join(incs)
        envs = " ".join("'%s'=%s" % (k.replace("$", "$$"), v) for k, v in sorted(self.maps.items()))
        run = ("%s$(MACRO11) -o %s%s %s %s" % ("env " + envs + " " if envs else "", obj, lflag, flags,
                                               " ".join(inputs))).replace("  ", " ")
        gone = obj + (" " + lst if lst else "")
        return "%s || { rm -f %s; exit 1; }" % (run, gone)

    def env(self) -> str:
        parts = []
        if self.a.lib_dir:
            parts.append("'LB'=%s" % self.a.lib_dir)
        parts.append("'SY'=%s" % self.a.volume)
        for k, v in sorted(self.maps.items()):
            parts.append("'%s'=%s" % (k.replace("$", "$$"), v))
        return "env " + " ".join(parts)

    def package_deps(self, deps: str) -> List[str]:
        """payload dependencies of a package: this makefile's targets, and built files of any tree directory"""
        found = []
        for d in deps.split():
            if d in self.targets or os.path.exists(d):
                found.append(d)
                continue
            for sub in sorted(os.listdir(self.a.volume)) if os.path.isdir(self.a.volume) else []:
                if sub.startswith("."):
                    continue
                q = os.path.join(self.a.volume, sub, d)
                if os.path.isfile(q):
                    found.append(os.path.relpath(q))
                    break
        return found

    def mkrpm(self, r: Rule, name: str) -> str:
        pkg = low(r.targets).split()[0]
        subdirs = [os.path.join(self.a.volume, d) for d in sorted(os.listdir(self.a.volume))
                   if not d.startswith(".") and os.path.isdir(os.path.join(self.a.volume, d))] if os.path.isdir(self.a.volume) else []
        search = " ".join("--search " + d for d in ["."] + subdirs)
        return ("$(MKPKG) %s.rpm -o %s --lbr $(LBRPY) %s >/dev/null && $(MKPKG) --verify %s --lbr $(LBRPY)"
                " || { rm -f %s; exit 1; }" % (name, pkg, search, pkg, pkg))

    def rule(self, r: Rule) -> List[str]:
        self.extra_deps = []
        self.after = []
        if any((c[0].split() or [""])[0] == "MKRPM" for c in r.commands):
            out = ["%s: %s" % (low(r.targets), " ".join(self.package_deps(low(r.deps))))]
        else:
            out = ["%s: %s" % (low(r.targets), low(r.deps))]
        if set(low(r.targets).split()) & self.skipped:
            return out + ["\t@echo 'skipped %s: no cross toolchain'" % low(r.targets).split()[0]]
        libs: Dict[str, Tuple[str, List[str]]] = {}   # lib -> (kind, modules)
        order: List[str] = []
        for cmd in r.commands:
            head = cmd[0].strip()
            verb = head.split()[0] if head else ""
            if re.match(r"CC(?:/\S*)?(?:\s|$)", head):
                out += self.cc(r, cmd)
            elif verb in ("MAC",):
                out.append("\t" + self.mac(cmd))
            elif verb == "TKB":
                m = re.match(r"TKB\s+@(\S+)", head)
                out.append("\t%s $(LINK11) --tkb %s" % (self.env(), low(m.group(1)) if m else "?"))
            elif verb == "LBR":
                m = re.match(r"LBR\s+(\S+?)/(CR(?::*(\w*))?|RP=(\S+))", head)
                if not m:
                    out.append("\t@echo 'unsupported: %s'; false" % head)
                    continue
                lib = m.group(1).lower()
                if m.group(2).startswith("CR"):
                    libs[lib] = ("mlb" if m.group(3) == "MAC" else "olb", [])
                    order.append(lib)
                else:
                    mod = m.group(4).lower()
                    kind = libs.get(lib, ("olb", []))[0]
                    libs.setdefault(lib, (kind, []))[1].append(mod if "." in mod else mod + ".obj")
            elif verb == "MKRPM":
                out.append("\t" + self.mkrpm(r, head.split()[1].lower() if len(head.split()) > 1 else ""))
            elif verb in ("BP2", "OLD", "COMPILE"):
                if verb == "OLD" or not getattr(self.a, "bp2c", ""):
                    if not getattr(self.a, "bp2c", ""):
                        out.append("\t@echo 'no cross toolchain for %s'; false" % verb)
                    continue
                if any(l.startswith("\t$(BP2C)") for l in out):
                    continue
                out += self.bp2(r)
            elif verb.startswith("-PIP") or verb == "PIP":
                pats = re.findall(r"(\*\.\w+);\*/DE", head, re.I)
                out.append("\t-rm -f %s" % " ".join(p.lower() for p in pats))
            else:
                out.append("\t@echo 'unsupported: %s'; false" % head.replace("'", ""))
        out += self.after
        if self.extra_deps:
            out[0] += " " + " ".join(dict.fromkeys(self.extra_deps))
        for lib in order:
            kind, mods = libs[lib]
            if kind == "mlb":
                out.append("\t$(LBR) create -P %s %s" % (lib, " ".join(mods)))
            else:
                out.append("\t$(LBR) create-olb %s %s" % (lib, " ".join(mods)))
        return out


def translate(text: str, a) -> Tuple[str, List[str]]:
    tr = Tr(a)
    items = parse(text)
    rules = [v for kind, v in items if kind == "rule"]
    variables = {}
    for kind, v in items:
        if kind == "raw" and re.match(r"^[A-Za-z0-9_]+\s*=", v):
            n, _, val = v.partition("=")
            variables[n.strip()] = low(val.strip())

    def deps_of(r) -> List[str]:
        d = low(r.deps)
        for _ in range(5):
            d = re.sub(r"\$\((\w+)\)", lambda m: variables.get(m.group(1), ""), d)
        return d.split()
    for v in rules:
        tr.targets.update(low(v.targets).split())
    # no cross toolchain for BP2/OLD/COMPILE: those targets, and everything made from them, are skipped
    for v in rules:
        if not getattr(a, "bp2c", "") and any((c[0].split() or [""])[0] in ("BP2", "OLD", "COMPILE")
                                              for c in v.commands):
            tr.skipped.update(low(v.targets).split())
    if not getattr(a, "rsxcc", ""):
        for v in rules:
            if any(re.match(r"CC(?:/\S*)?(?:\s|$)", c[0].strip()) for c in v.commands):
                tr.skipped.update(low(v.targets).split())
    while True:
        more = {t for v in rules if any(d in tr.skipped for d in deps_of(v))
                for t in low(v.targets).split()} - tr.skipped
        if not more:
            break
        tr.skipped |= more
    out = ["# generated by mke2make.py from the mke makefile; do not edit",
           "MACRO11 ?= %s" % a.macro11, "LINK11 ?= %s" % a.link11, "LBR ?= %s" % a.lbr,
           "MKPKG ?= %s" % getattr(a, "mkpkg", ""), "BP2C ?= %s" % getattr(a, "bp2c", ""), "LBRPY ?= %s" % getattr(a, "lbrpy", "")]
    if getattr(a, "rsxcc", ""):
        out.append("RSXCC ?= %s" % a.rsxcc)
    out.append("")
    for kind, v in parse(text):
        if kind == "raw":
            if re.match(r"^[A-Za-z0-9_]+\s*=", v):
                n, _, val = v.partition("=")
                out.append("%s = %s" % (n.strip(), low(val.strip())))
            elif v.startswith(";"):
                out.append("#" + v[1:])
            else:
                out.append(v)
        else:
            out += tr.rule(v) + [""]
    out.append(".DELETE_ON_ERROR:")
    out.append(".PHONY: all clean")
    return "\n".join(out) + "\n", tr.warn


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("makefile")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--volume", required=True, help="the tree root (SY:)")
    ap.add_argument("--map", action="append", default=[], metavar="LOGICAL=DIR")
    ap.add_argument("--mlb-root", default="")
    ap.add_argument("--source-root", default="")
    ap.add_argument("--syslib", default="", help="system macro library: a file, or a name found in --mlb-root")
    ap.add_argument("--lib-dir", default="")
    ap.add_argument("--macro11", default="macro11")
    ap.add_argument("--bp2c", default="", help="command that runs bp2c.py: BP2/OLD/COMPILE rules are built with it")
    ap.add_argument("--bp2-inc", action="append", default=[], help="directory searched for BP2 %%INCLUDE files")
    ap.add_argument("--link11", default="link11")
    ap.add_argument("--lbr", default="lbr.py")
    ap.add_argument("--mkpkg", default="", help="command that runs mkpkg.py (for MKRPM rules)")
    ap.add_argument("--lbrpy", default="", help="path of lbr.py, which mkpkg writes universal libraries with")
    ap.add_argument("--rsxcc", default="", help="command that runs rsxcc.py (with --gcc): CC rules are built with it")
    ap.add_argument("--c-flags", default="", help="extra rsxcc.py flags for every CC rule, e.g. --dec-main")
    ap.add_argument("--c-inc", action="append", default=[], metavar="DIR", help="extra include directory for CC rules")
    a = ap.parse_args(argv)
    if a.syslib and not os.path.isfile(a.syslib):
        a.syslib = Tr(a).find([a.mlb_root], a.syslib.lower(), [".sml", ".mlb"]) or ""
    text, warn = translate(open(a.makefile, encoding="utf-8", errors="replace").read(), a)
    open(a.output, "w", encoding="utf-8").write(text)
    for w in sorted(set(warn)):
        print("warning:", w, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
