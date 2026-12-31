#!/usr/bin/env python3
"""rsxhost: run a tree of host-side test drivers against the target, one at a time, and report as JUnit.

Some suites (a `test/` directory of scripts) are Python drivers, not model tests: each one logs in to the target
over telnet, starts a client, drives it, and prints one PASS/FAIL line per check and a final
`RESULT: PASS (n/n checks)` (or `RESULT: FAIL`).  This runner discovers them, gives each the environment it
expects, enforces a timeout, retries once when the telnet session dropped, and writes the same reports as
rsxtest.py (JUnit per directory, a status file, a session log, per-script screenshots).

    python3 tools/rsxhost.py --scripts ~/Source/build-root/src/x11/test [PATTERN...]
    PATTERN is a glob over `dir/script` (e.g. `rsxterm/clr`, `xfb/*`); the default is every driver.

Settings come from the same target.env / TARGET_* variables as rsxtest.py and reach the drivers under the same
names (TARGET_HOST/USER/PASSWORD).  Also used:
    TARGET_DISPLAY_HOST  what the target uses as its X display host (default: this machine's address as the
                         target sees it)            -> XCAP_DISPLAY_HOST
    TARGET_DISPLAY_NUM   the display number          -> XCAP_DISPLAY_NUM (0 when the host is detected: the
                         local XQuartz, reached directly, which must list the target in `xhost`)
    DISPLAY              XQuartz's socket (default: `launchctl getenv DISPLAY` on macOS)

`<scripts>/suite.json` (optional) tunes single drivers:
    {"defaults": {"timeoutSec": 560, "retries": 1},
     "scripts": {"rsxterm/vt-screens": {"skip": "needs a directory argument"},
                 "xfb/sm": {"knownFailure": "cause unexplained"},
                 "rsxterm/keys": {"timeoutSec": 900, "args": [], "env": {"TYPE_WAIT": "2"}}}}
A driver marked knownFailure is reported as skipped when it fails (and noted when it unexpectedly passes).

One driver at a time (the target and the X display cannot be shared).  Nothing here changes the X resource
database; it is read before and after, and a change is logged.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rsxtest import (Config, ConfigError, Redactor, Result, load_env_file,  # noqa: E402
                     open_commands, runner_identity, write_junit, write_summary)

DEFAULT_TIMEOUT_SEC = 560.0
RESULT_RE = re.compile(r"^\s*RESULT:\s*(PASS|FAIL)\b(.*)$", re.M)
FAIL_RE = re.compile(r"^\s*FAIL\b.*$", re.M)
# what a dropped or refused telnet session looks like in a driver's output
DROPPED_RE = re.compile(r"ConnectionResetError|ConnectionRefusedError|BrokenPipeError|Connection (?:reset|closed)|"
                        r"EOFError|socket\.timeout|TimeoutError|timed out", re.I)


class Script:
    def __init__(self, rel: str, path: Path, options: dict):
        self.rel, self.path, self.options = rel, path, options
        self.directory, _, self.name = rel.rpartition("/")


def discover(root: Path) -> List[Script]:
    """every `dir/script.py` that prints a RESULT: line and runs as a program (helpers are left out)"""
    suite = {}
    manifest = root / "suite.json"
    if manifest.is_file():
        suite = json.loads(manifest.read_text(encoding="utf-8"))
    defaults = suite.get("defaults") or {}
    overrides = suite.get("scripts") or {}
    scripts = []
    for path in sorted(root.glob("*/*.py")) + sorted(root.glob("*/*/*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if "RESULT:" not in text or "__main__" not in text:
            continue
        rel = path.relative_to(root).with_suffix("").as_posix()
        scripts.append(Script(rel, path, {**defaults, **(overrides.get(rel) or {})}))
    return scripts


def select(scripts: Sequence[Script], patterns: Sequence[str]) -> List[Script]:
    if not patterns:
        return list(scripts)
    return [s for s in scripts if any(fnmatch.fnmatch(s.rel, p) for p in patterns)]


def local_address_for(host: str) -> str:
    """the address of this machine as `host` sees it (a UDP connect sends nothing)"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, 9))
            return s.getsockname()[0]
    except OSError:
        return ""


def default_display() -> str:
    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"]
    if sys.platform == "darwin":
        try:
            r = subprocess.run(["launchctl", "getenv", "DISPLAY"], capture_output=True, text=True, timeout=5)
            return r.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def driver_env(cfg: Config, base: Dict[str, str], shotdir: Path, extra: Optional[dict] = None) -> Dict[str, str]:
    env = dict(base)
    env["TARGET_HOST"] = cfg.host
    if cfg.user:
        env["TARGET_USER"] = cfg.user
    env["TARGET_PASSWORD"] = cfg.password
    display_host = base.get("TARGET_DISPLAY_HOST") or base.get("XCAP_DISPLAY_HOST")
    detected = not display_host
    if detected:
        display_host = local_address_for(cfg.host)
    if display_host:
        env["XCAP_DISPLAY_HOST"] = display_host
    if base.get("TARGET_DISPLAY_NUM"):
        env["XCAP_DISPLAY_NUM"] = base["TARGET_DISPLAY_NUM"]
    elif detected and not base.get("XCAP_DISPLAY_NUM"):
        env["XCAP_DISPLAY_NUM"] = "0"       # this machine's own XQuartz, direct (the drivers' 90 is the proxy)
    display = default_display()
    if display:
        env["DISPLAY"] = display
    if "/opt/X11/bin" not in env.get("PATH", ""):
        env["PATH"] = env.get("PATH", "") + os.pathsep + "/opt/X11/bin"
    env["SHOTDIR"] = str(shotdir)
    env["PYTHONUNBUFFERED"] = "1"
    for k, v in (extra or {}).items():
        env[k] = str(v)
    return env


def xrdb_snapshot(env: Dict[str, str]) -> Optional[str]:
    try:
        r = subprocess.run(["xrdb", "-query"], capture_output=True, text=True, timeout=10, env=env)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def run_process(argv: List[str], cwd: Path, env: Dict[str, str], timeout_sec: float):
    """(returncode, output, timed_out); a driver that overruns gets its own process group killed, nothing else"""
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout_sec)
        return proc.returncode, out, False
    except KeyboardInterrupt:                         # cancel (SIGINT, or SIGTERM turned into one): stop the driver, then go on up
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.communicate(timeout=15)
        except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        raise
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGTERM)       # the driver restores the X resources on SIGTERM
            out, _ = proc.communicate(timeout=15)
        except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            out, _ = proc.communicate()
        return -1, out or "", True


def evaluate(rc: int, out: str, timed_out: bool, timeout_sec: float):
    """(status, message) from the driver's exit status and RESULT line"""
    results = RESULT_RE.findall(out)
    last = results[-1] if results else None
    fails = FAIL_RE.findall(out)
    if timed_out:
        return "failed", "timed out after %d s" % timeout_sec
    if rc == 2 and not last:
        return "error", "the driver refused to start: " + (out.strip().splitlines() or ["(no output)"])[-1][:200]
    if last and last[0] == "PASS" and rc == 0:
        return "passed", ("RESULT: PASS" + last[1]).strip()
    if last and last[0] == "PASS":
        return "failed", "RESULT: PASS but the exit status was %d" % rc
    if last:
        first = fails[0].strip() if fails else ""
        return "failed", ("RESULT: FAIL%s; %s" % (last[1], first) if first else "RESULT: FAIL" + last[1]).strip()
    if fails:
        return "failed", "stopped early (exit status %d): %s" % (rc, fails[0].strip()[:200])
    tail = (out.strip().splitlines() or ["(no output)"])[-1][:200]
    return "failed", "no RESULT line (exit status %d): %s" % (rc, tail)


class HostSuite:
    def __init__(self, cfg: Config, base_env: Dict[str, str], root: Path, log_file: Optional[Path] = None,
                 python: str = ""):
        self.cfg, self.base_env, self.root = cfg, base_env, root
        self.python = python or sys.executable
        self.redact = Redactor(cfg.secrets())
        self.log_file = log_file
        self.results: List[Result] = []
        self.started = datetime.now(timezone.utc)
        self.interrupted = False

    def log(self, text: str) -> None:
        line = self.redact(text)
        print(line, flush=True)
        if self.log_file:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            with self.log_file.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def status(self, **fields) -> None:
        path = self.cfg.results / "status" / "run.status.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"updatedAt": datetime.now(timezone.utc).isoformat(), "startedAt": self.started.isoformat(),
                "runner": runner_identity()}
        data.update(fields)
        path.write_text(json.dumps(data, indent=1), encoding="utf-8")

    def run_script(self, script: Script) -> Result:
        res = Result(script.directory or ".", script.name)
        opts = script.options
        if opts.get("skip"):
            res.status, res.message = "skipped", str(opts["skip"])
            self.log("SKIPPED %s: %s" % (script.rel, res.message))
            return res
        timeout = float(opts.get("timeoutSec") or DEFAULT_TIMEOUT_SEC)
        retries = int(opts.get("retries", 1))
        shots = self.cfg.results / "artifacts" / script.rel.replace("/", ".")
        shots.mkdir(parents=True, exist_ok=True)
        env = driver_env(self.cfg, self.base_env, shots, opts.get("env"))
        argv = [self.python, "-u", str(script.path)] + [str(a) for a in opts.get("args") or []]
        t0 = time.time()
        attempt = 0
        while True:
            attempt += 1
            self.log("running %s%s" % (script.rel, " (retry)" if attempt > 1 else ""))
            rc, out, timed_out = run_process(argv, script.path.parent, env, timeout)
            out = self.redact(out)
            res.status, res.message = evaluate(rc, out, timed_out, timeout)
            res.output = out
            if res.status == "passed" or attempt > retries or timed_out:
                break
            if not DROPPED_RE.search(out):
                break                               # a real failure is not retried
            self.log("the telnet session dropped; trying %s once more" % script.rel)
        res.seconds = time.time() - t0
        known = opts.get("knownFailure")
        if known and res.status in ("failed", "error"):
            res.message = "known failure (%s): %s" % (known, res.message)
            res.status = "skipped"
        elif known and res.status == "passed":
            res.message += " (marked as a known failure: %s)" % known
        self.log("%s %s: %s" % (res.status.upper(), script.rel, res.message))
        return res

    def run(self, scripts: Sequence[Script]) -> List[Result]:
        before = xrdb_snapshot(driver_env(self.cfg, self.base_env, self.cfg.results))
        self.status(state="running", total=len(scripts))
        last_dir = None
        try:
            for i, script in enumerate(scripts, 1):
                if last_dir is not None and script.directory != last_dir:
                    write_junit(self.results, self.cfg.results / "junit")
                last_dir = script.directory
                self.status(state="running", currentTarget=script.directory, currentTest=script.name,
                            testIndex=i, testCount=len(scripts))
                self.results.append(self.run_script(script))
        except KeyboardInterrupt:
            self.interrupted = True
            self.log("interrupted; %d drivers finished" % len(self.results))
        finally:
            if self.results:
                write_junit(self.results, self.cfg.results / "junit")
            after = xrdb_snapshot(driver_env(self.cfg, self.base_env, self.cfg.results))
            if before is not None and after is not None and before != after:
                self.log("WARNING: the X resource database changed during the run (xrdb -query); compare it "
                         "with ~/.Xresources before trusting colour or menu-bar failures")
        failed = [r for r in self.results if r.status in ("failed", "error")]
        state = "cancelled" if self.interrupted else ("failed" if failed else "passed")
        self.status(state=state, total=len(scripts), failed=len(failed),
                    message=failed[0].message if failed else "")
        return self.results


def suite_requires(scripts_dir: Path) -> List[str]:
    """devices suite.json says must be mounted on the target (defaults.requires.mounted)"""
    try:
        data = json.loads((scripts_dir / "suite.json").read_text())
    except (OSError, ValueError):
        return []
    return list((data.get("defaults", {}).get("requires", {}) or {}).get("mounted", []))


def mounted_devices(cfg: Config, devices: Sequence[str]) -> List[str]:
    """the DEVICES the target reports as mounted (DEV dev:); nothing is mounted or changed"""
    transport = open_commands(cfg.transport, cfg)
    transport.start("")
    try:
        return [d for d in devices if "Mounted" in transport.run("dev " + d, 60000)]
    finally:
        transport.close()


def preflight(cfg: Config, scripts: Sequence[Script]) -> List[str]:
    """problems that would fail every driver, found before the first one runs"""
    problems = []
    if not cfg.host:
        problems.append("TARGET_HOST is not set")
    if not cfg.password:
        problems.append("TARGET_PASSWORD is not set (the drivers need TARGET_PASSWORD)")
    if any(s.directory in ("rsxterm", "xfb", "xfv", "xhelp", "xrmd", "xclock", "xcalc", "x11ctl")
           for s in scripts):
        if not default_display():
            problems.append("no DISPLAY (XQuartz is not running, or `launchctl getenv DISPLAY` is empty)")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scripts", required=True, help="the directory of drivers (e.g. `test`)")
    ap.add_argument("--root", default="", help="project root, for target.env and test-results (default: the "
                                               "parent of --scripts)")
    ap.add_argument("--env-file", default="")
    ap.add_argument("--results", default="")
    ap.add_argument("--list", action="store_true", help="list the selected drivers and stop")
    ap.add_argument("--lock", default="", help="target lock file (default <results>/../target.lock, shared by all repos)")
    ap.add_argument("--wait", type=float, default=0.0, help="seconds to wait for the target lock (default: fail at once)")
    ap.add_argument("patterns", nargs="*", help="glob over dir/script; default all")
    a = ap.parse_args(argv)
    scripts_dir = Path(a.scripts).resolve()
    root = Path(a.root).resolve() if a.root else scripts_dir.parent
    env = dict(os.environ)
    try:
        if a.env_file:
            load_env_file(Path(a.env_file), env)
        else:
            for candidate in (root / "target.env", root.parent / "target.env"):
                if candidate.is_file():
                    load_env_file(candidate, env)
                    break
        if a.results:
            env["TARGET_RESULTS_DIR"] = a.results
        cfg = Config(env, root)
        chosen = select(discover(scripts_dir), a.patterns)
        if a.list:
            for s in chosen:
                note = " (skip: %s)" % s.options["skip"] if s.options.get("skip") else ""
                print(s.rel + note)
            return 0
        if not chosen:
            print("no drivers selected", file=sys.stderr)
            return 2
        problems = preflight(cfg, chosen)
        if problems:
            raise ConfigError("; ".join(problems))
    except ConfigError as exc:
        print("rsxhost: %s" % exc, file=sys.stderr)
        return 2
    import rsxlock
    lock_path = Path(a.lock) if a.lock else cfg.results.resolve().parent / "target.lock"
    lock = rsxlock.TargetLock(lock_path, command="xgui " + " ".join(a.patterns), repo=root.name, wait=a.wait)
    try:
        lock.acquire()                                  # before any session: the target takes one at a time
    except rsxlock.LockHeld as exc:
        print("rsxhost: %s (lock file %s)" % (exc, lock_path), file=sys.stderr)
        return 3
    if lock.took_over:
        print("rsxhost: took over the lock of %s (pid %s, gone)" % (lock.took_over.get("command"), lock.took_over.get("pid")))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_file = cfg.results / "logs" / ("host-%s.log" % stamp)
    suite = HostSuite(cfg, env, scripts_dir, log_file=log_file)
    started = time.time()

    def on_term(*_):
        raise KeyboardInterrupt
    old_term = signal.signal(signal.SIGTERM, on_term)
    try:
        need = suite_requires(scripts_dir)
        missing = [d for d in need if d not in mounted_devices(cfg, need)] if need else []
        if missing:
            msg = "not mounted on the target: %s (suite.json defaults.requires.mounted); mount them first" % ", ".join(missing)
            print("rsxhost: %s" % msg, file=sys.stderr)
            suite.status(state="error", total=len(chosen), message=msg)
            return 2
        results = suite.run(chosen)
    finally:
        signal.signal(signal.SIGTERM, old_term)
        lock.release()
    write_summary(results, cfg.results / "summary.json", log=log_file, started=started, finished=time.time(),
                  interrupted=suite.interrupted)
    bad = [r for r in results if r.status in ("failed", "error")]
    print("%d drivers, %d failed, %d skipped" % (len(results), len(bad),
                                                 sum(r.status == "skipped" for r in results)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
