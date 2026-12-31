"""buildstatus.py: run a build command, keep its log and a status file the extension, an agent or a person can read.

The status file has the shape of the test runs' run.status.json (state, total, completed, failed, runner, ...), so one
viewer shows both.  Progress is counted from the build's own output: a "cd build/X && ... link11" line starts a target
and the SUCCESS line (or make's "Error") that follows finishes it."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

TOOL = os.path.join(os.path.dirname(__file__), "..", "tools", "buildstatus.py")


def run(tmp_path, script, *extra, env=None, timeout=60):
    status = tmp_path / "status" / "build.status.json"
    log = tmp_path / "logs" / "build.log"
    e = dict(os.environ)
    e.pop("RSX_RUNNER", None)
    e.update(env or {})
    p = subprocess.run([sys.executable, TOOL, "--repo", "smb", "--status", str(status), "--log", str(log), *extra,
                        "--", sys.executable, "-c", script], capture_output=True, text=True, env=e, timeout=timeout)
    data = json.loads(status.read_text()) if status.exists() else None
    return p, data, log


BUILD = r'''
print("build-root: building smb with 4 jobs", flush=True)
for t in ("SMBCLI", "SMBACP"):
    print("cd build/%s && /x/link11 --tkb %s.TKB" % (t, t), flush=True)
    print("SUCCESS", flush=True)
'''


def test_a_passing_build_counts_its_targets_and_writes_the_log(tmp_path):
    mk = tmp_path / "makefile"
    mk.write_text("LINK11 ?= /x/link11\n# task SMBCLI: link with link11\n\tcd build/SMBCLI && link11 --tkb A\n# task SMBACP: link with link11\n\tcd build/SMBACP && link11 --tkb B\n\t@test -f x || { echo 'link11 did not produce x' >&2; exit 1; }\n")
    p, st, log = run(tmp_path, BUILD, "--makefile", str(mk))
    assert p.returncode == 0
    assert st["state"] == "passed" and st["total"] == 2 and st["completed"] == 2 and st["failed"] == 0
    assert st["exitCode"] == 0 and st["startedAt"] and st["updatedAt"] and st["finishedAt"]
    text = log.read_text()
    assert "building smb" in text and text.count("SUCCESS") == 2          # the log has the whole output
    assert "SUCCESS" in p.stdout                                          # and it is still shown to the caller


def test_a_failing_target_is_counted_and_the_exit_code_is_kept(tmp_path):
    script = BUILD + r'''
print("cd build/SMBRES && /x/link11 --tkb R.TKB", flush=True)
print("ERROR: Cannot find SY:NTLMV2", flush=True)
print("make: *** [build/SMBRES/SMBRES.TSK] Error 1", flush=True)
sys.exit(2)
'''
    p, st, _ = run(tmp_path, "import sys\n" + script, "--total", "3")
    assert p.returncode == 2
    assert st["state"] == "failed" and st["exitCode"] == 2
    assert st["total"] == 3 and st["completed"] == 3 and st["failed"] == 1
    assert st["currentTarget"] == "SMBRES"


def test_the_runner_identity_comes_from_RSX_RUNNER(tmp_path):
    _, st, _ = run(tmp_path, BUILD, env={"RSX_RUNNER": "mcp:claude"})
    assert st["runner"]["kind"] == "mcp" and st["runner"]["name"] == "claude" and st["runner"]["pid"]
    _, st, _ = run(tmp_path, BUILD)
    assert st["runner"]["kind"] == "terminal"


def test_the_status_is_running_while_the_build_runs_and_names_the_current_target(tmp_path):
    script = r'''
import time
print("cd build/SMBCLI && /x/link11 --tkb A", flush=True)
time.sleep(30)
'''
    status = tmp_path / "status" / "build.status.json"
    p = subprocess.Popen([sys.executable, TOOL, "--repo", "smb", "--status", str(status), "--log", str(tmp_path / "b.log"),
                          "--total", "5", "--", sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        st = None
        for _ in range(100):
            time.sleep(0.1)
            if status.exists():
                st = json.loads(status.read_text())
                if st.get("currentTarget") == "SMBCLI":
                    break
        assert st and st["state"] == "running" and st["currentTarget"] == "SMBCLI" and st["total"] == 5
        assert st["runner"]["pid"] == p.pid                              # what a cancel signals
    finally:
        p.send_signal(signal.SIGINT)
        p.wait(timeout=20)


def test_sigint_stops_the_build_and_records_it_as_interrupted(tmp_path):
    script = r'''
import time
print("cd build/SMBCLI && /x/link11 --tkb A", flush=True)
time.sleep(60)
'''
    status = tmp_path / "status" / "build.status.json"
    p = subprocess.Popen([sys.executable, TOOL, "--repo", "smb", "--status", str(status), "--log", str(tmp_path / "b.log"),
                          "--", sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    for _ in range(100):
        time.sleep(0.1)
        if status.exists():
            break
    p.send_signal(signal.SIGINT)
    assert p.wait(timeout=30) == 130
    st = json.loads(status.read_text())
    assert st["state"] == "failed" and st["interrupted"] is True and st["message"] == "cancelled"
    assert st["finishedAt"]


def test_a_command_that_cannot_start_is_a_failed_build_not_a_traceback(tmp_path):
    status = tmp_path / "s.json"
    p = subprocess.run([sys.executable, TOOL, "--repo", "smb", "--status", str(status), "--log", str(tmp_path / "b.log"),
                        "--", "/no/such/command"], capture_output=True, text=True)
    assert p.returncode == 127
    st = json.loads(status.read_text())
    assert st["state"] == "failed" and st["exitCode"] == 127 and "Traceback" not in p.stderr


def test_the_log_directory_and_status_directory_are_created_and_the_status_write_is_atomic(tmp_path):
    p, st, log = run(tmp_path, BUILD)
    assert log.exists() and not list((tmp_path / "status").glob("*.tmp"))
