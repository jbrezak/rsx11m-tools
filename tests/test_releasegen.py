"""Tests for tools/releasegen.py — release snapshot tree and .TKB file generation.

The .TKB generation logic mirrors src/core/tkb.ts (generateTkbFileContent) and
src/remotes/transfer.ts (local commandFile vs. generated fallback). Fixture
cases below are ported from scripts/test-tkb-generation.js so both
implementations are verified against the same behavior.
"""
from __future__ import annotations
import os, sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))

import releasegen
from releasegen import generate_tkb_file_content, build_release_tree


# ─── generate_tkb_file_content: unit tests ─────────────────────────────────

def test_basic_generation_merges_target_and_config_switches():
    target = {
        "name": "hello",
        "sources": ["src/hello.mac"],
        "tkb": {
            "task": "hlo",
            "taskSwitches": ["id"],
            "asg": ["ti:1", "sy:3"],
            "units": 7,
        },
    }
    config_tkb = {"taskSwitches": ["da"]}

    content = generate_tkb_file_content(target, config_tkb)

    assert "HELLO.TSK/ID/DA" in content
    assert "TASK=...HLO" in content
    assert "ASG=TI:1" in content
    assert "UNITS=7" in content
    assert "HELLO.OBJ" in content
    assert content.endswith("\r\n//\r\n")


def test_long_input_list_wraps_around_80_columns():
    target = {
        "name": "bigtask",
        "sources": [f"src/file{i}.mac" for i in range(20)],
        "tkb": {"task": "big"},
    }

    content = generate_tkb_file_content(target)
    for line in content.split("\r\n"):
        if line.strip() and not line.startswith("TASK") and not line.startswith("ASG"):
            assert len(line) <= 80, f"Line too long: {len(line)} chars: {line!r}"


def test_output_name_used_for_tsk_and_map():
    target = {
        "name": "testproc",
        "output": "PROG.TSK",
        "sources": ["src/main.mac"],
    }
    content = generate_tkb_file_content(target)
    assert "PROG.TSK" in content
    assert "PROG.MAP" in content


def test_output_basename_used_even_with_different_extension():
    target = {
        "name": "testproc",
        "output": "EXEC.EXE",
        "sources": ["src/main.mac"],
    }
    content = generate_tkb_file_content(target)
    assert "EXEC.TSK" in content
    assert "EXEC.MAP" in content


def test_library_with_explicit_switches_preserved():
    target = {
        "name": "libtest",
        "sources": ["src/main.mac"],
        "tkb": {"libs": ["LB:[5,54]RSXVEC.STB/SS"]},
    }
    content = generate_tkb_file_content(target)
    assert "RSXVEC.STB/SS" in content
    assert "RSXVEC.STB/SS/LB" not in content


def test_prelibs_placed_before_objects_and_first_object_prefixed():
    target = {
        "name": "crpfsl",
        "remoteRoot": "SY:[CRYPTO]",
        "sources": ["src/chacha20.mac", "src/ed25519.mac", "src/fldmath.mac"],
        "tkb": {"task": "crpfsl", "preLibs": ["LB:[1,1]SYSLIB/LB"]},
    }
    content = generate_tkb_file_content(target)
    assert "=LB:[1,1]SYSLIB/LB,[CRYPTO]CHACHA20.OBJ" in content
    assert ",ED25519.OBJ" in content


def test_prelibs_matching_target_root_skip_prefix():
    target = {
        "name": "crpsame",
        "remoteRoot": "SY:[CRYPTO]",
        "sources": ["src/chacha20.mac"],
        "tkb": {"task": "crpsame", "preLibs": ["SY:[CRYPTO]SYSLIB.OLB/LB"]},
    }
    content = generate_tkb_file_content(target)
    assert "[CRYPTO]CHACHA20.OBJ" not in content


def test_stb_output_default_when_switches_list_present_but_empty():
    target = {
        "name": "stbtest",
        "sources": ["src/main.mac"],
        "tkb": {"stbSwitches": []},
    }
    content = generate_tkb_file_content(target)
    assert "STBTEST.TSK,STBTEST.MAP/-SP,STBTEST.STB=" in content


def test_stb_switches_merge_target_and_config():
    target = {
        "name": "stbmerge",
        "sources": ["src/main.mac"],
        "tkb": {"stbSwitches": ["-hd"]},
    }
    content = generate_tkb_file_content(target, {"stbSwitches": ["pi"]})
    assert "STBMERGE.STB/-HD/PI=" in content


def test_uic_option_and_short_task_name_gets_dots_prefix():
    target = {
        "name": "uictest",
        "sources": ["src/main.mac"],
        "tkb": {"task": "htp", "uic": "[1,54]"},
    }
    content = generate_tkb_file_content(target)
    assert "TASK=...HTP" in content
    assert "UIC=[1,54]" in content
    assert ".STB=" not in content


def test_overlay_mode_basic():
    target = {
        "name": "hellovr",
        "sources": ["src/hello.mac"],
        "tkb": {
            "task": "hellovr",
            "asg": ["ti:1", "sy:3"],
            "units": 7,
            "overlay": "hellovr.odl",
        },
    }
    content = generate_tkb_file_content(target)
    assert "HELLOVR.TSK,HELLOVR.MAP/-SP=HELLOVR/MP" in content
    assert "TASK=HELLOVR" in content


def test_overlay_and_libs_are_mutually_exclusive():
    target = {
        "name": "bad",
        "sources": ["src/main.mac"],
        "tkb": {"overlay": "bad.odl", "libs": ["SYSLIB.OLB"]},
    }
    with pytest.raises(ValueError):
        generate_tkb_file_content(target)


# ─── build_release_tree: .TKB files are created by default ────────────────

def test_release_tree_generates_tkb_per_target_by_default(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "hello.mac").write_text(".END\n")

    model = {
        "targets": [
            {
                "name": "hello",
                "remoteRoot": "SY:[HELLO]",
                "sources": ["src/hello.mac"],
                "tkb": {"task": "HELLO", "asg": ["ti:1", "sy:3"], "units": 7},
            }
        ]
    }

    release_root = tmp_path / "release"
    result = build_release_tree(model, release_root, workspace, strict=False)

    tkb_path = release_root / "hello" / "hello.tkb"
    assert tkb_path.exists()
    assert tkb_path.read_bytes() == generate_tkb_file_content(model["targets"][0]).encode("utf-8")
    assert any(f.dst == "hello/hello.tkb" for f in result.files)


def test_release_tree_generates_tkb_for_every_target_group(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "hello.mac").write_text(".END\n")

    model = {
        "targets": [
            {
                "name": "hello",
                "remoteRoot": "SY:[HELLO]",
                "sources": ["src/hello.mac"],
                "tkb": {"task": "HELLO"},
            },
            {
                "name": "hellovr",
                "remoteRoot": "SY:[HELLOVR]",
                "sources": ["src/hello.mac"],
                "tkb": {"task": "HELLOVR", "overlay": "hellovr.odl"},
            },
        ]
    }
    (workspace / "hellovr.odl").write_text("ROOT\n")

    release_root = tmp_path / "release"
    result = build_release_tree(model, release_root, workspace, strict=False)

    assert (release_root / "hello" / "hello.tkb").exists()
    assert (release_root / "hellovr" / "hellovr.tkb").exists()
    assert (release_root / "hellovr" / "hellovr.odl").exists()
    assert "Strict mode" not in "".join(result.warnings)


def test_local_command_file_is_copied_verbatim_without_generating_tkb(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "hello.mac").write_text(".END\n")
    (workspace / "custom.cmd").write_text("HELLO.TSK=HELLO.OBJ\n//\n")

    model = {
        "targets": [
            {
                "name": "hello",
                "remoteRoot": "SY:[HELLO]",
                "sources": ["src/hello.mac"],
                "tkb": {"task": "HELLO", "commandFile": "custom.cmd"},
            }
        ]
    }

    release_root = tmp_path / "release"
    build_release_tree(model, release_root, workspace, strict=False)

    group_dir = release_root / "hello"
    assert (group_dir / "custom.cmd").read_text() == "HELLO.TSK=HELLO.OBJ\n//\n"
    assert not (group_dir / "hello.tkb").exists()
    assert not (group_dir / "custom.tkb").exists()


def _bundle_model(command: str) -> dict:
    return {
        "targets": [
            {
                "name": "readme.txt",
                "type": "bundle",
                "remoteRoot": "SY:[CRYPTO]",
                "hostBuild": {
                    "command": command,
                    "inputs": ["README.md"],
                    "outputs": ["build/host/readme.txt"],
                },
            }
        ]
    }


def test_bundle_hostbuild_runs_and_output_is_copied(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "README.md").write_text("# Hello\n")

    command = (
        f'"{sys.executable}" -c '
        "\"import pathlib; pathlib.Path('build/host/readme.txt').write_text("
        "pathlib.Path('README.md').read_text().replace('# ', ''))\""
    )
    model = _bundle_model(command)

    release_root = tmp_path / "release"
    result = build_release_tree(model, release_root, workspace, strict=False)

    assert (workspace / "build" / "host" / "readme.txt").read_text() == "Hello\n"
    copied = release_root / "crypto" / "readme.txt"
    assert copied.read_text() == "Hello\n"
    assert any(f.dst == "crypto/readme.txt" for f in result.files)
    assert len(result.hostBuilds) == 1
    assert result.hostBuilds[0].target == "readme.txt"
    assert result.hostBuilds[0].executed
    assert result.hostBuilds[0].exitCode == 0
    assert not result.warnings


def test_skip_hostbuild_leaves_output_ungenerated(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "README.md").write_text("# Hello\n")

    model = _bundle_model(f'"{sys.executable}" -c "raise SystemExit(1)"')

    release_root = tmp_path / "release"
    result = build_release_tree(
        model, release_root, workspace, strict=False, run_host_builds=False
    )

    assert result.hostBuilds == []
    assert not (release_root / "crypto" / "readme.txt").exists()
    assert any("Local file not found" in w for w in result.warnings)


def test_failing_hostbuild_adds_warning(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)

    model = _bundle_model(f'"{sys.executable}" -c "raise SystemExit(3)"')

    release_root = tmp_path / "release"
    result = build_release_tree(model, release_root, workspace, strict=False)

    assert result.hostBuilds[0].exitCode == 3
    assert any('hostBuild for target "readme.txt" failed with exit code 3' in w for w in result.warnings)


def test_failing_hostbuild_is_fatal_in_strict_mode(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)

    model = _bundle_model(f'"{sys.executable}" -c "raise SystemExit(3)"')

    with pytest.raises(RuntimeError):
        build_release_tree(model, tmp_path / "release", workspace, strict=True)


def test_missing_local_command_file_falls_back_to_generated_tkb(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "hello.mac").write_text(".END\n")

    model = {
        "targets": [
            {
                "name": "hello",
                "remoteRoot": "SY:[HELLO]",
                "sources": ["src/hello.mac"],
                "tkb": {"task": "HELLO", "commandFile": "missing.cmd"},
            }
        ]
    }

    release_root = tmp_path / "release"
    result = build_release_tree(model, release_root, workspace, strict=False)

    generated = release_root / "hello" / "missing.tkb"
    assert generated.exists()
    assert any(f.dst == "hello/missing.tkb" for f in result.files)
    assert not any("missing.cmd" in w for w in result.warnings)


def test_model_inputs_lists_what_the_targets_name_and_expands_globs(tmp_path: Path):
    (tmp_path / "src").mkdir()
    for n in ("a.mac", "b.mac", "c.txt"):
        (tmp_path / "src" / n).write_text("x")
    (tmp_path / "t.tkb").write_text("x")
    model = {"targets": [{"name": "t", "remoteRoot": "SY:[1,2]", "sources": ["src/*.mac", "SY:[1,2]OTHER.OBJ", "makefile"],
                          "additionalFiles": ["src/c.txt", "src/a.mac"], "tkb": {"commandFile": "t.tkb"}}]}
    assert releasegen.model_inputs(model, tmp_path) == ["src/a.mac", "src/b.mac", "src/c.txt", "t.tkb"]


def test_list_inputs_option_prints_and_copies_nothing(tmp_path: Path, capsys):
    (tmp_path / "a.mac").write_text("x")
    (tmp_path / "m.json").write_text('{"targets": [{"name": "t", "remoteRoot": "SY:[1,2]", "sources": ["a.mac"]}]}')
    assert releasegen.main(["--model", "m.json", "--workspace-root", str(tmp_path), "--release-root", str(tmp_path / "rel"), "--list-inputs"]) == 0
    assert capsys.readouterr().out.split() == ["a.mac"]
    assert not (tmp_path / "rel").exists()
