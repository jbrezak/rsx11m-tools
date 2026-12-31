#!/usr/bin/env python3
"""pubdebug.py - publish a cross build's debug sets to artifacts/<repo>/debug/<TASK>/cross/.

    pubdebug.py --build DIR --dest artifacts/REPO --repo REPO [--config CFG] [--tool NAME=VERSION ...]

Every directory under --build that holds a TASK.TSK is a task directory; each image in it is published with its TASK.MAP,
TASK.STB and the directory's listings (*.lst), plus an artifact.json that records how it was built (origin, config, tool
versions, build time, and the sha256 of the image so a debugger can tell whether its symbols belong to the image that runs).
The native set of the same task (debug/<TASK>/native) is never touched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional


def _ci(directory: Path, name: str) -> Optional[Path]:
    want = name.lower()
    for p in directory.iterdir():
        if p.name.lower() == want:
            return p
    return None


def _publish_task(task_dir: Path, task: str, image: Path, dest_repo: Path, repo: str, origin: str,
                  config: Optional[str], tools: Optional[Dict[str, str]]) -> None:
    out = dest_repo / "debug" / task / origin
    tmp = dest_repo / "debug" / task / (".%s.tmp" % origin)
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    data = image.read_bytes()
    shutil.copy2(image, tmp / image.name)
    for ext in ("MAP", "STB"):
        f = _ci(task_dir, "%s.%s" % (task, ext))
        if f:
            shutil.copy2(f, tmp / f.name)
    for f in sorted(task_dir.iterdir()):
        if f.suffix.lower() == ".lst" and f.is_file():
            shutil.copy2(f, tmp / f.name)
    manifest = {
        "task": task, "repo": repo, "origin": origin, "config": config,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(image.stat().st_mtime)),
        "tools": tools or {},
        "image": {"file": image.name, "sha256": hashlib.sha256(data).hexdigest()},
    }
    (tmp / "artifact.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    if out.exists():
        shutil.rmtree(out)
    tmp.rename(out)


def publish(build_dir, dest_repo, repo: str, origin: str = "cross", config: Optional[str] = None,
            tools: Optional[Dict[str, str]] = None) -> List[str]:
    """returns the tasks published"""
    build_dir, dest_repo = Path(build_dir), Path(dest_repo)
    done: List[str] = []
    for d in sorted(p for p in build_dir.iterdir() if p.is_dir()):
        seen = set()
        for image in sorted(d.iterdir()):
            if image.is_file() and image.suffix.lower() == ".tsk":
                task = image.stem.upper()
                if task in seen:                                  # X.TSK and x.tsk are one task
                    continue
                seen.add(task)
                _publish_task(d, task, image, dest_repo, repo, origin, config, tools)
                done.append(task)
    return done


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", required=True, help="the build directory (one subdirectory per target)")
    ap.add_argument("--dest", required=True, help="artifacts/<repo>")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--origin", default="cross", choices=("cross", "native"))
    ap.add_argument("--tool", action="append", default=[], metavar="NAME=VERSION")
    a = ap.parse_args(argv)
    if not Path(a.build).is_dir():
        print("pubdebug: no build directory %s" % a.build, file=sys.stderr)
        return 2
    tools = dict(t.split("=", 1) for t in a.tool if "=" in t)
    done = publish(a.build, a.dest, a.repo, a.origin, a.config, tools)
    print("pubdebug: published %d debug sets to %s" % (len(done), a.dest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
