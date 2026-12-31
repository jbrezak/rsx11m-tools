#!/usr/bin/env python3
"""buildstatus.py --repo R --status FILE --log FILE [--total N | --makefile FILE] -- COMMAND...

Run a build command (make, from bin/xbuild), tee its output to a log and keep a status file next to the test runs'
(same shape as run.status.json: state, total, completed, failed, currentTarget, runner, ...), so the extension, an agent
or a person can follow a build started from anywhere.  Progress is counted from the build's own output: a line
"cd build/X && ... link11 ..." starts target X; the SUCCESS line (or make's "*** ... Error") finishes it.

SIGINT/SIGTERM go to the build's process group (a second one escalates to SIGKILL); the status then says it was
cancelled and the exit status is 130.  The runner is RSX_RUNNER ('extension', 'mcp:<agent>', or empty for a terminal).
"""
import argparse
import getpass
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone

START = re.compile(r"^cd build/([^/\s]+) && .*link11")
DONE = re.compile(r"^SUCCESS\s*$")
FAIL = re.compile(r"^make: \*\*\* .*Error")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def runner_identity() -> dict:
    raw = os.environ.get("RSX_RUNNER", "").strip()
    kind, _, name = raw.partition(":")
    try:
        user = getpass.getuser()
    except Exception:                                   # noqa: BLE001
        user = "unknown"
    return {"kind": kind or "terminal", "name": name, "pid": os.getpid(), "user": user, "host": socket.gethostname()}


def count_links(makefile: str) -> int:
    try:
        with open(makefile, encoding="utf-8", errors="replace") as f:
            return sum(1 for line in f if line.startswith("# task ") and "link with" in line)
    except OSError:
        return 0


class Status:
    def __init__(self, path: str, repo: str, total: int):
        self.path, self.last = path, 0.0
        self.d = {"state": "running", "repo": repo, "startedAt": now(), "updatedAt": now(), "runner": runner_identity(),
                  "total": total, "completed": 0, "failed": 0, "message": ""}
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def write(self, force: bool = False, **fields) -> None:
        self.d.update(fields)
        t = time.time()
        if not force and t - self.last < 0.3:
            return
        self.last = t
        self.d["updatedAt"] = now()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.d, f, indent=1)
        os.replace(tmp, self.path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--status", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--total", type=int, default=0)
    ap.add_argument("--makefile", help="count its \"# task NAME: link with ...\" lines for the total")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd:
        ap.error("no command")
    total = a.total or (count_links(a.makefile) if a.makefile else 0)
    st = Status(a.status, a.repo, total)
    os.makedirs(os.path.dirname(os.path.abspath(a.log)), exist_ok=True)
    st.write(True)

    try:
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                                 start_new_session=True)
    except OSError as e:
        st.write(True, state="failed", exitCode=127, message=str(e), finishedAt=now())
        print("%s: %s" % (cmd[0], e), file=sys.stderr)
        return 127

    signals = {"n": 0}

    def forward(signum, _frame):
        signals["n"] += 1
        sig = signal.SIGINT if signals["n"] == 1 else signal.SIGTERM if signals["n"] == 2 else signal.SIGKILL
        try:
            os.killpg(child.pid, sig)
        except OSError:
            pass
        st.write(True, message="cancelling")
    signal.signal(signal.SIGINT, forward)
    signal.signal(signal.SIGTERM, forward)

    started = finished = 0
    with open(a.log, "w", encoding="utf-8") as log:
        for line in child.stdout:                       # type: ignore[union-attr]
            log.write(line)
            log.flush()
            sys.stdout.write(line)
            sys.stdout.flush()
            text = line.rstrip("\n")
            m = START.match(text)
            if m:
                started += 1
                st.write(True, currentTarget=m.group(1))
            elif DONE.match(text):
                finished += 1
                st.write(True, completed=finished)
            elif FAIL.match(text):
                st.d["failed"] += 1
                if started > finished:
                    finished += 1
                st.write(True, completed=finished)
    code = child.wait()
    interrupted = signals["n"] > 0
    total = st.d["total"]
    passed = code == 0 and not interrupted
    fields = {"exitCode": code, "finishedAt": now(), "state": "passed" if passed else "failed"}
    if passed and total:
        fields["completed"] = total
    elif total:
        fields["completed"] = min(finished, total)
    if interrupted:
        fields.update(interrupted=True, message="cancelled")
    elif not passed:
        fields["message"] = "make exited with status %d" % code
    st.write(True, **fields)
    return 130 if interrupted else code


if __name__ == "__main__":
    sys.exit(main())
