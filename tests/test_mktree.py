import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import pytest
import mktree


def project(tmp_path, targets, files):
    ws = tmp_path / "ws"
    for name, text in files.items():
        p = ws / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    model = ws / "rsx11m.build.json"
    model.write_text(json.dumps({"targets": targets}))
    return model, ws


def task(name, sources, root="SY:[APP]", **extra):
    return dict({"name": name, "type": "task", "remoteRoot": root, "sources": sources,
                 "tkb": {"task": name}}, **extra)


def test_stage_flattens_to_lowercase_directory(tmp_path):
    model, ws = project(tmp_path, [task("app", ["src/Main.MAC", "src/sub/Util.mac"])],
                        {"src/Main.MAC": "a\n", "src/sub/Util.mac": "b\n"})
    tree = tmp_path / "tree"
    r = mktree.stage(model, ws, tree, hostbuild=False)
    assert sorted(p.name for p in (tree / "app").iterdir()) == ["app.tkb", "main.mac", "makefile", "util.mac"]
    assert r["dirs"] == ["app"]


def test_uic_root_is_a_six_digit_directory(tmp_path):
    model, ws = project(tmp_path, [task("t", ["t.mac"], root="LB:[1,2]")], {"t.mac": "x\n"})
    tree = tmp_path / "tree"
    mktree.stage(model, ws, tree, hostbuild=False)
    assert (tree / "001002" / "t.mac").is_file() and (tree / "001002" / "makefile").is_file()


def test_unchanged_files_keep_their_mtime(tmp_path):
    model, ws = project(tmp_path, [task("app", ["m.mac"])], {"m.mac": "a\n"})
    tree = tmp_path / "tree"
    mktree.stage(model, ws, tree, hostbuild=False)
    f = tree / "app" / "m.mac"
    os.utime(f, (1, 1))
    mktree.stage(model, ws, tree, hostbuild=False)
    assert int(f.stat().st_mtime) == 1
    (ws / "m.mac").write_text("changed\n")
    mktree.stage(model, ws, tree, hostbuild=False)
    assert f.read_text() == "changed\n"


def test_two_sources_with_one_name_are_an_error(tmp_path):
    model, ws = project(tmp_path, [task("app", ["a/x.mac", "b/x.mac"])], {"a/x.mac": "1\n", "b/x.mac": "2\n"})
    with pytest.raises(mktree.TreeError):
        mktree.stage(model, ws, tmp_path / "tree", hostbuild=False)


def test_identical_duplicates_are_fine(tmp_path):
    model, ws = project(tmp_path, [task("app", ["a/x.mac", "b/x.mac"])], {"a/x.mac": "1\n", "b/x.mac": "1\n"})
    mktree.stage(model, ws, tmp_path / "tree", hostbuild=False)


def test_generated_tkb_may_not_replace_a_staged_source(tmp_path):
    model, ws = project(tmp_path, [task("app", ["m.mac"], additionalFiles=["app.tkb"])],
                        {"m.mac": "x\n", "app.tkb": "native\n"})
    with pytest.raises(mktree.TreeError):
        mktree.stage(model, ws, tmp_path / "tree", hostbuild=False)


def test_clean_removes_only_products(tmp_path):
    model, ws = project(tmp_path, [task("app", ["m.mac"])], {"m.mac": "x\n"})
    tree = tmp_path / "tree"
    mktree.stage(model, ws, tree, hostbuild=False)
    (tree / "app" / "m.obj").write_text("o")
    (tree / "app" / "app.tsk").write_text("t")
    assert mktree.clean(tree, dry_run=True) == ["app/app.tsk", "app/m.obj"]
    assert (tree / "app" / "m.obj").exists()
    mktree.clean(tree)
    assert sorted(p.name for p in (tree / "app").iterdir()) == ["app.tkb", "m.mac", "makefile"]


def test_models_accumulate_in_one_tree(tmp_path):
    m1, w1 = project(tmp_path / "one", [task("a", ["a.mac"], root="SY:[ONE]")], {"a.mac": "1\n"})
    m2, w2 = project(tmp_path / "two", [task("b", ["b.mac"], root="SY:[TWO]")], {"b.mac": "2\n"})
    tree = tmp_path / "tree"
    mktree.stage(m1, w1, tree, hostbuild=False)
    mktree.stage(m2, w2, tree, hostbuild=False)
    assert (tree / "one" / "a.mac").is_file() and (tree / "two" / "b.mac").is_file()
    (tree / "one" / "a.obj").write_text("o")
    assert mktree.clean(tree) == ["one/a.obj"]


def test_release_form_has_no_odt_and_debug_overrides_per_target(tmp_path):
    dbg = {"DBG": {"tkb": {"taskSwitches": ["DA"]}}}
    model, ws = project(tmp_path, [task("one", ["a.mac"], configs=dbg), task("two", ["b.mac"], configs=dbg)],
                        {"a.mac": "1\n", "b.mac": "2\n"})
    tree = tmp_path / "tree"
    mktree.stage(model, ws, tree, hostbuild=False)
    tkb = lambda n: (tree / "app" / f"{n}.tkb").read_text().upper()
    assert "/DA" not in tkb("one") and "/DA" not in tkb("two")
    mktree.stage(model, ws, tree, hostbuild=False, debug=["one"])
    assert "DA" in tkb("one").split("\n")[0] or "/DA" in tkb("one")
    assert "/DA" not in tkb("two")
    # remembered on the next stage, cleared by 'none'
    mktree.stage(model, ws, tree, hostbuild=False)
    assert "/DA" in tkb("one")
    mktree.stage(model, ws, tree, hostbuild=False, debug=["none"])
    assert "/DA" not in tkb("one")


def test_debug_of_an_unknown_target_warns(tmp_path):
    model, ws = project(tmp_path, [task("one", ["a.mac"])], {"a.mac": "1\n"})
    r = mktree.stage(model, ws, tmp_path / "tree", hostbuild=False, debug=["nope"])
    assert any("nope" in w for w in r["warnings"])


def test_rust_targets_are_not_staged(tmp_path):
    model, ws = project(tmp_path,
                        [task("game", ["src/game/Cargo.toml", {"rust": {"name": "GAME"}}]),
                         task("app", ["m.mac"])],
                        {"src/game/Cargo.toml": "[package]\n", "m.mac": "x\n"})
    tree = tmp_path / "tree"
    r = mktree.stage(model, ws, tree, hostbuild=False)
    assert any("game" in w for w in r["warnings"])
    assert sorted(p.name for p in (tree / "app").iterdir()) == ["app.tkb", "m.mac", "makefile"]


def test_rust_image_is_copied_from_the_build_dir(tmp_path):
    model, ws = project(tmp_path, [task("game", ["src/game/Cargo.toml", {"rust": {"name": "GAME"}}])],
                        {"src/game/Cargo.toml": "[package]\n"})
    tree = tmp_path / "tree"
    build = tmp_path / "build"
    (build / "GAME").mkdir(parents=True)
    (build / "GAME" / "GAME.TSK").write_bytes(b"\x00" * 64)
    r = mktree.stage(model, ws, tree, hostbuild=False, rust_build_dir=build)
    assert (tree / "app" / "game.tsk").read_bytes() == b"\x00" * 64
    assert not any("game" in w for w in r["warnings"])
    # a missing image warns instead of failing
    (build / "GAME" / "GAME.TSK").unlink()
    r = mktree.stage(model, ws, tree, hostbuild=False, rust_build_dir=build)
    assert any("game" in w and "image" in w for w in r["warnings"])
