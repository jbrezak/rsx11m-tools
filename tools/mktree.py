#!/usr/bin/env python3
"""mktree: stage RSX-11M projects into one build tree shaped like the target.

    tree/<remoteroot>/   one directory per model remoteRoot (SY:[SMB] -> smb/),
                         flat, lower-case names: sources, generated .tkb command
                         files, the mkegen makefile(s) (makefile, <group>.mke),
                         hostBuild outputs -- and later what the build produces.

The tree is a Files-11 volume as a host directory: mount an image of it on an RSX
system and MKE builds in place; the cross tools build in place from the same
files. See doc/build-tree.md.

    mktree.py stage --tree TREE [--model M] [--workspace-root W] [--config REL]
                    [--debug TARGET,...] [--skip-hostbuild] [--no-mke]
    mktree.py clean --tree TREE [--dry-run]     remove everything not staged
    mktree.py list  --tree TREE                 what was staged, per model

The tree is staged in REL form (no ODT). A developer turns ODT on for the targets
being debugged with `--debug NAME,...` (their DBG configuration is used for those
targets only); the choice is remembered, `--debug none` clears it.

Staging many models into one tree is cumulative; each model's files are recorded
in TREE/.mktree/manifest.json so `clean` removes exactly the build products
(everything in a staged directory that is not a recorded input).  A file is only
rewritten when its content changed, so timestamps (and make) stay meaningful.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import mkegen  # noqa: E402
import releasegen as rg  # noqa: E402
from audit_variants import audit  # noqa: E402

MANIFEST = Path(".mktree") / "manifest.json"
NAME_MAX, TYPE_MAX = 9, 3


class TreeError(Exception):
    pass


def dir_name(remote_root: str) -> str:
    """The tree directory of a remoteRoot: [SMB] -> smb, [1,2] -> 001002 (as on the system volume)."""
    m = re.search(r"\[\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\]", remote_root or "")
    if m:
        return f"{int(m.group(1)):03d}{int(m.group(2)):03d}"
    return rg.remote_root_to_unix_name(remote_root)


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def put(src: Path, dest: Path) -> bool:
    """Copy src to dest when the content differs; keep the source's mtime. -> changed"""
    if dest.is_file() and dest.stat().st_size == src.stat().st_size and digest(dest) == digest(src):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return True


def put_text(text: str, dest: Path) -> bool:
    data = text.encode("utf-8")
    if dest.is_file() and dest.read_bytes() == data:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return True


def check_name(name: str, warnings: List[str]) -> None:
    stem, _, ext = name.rpartition(".")
    if not stem:
        stem, ext = name, ""
    if len(stem) > NAME_MAX or len(ext) > TYPE_MAX:
        warnings.append(f"{name}: longer than an ODS-1 name (name {NAME_MAX}, type {TYPE_MAX})")


def load_manifest(tree: Path) -> Dict[str, Any]:
    p = tree / MANIFEST
    if p.is_file():
        return json.loads(p.read_text())
    return {"models": {}}


def save_manifest(tree: Path, manifest: Dict[str, Any]) -> None:
    p = tree / MANIFEST
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")


def apply_debug(model: Dict[str, Any], names: List[str], config: str, warnings: List[str]) -> None:
    """Stage the named targets (or 'all') with their DBG settings (ODT) in a tree
    that is otherwise in `config` (REL): the DBG overlay replaces the config's."""
    wanted = {n.lower() for n in names}
    known = {str(t.get("name", "")).lower() for t in model["targets"] if isinstance(t, dict)}
    for n in sorted(wanted - known - {"all"}):
        warnings.append(f"--debug: no target named {n}")
    for t in model["targets"]:
        if not isinstance(t, dict) or not ({"all", str(t.get("name", "")).lower()} & wanted):
            continue
        dbg = next((v for k, v in (t.get("configs") or {}).items() if k.upper() == "DBG"), None)
        if dbg is None:
            if "all" not in wanted:
                warnings.append(f"--debug: target {t.get('name')} has no DBG configuration")
            continue
        configs = {k: v for k, v in (t.get("configs") or {}).items() if k.upper() != config.upper()}
        configs[config] = dbg
        t["configs"] = configs


def follow_object_renames(target: dict, renames: Dict[str, str], gdir: Path, workspace: Path) -> None:
    """A BP2 source compiled with different switches by two targets gets one object name per variant
    (mkegen), and a task made from a single source has its own object NAME.OBJ.  The files that name
    the object follow: the target's generated .TKB (NAME.OBJ) and its overlay .ODL (a factor SY:NAME).
    An overlay shared with another target is copied to NAME.ODL for this one, and the .TKB names that."""
    if not renames:
        return
    tkb_cfg = target.get("tkb") or {}
    artifact = rg.rsx_basename(str(target.get("output") or target.get("name") or "")).lower()
    tkb = gdir / (artifact + ".tkb")
    if tkb.is_file():
        text = tkb.read_text(encoding="utf-8", errors="replace")
        new = text
        for old, rep in renames.items():
            new = re.sub(r"(?<![A-Za-z0-9$.])%s(?=\.OBJ\b)" % re.escape(old), rep, new, flags=re.I)
        if new != text:
            tkb.write_text(new, encoding="utf-8")
    overlay = tkb_cfg.get("overlay")
    if not overlay:
        return
    odl = gdir / Path(str(overlay)).name.lower()
    if not odl.is_file():
        return
    text = odl.read_text(encoding="utf-8", errors="replace")
    new = text
    for old, rep in renames.items():
        new = re.sub(r"(?<![A-Za-z0-9$.])((?:SY:)?)%s(?![A-Za-z0-9$.]|/LB)" % re.escape(old),
                     lambda mm: mm.group(1) + rep, new, flags=re.I)
    if new == text:
        return
    own = gdir / (artifact + ".odl")
    own.write_text(new, encoding="utf-8")
    if own != odl and tkb.is_file():
        t = tkb.read_text(encoding="utf-8", errors="replace")
        t = re.sub(r"=%s/MP" % re.escape(odl.stem), "=%s/MP" % own.stem.upper(), t, flags=re.I)
        tkb.write_text(t, encoding="utf-8")


def has_rust_source(target: dict) -> bool:
    """A Rust target names its crate by a Cargo.toml source (mkcross.is_rust_source, doc §5.3).  The tree has no
    rustc: such a target is not staged here, its image comes from the node build (bin/xbuild)."""
    for spec in target.get("sources") or []:
        if isinstance(spec, str) and Path(spec.replace("\\", "/")).name.upper() == "CARGO.TOML":
            return True
    return False


def rust_image(target: dict, build_dir: Path) -> Optional[Path]:
    """The node-built image of a Rust target: <build_dir>/<NAME>/<BASE>.TSK, mkcross's layout."""
    name = rg.rsx_basename(str(target.get("name") or ""))
    base = rg.rsx_basename(str(target.get("output") or target.get("name") or ""))
    p = build_dir / name / (base + ".TSK")
    return p if p.is_file() else None


def stage(model_path: Path, workspace: Path, tree: Path, config: str = "REL",
          hostbuild: bool = True, mke: bool = True,
          debug: Optional[List[str]] = None,
          rust_build_dir: Optional[Path] = None) -> Dict[str, Any]:
    model = json.loads(model_path.read_text(encoding="utf-8"))
    targets = [t for t in model.get("targets") or [] if isinstance(t, dict)]
    if not targets:
        raise TreeError(f"{model_path}: no targets")
    warnings: List[str] = []
    rust_targets = [t for t in targets if has_rust_source(t)]
    targets = [t for t in targets if not has_rust_source(t)]
    manifest = load_manifest(tree)
    # developers override per target; the choice is remembered for the next stage
    if debug is None:
        debug = manifest["models"].get(str(model_path.resolve()), {}).get("debug", [])
    debug = [d for d in debug if d.lower() != "none"]
    if debug:
        apply_debug(model, debug, config, warnings)

    for f in audit(model):
        if f["kind"] == "options":
            warnings.append(f"{f['root']} {f['source']}: compiled with different options by "
                            + "; ".join(",".join(v) for v in f["groups"].values())
                            + " (one object name in a flat directory)")

    if hostbuild:
        scratch = rg.ReleaseResult(releaseRoot=str(tree))
        for t in targets:
            rg.run_target_host_build(t, workspace, scratch, 300)
        warnings += scratch.warnings

    groups: Dict[str, List[dict]] = {}
    for t in targets:
        groups.setdefault(rg.normalize_setdef_directory(str(t.get("remoteRoot") or "")), []).append(t)

    renames = mkegen.target_object_renames(dict(model, targets=targets))
    staged: Dict[str, Dict[str, str]] = {}   # "dir/name" -> {"src":..., "kind":...}
    changed = 0
    for root, members in groups.items():
        sub = dir_name(root)
        gdir = tree / sub
        gdir.mkdir(parents=True, exist_ok=True)
        seen = set()
        for t in members:
            for spec in rg.collect_local_inputs(t):
                if spec in seen or rg.is_rsx_resident(spec) or rg.is_makefile_path(spec):
                    continue
                seen.add(spec)
                src = rg.resolve_local_path(spec, workspace)
                if not src.is_file():
                    warnings.append(f"local file not found: {src}")
                    continue
                name = rg.rsx_basename(str(src)).lower() + src.suffix.lower()
                key = f"{sub}/{name}"
                if key in staged and staged[key]["src"] != spec:
                    other = rg.resolve_local_path(staged[key]["src"], workspace)
                    if not other.is_file() or digest(other) != digest(src):
                        raise TreeError(f"{key}: both {staged[key]['src']} and {spec} stage to it")
                    continue
                check_name(name, warnings)
                changed += put(src, gdir / name)
                staged[key] = {"src": spec, "kind": "source"}
        for t in members:
            res = rg.ReleaseResult(releaseRoot=str(tree))
            rg.build_target_tkb_file(t, config, gdir, rg.remote_root_to_unix_name(root), workspace, res)
            follow_object_renames(t, renames.get(t.get("name") or "", {}), gdir, workspace)
            warnings += res.warnings
            for c in res.files:
                c.dst = sub + c.dst[c.dst.index("/"):]
                if c.dst in staged and staged[c.dst]["kind"] == "source" and c.src.startswith("<generated"):
                    raise TreeError(f"{c.dst}: a generated command file would replace a source")
                if c.src.startswith("<generated"):
                    staged[c.dst] = {"src": c.src, "kind": "generated"}
                else:
                    staged.setdefault(c.dst, {"src": c.src, "kind": "source"})

    for t in rust_targets:
        name = str(t.get("name") or "?")
        if rust_build_dir is None:
            warnings.append(f"{name}: a Rust target — not staged; the node build (bin/xbuild) makes its image")
            continue
        img = rust_image(t, rust_build_dir)
        if img is None:
            warnings.append(f"{name}: no image in {rust_build_dir} — run the node build (bin/xbuild) first")
            continue
        sub = dir_name(str(t.get("remoteRoot") or ""))
        base = rg.rsx_basename(str(t.get("output") or t.get("name") or "")).lower()
        dest = tree / sub / f"{base}.tsk"
        changed += put(img, dest)
        staged[f"{sub}/{dest.name}"] = {"src": str(img), "kind": "image"}

    if mke:
        for root, _unused, members in mkegen.group_targets_by_remote_root(dict(model, targets=targets)):
            remote = dir_name(root)
            by_file: Dict[str, List[dict]] = {}
            for t in members:
                by_file.setdefault(str(t.get("makefile") or "").strip().lower(), []).append(t)
            for group, sel in sorted(by_file.items()):
                if group and not any(mkegen.target_output_artifact(t) for t in sel):
                    continue
                text, _, _ = mkegen.generate_mke_from_model(
                    dict(model, targets=members), config_name=config,
                    workspace_root=str(workspace), emit=sel)
                if group:
                    text = text.split("\nclean:")[0] + "\n"
                name = f"{group}.mke" if group else "makefile"
                changed += put_text(text, tree / remote / name)
                staged[f"{remote}/{name}"] = {"src": "<mkegen>", "kind": "makefile"}

        for root, _unused, members in mkegen.group_targets_by_remote_root(dict(model, targets=targets)):
            text = mkegen.generate_packages_mke(members, str(workspace))
            if text:
                remote = dir_name(root)
                changed += put_text(text, tree / remote / "packages.mke")
                staged[f"{remote}/packages.mke"] = {"src": "<mkegen>", "kind": "makefile"}

    manifest = load_manifest(tree)
    manifest["models"][str(model_path.resolve())] = {"files": staged, "config": config, "debug": debug}
    save_manifest(tree, manifest)
    return {"files": len(staged), "changed": changed, "warnings": warnings,
            "dirs": sorted({k.split("/")[0] for k in staged})}


def recorded(tree: Path) -> Dict[str, set]:
    keep: Dict[str, set] = {}
    for info in load_manifest(tree)["models"].values():
        for key in info["files"]:
            d, _, n = key.partition("/")
            keep.setdefault(d, set()).add(n.lower())
    return keep


def clean(tree: Path, dry_run: bool = False) -> List[str]:
    keep = recorded(tree)
    removed = []
    for d, names in sorted(keep.items()):
        gdir = tree / d
        if not gdir.is_dir():
            continue
        for p in sorted(gdir.iterdir()):
            if p.is_file() and p.name.lower() not in names:
                removed.append(f"{d}/{p.name}")
                if not dry_run:
                    p.unlink()
    return removed


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stage")
    s.add_argument("--tree", required=True)
    s.add_argument("--model", default="rsx11m.build.json")
    s.add_argument("--workspace-root", default=".")
    s.add_argument("--config", default="REL")
    s.add_argument("--debug", action="append", metavar="TARGET[,TARGET]",
                   help="stage these targets with their DBG settings (ODT) instead of REL; 'all' for every "
                        "target, 'none' to go back to REL. Remembered for later stages of the model.")
    s.add_argument("--skip-hostbuild", action="store_true")
    s.add_argument("--no-mke", action="store_true")
    s.add_argument("--rust-build-dir", default="",
                   help="copy a Rust target's node-built image (<dir>/<NAME>/<BASE>.TSK, as bin/xbuild leaves it) "
                        "into the tree instead of staging the target; without it Rust targets are only reported")
    c = sub.add_parser("clean")
    c.add_argument("--tree", required=True)
    c.add_argument("--dry-run", action="store_true")
    l = sub.add_parser("list")
    l.add_argument("--tree", required=True)
    dd = sub.add_parser("dirs", help="the tree directories a staged model owns, one per line")
    dd.add_argument("--tree", required=True)
    dd.add_argument("--model", default="rsx11m.build.json")
    a = ap.parse_args(argv)
    tree = Path(a.tree).resolve()
    try:
        if a.cmd == "stage":
            r = stage(Path(a.model).resolve(), Path(a.workspace_root).resolve(), tree, a.config,
                      not a.skip_hostbuild, not a.no_mke,
                      None if a.debug is None else [n.strip() for v in a.debug for n in v.split(",") if n.strip()],
                      Path(a.rust_build_dir).resolve() if a.rust_build_dir else None)
            for w in r["warnings"]:
                print(f"warning: {w}", file=sys.stderr)
            print(f"{a.model}: {r['files']} files in {', '.join(r['dirs'])} ({r['changed']} written)")
        elif a.cmd == "clean":
            for f in clean(tree, a.dry_run):
                print(("would remove " if a.dry_run else "removed ") + f)
        elif a.cmd == "dirs":
            info = load_manifest(tree)["models"].get(str(Path(a.model).resolve()))
            for d in sorted({k.split("/")[0] for k in (info or {"files": {}})["files"]}):
                print(d)
        else:
            for model, info in load_manifest(tree)["models"].items():
                print(f"{model}: {len(info['files'])} files")
    except TreeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
