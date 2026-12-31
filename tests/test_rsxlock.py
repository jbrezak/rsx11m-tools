"""The target lock: one session at a time on the target (xtest, native builds, the debugger share it).

A lock file with the owner and the start time; a second user waits or is told who holds it; a lock whose process is
gone (a killed run) is taken over."""
import json
import os
import socket
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import rsxlock as L


def test_acquire_writes_owner_and_start_time(tmp_path):
    path = tmp_path / "target.lock"
    with L.TargetLock(path, command="xtest smb", repo="smb"):
        info = json.loads(path.read_text())
        assert info["pid"] == os.getpid() and info["host"] == socket.gethostname()
        assert info["command"] == "xtest smb" and info["repo"] == "smb"
        assert abs(info["started_epoch"] - time.time()) < 5 and "T" in info["started"]
    assert not path.exists()                                   # released on exit


def test_second_user_is_told_who_holds_it(tmp_path):
    path = tmp_path / "target.lock"
    first = L.TargetLock(path, command="xtest smb"); first.acquire()
    try:
        with pytest.raises(L.LockHeld) as e:
            L.TargetLock(path, command="xtest crypto").acquire()
        msg = str(e.value)
        assert "xtest smb" in msg and str(os.getpid()) in msg and "since" in msg
        assert e.value.info["command"] == "xtest smb"
    finally:
        first.release()


def test_a_dead_owner_is_taken_over(tmp_path):
    path = tmp_path / "target.lock"
    path.write_text(json.dumps({"pid": 2 ** 22 + 12345, "host": socket.gethostname(), "user": "x", "command": "xtest old",
                                "repo": "smb", "started": "2026-12-25T00:00:00", "started_epoch": 1.0}))
    lock = L.TargetLock(path, command="xtest new")
    lock.acquire()
    assert json.loads(path.read_text())["command"] == "xtest new" and lock.took_over["command"] == "xtest old"
    lock.release()


def test_a_lock_of_another_host_is_never_taken_over(tmp_path):
    path = tmp_path / "target.lock"
    path.write_text(json.dumps({"pid": 2 ** 22 + 1, "host": "some-other-host", "user": "x", "command": "xtest far",
                                "repo": "", "started": "2026-12-25T00:00:00", "started_epoch": 1.0}))
    with pytest.raises(L.LockHeld):
        L.TargetLock(path, command="xtest").acquire()


def test_release_leaves_somebody_elses_lock(tmp_path):
    path = tmp_path / "target.lock"
    lock = L.TargetLock(path, command="a"); lock.acquire()
    path.write_text(json.dumps({"pid": os.getpid() + 1, "host": socket.gethostname(), "command": "b",
                                "started": "x", "started_epoch": 1.0}))
    lock.release()
    assert path.exists() and json.loads(path.read_text())["command"] == "b"


def test_wait_times_out_and_then_gets_the_lock_when_it_is_freed(tmp_path):
    path = tmp_path / "target.lock"
    first = L.TargetLock(path, command="first"); first.acquire()
    t0 = time.time()
    with pytest.raises(L.LockHeld):
        L.TargetLock(path, command="second", wait=0.3, poll=0.05).acquire()
    assert time.time() - t0 >= 0.25
    import threading
    threading.Timer(0.2, first.release).start()
    second = L.TargetLock(path, command="second", wait=3, poll=0.05); second.acquire()
    assert json.loads(path.read_text())["command"] == "second"
    second.release()


def test_status_reports_free_held_and_stale(tmp_path):
    path = tmp_path / "target.lock"
    assert L.status(path) == {"locked": False}
    lock = L.TargetLock(path, command="xtest smb"); lock.acquire()
    s = L.status(path)
    assert s["locked"] is True and s["stale"] is False and s["command"] == "xtest smb" and s["age_seconds"] >= 0
    lock.release()
    path.write_text(json.dumps({"pid": 2 ** 22 + 7, "host": socket.gethostname(), "command": "gone", "started": "x",
                                "started_epoch": 1.0}))
    assert L.status(path)["stale"] is True


def test_the_lock_records_who_started_the_run(tmp_path, monkeypatch):
    monkeypatch.setenv("RSX_RUNNER", "mcp:claude")
    lock = L.TargetLock(tmp_path / "t.lock", command="xtest smb"); lock.acquire()
    try:
        info = L.status(tmp_path / "t.lock")
        assert info["runner"] == "mcp:claude"
    finally:
        lock.release()
    monkeypatch.delenv("RSX_RUNNER")
    lock = L.TargetLock(tmp_path / "t.lock", command="xtest smb"); lock.acquire()
    try:
        assert L.status(tmp_path / "t.lock")["runner"] == "terminal"
    finally:
        lock.release()
