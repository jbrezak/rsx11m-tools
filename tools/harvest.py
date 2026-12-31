#!/usr/bin/env python3
"""harvest.py - copy the system files a cross build needs (object libraries, resident libraries and their symbol
tables, macro libraries, include files, a few sources) from an RSX-11M system into a local directory.

The list of files comes from a manifest for the OS version, not from a project's build model: what a system provides
barely changes between installations, so the manifests are built in (tools/harvest/<version>.json).

    harvest.py --version 4.6 --source ~/net/target.lb --dest system/target.example [--check]
    harvest.py --print-name        the directory name for TARGET_HOST: canonical host name, no port

The source is a directory with one subdirectory per UIC (001001 for [1,1]), as the SMB share of the system shows it.

Manifest entries (all keys optional except from, and name or match):
    from      UIC directory on the system
    name      one file, any case          match   a glob, any case
    to        destination directory below --dest
    as        destination name (with name)       upper  upper-case the destination name   ext  force an extension
    optional  no complaint when it is missing    transform  a named conversion applied to the bytes
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

BUILTIN = Path(__file__).resolve().parent / "harvest"


class HarvestError(Exception):
    pass


class Report:
    def __init__(self) -> None:
        self.files: List[dict] = []
        self.missing: List[dict] = []
        self.rejected: List[dict] = []          # found, but not what the manifest says it is: not copied


def uic_dir(uic: str) -> str:
    """001001 -> [1,1]"""
    return "[%d,%d]" % (int(uic[:3]), int(uic[3:]))


class DirSource:
    """a directory with one subdirectory per UIC (the mounted share)"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def names(self, uic: str) -> List[str]:
        d = self.root / uic
        return sorted(os.listdir(d)) if d.is_dir() else []

    def read(self, uic: str, name: str, binary: Optional[bool] = None) -> bytes:
        return (self.root / uic / name).read_bytes()


class TransportSource:
    """a file transport of rsxtest (ftp or mount): list(LB:[g,m]) and get(remote, local, binary)"""

    def __init__(self, transport) -> None:
        self.t = transport

    def names(self, uic: str) -> List[str]:
        return sorted(n.split(";")[0] for n in self.t.list("LB:" + uic_dir(uic)))

    def read(self, uic: str, name: str, binary: Optional[bool] = None) -> bytes:
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            local = Path(d) / "f"
            self.t.get("LB:%s%s" % (uic_dir(uic), name), local, binary=binary)
            return local.read_bytes()


def as_source(x):
    return x if hasattr(x, "names") else DirSource(Path(x))


def is_lbr(data: bytes) -> bool:
    return len(data) >= 2 and data[0] == 1 and data[1] == 2


def valid_ascii(data: bytes, allow=(9, 10, 12, 13)) -> bool:
    return bool(data) and not any(b > 127 or (b < 32 and b not in allow) for b in data)


def valid_macro_text(data: bytes) -> bool:
    return (not any(b not in (9, 10, 12, 13, 14, 0) and (b < 32 or b > 126) for b in data)
            and re.search(rb"^\s*\.MACRO\s+\S+", data, re.I | re.M) is not None)


def entry_from_spec(spec: str) -> dict:
    """LB:[11,10]NAME.MAC -> a manifest entry (the extension passes the system sources a project names)"""
    m = re.match(r"^(?:LB:)?\[(\d+),(\d+)\]([A-Z0-9$%._-]+?)(?:;\d+)?$", spec.strip(), re.I)
    if not m:
        raise HarvestError("cannot read %r: expected LB:[g,m]NAME.EXT" % spec)
    uic = "%03d%03d" % (int(m.group(1)), int(m.group(2)))
    name = m.group(3)
    ext = os.path.splitext(name)[1].lower()
    if ext in (".mlb", ".sml"):
        return {"from": uic, "name": name, "to": "mlb", "kind": "macrolib", "upper": True}
    if ext in (".mac", ".b2s", ".h", ".mcr"):
        return {"from": uic, "name": name, "to": ("sources/" if ext == ".mac" else "include/") + uic, "check": "ascii", "upper": True}
    return {"from": uic, "name": name, "to": "olb"}


def builtin_versions() -> List[str]:
    return sorted(p.stem for p in BUILTIN.glob("*.json"))


def load_manifest(spec: str) -> dict:
    """a built-in version ('4.6') or the path of a manifest file"""
    p = BUILTIN / (spec + ".json")
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    if Path(spec).is_file():
        return json.loads(Path(spec).read_text(encoding="utf-8"))
    raise HarvestError("unknown version or manifest %r (built in: %s)" % (spec, ", ".join(builtin_versions()) or "none"))


def _dest_name(entry: dict, found: str) -> str:
    name = entry.get("as") or found
    if entry.get("ext"):
        name = os.path.splitext(name)[0] + entry["ext"]
    if entry.get("upper"):
        name = name.upper()
    return name


def _tools_revision() -> Optional[str]:
    """the short git revision of the tools doing the harvest, when they are a checkout"""
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def harvest(manifest: dict, source, dest: Path, transforms: Optional[Dict[str, Callable[[bytes], bytes]]] = None,
            check: bool = False, extra: Optional[List[dict]] = None, when: Optional[str] = None) -> Report:
    transforms = transforms or {}
    src, dest = as_source(source), Path(dest)
    rep = Report()
    for entry in list(manifest.get("files", [])) + list(extra or []):
        if entry.get("transform") and entry["transform"] not in transforms:
            raise HarvestError("unknown transform %r" % entry["transform"])
        have = src.names(entry["from"])
        if "match" in entry:
            found = [n for n in have if fnmatch.fnmatch(n.lower(), entry["match"].lower())]
        else:
            found = [n for n in have if n.lower() == entry["name"].lower()]
        if not found:
            if not entry.get("optional"):
                rep.missing.append({"from": entry["from"], "name": entry.get("name") or entry.get("match")})
            continue
        for n in found:
            force_ext = entry.get("ext")
            if entry.get("kind") == "macrolib":
                data = src.read(entry["from"], n, True)           # block mode first: a binary LBR library
                if is_lbr(data):
                    force_ext = ".MLB"
                else:
                    data = src.read(entry["from"], n, False)      # else an extracted text library
                    if not valid_macro_text(data):
                        rep.rejected.append({"name": n, "from": entry["from"], "why": "neither an LBR library nor macro text"})
                        continue
                    force_ext = ".SML"
            elif entry.get("check") == "ascii":
                data = src.read(entry["from"], n, False)
                if not valid_ascii(data):
                    rep.rejected.append({"name": n, "from": entry["from"], "why": "empty or not ASCII text"})
                    continue
                data = data.replace(b"\r\n", b"\n")      # the mount gives CR LF, ftp ASCII mode LF: store one form
            else:
                data = src.read(entry["from"], n)
            if entry.get("transform"):
                data = transforms[entry["transform"]](data)
            rel = "%s/%s" % (entry["to"], _dest_name(dict(entry, ext=force_ext), n))
            if not check:
                out = dest / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            rep.files.append({"dest": rel, "source": "%s/%s" % (entry["from"], n), "sha256": hashlib.sha256(data).hexdigest(),
                              "size": len(data), "transform": entry.get("transform")})
    if not check:
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "MANIFEST").write_text("".join("%s  %s  %s\n" % (f["sha256"][:16], f["dest"], f["source"]) for f in rep.files))
        # what the system was and when it was read: the provenance of every file (tools/systemlibs.py carries it into tools/system).
        # No machine name: this record ends up in public repositories.
        import datetime
        (dest / "HARVEST.json").write_text(json.dumps({
            "schema": 1, "os": manifest.get("os"), "os_version": manifest.get("version"),
            "date": when or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
            "tools_revision": _tools_revision(),
            "manifest_sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest(),
            "files": rep.files}, indent=1) + "\n")
    return rep


def default_transforms() -> Dict[str, Callable[[bytes], bytes]]:
    """reframe-obj: ODT objects lose their record counts over the share; link11's reframe_obj.py rebuilds them"""
    out: Dict[str, Callable[[bytes], bytes]] = {}
    here = Path(__file__).resolve().parent.parent / "link11" / "tools"
    if (here / "reframe_obj.py").is_file():
        sys.path.insert(0, str(here))
        import reframe_obj  # type: ignore
        out["reframe-obj"] = reframe_obj.reframe
    return out


def open_source(spec: str, env) -> "TransportSource | DirSource":
    """a directory; file:///mount (with ftp as the fallback when the target host is known); ftp://host[:port];
    or, with no spec, the root's TARGET_FILES (as xtest uses it)"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import rsxtest
    if spec and "://" not in spec:
        return DirSource(Path(spec))
    cfg = rsxtest.Config(dict(env), Path("."))
    url = spec or cfg.files
    return TransportSource(rsxtest.open_files(url, cfg, lambda m: print("harvest: " + m, file=sys.stderr)))


def canonical_host(host: str, forward=None, reverse=None) -> str:
    """the host's canonical name, lower case, no trailing dot: the reverse lookup of its address when that works,
    else the name the forward lookup gives, else the name as given"""
    import socket

    def default_forward(h: str):
        ai = socket.getaddrinfo(h, None, flags=socket.AI_CANONNAME)
        return ai[0][3], ai[0][4][0]

    def default_reverse(ip: str) -> str:
        return socket.gethostbyaddr(ip)[0]

    forward = forward or default_forward
    reverse = reverse or default_reverse
    try:
        canon, ip = forward(host)
    except OSError:
        return host.lower().rstrip(".")
    try:
        name = reverse(ip)
        if name:
            return name.lower().rstrip(".")
    except OSError:
        pass
    return (canon or host).lower().rstrip(".")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", default="4.6", help="built-in manifest (%s) or a manifest file" % ", ".join(builtin_versions()))
    ap.add_argument("--source", default="",
                    help="a directory with one subdirectory per UIC, file:///mount or ftp://host[:port] (default: TARGET_FILES). "
                         "A mount falls back to ftp when the share is down. TARGET_HOST/USER/PASSWORD come from the environment")
    ap.add_argument("--add", action="append", default=[], metavar="LB:[g,m]NAME.EXT",
                    help="one more file (repeatable): the system sources a project names, say")
    ap.add_argument("--dest", default="")
    ap.add_argument("--host", default="", help="the target host (default TARGET_HOST)")
    ap.add_argument("--print-name", action="store_true", help="print the directory name for this host (canonical, no port) and stop")
    ap.add_argument("--check", action="store_true", help="report what is there and what is missing; copy nothing")
    a = ap.parse_args(argv)
    if a.print_name:
        host = a.host or os.environ.get("TARGET_HOST", "")
        if not host:
            print("harvest: no host: use --host or TARGET_HOST", file=sys.stderr)
            return 2
        print(canonical_host(host))
        return 0
    if not a.dest:
        ap.error("--dest is required")
    try:
        m = load_manifest(a.version)
        source = open_source(a.source, os.environ)
        rep = harvest(m, source, Path(a.dest), default_transforms(), check=a.check, extra=[entry_from_spec(x) for x in a.add])
    except HarvestError as exc:
        print("harvest: %s" % exc, file=sys.stderr)
        return 2
    print("harvest: %d files%s, %d missing" % (len(rep.files), " (check only)" if a.check else "", len(rep.missing)))
    for mi in rep.missing:
        print("  missing: %s/%s" % (mi["from"], mi["name"]))
    for rj in rep.rejected:
        print("  rejected: %s/%s (%s)" % (rj["from"], rj["name"], rj["why"]))
    return 1 if rep.missing or rep.rejected else 0


if __name__ == "__main__":
    sys.exit(main())
