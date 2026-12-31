import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import audit_variants as av


def model(*targets):
    return {"targets": [dict({"remoteRoot": "SY:[X]", "type": "task"}, **t) for t in targets]}


def test_same_options_is_not_a_variant():
    m = model({"name": "a", "sources": ["src/s.mac"]}, {"name": "b", "sources": ["other/S.MAC"]})
    assert av.audit(m) == []


def test_macflags_difference_is_an_options_variant():
    m = model({"name": "a", "sources": ["s.mac"]}, {"name": "b", "sources": ["s.mac"], "macFlags": "-DX"})
    (f,) = av.audit(m)
    assert f["kind"] == "options" and f["source"] == "s.mac"
    assert sorted(n for names in f["groups"].values() for n in names) == ["a", "b"]


def test_config_macflags_and_toolchain_flags_count():
    m = model({"name": "a", "sources": ["s.b2s"]},
              {"name": "b", "sources": ["s.b2s"], "toolchainFlags": {"BP2": "VARIANT:2"}},
              {"name": "c", "sources": ["t.mac"]},
              {"name": "d", "sources": ["t.mac"], "configs": {"DBG": {"macFlags": "-DX"}}})
    assert sorted(f["source"] for f in av.audit(m)) == ["s.b2s", "t.mac"]


def test_macro_libraries_only_is_reported_apart():
    m = model({"name": "a", "sources": ["s.mac"]}, {"name": "b", "sources": ["s.mac"], "macroLibraries": ["LB:[1,1]EXEMC"]})
    (f,) = av.audit(m)
    assert f["kind"] == "libraries"


def test_different_roots_do_not_collide():
    m = {"targets": [{"name": "a", "remoteRoot": "SY:[A]", "sources": ["s.mac"]},
                     {"name": "b", "remoteRoot": "SY:[B]", "sources": ["s.mac"], "macFlags": "en"}]}
    assert av.audit(m) == []


def test_listing_only_flags_are_not_variants():
    m = model({"name": "a", "sources": ["s.mac"]},
              {"name": "b", "sources": ["s.mac"], "macFlags": "cr"},
              {"name": "c", "sources": ["s.mac"], "macFlags": "en:dbg"})
    assert av.audit(m) == []
