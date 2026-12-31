"""pubdebug.py: publish a cross build's debug sets (image, map, symbols, listings) to
artifacts/<repo>/debug/<TASK>/cross/ with an artifact.json, the one place Find-PC and the debugger look."""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import pubdebug as P


def build(tmp_path, tasks=("SMBCLI",)):
    b = tmp_path / "build"
    for t in tasks:
        d = b / t
        d.mkdir(parents=True)
        (d / (t + ".TSK")).write_bytes(b"image-" + t.encode())
        (d / (t + ".MAP")).write_text("map " + t)
        (d / (t + ".STB")).write_bytes(b"stb")
        (d / "A.lst").write_text("a")
        (d / "B.lst").write_text("b")
        (d / "A.OBJ").write_bytes(b"obj")                      # not part of the debug set
    (b / "SMBCLI.MLB").write_bytes(b"x")                       # a file at the top: not a task directory
    (b / "OLBONLY").mkdir()
    (b / "OLBONLY" / "LIB.OLB").write_bytes(b"x")              # a directory without an image: not a task
    return b


def test_publishes_each_task_with_an_image(tmp_path):
    b = build(tmp_path, ("SMBCLI", "SMBD"))
    done = P.publish(b, tmp_path / "artifacts" / "smb", repo="smb")
    assert sorted(done) == ["SMBCLI", "SMBD"]
    d = tmp_path / "artifacts" / "smb" / "debug" / "SMBCLI" / "cross"
    assert sorted(os.listdir(d)) == ["A.lst", "B.lst", "SMBCLI.MAP", "SMBCLI.STB", "SMBCLI.TSK", "artifact.json"]
    assert not (tmp_path / "artifacts" / "smb" / "debug" / "OLBONLY").exists()


def test_the_manifest_records_how_it_was_built(tmp_path):
    b = build(tmp_path)
    P.publish(b, tmp_path / "a", repo="smb", config="DBG", tools={"macro11": "m1", "link11": "l1"})
    m = json.loads((tmp_path / "a" / "debug" / "SMBCLI" / "cross" / "artifact.json").read_text())
    assert m["task"] == "SMBCLI" and m["repo"] == "smb" and m["origin"] == "cross" and m["config"] == "DBG"
    assert m["tools"] == {"macro11": "m1", "link11": "l1"}
    assert m["image"] == {"file": "SMBCLI.TSK", "sha256": hashlib.sha256(b"image-SMBCLI").hexdigest()}
    assert m["built"].endswith("Z") and "T" in m["built"]


def test_built_time_is_the_images_modification_time(tmp_path):
    b = build(tmp_path)
    os.utime(b / "SMBCLI" / "SMBCLI.TSK", (1_700_000_000, 1_700_000_000))
    P.publish(b, tmp_path / "a", repo="smb")
    m = json.loads((tmp_path / "a" / "debug" / "SMBCLI" / "cross" / "artifact.json").read_text())
    assert m["built"] == "2023-11-14T22:13:20Z"


def test_a_republish_replaces_the_set_and_drops_listings_that_are_gone(tmp_path):
    b = build(tmp_path)
    P.publish(b, tmp_path / "a", repo="smb")
    (b / "SMBCLI" / "B.lst").unlink()
    (b / "SMBCLI" / "SMBCLI.TSK").write_bytes(b"new image")
    P.publish(b, tmp_path / "a", repo="smb")
    d = tmp_path / "a" / "debug" / "SMBCLI" / "cross"
    assert sorted(os.listdir(d)) == ["A.lst", "SMBCLI.MAP", "SMBCLI.STB", "SMBCLI.TSK", "artifact.json"]
    assert (d / "SMBCLI.TSK").read_bytes() == b"new image"


def test_the_native_set_beside_it_is_left_alone(tmp_path):
    b = build(tmp_path)
    nat = tmp_path / "a" / "debug" / "SMBCLI" / "native"
    nat.mkdir(parents=True); (nat / "SMBCLI.TSK").write_bytes(b"native")
    P.publish(b, tmp_path / "a", repo="smb")
    assert (nat / "SMBCLI.TSK").read_bytes() == b"native"


def test_several_images_in_one_directory_are_separate_tasks(tmp_path):
    b = build(tmp_path)
    (b / "SMBCLI" / "TSTX.TSK").write_bytes(b"x"); (b / "SMBCLI" / "TSTX.MAP").write_text("m")
    done = P.publish(b, tmp_path / "a", repo="smb")
    assert sorted(done) == ["SMBCLI", "TSTX"]
    assert (tmp_path / "a" / "debug" / "TSTX" / "cross" / "TSTX.MAP").exists()
    assert not (tmp_path / "a" / "debug" / "TSTX" / "cross" / "SMBCLI.MAP").exists()


def test_a_task_without_a_map_is_still_published_with_what_it_has(tmp_path):
    b = build(tmp_path)
    (b / "SMBCLI" / "SMBCLI.MAP").unlink()
    P.publish(b, tmp_path / "a", repo="smb")
    assert "SMBCLI.MAP" not in os.listdir(tmp_path / "a" / "debug" / "SMBCLI" / "cross")


def test_main_takes_the_build_and_destination_directories(tmp_path, capsys):
    b = build(tmp_path)
    assert P.main(["--build", str(b), "--dest", str(tmp_path / "a"), "--repo", "smb", "--config", "REL"]) == 0
    assert "published 1" in capsys.readouterr().out
    assert P.main(["--build", str(tmp_path / "nope"), "--dest", str(tmp_path / "a"), "--repo", "smb"]) == 2


def test_two_images_that_differ_only_in_case_are_one_task(tmp_path):
    b = tmp_path / "build" / "X"
    b.mkdir(parents=True)
    (b / "X.TSK").write_bytes(b"one")
    (b / "x.tsk").write_bytes(b"two")                       # a case-sensitive host sees two files
    done = P.publish(tmp_path / "build", tmp_path / "a", repo="r")
    assert done == ["X"]
