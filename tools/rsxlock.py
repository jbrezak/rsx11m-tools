#!/usr/bin/env python3
"""The target lock: the target takes one session at a time, so xtest, native builds and the debugger share a lock file.

The file holds the owner (user, host, pid), the command and the start time as JSON, and is created atomically.  A second
user waits (--wait) or is told who holds it.  A lock whose process has gone (a killed run) on this host is taken over;
a lock of another host is never taken over, since its process cannot be checked.

    rsxlock.py status LOCKFILE        prints the holder as JSON; exit 0 free, 1 held
"""
import datetime
import getpass
import json
import os
import socket
import sys
import time
from pathlib import Path


class LockHeld(Exception):
    def __init__(self, info: dict):
        self.info = info
        when = info.get("started", "?")
        super().__init__("the target is held by %s@%s (pid %s, %s) since %s" % (
            info.get("user", "?"), info.get("host", "?"), info.get("pid", "?"), info.get("command", "?"), when))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_lock(path: Path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _stale(info: dict) -> bool:
    return info.get("host") == socket.gethostname() and isinstance(info.get("pid"), int) and not _alive(info["pid"])


def status(path: Path) -> dict:
    info = read_lock(path)
    if info is None:
        return {"locked": False}
    out = dict(info)
    out.update(locked=True, stale=_stale(info), age_seconds=max(0.0, time.time() - float(info.get("started_epoch", 0))))
    return out


class TargetLock:
    def __init__(self, path, command: str = "", repo: str = "", wait: float = 0.0, poll: float = 1.0):
        self.path, self.command, self.repo, self.wait, self.poll = Path(path), command, repo, wait, poll
        self.took_over = None
        self._held = False

    def _record(self) -> dict:
        now = time.time()
        return {"pid": os.getpid(), "host": socket.gethostname(), "user": getpass.getuser(), "command": self.command,
                "repo": self.repo, "runner": os.environ.get("RSX_RUNNER", "").strip() or "terminal", "started_epoch": now,
                "started": datetime.datetime.fromtimestamp(now).isoformat(timespec="seconds")}

    def _try(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w") as f:
            json.dump(self._record(), f)
        return True

    def acquire(self) -> None:
        deadline = time.time() + self.wait
        while True:
            if self._try():
                self._held = True
                return
            info = read_lock(self.path)
            if info is not None and _stale(info):          # the owner is gone: take the lock over
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
                self.took_over = info
                continue
            if time.time() >= deadline:
                raise LockHeld(info or {})
            time.sleep(self.poll)

    def release(self) -> None:
        if not self._held:
            return
        info = read_lock(self.path)
        if info is not None and info.get("pid") == os.getpid() and info.get("host") == socket.gethostname():
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
        self._held = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 2 and argv[0] == "status":
        s = status(Path(argv[1]))
        print(json.dumps(s))
        return 1 if s["locked"] else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
