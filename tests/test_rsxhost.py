import json, os, stat, sys, xml.etree.ElementTree as ET
from pathlib import Path
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import rsxhost as h  # noqa: E402
import rsxtest as r  # noqa: E402


def make_cfg(tmp_path, **extra):
    env = {"TARGET_HOST": "the target.test", "TARGET_USER": "sys", "TARGET_PASSWORD": "s3cretpw",
           "TARGET_DISPLAY_HOST": "10.0.0.9", "TARGET_RESULTS_DIR": str(tmp_path / "res"), "PATH": os.environ["PATH"]}
    env.update(extra)
    return r.Config(env, tmp_path), env


def driver(tmp_path, rel, body):
    p = tmp_path / "test" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("import os, sys\n" + body + "\nif __name__ == '__main__':\n    sys.exit(main())\n")
    return p


PASSING = "def main():\n    print('PASS: a')\n    print('RESULT: PASS (1/1 checks)')\n    return 0\n"
FAILING = "def main():\n    print('PASS: a')\n    print('FAIL: b detail')\n    print('RESULT: FAIL (1/2 checks)')\n    return 1\n"


def run(tmp_path, patterns=(), **extra):
    cfg, env = make_cfg(tmp_path, **extra)
    scripts = h.select(h.discover(tmp_path / "test"), patterns)
    suite = h.HostSuite(cfg, env, tmp_path / "test", log_file=cfg.results / "logs" / "x.log")
    return suite.run(scripts), cfg


def test_discovery_skips_helpers(tmp_path):
    driver(tmp_path, "a/ok.py", PASSING)
    (tmp_path / "test" / "a" / "helper.py").write_text("def f():\n    return 1\n")
    assert [s.rel for s in h.discover(tmp_path / "test")] == ["a/ok"]


def test_pass_fail_and_junit(tmp_path):
    driver(tmp_path, "a/ok.py", PASSING)
    driver(tmp_path, "a/bad.py", FAILING)
    results, cfg = run(tmp_path)
    by = {x.name: x for x in results}
    assert by["ok"].status == "passed" and by["bad"].status == "failed"
    assert "FAIL: b detail" in by["bad"].message
    root = ET.parse(cfg.results / "junit" / "a.xml").getroot()
    assert root.get("tests") == "2" and root.get("failures") == "1"


def test_env_mapping_and_secret_masking(tmp_path):
    driver(tmp_path, "a/env.py", "def main():\n"
           "    print(os.environ['TARGET_HOST'], os.environ['TARGET_USER'], os.environ['XCAP_DISPLAY_HOST'], os.environ['TARGET_PASSWORD'])\n"
           "    print('RESULT: PASS')\n    return 0\n")
    results, _ = run(tmp_path)
    out = results[0].output
    assert "the target.test sys 10.0.0.9" in out
    assert "s3cretpw" not in out and "XXXXXX" in out


def test_skip_known_failure_and_args(tmp_path):
    driver(tmp_path, "a/skipme.py", FAILING)
    driver(tmp_path, "a/known.py", FAILING)
    driver(tmp_path, "a/args.py", "def main():\n    print('RESULT: PASS' if sys.argv[1:] == ['x'] else 'RESULT: FAIL')\n    return 0 if sys.argv[1:] == ['x'] else 1\n")
    (tmp_path / "test" / "suite.json").write_text(json.dumps({"scripts": {
        "a/skipme": {"skip": "needs a thing"}, "a/known": {"knownFailure": "why"}, "a/args": {"args": ["x"]}}}))
    results, _ = run(tmp_path)
    by = {x.name: x for x in results}
    assert by["skipme"].status == "skipped" and by["known"].status == "skipped"
    assert "known failure (why)" in by["known"].message
    assert by["args"].status == "passed"


def test_timeout_kills_only_the_driver(tmp_path):
    driver(tmp_path, "a/slow.py", "def main():\n    import time\n    time.sleep(30)  # RESULT:\n    return 0\n")
    (tmp_path / "test" / "suite.json").write_text(json.dumps({"scripts": {"a/slow": {"timeoutSec": 1}}}))
    results, _ = run(tmp_path)
    assert results[0].status == "failed" and "timed out" in results[0].message


def test_dropped_session_is_retried_once_and_real_failures_are_not(tmp_path):
    marker = tmp_path / "marker"
    driver(tmp_path, "a/flaky.py", "def main():\n    m = %r\n    if not os.path.exists(m):\n        open(m, 'w').close()\n"
           "        print('ConnectionResetError: x')\n        return 1\n    print('RESULT: PASS')\n    return 0\n" % str(marker))
    driver(tmp_path, "a/real.py", FAILING)
    results, _ = run(tmp_path)
    by = {x.name: x for x in results}
    assert by["flaky"].status == "passed"
    assert by["real"].status == "failed"


def test_missing_result_line_and_refusal(tmp_path):
    driver(tmp_path, "a/noresult.py", "def main():\n    print('RESULT: nothing')\n    return 0\n")
    driver(tmp_path, "a/refuse.py", "def main():\n    print('set TARGET_PASSWORD')\n    # RESULT:\n    return 2\n")
    results, _ = run(tmp_path)
    by = {x.name: x for x in results}
    assert by["noresult"].status == "failed" and "no RESULT line" in by["noresult"].message
    assert by["refuse"].status == "error"


def test_patterns_and_cli_list(tmp_path, capsys):
    driver(tmp_path, "a/one.py", PASSING)
    driver(tmp_path, "b/two.py", PASSING)
    assert h.main(["--scripts", str(tmp_path / "test"), "--list", "b/*"]) == 0
    assert capsys.readouterr().out.split() == ["b/two"]


def test_preflight_requires_password_and_display(tmp_path, monkeypatch):
    driver(tmp_path, "rsxterm/g.py", PASSING)
    cfg, _ = make_cfg(tmp_path, TARGET_PASSWORD="")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr(h, "default_display", lambda: "")
    problems = h.preflight(cfg, h.discover(tmp_path / "test"))
    assert any("TARGET_PASSWORD" in p for p in problems) and any("DISPLAY" in p for p in problems)


def test_display_defaults(tmp_path, monkeypatch):
    cfg, env = make_cfg(tmp_path)
    monkeypatch.setattr(h, "local_address_for", lambda host: "10.1.1.1")
    detected = {k: v for k, v in env.items() if k != "TARGET_DISPLAY_HOST"}
    e = h.driver_env(cfg, detected, tmp_path)
    assert e["XCAP_DISPLAY_HOST"] == "10.1.1.1" and e["XCAP_DISPLAY_NUM"] == "0"
    e = h.driver_env(cfg, env, tmp_path)           # given explicitly: the drivers' own number stays
    assert e["XCAP_DISPLAY_HOST"] == "10.0.0.9" and "XCAP_DISPLAY_NUM" not in e


# ---- the common runner integration: lock, preconditions, status identity, summary, cancel

def cli(tmp_path, monkeypatch, *args, suite=None):
    """h.main() on a tree of drivers under tmp_path/test, results in tmp_path/res, target.env from the test."""
    (tmp_path / "target.env").write_text("TARGET_HOST=the target.test\nTARGET_USER=sys\nTARGET_PASSWORD=s3cretpw\n"
                                         "TARGET_DISPLAY_HOST=10.0.0.9\n")
    (tmp_path / "target.env").chmod(0o600)
    if suite is not None:
        (tmp_path / "test" / "suite.json").write_text(json.dumps(suite))
    monkeypatch.setenv("DISPLAY", "/tmp/fake-display")
    return h.main(["--scripts", str(tmp_path / "test"), "--root", str(tmp_path), "--results", str(tmp_path / "res"),
                   *args])


def test_status_names_the_runner_and_start(tmp_path, monkeypatch):
    driver(tmp_path, "a/ok.py", PASSING)
    assert cli(tmp_path, monkeypatch) == 0
    st = json.loads((tmp_path / "res" / "status" / "run.status.json").read_text())
    assert st["state"] == "passed" and "startedAt" in st and st["runner"]["pid"] == os.getpid()


def test_summary_json_for_the_views(tmp_path, monkeypatch):
    driver(tmp_path, "a/ok.py", PASSING)
    driver(tmp_path, "a/bad.py", FAILING)
    assert cli(tmp_path, monkeypatch) == 1
    s = json.loads((tmp_path / "res" / "summary.json").read_text())
    assert s["total"] == 2 and s["failed"] == 1 and not s["interrupted"]
    assert {t["name"]: t["status"] for t in s["tests"]} == {"ok": "passed", "bad": "failed"}


def test_the_target_lock_is_taken_and_released(tmp_path, monkeypatch):
    driver(tmp_path, "a/lock.py", "def main():\n"
           "    print('PASS: held' if os.path.exists(os.environ['LOCKFILE']) else 'FAIL: not held')\n"
           "    print('RESULT: PASS' if os.path.exists(os.environ['LOCKFILE']) else 'RESULT: FAIL')\n"
           "    return 0 if os.path.exists(os.environ['LOCKFILE']) else 1\n")
    monkeypatch.setenv("LOCKFILE", str(tmp_path / "target.lock"))
    assert cli(tmp_path, monkeypatch) == 0
    assert not (tmp_path / "target.lock").exists()             # released at the end


def test_a_held_lock_stops_the_run_before_any_driver(tmp_path, monkeypatch, capsys):
    driver(tmp_path, "a/ran.py", "def main():\n    open(os.environ['MARK'], 'w').write('x')\n    print('RESULT: PASS')\n    return 0\n")
    monkeypatch.setenv("MARK", str(tmp_path / "ran"))
    (tmp_path / "target.lock").write_text(json.dumps({"user": "other", "host": "elsewhere", "pid": 1, "command": "xtest x",
                                                      "started": "2026-12-27T00:00:00"}))
    assert cli(tmp_path, monkeypatch) == 3
    assert not (tmp_path / "ran").exists()
    assert "held by other@elsewhere" in capsys.readouterr().err


def test_missing_mounts_are_a_precondition_not_failures(tmp_path, monkeypatch, capsys):
    driver(tmp_path, "a/ran.py", "def main():\n    open(os.environ['MARK'], 'w').write('x')\n    print('RESULT: PASS')\n    return 0\n")
    monkeypatch.setenv("MARK", str(tmp_path / "ran"))
    monkeypatch.setattr(h, "mounted_devices", lambda cfg, devices: [d for d in devices if d == "DU0:"])
    suite = {"defaults": {"requires": {"mounted": ["DU0:", "DU1:", "SM0:"]}}, "scripts": {}}
    assert cli(tmp_path, monkeypatch, suite=suite) == 2
    assert not (tmp_path / "ran").exists()
    err = capsys.readouterr().err
    assert "DU1:" in err and "SM0:" in err and "DU0:" not in err.split("not mounted")[-1]
    assert not (tmp_path / "target.lock").exists()             # the lock is released on the way out


def test_mounted_devices_pass_the_precondition(tmp_path, monkeypatch):
    driver(tmp_path, "a/ok.py", PASSING)
    monkeypatch.setattr(h, "mounted_devices", lambda cfg, devices: list(devices))
    suite = {"defaults": {"requires": {"mounted": ["DU0:"]}}, "scripts": {}}
    assert cli(tmp_path, monkeypatch, suite=suite) == 0


def test_per_script_timeout_comes_from_suite_json(tmp_path, monkeypatch):
    driver(tmp_path, "a/slow.py", "import time\ndef main():\n    time.sleep(2)\n    print('RESULT: PASS')\n    return 0\n")
    suite = {"defaults": {"timeoutSec": 1, "retries": 0}, "scripts": {"a/slow": {"timeoutSec": 20}}}
    assert cli(tmp_path, monkeypatch, suite=suite) == 0


def test_sigterm_cancels_and_releases_the_lock(tmp_path):
    import signal, subprocess, time
    driver(tmp_path, "a/hang.py", "import time\ndef main():\n    time.sleep(60)\n    print('RESULT: PASS')\n    return 0\n")
    (tmp_path / "target.env").write_text("TARGET_HOST=the target.test\nTARGET_USER=sys\nTARGET_PASSWORD=s3cretpw\n"
                                         "TARGET_DISPLAY_HOST=10.0.0.9\n")
    (tmp_path / "target.env").chmod(0o600)
    env = dict(os.environ, DISPLAY="/tmp/fake-display")
    p = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(h.__file__), "rsxhost.py"), "--scripts", str(tmp_path / "test"),
                          "--root", str(tmp_path), "--results", str(tmp_path / "res")], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    end = time.time() + 20
    while time.time() < end and not (tmp_path / "target.lock").exists():
        time.sleep(0.1)
    assert (tmp_path / "target.lock").exists()
    time.sleep(1)
    p.send_signal(signal.SIGTERM)
    p.communicate(timeout=30)
    assert not (tmp_path / "target.lock").exists()
    s = json.loads((tmp_path / "res" / "summary.json").read_text())
    assert s["interrupted"] is True
