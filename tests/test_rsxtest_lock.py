"""xtest takes the target lock before it opens the session, and writes a JSON summary of the run."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import rsxlock as L
import rsxtest as r


MODEL = {"targets": [{"name": "app", "remoteRoot": "SY:[X]", "tests": [{"name": "t1", "command": "RUN A"}]}]}


def project(tmp_path):
    (tmp_path / "rsx11m.build.json").write_text(json.dumps(MODEL))
    (tmp_path / "target.env").write_text("TARGET_HOST=the target\nTARGET_USER=1,54\nTARGET_PASSWORD=x\n")
    os.chmod(tmp_path / "target.env", 0o600)
    return ["--model", str(tmp_path / "rsx11m.build.json"), "--root", str(tmp_path), "--env-file", str(tmp_path / "target.env"),
            "--results", str(tmp_path / "test-results" / "app")]


def test_a_held_lock_stops_the_run_before_any_session(tmp_path, capsys, monkeypatch):
    args = project(tmp_path)
    lock = L.TargetLock(tmp_path / "test-results" / "target.lock", command="xtest smb"); lock.acquire()
    opened = []
    monkeypatch.setattr(r, "open_commands", lambda *a, **k: opened.append(1))
    try:
        assert r.main(args + ["app.*"]) == 3
    finally:
        lock.release()
    err = capsys.readouterr().err
    assert "xtest smb" in err and "held" in err.lower() and not opened


def test_status_option_reports_the_holder_and_does_not_run(tmp_path, capsys):
    args = project(tmp_path)
    assert r.main(args + ["--status"]) == 0 and json.loads(capsys.readouterr().out) == {"locked": False}
    lock = L.TargetLock(tmp_path / "test-results" / "target.lock", command="xtest smb"); lock.acquire()
    try:
        assert r.main(args + ["--status"]) == 1
        assert json.loads(capsys.readouterr().out)["command"] == "xtest smb"
    finally:
        lock.release()


def test_summary_json_lists_every_test(tmp_path):
    res = [r.Result("app", "t1"), r.Result("app", "t2")]
    res[0].status, res[0].seconds = "passed", 1.5
    res[1].status, res[1].message = "failed", "expectation failed"
    out = tmp_path / "summary.json"
    r.write_summary(res, out, log=tmp_path / "logs" / "run-1.log", started=1000.0, finished=1010.0)
    d = json.loads(out.read_text())
    assert d["total"] == 2 and d["failed"] == 1 and d["passed"] == 1 and d["duration_seconds"] == 10.0
    assert d["log"].endswith("run-1.log")
    assert d["tests"][1] == {"target": "app", "name": "t2", "status": "failed", "message": "expectation failed",
                             "seconds": 0.0}


def test_an_interrupt_writes_partial_results_cleans_up_and_releases_the_lock(tmp_path, monkeypatch):
    """cancel from the extension = SIGINT/SIGTERM: results so far are kept, the scratch directory is cleaned,
    the session is brought back to MCR, the lock is released, and the exit code is 130"""
    args = project(tmp_path)
    calls = []

    class T:
        def close(self): calls.append("close")

    monkeypatch.setattr(r, "open_commands", lambda *a, **k: T())
    monkeypatch.setattr(r, "open_files", lambda *a, **k: None)

    def boom(self, patterns):
        self.results.append(r.Result("app", "done1"))
        raise KeyboardInterrupt
    monkeypatch.setattr(r.Runner, "run", boom)
    assert r.main(args + ["app.*"]) == 130
    assert calls == ["close"]
    assert not (tmp_path / "test-results" / "target.lock").exists()
    summary = json.loads((tmp_path / "test-results" / "app" / "summary.json").read_text())
    assert summary["interrupted"] is True and summary["total"] == 1


def test_sigterm_is_handled_like_an_interrupt(tmp_path, monkeypatch):
    import signal
    args = project(tmp_path)
    monkeypatch.setattr(r, "open_commands", lambda *a, **k: type("T", (), {"close": lambda s: None})())
    monkeypatch.setattr(r, "open_files", lambda *a, **k: None)
    seen = {}

    def run(self, patterns):
        os.kill(os.getpid(), signal.SIGTERM)
        seen["after"] = True
        return []
    monkeypatch.setattr(r.Runner, "run", run)
    old = signal.getsignal(signal.SIGTERM)
    try:
        assert r.main(args + ["app.*"]) == 130
    finally:
        signal.signal(signal.SIGTERM, old)
    assert "after" not in seen
