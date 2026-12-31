#!/usr/bin/env python3
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tools"))

from mkegen import generate_mke_from_model, select_targets  # noqa: E402


def test_tkb_command_uses_generated_tkb_file() -> None:
    model = {
        "targets": [
            {
                "name": "foo",
                "type": "task",
                "output": "foo.tsk",
                "sources": ["src/foo.mac"],
                "tkb": {
                    "task": "foo",
                },
            }
        ]
    }

    content, _, _ = generate_mke_from_model(model, config_name="DBG")
    upper_content = content.upper()

    assert "FOO.TSK: FOO.OBJ FOO.TKB" in upper_content
    assert "\tTKB @FOO.TKB" in upper_content
    assert "\tTKB @$..TKB" not in upper_content


def _task(name, **extra):
    return dict({"name": name, "type": "task", "sources": [f"{name}.mac"],
                 "tkb": {"task": name}}, **extra)


def test_include_list_shared_by_rules_is_written_once() -> None:
    model = {"targets": [{"name": "foo", "type": "task",
                          "sources": ["a.mac", "b.mac"],
                          "includeFiles": ["i1.mac", "i2.mac", "i3.mac", "i4.mac"],
                          "tkb": {"task": "foo"}}]}

    content, _, _ = generate_mke_from_model(model)

    assert content.count("I1.MAC I2.MAC I3.MAC I4.MAC") == 1
    assert "A.OBJ: A.MAC $(INC1)" in content
    assert "B.OBJ: B.MAC $(INC1)" in content


def test_emit_keeps_dependencies_on_targets_left_out() -> None:
    lib = {"name": "lib", "type": "olb", "sources": ["l.mac"]}
    app = _task("app", dependsOn=["lib"])

    content, outputs, _ = generate_mke_from_model({"targets": [lib, app]},
                                                  emit=[app])

    assert outputs == ["APP.TSK"]
    assert "APP.TSK: APP.OBJ LIB.OLB APP.TKB" in content
    assert "LIB.OLB:" not in content


def test_select_targets_follows_dependencies() -> None:
    lib = {"name": "lib", "type": "olb", "sources": ["l.mac"]}
    holder = {"name": "holder", "libraries": [{"name": "inner", "type": "olb",
                                               "sources": ["n.mac"]}]}
    app = _task("app", dependsOn=["lib", "inner"])
    model = {"targets": [lib, holder, _task("other"), app]}

    chosen = select_targets(model, ["APP"])

    assert [t["name"] for t in chosen] == ["lib", "holder", "app"]


def main() -> int:
    test_select_targets_follows_dependencies()
    test_tkb_command_uses_generated_tkb_file()
    test_include_list_shared_by_rules_is_written_once()
    test_emit_keeps_dependencies_on_targets_left_out()
    print("mkegen tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
