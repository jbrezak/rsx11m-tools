#!/usr/bin/env python3
"""mapsize.py MAP...: what each library adds to a task, from the LINK11/TKB memory allocation map.

Every module contribution line of the map ("address length(octal) length(dec). module ident file") is attributed to its file and to
the space of its psect (I = instruction space, D = data space).  The output is one row per task: bytes of I and D space by library
(the GCC runtime library GCC.OLB, the executive's SYSLIB, anything else = the program's own objects) and, with --modules, the modules
of GCC.OLB one by one.  Use it to keep the C++ runtime and RSXTL lean: a class that costs code in every task shows up here.
"""
import argparse
import json
import os
import re
import sys

SECTION = re.compile(r"^(\S+)\s*:\((\w+),(\w),")
MODULE = re.compile(r"^\s+([0-7]{6}) ([0-7]{6}) +(\d+)\. +(\S+) +(\S+) +(\S+?)(?:;\d+)?\s*$")


def parse(path):
    """-> {(space, file): bytes}, {(space, module): bytes} for GCC.OLB, per-module list in map order."""
    by_file, by_module = {}, {}
    space = None
    with open(path, errors="replace") as f:
        for line in f:
            m = SECTION.match(line)
            if m:
                space = m.group(3)
                continue
            m = MODULE.match(line)
            if m and space in ("I", "D"):
                length = int(m.group(2), 8)
                fname = m.group(6).upper()
                by_file[(space, fname)] = by_file.get((space, fname), 0) + length
                if fname == "GCC.OLB":
                    k = (space, m.group(4))
                    by_module[k] = by_module.get(k, 0) + length
    return by_file, by_module


def summary(path):
    by_file, by_module = parse(path)
    row = {"task": os.path.splitext(os.path.basename(path))[0].upper()}
    for space in ("I", "D"):
        gcc = by_file.get((space, "GCC.OLB"), 0)
        sysl = by_file.get((space, "SYSLIB.OLB"), 0)
        total = sum(v for (s, _), v in by_file.items() if s == space)
        row[space] = {"gcc": gcc, "syslib": sysl, "own": total - gcc - sysl, "total": total}
    row["modules"] = {"%s:%s" % k: v for k, v in sorted(by_module.items())}
    return row


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("maps", nargs="+")
    ap.add_argument("--modules", action="store_true", help="list the GCC.OLB modules of each task")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rows = [summary(p) for p in a.maps]
    if a.json:
        json.dump(rows, sys.stdout, indent=1)
        print()
        return 0
    print("%-10s %8s %8s %8s %8s   %8s %8s %8s %8s" % ("task", "I gcc", "I syslib", "I own", "I total", "D gcc", "D syslib", "D own", "D total"))
    for r in rows:
        i, d = r["I"], r["D"]
        print("%-10s %8d %8d %8d %8d   %8d %8d %8d %8d" % (r["task"], i["gcc"], i["syslib"], i["own"], i["total"], d["gcc"], d["syslib"], d["own"], d["total"]))
        if a.modules:
            for k, v in sorted(r["modules"].items(), key=lambda kv: -kv[1]):
                print("    %-16s %6d" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
