#!/usr/bin/env python3
"""List the sources that more than one target of a model compiles with different
options, i.e. the places where a flat build directory (one object per source)
would give two targets the same object name for different code.

An object is a variant when the targets differ in macFlags, toolchainFlags or a
configuration's macFlags (they change the code generated). A difference only in
macroLibraries is reported separately: it changes which macros can be found, not
normally what they expand to.

usage: audit_variants.py [--json] MODEL [MODEL...]
"""
import collections, json, os, sys


# macFlags that change only the listing, not the object
LISTING_ONLY = {"cr", "en", "en:dbg"}


def code_flags(flags):
    """macFlags with the listing-only (and legacy no-op) switches removed."""
    kept = [f for f in str(flags or "").replace("/", " ").split() if f.lower() not in LISTING_ONLY]
    return " ".join(kept) or None


def options(target):
    cfg = {name: code_flags((c or {}).get("macFlags")) for name, c in (target.get("configs") or {}).items()
           if code_flags((c or {}).get("macFlags"))}
    return json.dumps({"macFlags": code_flags(target.get("macFlags")),
                       "toolchainFlags": target.get("toolchainFlags"),
                       "configMacFlags": cfg}, sort_keys=True)


def audit(model):
    """-> list of dicts: root, source, kind ('options' | 'libraries'), groups {signature: [targets]}"""
    by_source = collections.defaultdict(list)
    for t in model.get("targets", []):
        for s in t.get("sources") or []:
            if isinstance(s, str):
                by_source[(t.get("remoteRoot"), os.path.basename(s).lower())].append(t)
    found = []
    for (root, base), targets in sorted(by_source.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        if len(targets) < 2:
            continue
        opts = collections.defaultdict(list)
        libs = collections.defaultdict(list)
        for t in targets:
            opts[options(t)].append(t["name"])
            libs[json.dumps(t.get("macroLibraries") or [])].append(t["name"])
        if len(opts) > 1:
            found.append({"root": root, "source": base, "kind": "options", "groups": dict(opts)})
        elif len(libs) > 1:
            found.append({"root": root, "source": base, "kind": "libraries", "groups": dict(libs)})
    return found


def main(argv):
    as_json = "--json" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if not paths:
        print(__doc__); return 2
    out = {}
    for p in paths:
        out[p] = audit(json.load(open(p)))
    if as_json:
        print(json.dumps(out, indent=1)); return 0
    for p, found in out.items():
        n_opt = sum(1 for f in found if f["kind"] == "options")
        print(f"{p}: {n_opt} sources with differing options, {len(found) - n_opt} with differing macro libraries only")
        for f in found:
            if f["kind"] != "options":
                continue
            print(f"  {f['root']} {f['source']}")
            for sig, names in f["groups"].items():
                print(f"      {sig}  <- {', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
