#!/usr/bin/env python3
"""rsxtest -- run the `tests` of an rsx11m.build.json model against an RSX-11M system.

    rsxtest.py --model rsx11m.build.json [--root DIR] [--results DIR] [TARGET[.TEST] ...]
    rsxtest.py --model rsx11m.build.json --list

Serial by design: one session, one test at a time.  A pattern may use shell globs (`smb.*`, `*.smoke`).

Configuration comes from environment variables, with a protected file in the root as the usual source
(`target.env`, KEY=VALUE lines, mode 600; a variable already in the environment wins):

    TARGET_HOST  TARGET_USER  TARGET_PASSWORD  TARGET_TELNET_PORT  TARGET_COMMAND_TIMEOUT
    TARGET_TRANSPORT   command channel URL: telnet://host[:port] (default), ssh://user@host[:port]
    TARGET_FILES       file copy URL: ftp://host[:port] (default), file:///mount/point
    TARGET_RESULTS_DIR where logs and reports go (default <root>/test-results)
    TARGET_VAR_<NAME>  the value of the model's secure variable <NAME>

Reports: JUnit XML (`junit/<target>.xml`), a status file per run (`status/run.status.json`) updated while the
run progresses, and the session log (`logs/<run>.log`).  Secrets are masked in all of them.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from rsxtelnet import TestTimeout, parse_crash_output, postmortem_note  # noqa: E402
from typing import Callable, Dict, List, Optional, Sequence, Tuple

MCR_ERROR = re.compile(r"(INS|CLI|TKB|LBR|ACS|NCP|MAC|LST) -- ", re.I)
TASK_ACTIVE = re.compile(r"MCR\s*--\s*Task active", re.I)
MAX_TASK_ACTIVE_RETRIES = 5
DEFAULT_TIMEOUT_MS = 15000


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- configuration

def load_env_file(path: Path, env: Dict[str, str]) -> None:
    """KEY=VALUE lines into env, without overriding what is already there."""
    if not path.is_file():
        return
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError("%s is readable by group or others: chmod 600 it" % path)
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        env.setdefault(k.strip(), v)


class Config:
    def __init__(self, env: Dict[str, str], root: Path):
        self.env = env
        self.root = root
        self.host = env.get("TARGET_HOST", "")
        self.user = env.get("TARGET_USER", "")
        self.password = env.get("TARGET_PASSWORD", "")
        self.timeout_ms = int(env.get("TARGET_COMMAND_TIMEOUT", "60")) * 1000
        self.transport = env.get("TARGET_TRANSPORT") or ("telnet://%s:%s" % (
            self.host, env.get("TARGET_TELNET_PORT", "23")))
        self.files = env.get("TARGET_FILES") or ("ftp://%s:%s" % (self.host, env.get("TARGET_FTP_PORT", "21")))
        self.results = Path(env.get("TARGET_RESULTS_DIR") or root / "test-results")

    def secrets(self) -> List[str]:
        return [v for k, v in self.env.items() if k == "TARGET_PASSWORD" or k.startswith("TARGET_VAR_")
                if v]


def resolve_variables(model: dict, cfg: Config) -> Tuple[Dict[str, str], List[str]]:
    """${NAME} values: the environment, the model's variables (secure ones from TARGET_VAR_<NAME>)."""
    values = dict(cfg.env)
    secure: List[str] = []
    for key, var in (model.get("variables") or {}).items():
        if var.get("secure"):
            values[key] = cfg.env.get("TARGET_VAR_" + key, "")
            if values[key]:
                secure.append(values[key])
        elif "value" in var:
            values[key] = var["value"]
        else:                                  # no default in the model: the environment decides (empty = not available)
            values[key] = cfg.env.get("TARGET_VAR_" + key, cfg.env.get(key, ""))
            if values[key]:
                secure.append(values[key])     # a host or user name is as private as a password: keep it out of logs
    values["TARGET"] = cfg.host
    return values, secure


def substitute(text: str, variables: Dict[str, str]) -> str:
    return re.sub(r"\$\{([^}]+)\}", lambda m: variables.get(m.group(1), m.group(0)), text)


def error_line(text: str) -> str:
    """the line that holds the system's error (INS -- File not found), not the echoed command above it"""
    m = MCR_ERROR.search(text)
    if m:
        start = text.rfind("\n", 0, m.start()) + 1
        end = text.find("\n", m.end())
        return text[start:end if end >= 0 else len(text)].strip()
    lines = text.strip().splitlines()
    return lines[0] if lines else ""


def decode_escapes(text: str) -> str:
    return text.replace("\\n", "\n").replace("\\r", "\r")


def prompt_like(expect: str) -> bool:
    t = expect.strip()
    if not t:
        return False
    return t in (">", "$", "_") or re.match(r"^[A-Z0-9$._%+-]+[>$]$", t, re.I) is not None


def normalize_actions(interaction: dict) -> List[dict]:
    if interaction.get("actions"):
        return interaction["actions"]
    for key in ("sendString", "sendValue", "hostCommand"):     # legacy precedence
        if interaction.get(key) is not None:
            return [{key: interaction[key]}]
    return []


# ---------------------------------------------------------------- transports

class CommandTransport:
    """A command channel to the RSX system.  Output is consumed by wait_for / read_until_prompt."""

    def start(self, working_dir: str = "") -> None: raise NotImplementedError
    def close(self) -> None: pass
    def write(self, text: str) -> None: raise NotImplementedError          # raw, no newline added
    def wait_for(self, pattern: "re.Pattern", timeout_ms: int) -> str: raise NotImplementedError
    def read_until_prompt(self, timeout_ms: int) -> str: raise NotImplementedError
    def buffer(self) -> str: raise NotImplementedError
    def clear_buffer(self) -> None: raise NotImplementedError
    def at_prompt(self) -> bool: raise NotImplementedError
    def history(self) -> str: return ""

    def send_line(self, text: str) -> None:
        self.write(text + "\r")

    def run(self, command: str, timeout_ms: int) -> str:
        self.send_line(command)
        return self.read_until_prompt(timeout_ms)


class FakeTransport(CommandTransport):
    """A scripted system for tests: write() of a line matching a rule queues that rule's output.

    rules: (regex, output) pairs; a rule is used once, in order of the first match among unused ones,
    unless `repeat` is true.  After each response the prompt is appended."""

    def __init__(self, rules: Sequence[Tuple[str, str]] = (), prompt: str = "MCR>", banner: str = "",
                 repeat: bool = False):
        self.rules = [[re.compile(p, re.I), out, False] for p, out in rules]
        self.prompt, self.repeat = prompt, repeat
        self._buf = banner + prompt
        self._hist = self._buf
        self.written: List[str] = []
        self.started_in: Optional[str] = None

    def start(self, working_dir: str = "") -> None:
        self.started_in = working_dir
        self._buf = ""                      # the login banner and first prompt are not test output

    def write(self, text: str) -> None:
        self.written.append(text)
        line = text.strip("\r\n")
        for rule in self.rules:
            if (not rule[2] or self.repeat) and rule[0].search(line):
                rule[2] = True
                out = rule[1]
                self._buf += out + ("" if out.endswith(self.prompt) else self.prompt)
                self._hist += out + self.prompt
                return
        self._buf += self.prompt                       # unknown input: just a new prompt

    def wait_for(self, pattern, timeout_ms: int) -> str:
        m = pattern.search(self._buf)
        if not m:
            raise TestTimeout("timed out waiting for %s" % pattern.pattern)
        out, self._buf = self._buf[:m.end()], self._buf[m.end():]
        return out

    def read_until_prompt(self, timeout_ms: int) -> str:
        i = self._buf.find(self.prompt)
        if i < 0:
            raise TestTimeout("timed out waiting for the prompt")
        end = i + len(self.prompt)
        out, self._buf = self._buf[:end], self._buf[end:]
        return out

    def buffer(self) -> str:
        return self._buf

    def clear_buffer(self) -> None:
        self._buf = ""

    def at_prompt(self) -> bool:
        return self._buf.endswith(self.prompt)

    def history(self) -> str:
        return self._hist


class FileTransport:
    """Copy files to and from the RSX system.  Paths are host paths and RSX specs (SY:[DIR]NAME.EXT)."""

    def put(self, local: Path, remote: str) -> None: raise NotImplementedError
    def get(self, remote: str, local: Path, binary: Optional[bool] = None) -> None: raise NotImplementedError
    def sync(self) -> None: pass
    def list(self, remote_dir: str) -> Dict[str, Tuple[int, float]]:
        """name -> (size, mtime) of the files in [dir] (empty if unsupported)"""
        return {}

    def names(self, remote_dir: str) -> set:
        """the lower-case names of the files in [dir]: for a transport where size and time cost a round trip each"""
        return {k.lower() for k in self.list(remote_dir)}


def host_name(spec: str) -> str:
    """SY:[DIR]NAME.EXT or [g,m]NAME.EXT -> dir/name.ext on the host, as mktree.py lays it out"""
    spec = spec.split("::")[-1]
    m = re.match(r"(?:\w+:)?(?:\[([^\]]*)\])?(.*)$", spec)
    d, name = m.group(1) or "", m.group(2).lower()
    g = re.match(r"(\d+),(\d+)$", d)
    sub = "%03d%03d" % (int(g.group(1)), int(g.group(2))) if g else d.lower()
    return "%s/%s" % (sub, name) if sub else name


class MountTransport(FileTransport):
    """file:///mount/point: the volume is mounted on the host, so a copy is a copy and sync() flushes it."""

    def __init__(self, url: str, require_mount: bool = False):
        self.base = Path(re.sub(r"^file://", "", url))
        self.require_mount = require_mount          # a share that is down is a plain empty directory: never write into it

    def _check(self) -> None:
        if self.require_mount and not os.path.ismount(self.base):
            raise OSError("%s is not mounted" % self.base)

    def put(self, local: Path, remote: str) -> None:
        self._check()
        dst = self.base / host_name(remote)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(Path(local).read_bytes())

    def get(self, remote: str, local: Path, binary: Optional[bool] = None) -> None:
        self._check()
        Path(local).write_bytes((self.base / host_name(remote)).read_bytes())

    def sync(self) -> None:
        if hasattr(os, "sync"):
            os.sync()

    def list(self, remote_dir: str) -> Dict[str, Tuple[int, float]]:
        self._check()
        d = self.base / host_name(remote_dir.rstrip(":") + "x").rsplit("/", 1)[0] if "[" in remote_dir else self.base
        out: Dict[str, Tuple[int, float]] = {}
        try:
            for e in os.scandir(d):
                if e.is_file():
                    st = e.stat()
                    out[e.name.lower()] = (st.st_size, st.st_mtime)
        except OSError:
            pass
        return out

    def names(self, remote_dir: str) -> set:
        """names only: an SMB mount costs a round trip for every stat, and [SMB] holds thousands of versions"""
        self._check()
        d = self.base / host_name(remote_dir.rstrip(":") + "x").rsplit("/", 1)[0] if "[" in remote_dir else self.base
        out: set = set()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_file():
                        out.add(e.name.lower())
        except OSError:
            pass
        return out


class FakeFiles(FileTransport):
    def __init__(self):
        self.files: Dict[str, bytes] = {}
        self.synced = 0

    def put(self, local: Path, remote: str) -> None:
        self.files[remote.upper()] = Path(local).read_bytes()

    def get(self, remote: str, local: Path, binary: Optional[bool] = None) -> None:
        Path(local).write_bytes(self.files[remote.upper()])

    def sync(self) -> None:
        self.synced += 1


BINARY_EXTS = (".tsk", ".olb", ".mlb", ".stb", ".pmd", ".obj", ".sav", ".dat", ".pkg", ".bin")


class FtpTransport(FileTransport):
    """ftp://host[:port]: files go through RSX FTP.  Binary files need TYPE I and BLOCK mode (`bin`, `quote
    block`) so the Files-11 attributes survive; text goes as ASCII.  `user`/`password` log in."""

    def __init__(self, url: str, user: str, password: str):
        from urllib.parse import urlparse
        u = urlparse(url)
        self.host, self.port, self.user, self.password = u.hostname, u.port or 21, user, password
        self._ftp = None

    def _conn(self):
        import ftplib
        if self._ftp is None:
            f = ftplib.FTP()
            f.connect(self.host, self.port, timeout=60)
            f.login(self.user, self.password)
            self._ftp = f
        return self._ftp

    def _mode(self, remote: str, binary: Optional[bool] = None):
        f = self._conn()
        if remote.lower().endswith(BINARY_EXTS) if binary is None else binary:
            f.voidcmd("TYPE I")
            try:
                f.voidcmd("BLOCK")
            except Exception:                      # noqa: BLE001 -- a server without BLOCK
                pass
            return True
        try:                                       # BLOCK stays on for the session: a text file sent after
            f.voidcmd("STRU F")                    # a task would be stored with the wrong record format
        except Exception:                          # noqa: BLE001 -- a server without STRU
            pass
        f.voidcmd("TYPE A")
        return False

    @staticmethod
    def path(remote: str) -> str:
        m = re.match(r"(?:\w+:)?(\[[^\]]*\])?(.*)$", remote)
        return (m.group(1) or "") + m.group(2)

    def put(self, local: Path, remote: str) -> None:
        f = self._conn()
        binary = self._mode(remote)
        with open(local, "rb") as fh:
            f.storbinary("STOR " + self.path(remote), fh) if binary else \
                f.storlines("STOR " + self.path(remote), fh)

    def get(self, remote: str, local: Path, binary: Optional[bool] = None) -> None:
        f = self._conn()
        binary = self._mode(remote, binary)
        with open(local, "wb") as fh:
            if binary:
                f.retrbinary("RETR " + self.path(remote), fh.write)
            else:
                f.retrlines("RETR " + self.path(remote), lambda l: fh.write((l + "\n").encode("latin-1")))

    def list(self, remote_dir: str) -> Dict[str, Tuple[int, float]]:
        f = self._conn()
        lines: List[str] = []
        try:
            f.retrlines("NLST " + self.path(remote_dir + "*.*"), lines.append)
        except Exception:                          # noqa: BLE001
            return {}
        return {l.strip().split(";")[0].split("]")[-1].lower(): (0, 0.0) for l in lines if l.strip()}


class FallbackFiles(FileTransport):
    """The mount first; when it fails (a flaky SMB mount), ftp."""

    def __init__(self, primary: FileTransport, secondary: FileTransport, log=lambda s: None):
        self.a, self.b, self.log = primary, secondary, log

    def _try(self, op: str, *args):
        try:
            return getattr(self.a, op)(*args)
        except OSError as exc:
            self.log("mount %s failed (%s): falling back to ftp" % (op, exc))
            return getattr(self.b, op)(*args)

    def put(self, local: Path, remote: str) -> None: self._try("put", local, remote)
    def get(self, remote: str, local: Path, binary: Optional[bool] = None) -> None: self._try("get", remote, local, binary)
    def list(self, remote_dir: str):
        got = self._try("list", remote_dir)
        if not got:                           # an unmounted share lists as an empty directory
            self.log("mount list of %s was empty: falling back to ftp" % remote_dir)
            return self.b.list(remote_dir)
        return got
    def names(self, remote_dir: str) -> set:
        got = self._try("names", remote_dir)
        if not got:
            self.log("mount names of %s was empty: falling back to ftp" % remote_dir)
            return self.b.names(remote_dir)
        return got
    def sync(self) -> None: self.a.sync()


def open_files(url: str, cfg: Optional[Config] = None, log=lambda s: None) -> FileTransport:
    """file:///mount for a direct copy, ftp://host for ftp; with both configured (TARGET_FTP) the mount falls
    back to ftp when it fails."""
    user, password = (cfg.user, cfg.password) if cfg else ("", "")
    if url.startswith("file://"):
        mount = MountTransport(url, require_mount=True)
        ftp = (cfg.env.get("TARGET_FTP") if cfg else None) or (
            "ftp://%s:%s" % (cfg.host, cfg.env.get("TARGET_FTP_PORT", "21")) if cfg and cfg.host else "")
        return FallbackFiles(mount, FtpTransport(ftp, user, password), log) if ftp else mount
    if url.startswith("ftp://"):
        return FtpTransport(url, user, password)
    raise ConfigError("file transport %r is not implemented" % url.split(":")[0])


def open_commands(url: str, cfg: Config, log=lambda s: None) -> CommandTransport:
    from urllib.parse import urlparse
    u = urlparse(url)
    if u.scheme == "telnet":
        from rsxtelnet import TelnetTransport
        return TelnetTransport(u.hostname or cfg.host, u.port or 23, cfg.user, cfg.password, cfg.timeout_ms, log)
    raise ConfigError("command transport %r is not implemented yet" % u.scheme)


# ---------------------------------------------------------------- running

class Redactor:
    def __init__(self, secrets: Sequence[str]):
        self.secrets = sorted({s for s in secrets if s}, key=len, reverse=True)

    def __call__(self, text: str) -> str:
        for s in self.secrets:
            # whole words only, so a short secret ("test") does not eat "testlock"
            text = re.sub(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(s), "XXXXXX", text)
        return text


def run_host(command: str, cwd: Path, timeout_ms: int,
             env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str, bool]:
    try:
        r = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, env=env,
                           timeout=timeout_ms / 1000.0, check=False)
        return r.returncode, r.stdout, r.stderr, False
    except subprocess.TimeoutExpired as exc:
        return -1, (exc.stdout or b"").decode("latin-1") if isinstance(exc.stdout, bytes) else (exc.stdout or ""), \
            "", True


class Stager:
    """Puts what a target's tests need into a scratch directory on the system, and takes it away again.

    Files come from the build tree (`tree/<dir>/NAME`); a task is copied contiguous (a file written over a
    mount or ftp is not, and INSTALL/RUN refuse that).  Disk space is tight: the directory is emptied after
    each target and removed at the end."""

    EXTS = (".tsk", ".cmd", ".dat", ".txt", ".inc", ".mac", ".olb", ".stb", ".hex", ".pem", ".crt", ".hlp")

    TEXT_EXTS = (".cmd", ".dat", ".txt", ".inc", ".hex", ".pem", ".crt", ".hlp")
    SKIP_DIRS = {".git", "tree", "test-results", "node_modules", "__pycache__"}

    def __init__(self, tree: Path, files: FileTransport, testdir: str = "LB:[TESTME]", keep: bool = False,
                 sources: Optional[Path] = None):
        self.tree, self.files, self.testdir, self.keep = Path(tree), files, testdir, keep
        self.sources = Path(sources) if sources else None
        self.staged: List[str] = []
        self._index: Optional[Dict[str, Path]] = None

    def source_index(self) -> Dict[str, Path]:
        """text files a test may name (command files, data) that the build tree does not carry, by lowercase name"""
        if self._index is None:
            self._index = {}
            if self.sources and self.sources.is_dir():
                for dirpath, dirnames, filenames in os.walk(self.sources):
                    dirnames[:] = sorted(d for d in dirnames if d not in self.SKIP_DIRS and not d.startswith("."))
                    for fn in sorted(filenames):
                        if fn.lower().endswith(self.TEXT_EXTS):
                            self._index.setdefault(fn.lower(), Path(dirpath) / fn)
        return self._index

    def find(self, src: Path, name: str) -> Optional[Path]:
        f = src / name
        if f.is_file():
            return f
        if name.lower().endswith(self.TEXT_EXTS):
            return self.source_index().get(name.lower())
        return None

    @staticmethod
    def references(path: Path) -> List[str]:
        """the files a staged command file pulls in: @NAME and the names that follow RUN/INS/@"""
        try:
            text = path.read_text(encoding="latin-1")
        except OSError:
            return []
        names = re.findall(r"@\s*(?:\w+:)?(?:\[[^\]]*\])?([A-Za-z0-9$_]+(?:\.[A-Za-z0-9]+)?)", text)
        names += re.findall(r"(?im)^\s*(?:run|ins|install)\s+(?:\w+:)?(?:\[[^\]]*\])?([A-Za-z0-9$_]+)", text)
        names += re.findall(r"(?i)(?<![A-Za-z0-9$_.])([A-Za-z0-9$_]+\.(?:hex|pem|crt|dat|txt|inc))\b", text)
        return [n.lower() for n in names]

    def spec(self, name: str) -> str:
        return self.testdir + name.upper()

    def candidates(self, target: dict, test: dict) -> List[str]:
        text = " ".join(str(v) for key in ("command", "setupTarget", "cleanupTarget") for v in [test.get(key) or ""])
        def strings(node):                          # interactions nest: expectInput[].actions[].sendString
            if isinstance(node, str):
                yield node
            elif isinstance(node, dict):
                for v in node.values():
                    yield from strings(v)
            elif isinstance(node, list):
                for v in node:
                    yield from strings(v)
        for inter in test.get("expectInput") or []:
            text += " " + " ".join(strings(inter))
        names = [os.path.basename(str(target.get("output") or target["name"])).split(".")[0]]
        for tok in re.findall(r"[A-Za-z0-9$_]+(?:\.[A-Za-z0-9]+)?", text):
            names.append(tok)
        return list(dict.fromkeys(n.lower() for n in names))

    def redirect(self, target: dict, text: str) -> str:
        """SY:[CRYPTO]NAME (the target's remoteRoot) -> the scratch directory"""
        root = (target.get("remoteRoot") or "").strip()
        m = re.search(r"\[[^\]]*\]", root)
        if not m:
            return text
        return re.sub(r"(?:\w+:)?" + re.escape(m.group(0)), lambda _m: self.testdir, text, flags=re.I)

    def source_dir(self, target: dict) -> Path:
        import mktree
        return self.tree / mktree.dir_name(target.get("remoteRoot") or "")

    def stage(self, target: dict, test: dict, command: CommandTransport, log) -> List[str]:
        src = self.source_dir(target)
        done = []
        queue = list(self.candidates(target, test))
        seen = set(queue)
        while queue:
            name = queue.pop(0)
            for ext in ([""] if "." in name else [".tsk", ".cmd"]):
                f = self.find(src, name + ext)
                if f and f.name.lower() not in [x.lower() for x in self.staged] and f.suffix.lower() in self.EXTS:
                    self.files.put(f, self.spec(f.name))
                    self.staged.append(f.name)
                    done.append(f.name)
                    if f.suffix.lower() == ".cmd":
                        for ref in self.references(f):
                            if ref not in seen:
                                seen.add(ref)
                                queue.append(ref)
        # test data that lives in the target's own directory (DIR.TXT, TEST.KEY: what the tests were written to find in
        # the default directory) is copied on the target into the scratch directory, once
        root = (target.get("remoteRoot") or "").strip()
        if root:
            remote = self.remote_names(root)
            have = {x.lower() for x in self.staged}
            for name in sorted(n for n in seen if "." in n and n in remote and n not in have):
                out = command.run("pip %s%s=%s%s" % (self.testdir, name.upper(), root, name.upper()), 60000)
                if out and out.strip():
                    log("pip copy %s from %s: %s" % (name, root, " ".join(out.split())[:200]))
                self.staged.append(name)
                done.append(name)
        if done:
            self.files.sync()
            for n in done:
                if n.endswith(".tsk"):                 # contiguous, and only one version
                    out = command.run("pip %s/co/nv=%s;1" % (n, n), 60000)
                    if out and out.strip():
                        log("pip /co %s: %s" % (n, " ".join(out.split())[:200]))
                    command.run("pip %s;1/de" % n, 60000)
            log("staged %s in %s" % (", ".join(done), self.testdir))
        return done

    def remote_names(self, root: str) -> set:
        """lower-case names of the files in the target's directory (cached): FTP or the mount lists it"""
        cache = self.__dict__.setdefault("_remote", {})
        if root not in cache:
            try:
                cache[root] = {k.lower() for k in self.files.names(root)}
            except Exception:                                  # noqa: BLE001 -- no listing: nothing to copy
                cache[root] = set()
        return cache[root]

    def purge(self, command: CommandTransport, log) -> None:
        """the start of a run: what an earlier run left (a killed one never cleaned) would give the staged files
        versions above ;1, and 'pip X/co/nv=X;1' then finds nothing"""
        if not self.keep:
            command.run("pip %s*.*;*/de" % self.testdir, 120000)
            log("emptied %s (leftovers of an earlier run)" % self.testdir)

    def clean(self, command: CommandTransport, log) -> None:
        if self.staged and not self.keep:
            command.run("pip %s*.*;*/de" % self.testdir, 120000)
            log("emptied %s" % self.testdir)
        self.staged = []

    def remove_dir(self, command: CommandTransport, log) -> None:
        """best effort: deleting a UFD needs a privileged terminal, so the empty directory may stay (1 block)"""
        if self.keep:
            return
        name = self.testdir.split("[")[1].rstrip("]").lower()
        out = command.run("pip lb:[0,0]%s.dir;1/de" % name, 60000)
        if re.search(r"PIP --|rivilege", out):
            log("kept %s (an empty directory: %s)" % (self.testdir, re.sub(r"\s+", " ", out.strip())[-60:]))
        else:
            log("removed %s" % self.testdir)


PMD_DIR = "LB:[1,4]"


class Crash(Exception):
    pass


class Result:
    def __init__(self, target: str, name: str):
        self.target, self.name = target, name
        self.status = "passed"          # passed | failed | error | skipped
        self.message = ""
        self.seconds = 0.0
        self.output = ""


def runner_identity() -> dict:
    """who is running: RSX_RUNNER is 'extension', 'mcp:<agent>' or empty (a person at a terminal)"""
    import getpass
    import socket
    raw = os.environ.get("RSX_RUNNER", "").strip()
    kind, _, name = raw.partition(":")
    try:
        user = getpass.getuser()
    except Exception:                                   # noqa: BLE001
        user = "unknown"
    return {"kind": kind or "terminal", "name": name, "pid": os.getpid(), "user": user, "host": socket.gethostname()}


class Runner:
    def __init__(self, model: dict, cfg: Config, transport: CommandTransport, files: Optional[FileTransport] = None,
                 host_runner: Optional[Callable[[str, Path, int], Tuple[int, str, str, bool]]] = None,
                 sleep: Callable[[float], None] = time.sleep, log_file: Optional[Path] = None,
                 stability_wait: float = 1.0, stager: Optional[Stager] = None):
        self.model, self.cfg, self.t, self.files = model, cfg, transport, files
        self.stager = stager
        self.variables, secure = resolve_variables(model, cfg)
        self.secure_keys = {k for k, v in (model.get("variables") or {}).items() if v.get("secure")}
        self.redact = Redactor(cfg.secrets() + secure)
        # a host script reads the model's variables as RSXVAR_<NAME> (so a password is never on a command line)
        self.host_env = dict(os.environ)
        for key, value in self.variables.items():
            if key in (model.get("variables") or {}):
                self.host_env["RSXVAR_" + re.sub(r"[^A-Za-z0-9]", "_", key).upper()] = value
        self.run_host = host_runner or (lambda c, cwd, ms: run_host(c, cwd, ms, self.host_env))
        self.sleep = sleep
        self.stability = stability_wait
        self.log_file = log_file
        self.results: List[Result] = []
        self.junit_dir: Optional[Path] = None
        self.started = datetime.now(timezone.utc)

    # -- logging
    def log(self, text: str) -> None:
        line = self.redact(text)
        print(line)
        if self.log_file:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_file, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def status(self, **fields) -> None:
        path = self.cfg.results / "status" / "run.status.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"updatedAt": datetime.now(timezone.utc).isoformat(), "startedAt": self.started.isoformat()}
        data["runner"] = runner_identity()
        data.update(fields)
        path.write_text(self.redact(json.dumps(data, indent=1)), encoding="utf-8")

    # -- selection
    def select(self, patterns: Sequence[str]) -> List[Tuple[dict, dict]]:
        chosen = []
        for target in self.model.get("targets") or []:
            for test in target.get("tests") or []:
                full = "%s.%s" % (target["name"], test["name"])
                if not patterns or any(fnmatch.fnmatch(full.lower(), p.lower()) or
                                       fnmatch.fnmatch(target["name"].lower(), p.lower()) for p in patterns):
                    chosen.append((target, test))
        return chosen

    # -- one test
    def run_test(self, target: dict, test: dict) -> Result:
        res = Result(target["name"], test["name"])
        t0 = time.time()
        timeout = test.get("timeoutMs") if isinstance(test.get("timeoutMs"), int) and test.get("timeoutMs") > 0 \
            else None
        tmo = timeout or DEFAULT_TIMEOUT_MS
        cwd = self.cfg.root
        missing = [v for v in test.get("requires") or [] if not self.variables.get(v)]
        if missing:                                # not available here: say so and leave the test alone
            res.status = "skipped"
            res.message = "variables not set: " + ", ".join(missing)
            self.log("WARNING: skipping %s.%s: %s (set TARGET_VAR_<name> in the environment file)"
                     % (target["name"], test["name"], res.message))
            return res
        out_parts: List[str] = []
        host_out = ""
        def sub(text: str) -> str:
            text = substitute(text, self.variables)
            if self.stager:                       # the installed copy is not what is under test: use the staged one
                text = self.stager.redirect(target, text)
            return text
        try:
            if test.get("setupHost"):
                self.log("setupHost: " + sub(test["setupHost"]))
                code, so, se, to = self.run_host(sub(test["setupHost"]), cwd, timeout or self.cfg.timeout_ms)
                if code != 0:
                    self.log("setupHost exit %s (ignored)" % code)
            if self.files:
                self.files.sync()
            if self.stager:                       # before the setup: a setup command file has to be there
                self.stager.stage(target, test, self.t, self.log)
            if test.get("setupTarget"):
                self.log("setupTarget: " + sub(test["setupTarget"]))
                try:
                    got = self.t.run(sub(test["setupTarget"]), tmo)
                    bad = re.search(r"(?m)^.*(?:(?:INS|CLI|TKB|LBR|ACS|NCP|MAC|LST|AT\.\w+) -- |open error).*$", got or "")
                    if bad:
                        self.log("setupTarget reported: %s" % bad.group(0).strip()[:160])
                except TestTimeout as exc:
                    self.log("setupTarget error (ignored): %s" % exc)
            pmd_before = self.files.list(PMD_DIR) if self.files else {}
            command = sub(test["command"])
            self.log("running %s.%s: %s" % (target["name"], test["name"], command))
            interactions = test.get("expectInput") or []
            if interactions:
                self.t.send_line(command)
                last = command
                for inter in interactions:
                    consumed, host_chunk, last = self.interact(inter, tmo, last, out_parts)
                    host_out += host_chunk
            else:
                out = self.t.run(command, tmo)
                out_parts.append(out)
                if MCR_ERROR.search(out):
                    raise AssertionError("RSX system error: " + error_line(out))
            if not self.t.at_prompt() and interactions:
                out_parts.append(self.t.read_until_prompt(tmo))
            self.sleep(self.stability)
            rest = self.t.buffer()
            if rest:
                out_parts.append(rest)
                self.t.clear_buffer()
            output = "".join(out_parts)
            clean = re.sub(r"[^\x20-\x7E\r\n\t]", "", output)
            res.output = output
            pc, kind = parse_crash_output(clean)
            if kind and not (kind == "odt" and pc == -1):
                raise Crash("crashed: %s%s" % (kind.upper(), (" at %06o" % pc) if pc != -1 else " (unexpected halt)"))
            if test.get("failIf") and re.search(test["failIf"], clean, re.I):
                raise AssertionError("negative expectation matched: found %r in output" % test["failIf"])
            if test.get("expect") and not re.search(test["expect"], clean, re.I):
                raise AssertionError("expectation failed: did not find %r in output" % test["expect"])
            if test.get("expectHost"):
                hay = host_out.replace("\0", "").replace("\r", "")
                want = test["expectHost"].replace("\r", "")
                ok = want.lower() in hay.lower()
                if not ok:
                    try:
                        ok = re.search(test["expectHost"], hay, re.I) is not None
                    except re.error:
                        ok = False
                if not ok:
                    raise AssertionError("host expectation failed: did not find %r in host command output"
                                         % test["expectHost"])
        except Crash as exc:
            res.status, res.message = "failed", str(exc)
            res.output = "".join(out_parts)
        except AssertionError as exc:
            res.status, res.message = "failed", str(exc)
        except TestTimeout as exc:
            res.status, res.message = "failed", "timeout: %s" % exc
            res.output = res.output or "".join(out_parts)
        except Exception as exc:                      # noqa: BLE001 -- a broken test must not stop the run
            res.status, res.message = "error", "%s: %s" % (type(exc).__name__, exc)
        finally:
            if res.status != "passed" and test.get("expectInput"):
                self.recover(tmo)
            for key, runner in (("cleanupTarget", lambda c: self.t.run(c, tmo)),
                                ("cleanupHost", lambda c: self.run_host(c, cwd, timeout or self.cfg.timeout_ms))):
                if test.get(key):
                    self.log("%s: %s" % (key, sub(test[key])))
                    try:
                        got = runner(sub(test[key]))
                        if key == "cleanupTarget" and isinstance(got, str) and MCR_ERROR.search(got):
                            self.log("%s reported: %s" % (key, error_line(got)[:160]))
                    except Exception as exc:          # noqa: BLE001
                        self.log("%s error (ignored): %s" % (key, exc))
        if res.status != "passed" or postmortem_note(res.output):
            self.harvest(res, pmd_before if "pmd_before" in locals() else {})
        res.seconds = time.time() - t0
        res.message = self.redact(res.message)
        res.output = self.redact(res.output)
        self.log("%s %s.%s%s" % (res.status.upper(), res.target, res.name,
                                 (": " + res.message) if res.message else ""))
        return res

    def recover(self, tmo: int) -> None:
        """a test failed inside a task's own prompt (SMB>): the session must be at MCR again before the cleanup and the
        next test.  ^Z leaves the task; TIM is understood by MCR only, so a time in the answer says MCR is back."""
        for attempt in range(3):
            try:
                self.t.write("\x1a")
                self.sleep(0.5)
                self.t.clear_buffer()
                out = self.t.run("TIM", min(tmo, 15000))
            except TestTimeout:
                continue
            if re.search(r"\d\d:\d\d:\d\d", out):
                if attempt:
                    self.log("recovered the MCR prompt after %d tries" % (attempt + 1))
                return
        self.log("could not get back to MCR after a failed interaction; the tests that follow may fail")

    def harvest(self, res: Result, before: Dict[str, Tuple[int, float]]) -> None:
        """a failed or crashed test: keep the postmortem dump(s) the system wrote to [1,4]"""
        note = postmortem_note(res.output)
        if note:
            res.message += (" " if res.message else "") + "(" + note + ")"
        if not self.files:
            return
        self.sleep(1.0)
        self.files.sync()
        after = self.files.list(PMD_DIR)
        new = [n for n, st in after.items() if n.endswith(".pmd") and before.get(n) != st]
        for n in new:
            dest = self.cfg.results / "artifacts" / ("%s.%s" % (res.target, res.name)) / n
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                self.files.get(PMD_DIR + n.upper(), dest)
                res.message += " postmortem dump kept: %s" % dest
                self.log("postmortem dump %s -> %s" % (n, dest))
            except OSError as exc:
                self.log("could not retrieve %s: %s" % (n, exc))

    def interact(self, inter: dict, tmo: int, last: str, out_parts: List[str]) -> Tuple[str, str, str]:
        wait = inter.get("timeoutMs") or tmo
        expect = substitute(inter["expect"], self.variables)
        retries = 0
        while True:
            try:
                got = self.t.read_until_prompt(wait) if prompt_like(expect) else \
                    self.t.wait_for(re.compile(re.escape(expect), re.I), wait)
            except TestTimeout:
                buf = self.t.buffer()
                if TASK_ACTIVE.search(buf) and retries < MAX_TASK_ACTIVE_RETRIES:
                    retries += 1
                    self.log("MCR -- Task active: resending %r (%d/%d)" % (last, retries, MAX_TASK_ACTIVE_RETRIES))
                    self.t.clear_buffer()
                    self.sleep(0.75)
                    self.t.write(last)
                    continue
                raise AssertionError("interaction failed waiting for %r (buffer tail: %r)" % (expect, buf[-100:]))
            if TASK_ACTIVE.search(got) and retries < MAX_TASK_ACTIVE_RETRIES:
                retries += 1
                self.t.clear_buffer()
                self.sleep(0.75)
                self.t.write(last)
                continue
            break
        out_parts.append(got)
        if MCR_ERROR.search(got):
            raise AssertionError("RSX system error: " + error_line(got))
        host = ""
        for action in normalize_actions(inter):
            if action.get("hostCommand") is not None:
                cmd = decode_escapes(substitute(action["hostCommand"], self.variables))
                code, so, se, timed_out = self.run_host(cmd, self.cfg.root, inter.get("timeoutMs") or tmo)
                host += so
                if timed_out:
                    raise AssertionError("hostCommand timed out")
                if code != 0:
                    raise AssertionError("hostCommand failed with exit code %s" % code)
                continue
            if action.get("sendString") is not None:
                value = decode_escapes(substitute(action["sendString"], self.variables))
            else:
                value = self.variables.get(action.get("sendValue", ""), "")
            if value != "":
                shown = "XXXXXX" if action.get("sendValue") in self.secure_keys else value
                self.log("sending input: " + shown.replace("\n", "\\n").replace("\r", "\\r"))
                last = value
                self.t.write(value)
        return got, host, last

    def flush_reports(self) -> None:
        """the JUnit files so far, so a killed run still leaves its finished targets behind"""
        if self.results and self.junit_dir:
            write_junit(self.results, self.junit_dir)

    # -- a run
    def run(self, patterns: Sequence[str]) -> List[Result]:
        chosen = self.select(patterns)
        if self.stager:
            missing = sorted({str(self.stager.source_dir(t)) for t, _ in chosen
                              if not self.stager.source_dir(t).is_dir()})
            if missing:
                raise ConfigError("nothing to stage from: %s (--tree is the build tree that holds the "
                                  "project directories, e.g. ../tree)" % ", ".join(missing))
        group_count = len(dict.fromkeys(t["name"] for t, _ in chosen))
        groups_done = 0
        self.status(state="running", total=len(chosen), completed=0, groupCount=group_count, groupsCompleted=0)
        current = None
        cancelled = False
        try:
            for i, (target, test) in enumerate(chosen, 1):
                if current != target["name"]:
                    first = current is None
                    self.flush_reports()
                    if current is not None and self.stager:
                        try:
                            self.stager.clean(self.t, self.log)
                        except TestTimeout as exc:         # a wedged session must not end the run with a traceback
                            self.log("cleanup between targets failed: %s" % exc)
                    current = target["name"]
                    if self.stager:
                        self.t.start("")
                        try:
                            self.t.run("ufd " + self.stager.testdir, 60000)
                        except TestTimeout:
                            pass
                        self.t.run("set def " + self.stager.testdir, 60000)
                        if first:
                            self.stager.purge(self.t, self.log)
                    else:
                        self.t.start(target.get("remoteRoot") or "")
                self.status(state="running", currentTarget=target["name"], currentTest=test["name"],
                            testIndex=i, testCount=len(chosen), total=len(chosen), completed=i - 1,
                            groupCount=group_count, groupsCompleted=groups_done)
                self.results.append(self.run_test(target, test))
                if i == len(chosen) or chosen[i][0]["name"] != target["name"]:
                    groups_done += 1                  # the counts advance when a test or group finishes, not when one starts
                self.status(state="running", total=len(chosen), completed=i, groupCount=group_count,
                            groupsCompleted=groups_done)
        finally:
            cancelled = sys.exc_info()[0] is KeyboardInterrupt
            if cancelled:                                   # cancelled: leave a task's own prompt before the cleanup
                try:
                    self.recover(15000)
                except BaseException as exc:                # noqa: BLE001
                    self.log("recovery after cancel failed: %s" % exc)
            self.flush_reports()
            if self.stager:
                try:
                    self.stager.clean(self.t, self.log)
                    self.stager.remove_dir(self.t, self.log)
                except Exception as exc:          # noqa: BLE001
                    self.log("cleanup error: %s" % exc)
            if cancelled:                                   # a view must not go on showing a run that is gone
                self.status(state="failed", interrupted=True, message="cancelled", total=len(chosen),
                            failed=len([x for x in self.results if x.status not in ("passed", "skipped")]),
                            completed=len(self.results), groupCount=group_count, groupsCompleted=groups_done)
        failed = [r for r in self.results if r.status not in ("passed", "skipped")]
        self.status(state="failed" if failed else "passed", total=len(chosen), failed=len(failed),
                    completed=len(self.results), groupCount=group_count, groupsCompleted=groups_done,
                    message=(failed[0].message if failed else ""))
        return self.results


# ---------------------------------------------------------------- reports

def write_junit(results: Sequence[Result], directory: Path) -> List[Path]:
    """one junit/<target>.xml per target"""
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for target in dict.fromkeys(r.target for r in results):
        mine = [r for r in results if r.target == target]
        suite = ET.Element("testsuite", name=target, tests=str(len(mine)),
                           failures=str(sum(r.status == "failed" for r in mine)),
                           errors=str(sum(r.status == "error" for r in mine)),
                           skipped=str(sum(r.status == "skipped" for r in mine)),
                           time="%.3f" % sum(r.seconds for r in mine))
        for r in mine:
            case = ET.SubElement(suite, "testcase", classname=r.target, name=r.name, time="%.3f" % r.seconds)
            if r.status == "failed":
                ET.SubElement(case, "failure", message=r.message).text = r.message
            elif r.status == "error":
                ET.SubElement(case, "error", message=r.message).text = r.message
            elif r.status == "skipped":
                ET.SubElement(case, "skipped", message=r.message)
            if r.output:
                ET.SubElement(case, "system-out").text = re.sub(r"[^\x09\x0a\x0d\x20-\x7e]", "", r.output)
        path = directory / ("%s.xml" % target)
        ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)
        written.append(path)
    return written


# ---------------------------------------------------------------- CLI

def write_summary(results, path: Path, log: Path, started: float, finished: float, interrupted: bool = False) -> None:
    """summary.json: what a view needs without parsing the JUnit files"""
    tests = [{"target": r.target, "name": r.name, "status": r.status, "message": r.message, "seconds": round(r.seconds, 3)}
             for r in results]
    failed = sum(1 for r in results if r.status not in ("passed", "skipped"))
    data = {"total": len(results), "passed": len(results) - failed, "failed": failed,
            "started": datetime.fromtimestamp(started).isoformat(timespec="seconds"),
            "duration_seconds": round(finished - started, 3), "log": str(log), "interrupted": interrupted,
            "tests": tests}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1) + "\n")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--scripts" in argv:                    # host-side driver suites: see rsxhost.py
        import rsxhost
        return rsxhost.main(argv)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default="rsx11m.build.json")
    ap.add_argument("--root", default="", help="project root (default: the model's directory)")
    ap.add_argument("--env-file", default="", help="default <root>/target.env")
    ap.add_argument("--results", default="", help="results directory (default <root>/test-results)")
    ap.add_argument("--tree", default="", help="build tree to stage task files from (default <root>/tree)")
    ap.add_argument("--testdir", default="", help="scratch directory on the system (default $TARGET_TESTDIR or LB:[TESTME])")
    ap.add_argument("--keep", action="store_true", help="leave the staged files on the system")
    ap.add_argument("--list", action="store_true", help="list the selected tests and stop")
    ap.add_argument("--status", action="store_true", help="print who holds the target lock (JSON) and stop; exit 1 if held")
    ap.add_argument("--lock", default="", help="target lock file (default <results>/../target.lock, shared by all repos)")
    ap.add_argument("--wait", type=float, default=0.0, help="seconds to wait for the target lock (default: fail at once)")
    ap.add_argument("patterns", nargs="*", help="TARGET[.TEST] globs; default all")
    a = ap.parse_args(argv)
    model_path = Path(a.model).resolve()
    root = Path(a.root).resolve() if a.root else model_path.parent
    env = dict(os.environ)
    lock_path = Path(a.lock) if a.lock else (Path(a.results).resolve().parent if a.results else root / "test-results") / "target.lock"
    if a.status:
        import rsxlock
        s = rsxlock.status(lock_path)
        print(json.dumps(s))
        return 1 if s["locked"] else 0
    try:
        if a.env_file:
            load_env_file(Path(a.env_file), env)
        else:               # the project's own, then the parent's (the project's parent)
            for candidate in (root / "target.env", root.parent / "target.env"):
                if candidate.is_file():
                    load_env_file(candidate, env)
                    break
        if not env.get("TARGET_HOST") and not a.list:
            raise ConfigError("no TARGET_HOST: set it in the environment or in target.env")
        if a.results:
            env["TARGET_RESULTS_DIR"] = a.results
        cfg = Config(env, root)
        model = json.loads(model_path.read_text(encoding="utf-8"))
        runner_for_list = Runner(model, cfg, FakeTransport())
        chosen = runner_for_list.select(a.patterns)
        if a.list:
            for target, test in chosen:
                print("%s.%s" % (target["name"], test["name"]))
            return 0
        if not chosen:
            print("no tests selected", file=sys.stderr)
            return 2
    except ConfigError as exc:
        print("rsxtest: %s" % exc, file=sys.stderr)
        return 2
    import rsxlock
    lock = rsxlock.TargetLock(lock_path, command="xtest " + " ".join(a.patterns), repo=root.name, wait=a.wait)
    try:
        lock.acquire()                                  # before any session: the target takes one at a time
    except rsxlock.LockHeld as exc:
        print("rsxtest: %s (lock file %s)" % (exc, lock_path), file=sys.stderr)
        return 3
    if lock.took_over:
        print("rsxtest: took over the lock of %s (pid %s, gone)" % (lock.took_over.get("command"), lock.took_over.get("pid")))
    try:
        transport = open_commands(cfg.transport, cfg, print)
        files = open_files(cfg.files, cfg, print)
    except ConfigError as exc:
        lock.release()
        print("rsxtest: %s" % exc, file=sys.stderr)
        return 2
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    stager = None
    if files and (a.tree or (root / "tree").is_dir()):
        stager = Stager(Path(a.tree) if a.tree else root / "tree", files,
                        a.testdir or env.get("TARGET_TESTDIR", "LB:[TESTME]"), a.keep, sources=root)
    runner = Runner(model, cfg, transport, files, log_file=cfg.results / "logs" / ("run-%s.log" % stamp),
                    stager=stager)
    runner.junit_dir = cfg.results / "junit"
    started = time.time()
    import signal

    def on_term(*_):
        raise KeyboardInterrupt
    old_term = signal.signal(signal.SIGTERM, on_term)
    interrupted = False
    try:
        try:
            results = runner.run(a.patterns)
        except KeyboardInterrupt:                       # cancel: SIGINT, or SIGTERM (handled above)
            interrupted = True
            results = runner.results
            print("rsxtest: interrupted; %d tests finished" % len(results))
    finally:
        signal.signal(signal.SIGTERM, old_term)
        transport.close()
        lock.release()
    write_junit(results, cfg.results / "junit")
    write_summary(results, cfg.results / "summary.json", log=cfg.results / "logs" / ("run-%s.log" % stamp),
                  started=started, finished=time.time(), interrupted=interrupted)
    if interrupted:
        return 130
    bad = [r for r in results if r.status not in ("passed", "skipped")]
    skipped = sum(r.status == "skipped" for r in results)
    print("%d tests, %d failed%s" % (len(results), len(bad), (", %d skipped" % skipped) if skipped else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
