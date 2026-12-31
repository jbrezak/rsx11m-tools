"""Telnet command transport for rsxtest: login, prompt detection and crash recognition.

Ported from vscode-rsx11m (src/remotes/telnet.ts, src/remotes/utils.ts, src/symbols/resolver.ts) so the
extension and the standalone runner behave the same way."""
from __future__ import annotations

import re
import socket
import time
from typing import List, Optional, Tuple

class TestTimeout(Exception):
    __test__ = False


IAC, DONT, DO, WONT, WILL, SB, SE, ESC = 255, 254, 253, 252, 251, 250, 240, 0x1B


def process_telnet_data(data: bytes) -> Tuple[str, bytes]:
    """-> (text, replies): strips telnet negotiation and terminal inquiries, refusing every option."""
    replies = bytearray()
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        b = data[i]
        if b == ESC:
            if i + 1 < n and data[i + 1] == 0x5A:                      # ESC Z: VT52 inquire
                replies += b"\x1b[?1;0c"; i += 2; continue
            if i + 2 < n and data[i + 1] == 0x5B and data[i + 2] == 0x63:  # ESC [ c: DECID
                replies += b"\x1b[?1;0c"; i += 3; continue
            i += 1                                                      # other escapes are dropped
            continue
        if b != IAC:
            out.append(b); i += 1; continue
        cmd = data[i + 1] if i + 1 < n else None
        if cmd == IAC:
            out.append(IAC); i += 2
        elif cmd in (DO, DONT) and i + 2 < n:
            replies += bytes([IAC, WONT, data[i + 2]]); i += 3
        elif cmd in (WILL, WONT) and i + 2 < n:
            replies += bytes([IAC, DONT, data[i + 2]]); i += 3
        elif cmd == SB:
            i += 2
            while i < n and not (data[i] == IAC and i + 1 < n and data[i + 1] == SE):
                i += 1
            i += 2
        else:
            i += 2
    return out.decode("latin-1"), bytes(replies)


def normalize_text(text: str) -> str:
    text = text.replace("\0", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
    return text.replace("\x1bZ", "")


def _clean(buf: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", buf)


def find_prompt_char(buffer: str, preferred: Optional[str] = None) -> Optional[str]:
    cleaned = _clean(buffer).rstrip()
    lines = cleaned.split("\n")
    last = lines[-1].strip() if lines else ""
    if not last:
        return None
    if re.search(r"MCR -- Task active", cleaned, re.I) and re.fullmatch(r"[>$_]", last):
        return None
    if preferred and last == preferred:
        return preferred
    if last in (">", "$", "_"):
        return last
    if preferred and last.endswith(preferred):
        return preferred
    if last.endswith("_"):
        if last == "_" or last.endswith(" _") or re.search(r"[0-7]{3,10}_$", last) or \
                re.search(r"\b(MP|OD|BPT|IOT|EMT|TRAP|ODT)[:\s]+[0-7]{0,10}[\s\r\n]*_$", last, re.I):
            return "_"
    m = re.search(r"([>$])$", last)
    return m.group(1) if m else None


def is_task_active_rejection(buffer: str) -> bool:
    cleaned = _clean(buffer).rstrip()
    if not re.search(r"MCR\s*--\s*Task active", cleaned, re.I):
        return False
    return re.fullmatch(r"[>$_]", cleaned.split("\n")[-1].strip()) is not None


def parse_crash_output(output: str) -> Tuple[int, Optional[str]]:
    """-> (pc, type): type is 'odt', 'beast', 'rsx' or None; pc is -1 when there is no address."""
    clean = _clean(output)
    lines = clean.rstrip().split("\n")
    last = lines[-1].strip() if lines else ""
    odt_prompt = last == "_" or last.endswith(" _") or re.search(r"[0-7]{3,10}_$", last) is not None
    traps = re.findall(r"(?:^|\b)(?:BE|EM|FP|IL|IE|IO|MP|OD|TE|TR|BPT|IOT|EMT|TRAP|ODT|[0-7]B)[:\s,]+(?:[0-7],)?([0-7]{3,10})",
                       clean)
    if "BEAST" in clean:
        m = re.search(r"PC[:\s]+([0-7]+)", clean, re.I)
        if m:
            return int(m.group(1), 8), "beast"
    if odt_prompt:
        if traps:
            return int(traps[-1], 8), "odt"
        for line in reversed(lines):
            m = re.search(r"(^|\s|:)([0-7]{3,10})(_|\s|$)", line.strip())
            if m:
                return int(m.group(2), 8), "odt"
        return -1, "odt"
    rsx = re.findall(r"\b(?:FAULT|ERROR|PC|HALTED)[:\s]+([0-7]{3,10})", clean)
    if rsx:
        return int(rsx[-1], 8), "rsx"
    return -1, None


POSTMORTEM = re.compile(r"(?:post[\s-]?mortem|PMD|scrap)\b[^\n]*", re.I)


def postmortem_note(output: str) -> Optional[str]:
    """The line of a task's abort message that mentions a postmortem dump (or a scrap file), if any."""
    m = POSTMORTEM.search(output)
    return m.group(0).strip() if m else None


class TelnetTransport:
    """The command channel over telnet to an RSX-11M(-PLUS) terminal server."""

    def __init__(self, host: str, port: int, user: str, password: str, timeout_ms: int = 60000,
                 log=lambda s: None, idle_ms: int = 500):
        self.host, self.port, self.user, self.password = host, port, user, password
        self.timeout_ms, self._log, self.idle = timeout_ms, log, idle_ms / 1000.0
        self.sock: Optional[socket.socket] = None
        self._buf = ""
        self._hist = ""
        self.prompt_char: Optional[str] = None
        self._at_prompt = False

    # -- plumbing
    def _pump(self, wait: float = 0.1) -> None:
        if not self.sock:
            return
        self.sock.settimeout(wait)
        try:
            data = self.sock.recv(65536)
        except (socket.timeout, BlockingIOError):
            return
        if not data:
            raise ConnectionError("the telnet connection was closed")
        text, replies = process_telnet_data(data)
        if replies:
            self.sock.sendall(replies)
        text = normalize_text(text)
        self._buf += text
        self._hist += text

    def _write_raw(self, text: str) -> None:
        assert self.sock
        self.sock.sendall(text.encode("latin-1", "replace").replace(bytes([IAC]), bytes([IAC, IAC])))

    def write(self, text: str) -> None:
        self._write_raw(re.sub(r"(?<!\r)\n", "\r\n", text))

    def send_line(self, text: str) -> None:
        self._at_prompt = False
        self._write_raw(text + "\r\n")

    def _idle_wait(self, idle: float, max_wait: float = 2.0) -> None:
        deadline = time.time() + max_wait
        last, stable = _clean(self._buf), 0.0
        while stable < idle and time.time() < deadline:
            self._pump(0.05)
            now = _clean(self._buf)
            if now == last and now:
                stable += 0.05
            else:
                last, stable = now, 0.0

    # -- the CommandTransport interface
    def start(self, working_dir: str = "") -> None:
        if not self.sock:
            self.sock = socket.create_connection((self.host, self.port), timeout=10)
            self._login()
        if working_dir:
            self._buf = ""
            self.run("set def " + working_dir.strip(), self.timeout_ms)

    def close(self) -> None:
        if not self.sock:
            return
        try:
            self._write_raw(("logout" if self.prompt_char == "$" else "bye") + "\r\n")
            time.sleep(0.2)
        except OSError:
            pass
        try:
            self.sock.close()
        finally:
            self.sock = None

    def _login(self) -> None:
        deadline = time.time() + self.timeout_ms / 1000.0
        started = time.time()
        sent_cr = False
        while time.time() < deadline:
            self._pump(0.2)
            low = self._buf.lower()
            if "host:" in low:
                self._buf = self._buf[low.index("host:") + 5:]
                self.send_line("")
            elif "user name:" in low or "username:" in low:
                self._buf = ""
                self.send_line(self.user)
            elif "password:" in low:
                self._buf = ""
                self.send_line(self.password)
            elif ">" in self._buf or "$" in self._buf:
                break
            elif not sent_cr and time.time() - started > 2:
                sent_cr = True
                self.send_line("")
        for attempt in (1, 2):
            self._buf = ""
            self.send_line("hel %s/%s" % (self.user, self.password))
            try:
                banner = self.read_until_prompt(self.timeout_ms)
                self._at_prompt = True
                self._log("login succeeded (attempt %d)" % attempt)
                self._buf = ""
                return
            except Exception as exc:                    # noqa: BLE001
                if attempt == 2:
                    raise ConnectionError("RSX login failed: %s" % exc)
                self.send_line("")
                time.sleep(5)

    def read_until_prompt(self, timeout_ms: int) -> str:
        deadline = time.time() + timeout_ms / 1000.0
        while time.time() < deadline:
            self._pump(0.1)
            p = find_prompt_char(self._buf, self.prompt_char)
            if p:
                self.prompt_char = p
                self._idle_wait(self.idle)
                out, self._buf = self._buf, ""
                self._at_prompt = True
                return out
        raise TestTimeout("no prompt after %d ms; last output: %r" % (timeout_ms, self._buf[-300:]))

    def wait_for(self, pattern, timeout_ms: int) -> str:
        deadline = time.time() + timeout_ms / 1000.0
        while time.time() < deadline:
            m = pattern.search(self._buf)
            if m:
                out, self._buf = self._buf[:m.end()], self._buf[m.end():]
                return out
            self._pump(0.1)
        raise TestTimeout("timed out waiting for %s; last output: %r" % (pattern.pattern, self._buf[-300:]))

    def run(self, command: str, timeout_ms: int) -> str:
        if not self._at_prompt:
            self.read_until_prompt(timeout_ms)
        self._buf = ""
        self.send_line(command)
        out = self.read_until_prompt(timeout_ms)
        self._hist += ""
        return out

    def buffer(self) -> str:
        self._pump(0.05)
        return self._buf

    def clear_buffer(self) -> None:
        self._buf = ""

    def at_prompt(self) -> bool:
        return self._at_prompt

    def history(self) -> str:
        return self._hist
