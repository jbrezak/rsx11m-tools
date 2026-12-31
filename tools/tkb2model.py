#!/usr/bin/env python3
"""tkb2model: turn a hand-written TKB command file into the `tkb` block of a model
target, so that the model can generate it (releasegen.generate_tkb_file_content).

    tkb2model.py FILE.tkb [--model rsx11m.build.json --target NAME] [--check]

Without a model it prints the block. With a model and a target it compares what
the generator makes from the target (its sources, `remoteRoot`, this block) to the
file, token for token (line wrapping and blank space do not matter), and says
what differs. --write puts the block into the model (textually, one target).
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import releasegen as rg  # noqa: E402


def clean_lines(text: str) -> List[str]:
    out = []
    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        out.append(line)
    return out


def sections(text: str) -> Tuple[str, List[str]]:
    """(header, option lines): the command line and its input lines are all lines before the
    first "/" (they continue each other whether or not a comma ends them); the options follow."""
    lines = [l for l in clean_lines(text)]
    head: List[str] = []
    i = 0
    while i < len(lines) and lines[i] != "/" and lines[i] != "//":
        head.append(lines[i].rstrip(","))
        i += 1
        # an overlay description (X.ODL/MP) is the whole command: options follow with no "/"
        if lines[i - 1].upper().endswith("/MP"):
            break
    return ",".join(head), [l for l in lines[i:] if l not in ("/", "//")]


def split_switches(spec: str) -> Tuple[str, List[str]]:
    name, _, rest = spec.partition("/")
    return name, [s for s in rest.split("/") if s] if rest else []


def parse(text: str) -> Dict[str, Any]:
    head, opt_lines = sections(text)
    if not head:
        raise ValueError("empty command file")
    outs, _, ins = head.partition("=")
    outputs = [split_switches(o) for o in outs.split(",") if o]
    block: Dict[str, Any] = {}
    tsk = outputs[0]
    block["_artifact"] = tsk[0].rsplit(".", 1)[0].upper()
    if tsk[1]:
        block["taskSwitches"] = [s.upper() for s in tsk[1]]
    if len(outputs) > 1 and outputs[1][1] and [s.upper() for s in outputs[1][1]] != ["-SP"]:
        block["mapSwitches"] = [s.upper() for s in outputs[1][1]]
    if len(outputs) > 2:
        n, sw = outputs[2]
        block["stbName"] = n.rsplit(".", 1)[0].upper()
        block["stbSwitches"] = [s.upper() for s in sw]
    items = [i for i in re.split(r",(?![^\[]*\])", ins) if i]
    if len(items) == 1 and items[0].upper().endswith("/MP"):
        block["overlay"] = re.sub(r"(?i)\.ODL$", "", items[0][:-3])
    else:
        pre, objs, libs, seen_obj = [], [], [], False
        for it in items:
            base = it.split("]")[-1] if "]" in it else it
            if re.match(r"(?i)[^/:]*\.OBJ$", base):
                objs.append(re.sub(r"(?i)\.OBJ$", "", base).upper())
                seen_obj = True
            elif seen_obj:
                libs.append(it)
            else:
                pre.append(it)
        block["_objs"] = objs
        if pre:
            block["preLibs"] = pre
        if libs:
            block["libs"] = libs
    options: List[str] = []
    for line in opt_lines:
        k, _, v = line.partition("=")
        ku = k.strip().upper()
        v = v.strip()
        if ku == "TASK":
            # the generator prefixes "..." to a name of up to three characters; a literal one stays an option
            if v.startswith("...") or len(v) > 3:
                block["task"] = v
            else:
                options.append(line)
        elif ku == "UNITS":
            block["units"] = int(v) if v.isdigit() else v
        elif ku == "UIC":
            block["uic"] = v
        elif ku == "ASG":
            block.setdefault("asg", []).append(v)
        else:
            options.append(line)
    if options:
        block["options"] = options
    return block


def public(block: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in block.items() if not k.startswith("_")}


def canon(text: str, remote_root: Optional[str]) -> Tuple[List[str], List[str]]:
    head, opts = sections(text)
    head = re.sub(r"\s+", "", head).upper()
    root = rg.render_tkb_remote_root_prefix(remote_root) if remote_root else ""
    if root:                       # [X11]A.OBJ and A.OBJ are the same file when the root is [X11]
        head = head.replace(root, "")
    head = re.sub(r"\.ODL/MP", "/MP", head)
    return head.split(","), sorted(re.sub(r"\s+", "", o).upper() for o in opts)


def compare(target: Dict[str, Any], native_text: str) -> List[str]:
    """differences between the generator's file for `target` and the hand-written one"""
    gen = rg.generate_tkb_file_content(target, None)
    root = target.get("remoteRoot")
    (nh, no), (gh, go) = canon(native_text, root), canon(gen, root)
    out = []
    if nh != gh:
        out.append("  inputs/outputs:\n    native:    %s\n    generated: %s" % (",".join(nh), ",".join(gh)))
    if no != go:
        out.append("  options:\n    native:    %s\n    generated: %s" % (no, go))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("--model")
    ap.add_argument("--target")
    a = ap.parse_args(argv)
    block = parse(Path(a.file).read_text(encoding="latin-1"))
    print(json.dumps(public(block), indent=2))
    if a.model and a.target:
        model = json.loads(Path(a.model).read_text())
        t = next(t for t in model["targets"] if t["name"] == a.target)
        t = dict(t, tkb=public(block))
        for d in compare(t, Path(a.file).read_text(encoding="latin-1")):
            print(d)
    return 0


if __name__ == "__main__":
    sys.exit(main())
