#!/usr/bin/env python3
"""tools/pmd.py — RSX-11M / M-PLUS Post-Mortem & Snapshot Dump analyzer.

The task-scoped sibling of ``cda.py`` (doc/pmd.md). Unlike a crash
dump (raw memory needing symbols to interpret), a ``.PMD`` file is *already
interpreted text*, so this is a pure text transform: parse the formatted
listing into structured JSON. No target access and no symbols are required —
symbol correlation happens a layer up (the extension resolver / the
``rsx11m_pmd_analyze`` MCP tool), which feeds the addresses produced here
(``backtrace``, ``fault``) into ``rsx11m_find_pc``.

The PDP-11 disassembler, effective-address computation, RAD50 and PS decode
are shared with ``cda.py`` (imported), so the ``fault`` root-cause pass stays
in lockstep with the crash-dump one (doc/pmd.md §5d).

CLI::

    python3 tools/pmd.py FILE.PMD [--json] [--raw] CMD [args]

      info                 header: task, time, PC, abort reason, snapshot ID
      regs                 R0-R5, SP, PS (decoded), status flags, DSW, FPU/EAE
      luns                 logical unit table
      overlays             segment table: relative block, base, length, name
      stack                stack words with ASCII / RAD50
      backtrace            JSR/EMT stack-scan call chain (innermost first)
      memory [lo hi]       reconstructed memory (duplicates re-expanded)
      find PC              which window/segment contains an address
      fault                automatic odd-address / trap-4 root cause (§5d)
      strings              ASCII + RAD50 strings from reconstructed memory
"""
from __future__ import annotations
import argparse
import bisect
import gzip
import json
import os
import re
import sys

# Shared PDP-11 machinery — one decoder for both cda.py and pmd.py.
# cda.py sits next to this file; put that directory on the path so the tool
# also runs from another directory and under `python3 -I`.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cda
from cda import decode_insn, octal, rad50_word, PS_MODE, _RNAME, MapSymbols

try:
    import signal
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
except (AttributeError, ValueError):
    pass


# --------------------------------------------------------------------------- #
# Line hygiene — a .PMD is FCS variable-record text. Fetched by FTP ASCII it
# arrives as plain lines (ssh.pmd); extracted straight from a disk image it
# still carries the raw record framing — a print-control byte (often followed
# by a NUL) at the head of each line, and CR line ends (NTNNS.PMD). The framing
# byte can itself be printable ('>' , 'J'), so we can't strip a fixed column;
# we cut through a leading NUL and drop form-feeds, then anchor every parse on
# the *content* with re.search rather than trusting column position.
# --------------------------------------------------------------------------- #
def _clean(line: str) -> str:
    line = line.replace("\r", "").replace("\f", "")
    nul = line.find("\x00", 0, 6)
    if nul >= 0:
        line = line[nul + 1:]
    return line


def _rad50(word: int) -> str:
    """RAD50 decode of an arbitrary memory word. ``cda.rad50_word`` assumes a
    valid RAD50 value (it only ever sees symbol fields); here we scan raw
    memory, so guard the invalid range (a first character index >= 50(8))."""
    if word is None or word >= 40 * 1600:
        return "   "
    return rad50_word(word)


def _ascii2(word: int) -> str:
    """The two bytes of a word as printable ASCII (low byte first)."""
    out = []
    for b in (word & 0xFF, (word >> 8) & 0xFF):
        out.append(chr(b) if 0x20 <= b <= 0x7E else ".")
    return "".join(out)


_WORD_ROW = re.compile(r"([0-7]{6})((?:\s+[0-7]{6}){1,4})(?!\d)")
_STACK_ROW = re.compile(r"([0-7]{6})\s+([0-7]{6})")
_SEG_ROW = re.compile(
    r"STARTING RELATIVE BLOCK:\s*([0-7]+)\s+BASE:\s*([0-7]+)\s+LENGTH:\s*([0-7]+)"
    r"(?:\s+(\S.*?))?\s*$")
_WIN_HDR = re.compile(
    r"PARTITION:\s*(\S+)\s+(?:([ID])-SPACE\s+)?VIRTUAL LIMITS:\s*"
    r"([0-7]+)\s*-\s*([0-7]+)")
_DUP = re.compile(r"DUPLICATE THROUGH\s+([0-7]+)")


# --------------------------------------------------------------------------- #
# Symbolication — resolve an address to module!symbol+offset (and source line).
# Two artifact kinds are accepted, both keyed by region name so a library can be
# located by its name (from a --suplib mapping or an overlay segment):
#   * a TKB .MAP           -> reuse cda.MapSymbols (module-level)
#   * a *.symbol-table.json -> the extension's resolver artifact (symbol + line)
# --------------------------------------------------------------------------- #
class JsonSymbols:
    """Resolver over a `*.symbol-table.json` (the artifact `rsx11m_find_pc`
    consumes). Instruction-space code symbols give name+offset; the per-module
    `lineMap` (task-absolute byte address -> LST line) gives the source line.
    Addresses are plain integers, so an octal PC passed as a Python int
    resolves directly (49048 == 0o137630)."""

    def __init__(self, path: str):
        d = json.load(open(path))
        tn = (d.get("taskMetadata", {}).get("taskName") or "").strip(". ")
        self.name = (tn or os.path.basename(path).split(".")[0]).upper()
        self.kind = "json"
        syms = []
        for s in d.get("symbols", []):
            if s.get("addressSpace") == "instruction" or s.get("kind") == "code":
                wa = (s.get("taskLocation") or {}).get("wordAddress")
                if isinstance(wa, int):
                    syms.append((wa, s["name"], s.get("moduleId")))
        syms.sort()
        self._syms = syms
        self._addrs = [a for a, _, _ in syms]
        self._mods = []
        for m in d.get("modules", []):
            lm = {int(k): v for k, v in (m.get("lineMap") or {}).items()}
            self._mods.append({
                "base": m.get("baseAddressWord"), "len": m.get("lengthWords"),
                "lst": m.get("lstFileName") or m.get("sourceFile") or m.get("name"),
                "map": lm, "keys": sorted(lm)})

    def resolve(self, addr: int):
        i = bisect.bisect_right(self._addrs, addr) - 1
        if i < 0:
            return None
        a, name, mod = self._syms[i]
        sym = f"{mod}!{name}" if mod else name
        if addr != a:
            sym += f"+{addr - a:o}"
        out = {"symbol": sym}
        src = self._source(addr)
        if src:
            out["source"] = src
        return out

    def _source(self, addr: int):
        for m in self._mods:
            b, ln = m["base"], m["len"]
            if b is None or ln is None or not (b <= addr < b + ln) or not m["keys"]:
                continue
            j = bisect.bisect_right(m["keys"], addr) - 1
            if j < 0:
                return None
            return f"{m['lst']}:{m['map'][m['keys'][j]]}"
        return None


class _MapRegion:
    """Adapt cda.MapSymbols to the JsonSymbols resolve() shape."""
    kind = "map"

    def __init__(self, path: str):
        self._m = MapSymbols(path)
        self.name = self._m.name

    def resolve(self, addr: int):
        r = self._m.resolve(addr)
        return {"symbol": r} if r else None


def load_region(path: str):
    """Load one symbolication artifact (.MAP or *.symbol-table.json)."""
    if path.endswith(".json"):
        return JsonSymbols(path)
    return _MapRegion(path)


def load_maps_dir(path: str) -> dict:
    """Index every .MAP / *.symbol-table.json in a directory by region NAME
    (uppercased) so a library can be found by the name a --suplib mapping or an
    overlay segment carries. The maps path answer to 'can we locate it by name?'."""
    regions = {}
    for fn in sorted(os.listdir(path)):
        if fn.lower().endswith((".map", ".symbol-table.json")):
            try:
                r = load_region(os.path.join(path, fn))
            except Exception:
                continue
            # index by the region's own name AND the file stem — a library's
            # artifact is usually named for the library (FCSRES.symbol-table.json)
            # while its internal task name may differ (...SSH).
            stem = re.split(r"\.(map|symbol-table\.json)$", fn, flags=re.I)[0]
            for key in (r.name, stem.upper()):
                regions.setdefault(key, r)
    return regions


def parse_suplib(spec: str) -> dict:
    """Parse a ``NAME:LOW-HIGH[:mode]`` library-mapping spec (octal limits),
    e.g. ``FCSRES:140000-177777`` or ``CRPSSH:0-67077:super``. These come from
    the task label block (`tin`) or the TKB `.MAP`, not the dump."""
    m = re.fullmatch(r"([^:]+):([0-7]+)-([0-7]+)(?::(\w+))?", spec.strip())
    if not m:
        raise ValueError(f"bad --suplib spec {spec!r}; "
                         "expected NAME:LOW-HIGH[:mode] with octal limits")
    name, lo, hi, mode = m.groups()
    return {"name": name.upper(), "lo": int(lo, 8), "hi": int(hi, 8),
            "mode": (mode or "super").lower()}


# --------------------------------------------------------------------------- #
# Pmd — one parsed listing
# --------------------------------------------------------------------------- #
class Pmd:
    def __init__(self, path: str, suplibs=None, regions=None, task_syms=None):
        raw = (gzip.open(path, "rb") if path.endswith(".gz")
               else open(path, "rb")).read()
        self.path = path
        self.lines = [_clean(l) for l in raw.decode("latin-1").split("\n")]

        # Symbolication artifacts (optional):
        #   task_syms — the task's own .MAP / symbol-table.json (resolves the
        #     backtrace call sites and the fault PC in user space).
        #   regions   — name-keyed .MAP / symbol-table.json (from --maps-dir);
        #     a supervisor-library or overlay name is looked up here so its PC
        #     resolves against THAT library's artifact.
        self.task_syms = task_syms
        self.regions = regions or {}

        # Supervisor-mode (and other resident) library mappings supplied from
        # the build side — the task label block or the TKB .MAP. The task PMD
        # does NOT dump read-only shared library code, and may omit the RESIDENT
        # LIBRARIES MAPPED section entirely (ssh.pmd does), so a supervisor PC
        # can only be placed if the caller feeds the library's name + virtual
        # range here. Each entry: {name, lo, hi, mode}.
        self.suplibs = list(suplibs or [])

        # header
        self.dump_type = "post-mortem"
        self.snapshot_id = None
        self.task = self.time = None
        self.pc = None
        self.abort_reason = None
        self.regs: dict[str, int] = {}
        self.status_flags: list[str] = []
        self.event_flags: list[dict] = []
        self.uic = None
        self.dsw = None
        self.priority_default = self.priority_running = None
        self.io_count = None
        self.ti_device = None
        self.load_device = None
        self.lbn = None
        self.fpu: dict | None = None

        # sections
        self.luns: list[dict] = []
        self.segments: list[dict] = []
        self.stack: list[dict] = []
        self.windows: list[dict] = []     # {space, partition, lo, hi}
        self.imem: dict[int, int] = {}    # instruction-space va -> word
        self.dmem: dict[int, int] = {}    # data-space va -> word
        self.integrity_mismatches = 0

        self._parse()
        if self.task is None and self.pc is None:
            raise ValueError(f"{path}: no POST-MORTEM/SNAPSHOT header found — "
                             "not a PMD listing?")

    # -- parse ------------------------------------------------------------- #
    def _parse(self):
        state = "head"
        fpu_active = False
        win = None          # current TASK IMAGE window
        last_row = None     # (addr, [words]) for DUPLICATE re-expansion
        pending_words = None  # word row awaiting its byte row (integrity check)

        for line in self.lines:
            s = line.strip()

            # section transitions (checked in every state)
            if re.search(r"\b(POST-MORTEM|SNAPSHOT)\s+DUMP", line):
                if "SNAPSHOT" in line:
                    self.dump_type = "snapshot"
                m = re.search(r"\bID[:#]?\s*(\d+)", line)
                if m:
                    self.snapshot_id = int(m.group(1))
                continue
            if s.startswith("LOGICAL UNITS"):
                state = "luns"; continue
            if s.startswith("OVERLAY SEGMENTS"):
                state = "seg"; continue
            if s.startswith("TASK STACK"):
                state = "stack"; continue
            if s.startswith("TASK IMAGE"):
                state = "image"; win = None; last_row = None; continue

            if state == "head":
                self._parse_head(line, s)
                # Registers: the REGS: block is split by a blank line (R0-R3,
                # then R4/R5/SP/PS), and the FPU block reuses R0-R5 with four
                # values each — so gate collection on the FPU block, not blanks.
                if re.search(r"FLOATING POINT UNIT|\bEAE\b", line):
                    fpu_active = True
                    self.fpu = {"kind": "EAE" if "EAE" in line else "FPU",
                                "status": None, "registers": []}
                elif fpu_active:
                    fpu_active = self._parse_fpu(line, s)
                else:
                    for m in re.finditer(r"\b(R[0-5]|SP|PS)\s*-\s*([0-7]+)", line):
                        self.regs[m.group(1)] = int(m.group(2), 8)

            elif state == "luns":
                m = re.match(r"(\d+)\s*(\S+)?\s*(.*)$", s)
                if m and s and not s.startswith("UNIT"):
                    self.luns.append({
                        "unit": int(m.group(1)),
                        "device": m.group(2),
                        "file_status": (m.group(3) or "").strip() or None,
                    })

            elif state == "seg":
                m = _SEG_ROW.search(line)
                if m:
                    self.segments.append({
                        "relative_block": int(m.group(1), 8),
                        "base": int(m.group(2), 8),
                        "length": int(m.group(3), 8),
                        "name": (m.group(4) or "").strip() or None,
                    })

            elif state == "stack":
                m = _STACK_ROW.search(line)
                if m and "ADDRESS" not in line:
                    a, v = int(m.group(1), 8), int(m.group(2), 8)
                    self.stack.append({
                        "addr": octal(a), "value": octal(v),
                        "ascii": _ascii2(v), "rad50": _rad50(v),
                    })

            elif state == "image":
                hdr = _WIN_HDR.search(line)
                if hdr:
                    part, space, lo, hi = hdr.groups()
                    win = {"space": space or "I", "partition": part,
                           "lo": int(lo, 8), "hi": int(hi, 8)}
                    self.windows.append(win)
                    last_row = None
                    pending_words = None
                    continue
                if win is None:
                    continue
                dup = _DUP.search(line)
                if dup and last_row is not None:
                    self._expand_dup(win, last_row, int(dup.group(1), 8))
                    continue
                row = _WORD_ROW.search(line)
                if row:
                    addr = int(row.group(1), 8)
                    words = [int(x, 8) for x in row.group(2).split()]
                    self._store_row(win, addr, words)
                    last_row = (addr, words)
                    pending_words = words
                    continue
                # byte row (integrity cross-check against the preceding word row)
                if pending_words is not None:
                    bytes_ = re.findall(r"(?<!\d)([0-7]{3})(?!\d)", line)
                    if len(bytes_) >= 2 * len(pending_words):
                        bv = [int(b, 8) for b in bytes_]
                        for i, w in enumerate(pending_words):
                            lo_b, hi_b = bv[2 * i], bv[2 * i + 1]
                            if (hi_b << 8 | lo_b) != w:
                                self.integrity_mismatches += 1
                        pending_words = None

    def _parse_head(self, line: str, s: str):
        m = re.search(r"TASK:\s*(\S+)", line)
        if m:
            self.task = m.group(1)
        m = re.search(r"TIME:\s*(.+?)\s*$", line)
        if m:
            self.time = m.group(1)
        m = re.match(r"PC:\s*([0-7]+)\s*(.*)$", s)
        if m:
            self.pc = int(m.group(1), 8)
            self.abort_reason = m.group(2).strip() or None
        m = re.search(r"TASK STATUS:\s*(.*)$", line)
        if m:
            self.status_flags = m.group(1).split()
        m = re.search(r"EVENT FLAG MASK FOR\s*<([^>]+)>\s*([0-7]+)", line)
        if m:
            self.event_flags.append({"range": m.group(1),
                                     "mask": octal(int(m.group(2), 8))})
        m = re.search(r"CURRENT UIC:\s*\[([0-7,]+)\]\s*DSW:\s*(-?\d+)", line)
        if m:
            self.uic = m.group(1)
            self.dsw = int(m.group(2))
        m = re.search(r"PRIORITY:\s*DEFAULT\s*-\s*(\d+)\.\s*RUNNING\s*-\s*(\d+)\.\s*"
                      r"I/O COUNT:\s*(\d+)\.\s*TI DEVICE\s*-\s*(\S+)", line)
        if m:
            self.priority_default = int(m.group(1))
            self.priority_running = int(m.group(2))
            self.io_count = int(m.group(3))
            self.ti_device = m.group(4)
        m = re.search(r"LOAD DEVICE\s*-\s*(\S+)\s+LBN:\s*([0-9,]+)", line)
        if m:
            self.load_device = m.group(1)
            self.lbn = m.group(2)

    def _parse_fpu(self, line: str, s: str) -> bool:
        # Stay active until the next section header flips the state machine —
        # the FPU block itself contains blank lines (after STATUS, etc.), so a
        # blank must not be read as the end of the block.
        m = re.search(r"STATUS\s*-\s*([0-7]+)", line)
        if m:
            self.fpu["status"] = octal(int(m.group(1), 8))
        m = re.match(r"R(\d)\s*-\s*((?:[0-7]+\s*)+)$", s)
        if m:
            self.fpu["registers"].append(
                {"reg": f"AC{m.group(1)}",
                 "words": [octal(int(x, 8)) for x in m.group(2).split()]})
        return True

    # -- memory reconstruction -------------------------------------------- #
    def _mem(self, win):
        return self.dmem if win["space"] == "D" else self.imem

    def _store_row(self, win, addr, words):
        mem = self._mem(win)
        for i, w in enumerate(words):
            mem[addr + 2 * i] = w

    def _expand_dup(self, win, last_row, through):
        """Re-expand a ``DUPLICATE THROUGH x`` run: every 4-word row from just
        past the last printed row through ``through`` repeats that row. Driven
        off the given terminator (not the next section header) — the subtle
        window-end bug called out in doc/pmd.md §5a."""
        base_addr, words = last_row
        step = 2 * len(words)
        a = base_addr + step
        hi = win["hi"]
        while a <= through and a <= hi:
            self._store_row(win, a, words)
            a += step

    # -- window / space helpers ------------------------------------------- #
    def _windows_for(self, space):
        return [w for w in self.windows if w["space"] == space]

    def _in_space(self, va, space):
        return any(w["lo"] <= va <= w["hi"] for w in self._windows_for(space))

    def _iread(self, va):
        return 0 if va is None else self.imem.get(va & 0xFFFE, 0)

    def _dread(self, va):
        if va is None:
            return 0
        # non-split (11M) tasks have no D-space windows — data lives in I-space
        if not self.dmem:
            return self.imem.get(va & 0xFFFE, 0)
        return self.dmem.get(va & 0xFFFE, 0)

    # ===================================================================== #
    # Reports (JSON contract mirrors the listing sections 1:1)
    # ===================================================================== #
    def info(self) -> dict:
        return {
            "dump_type": self.dump_type,
            "snapshot_id": self.snapshot_id,
            "task": self.task,
            "time": self.time,
            "pc": octal(self.pc),
            "abort_reason": self.abort_reason,
            "ps": octal(self.regs.get("PS")),
            "ps_decode": self._ps(self.regs.get("PS")),
            "uic": self.uic,
            "dsw": self.dsw,
            "priority": {"default": self.priority_default,
                         "running": self.priority_running},
            "io_count": self.io_count,
            "ti_device": self.ti_device,
            "load_device": self.load_device,
            "lbn": self.lbn,
            "windows": [{"space": w["space"], "partition": w["partition"],
                         "lo": octal(w["lo"]), "hi": octal(w["hi"])}
                        for w in self.windows],
            "integrity_mismatches": self.integrity_mismatches,
        }

    @staticmethod
    def _ps(ps):
        if ps is None:
            return None
        cc = ["n" if ps & 8 else "-", "z" if ps & 4 else "-",
              "v" if ps & 2 else "-", "c" if ps & 1 else "-"]
        return {
            "cur_mode": PS_MODE.get(ps >> 14),
            "prev_mode": PS_MODE.get((ps >> 12) & 3),
            "priority": (ps >> 5) & 7,
            "tbit": bool((ps >> 4) & 1),
            "cc": "".join(cc),
        }

    def registers(self) -> dict:
        return {
            "regs": {r: octal(self.regs.get(r)) for r in
                     ("R0", "R1", "R2", "R3", "R4", "R5", "SP", "PS")},
            "ps_decode": self._ps(self.regs.get("PS")),
            "pc": octal(self.pc),
            "abort_reason": self.abort_reason,
            "status_flags": self.status_flags,
            "event_flags": self.event_flags,
            "dsw": self.dsw,
            "uic": self.uic,
            "fpu": self.fpu,
        }

    def luns_report(self) -> dict:
        return {"luns": self.luns}

    def overlays(self) -> dict:
        return {"segments": [
            {"relative_block": octal(s["relative_block"]),
             "base": octal(s["base"]), "length": octal(s["length"]),
             "name": s["name"]} for s in self.segments]}

    def stack_report(self) -> dict:
        return {"words": self.stack}

    # -- backtrace (JSR/EMT stack scan) ----------------------------------- #
    def backtrace(self) -> dict:
        """Scan the TASK STACK for return addresses: an even word that lands in
        an I-space window and sits just past a ``JSR PC,x`` or an ``EMT``/``TRAP``
        is a call frame. Emit the *call site* (return address minus the call
        instruction) innermost first, each tagged with a confidence. Addresses
        only — the resolver adds module/symbol/line (§5b)."""
        frames = []
        for wd in self.stack:
            ra = int(wd["value"], 8)
            if ra & 1 or not self._in_space(ra, "I"):
                continue
            kind, call_site, conf = self._classify_return(ra)
            if kind is None:
                continue
            frame = {
                "return_addr": octal(ra),
                "call_site": octal(call_site),
                "via": kind,
                "confidence": conf,
                "from_stack": wd["addr"],
                "space": "I",
            }
            if self.task_syms:
                r = self.task_syms.resolve(call_site)
                if r:
                    frame.update(r)          # symbol (+ source line)
            frames.append(frame)
        note = ("heuristic JSR/EMT stack scan; "
                + ("resolved against the supplied task symbols"
                   if self.task_syms else
                   "verify call sites via rsx11m_find_pc against THIS task's "
                   "symbol-table.json"))
        return {
            "note": note,
            "frames": frames,
            "pc_addresses": [f["call_site"] for f in frames],  # find_pc handoff
        }

    def _classify_return(self, ra):
        """Given a return address, identify the call instruction just before it
        and the call site. Returns (via, call_site, confidence)."""
        w4 = self._iread(ra - 4)     # 2-word JSR PC,src
        if w4 in (0o004767, 0o004737):   # JSR PC,rel  /  JSR PC,@#abs
            return ("JSR PC", ra - 4, "high")
        w2 = self._iread(ra - 2)     # 1-word forms
        if (w2 & 0o177700) == 0o004700:  # JSR PC,(reg)+ / @(reg)+ ...
            return ("JSR PC", ra - 2, "high")
        if 0o104000 <= w2 <= 0o104777:   # EMT / TRAP
            return ("EMT/TRAP", ra - 2, "high")
        # code-looking word with no recognizable call before it: keep it, but
        # flag low — a stale stack word can merely look like a return address.
        return ("scan", ra, "low")

    # -- memory ----------------------------------------------------------- #
    def memory(self, lo=None, hi=None, raw=False) -> dict:
        def dump(mem):
            items = sorted(mem.items())
            if lo is not None:
                items = [(a, w) for a, w in items if a >= lo]
            if hi is not None:
                items = [(a, w) for a, w in items if a <= hi]
            if raw:
                return [[octal(a), octal(w)] for a, w in items]
            return [{"addr": octal(a), "word": octal(w),
                     "ascii": _ascii2(w), "rad50": _rad50(w)}
                    for a, w in items]
        return {"i_space": dump(self.imem), "d_space": dump(self.dmem)}

    # -- mode context ----------------------------------------------------- #
    def mode_context(self) -> dict:
        """Processor-mode context from the saved PS. RSX-11M-PLUS runs code in
        kernel / supervisor / user modes, each with its own instruction- and
        data-space APRs. A supervisor-mode library is mapped through the
        *supervisor* I-space APRs, so a PC that was executing in supervisor mode
        must be resolved against that library's image — not the task's user
        I-space. The PS previous-mode field (bits 13-12) records the mode the
        processor came from at the fault, so it is the flag to check."""
        d = self._ps(self.regs.get("PS"))
        libraries = [{"name": s["name"], "base": octal(s["base"]),
                      "length": octal(s["length"]), "source": "dump",
                      "mode": "user"}
                     for s in self.segments if s["name"]]
        libraries += [{"name": s["name"], "base": octal(s["lo"]),
                       "length": octal(s["hi"] - s["lo"] + 1),
                       "source": "label-block/map", "mode": s["mode"]}
                      for s in self.suplibs]
        supervisor = bool(d and (d["cur_mode"] == "super"
                                 or d["prev_mode"] == "super"))
        out = {"ps_decode": d, "supervisor_involved": supervisor,
               "mapped_libraries": libraries}
        if supervisor:
            note = ("PS shows supervisor mode: this task maps supervisor-mode "
                    "library code (supervisor I-space APRs) that ALIASES the "
                    "task's user I-space at the same virtual addresses — mode, "
                    "not address, selects the image. If a PC does not resolve "
                    "against the task's user-space code, resolve it against the "
                    "supervisor library using THAT library's .STB/.MAP.")
            if libraries:
                note += (" Mapped libraries (below) give the name + range; the "
                         "read-only shared library code itself is NOT in the "
                         "task dump, so symbolication needs the library's own "
                         "build artifacts.")
            else:
                note += (" No library mapping is available here — the dump has "
                         "no RESIDENT LIBRARIES MAPPED section; supply the "
                         "range from the task label block / .MAP via --suplib "
                         "NAME:LOW-HIGH.")
            out["note"] = note
        return out

    # -- find PC ---------------------------------------------------------- #
    def find_pc(self, addr: int) -> dict:
        wins = [{"space": w["space"], "partition": w["partition"],
                 "lo": octal(w["lo"]), "hi": octal(w["hi"])}
                for w in self.windows if w["lo"] <= addr <= w["hi"]]
        segs = []
        for s in self.segments:
            if s["base"] <= addr < s["base"] + s["length"]:
                segs.append({
                    "name": s["name"],
                    "kind": "resident-library" if s["name"] else "overlay-segment",
                    "base": octal(s["base"]), "length": octal(s["length"]),
                    "relative_block": octal(s["relative_block"]),
                    "offset": octal(addr - s["base"])})
        libs = []
        for s in self.suplibs:
            if s["lo"] <= addr <= s["hi"]:
                hit = {"name": s["name"], "mode": s["mode"],
                       "kind": "supervisor-library" if s["mode"] == "super"
                       else "resident-library",
                       "base": octal(s["lo"]), "hi": octal(s["hi"]),
                       "offset": octal(addr - s["lo"])}
                sym = self._resolve_region(s["name"], addr, s["lo"])
                if sym:
                    hit.update(sym)
                    hit["symbol_source"] = f"region:{s['name']}"
                else:
                    hit["note"] = ("supply this library's .MAP / "
                                   "symbol-table.json (via --maps-dir) to "
                                   "resolve — code is not in the task dump")
                libs.append(hit)
        return {"address": octal(addr), "windows": wins, "segments": segs,
                "libraries": libs}

    def _resolve_region(self, name: str, addr: int, base: int):
        """Resolve an address in a named library via a loaded region artifact.
        Tries the address directly (library linked at its mapped base — FCSRES,
        CRPSSH) and, failing that, library-relative (a PIC library linked at 0
        but mapped elsewhere)."""
        region = self.regions.get(name.upper())
        if region is None:
            return None
        return region.resolve(addr) or region.resolve(addr - base)

    # -- fault (automatic OD / trap-4 root cause, §5d) -------------------- #
    def fault(self) -> dict:
        """Task-level port of ``cda.py fault``: disassemble the faulting
        instruction (the one ending at PC, since the trap advances PC past it),
        compute each operand's effective address from the saved registers, flag
        the odd/invalid one, and trace the offending register's provenance.
        Structure/field *naming* is the resolver's job (needs the symbol
        table) — this stage produces the instruction-level evidence."""
        pc = self.pc
        regs = [self.regs.get(f"R{i}") for i in range(6)] + \
               [self.regs.get("SP"), pc]
        out = {
            "fault_pc": octal(pc),
            "abort_reason": self.abort_reason,
            "ps_decode": self._ps(self.regs.get("PS")),
            "registers": {f"R{i}": octal(regs[i]) for i in range(6)},
            "mode": self.mode_context(),
        }

        # No decodable instruction at PC (odd, or not in any I-space window):
        # a wild branch through a bad pointer. Point at the innermost caller.
        if pc is None or (pc & 1) or not self._in_space(pc, "I"):
            out["wild_branch"] = {
                "pc": octal(pc),
                "note": "PC is not in any task instruction segment — control "
                        "was dispatched through a corrupt/near-null pointer "
                        "(no instruction to disassemble at the fault PC)",
            }
            bt = self.backtrace()
            if bt["frames"]:
                out["jumped_from"] = bt["frames"][0]
            return out

        # The faulting instruction ends exactly at PC.
        faulting = None
        for back in (2, 4, 6, 8, 10):
            ins = decode_insn(pc - back, self._iread)
            if ins.end_va == pc:
                if any((o.effective_address(regs, self._dread) or 0) & 1
                       for o in ins.ops if not o.is_register):
                    faulting = ins
                    break
                faulting = faulting or ins
        if faulting is None:
            faulting = decode_insn(pc - 2, self._iread)

        # PC ended up on a HALT (000000) or an undecodable word: it points into
        # a data/library window, not real code — a bad dispatch, the even-PC
        # cousin of the odd-PC wild branch above.
        first_word = self._iread(faulting.va)
        if faulting.mnemonic == ".WORD" or first_word == 0:
            out["faulting_instruction"] = {
                "va": octal(faulting.va),
                "text": f".WORD {octal(first_word)}"
                        + (" (HALT)" if first_word == 0 else ""),
                "note": "the fault PC does not point at a valid instruction "
                        "(HALT / data word) — probable bad dispatch into a "
                        "data or library window",
            }
            bt = self.backtrace()
            if bt["frames"]:
                out["jumped_from"] = bt["frames"][0]
            return out

        out["faulting_instruction"] = {"va": octal(faulting.va),
                                       "text": faulting.text()}
        if self.task_syms:
            r = self.task_syms.resolve(faulting.va)
            if r:
                out["faulting_instruction"].update(r)

        bad = None
        for o in faulting.ops:
            if o.is_register:
                continue
            ea = o.effective_address(regs, self._dread)
            if ea is not None and (ea & 1) and not faulting.byte:
                bad = (o, ea)
                break
        if bad:
            o, ea = bad
            out["odd_reference"] = {
                "operand": o.text(), "register": _RNAME[o.reg],
                "register_value": octal(regs[o.reg]),
                "effective_address": octal(ea),
                "text": f"{faulting.text()} — {o.text()} with "
                        f"{_RNAME[o.reg]}={octal(regs[o.reg])} -> "
                        f"EA {octal(ea)} (odd)",
            }
            # provenance: last writer of the offending register, found by a
            # forward, self-consistent disassembly (backward decode is
            # ambiguous — the bug cda.py hit and fixed).
            reg = o.reg
            for back in range(0o40, 1, -2):
                cur, stream = faulting.va - back, []
                while cur < faulting.va:
                    ins = decode_insn(cur, self._iread)
                    stream.append(ins)
                    cur = ins.end_va
                if cur != faulting.va:
                    continue
                writers = [i for i in stream
                           if any(op.writes_reg() == reg for op in i.ops)]
                if writers:
                    prov = writers[-1]
                    src = prov.ops[0] if prov.mnemonic == "MOV" and prov.ops else None
                    out["register_provenance"] = {
                        "va": octal(prov.va), "text": prov.text(),
                        "note": f"{_RNAME[reg]} loaded here — trace this "
                                f"source (a corrupt pointer/link); resolve "
                                f"the base+offset against the task's data "
                                f"symbols to name the corrupted field",
                        "source_operand": src.text() if src else None,
                    }
                    break
        return out

    # -- strings ---------------------------------------------------------- #
    def strings(self, minlen=4) -> dict:
        def ascii_runs(mem):
            runs, cur, start = [], [], None
            for a in range(min(mem), max(mem) + 2, 2) if mem else []:
                w = mem.get(a)
                bs = [w & 0xFF, (w >> 8) & 0xFF] if w is not None else [0, 0]
                for j, b in enumerate(bs):
                    ba = a + j
                    if 0x20 <= b <= 0x7E:
                        if not cur:
                            start = ba
                        cur.append(chr(b))
                    else:
                        if len(cur) >= minlen:
                            runs.append({"addr": octal(start), "text": "".join(cur)})
                        cur = []
            if len(cur) >= minlen:
                runs.append({"addr": octal(start), "text": "".join(cur)})
            return runs

        def rad50_runs(mem):
            runs, cur, start = [], [], None
            for a in sorted(mem):
                r = _rad50(mem[a])
                t = r.rstrip()
                if t and "%" not in t and t.strip(" "):
                    if not cur:
                        start = a
                    cur.append(r)
                else:
                    if sum(len(x.strip()) for x in cur) >= minlen:
                        runs.append({"addr": octal(start),
                                     "text": "".join(cur).strip()})
                    cur = []
            return runs

        return {
            "i_space_ascii": ascii_runs(self.imem),
            "d_space_ascii": ascii_runs(self.dmem or self.imem),
            "d_space_rad50": rad50_runs(self.dmem or self.imem),
        }


# --------------------------------------------------------------------------- #
# Human-readable rendering
# --------------------------------------------------------------------------- #
def _print_human(p: Pmd, cmd: str, args):
    if cmd == "info":
        i = p.info()
        print(f"dump    : {i['dump_type']}"
              + (f" (snapshot ID {i['snapshot_id']})" if i["snapshot_id"] else ""))
        print(f"task    : {i['task']!r}   time {i['time']!r}")
        print(f"fault   : PC {i['pc']}   {i['abort_reason']}")
        print(f"PS      : {i['ps']}  {i['ps_decode']}")
        print(f"UIC/DSW : {i['uic']}   DSW {i['dsw']}")
        print(f"pri     : default {i['priority']['default']} running "
              f"{i['priority']['running']}   I/O {i['io_count']}   TI {i['ti_device']}")
        print(f"load    : {i['load_device']}  LBN {i['lbn']}")
        print("windows :")
        for w in i["windows"]:
            print(f"   {w['space']}-space {w['partition']:<8} {w['lo']} - {w['hi']}")
        if i["integrity_mismatches"]:
            print(f"WARNING : {i['integrity_mismatches']} word/byte integrity "
                  f"mismatches (OCR corruption / truncated spool?)")
    elif cmd == "regs":
        r = p.registers()
        g = r["regs"]
        print(f"R0-R5   : {g['R0']} {g['R1']} {g['R2']} {g['R3']} {g['R4']} {g['R5']}")
        print(f"SP/PS   : {g['SP']} / {g['PS']}   {r['ps_decode']}")
        print(f"PC      : {r['pc']}   {r['abort_reason']}")
        print(f"status  : {' '.join(r['status_flags'])}")
        print(f"DSW/UIC : {r['dsw']}   {r['uic']}")
        for ef in r["event_flags"]:
            print(f"eflags  : <{ef['range']}> {ef['mask']}")
        if r["fpu"]:
            print(f"{r['fpu']['kind']}     : status {r['fpu']['status']}")
    elif cmd == "luns":
        for l in p.luns_report()["luns"]:
            print(f"  LUN {l['unit']:<3} {l['device'] or '(none)':<8} "
                  f"{l['file_status'] or ''}")
    elif cmd == "overlays":
        for s in p.overlays()["segments"]:
            print(f"  blk {s['relative_block']}  base {s['base']}  "
                  f"len {s['length']}  {s['name'] or ''}")
    elif cmd == "stack":
        for w in p.stack_report()["words"]:
            print(f"  {w['addr']}  {w['value']}  {w['ascii']:<2}  {w['rad50']}")
    elif cmd == "backtrace":
        bt = p.backtrace()
        print(f"backtrace ({bt['note']}):")
        for n, f in enumerate(bt["frames"]):
            tag = "" if f["confidence"] == "high" else "  ?"
            sym = f"  {f['symbol']}" if f.get("symbol") else ""
            src = f"  {f['source']}" if f.get("source") else ""
            print(f"  #{n:<2} {f['call_site']}  (ret {f['return_addr']}, "
                  f"via {f['via']}){sym}{src}{tag}")
        print(f"  find_pc addresses: {' '.join(bt['pc_addresses']) or '(none)'}")
    elif cmd == "memory":
        lo = int(args[0], 8) if len(args) > 0 else None
        hi = int(args[1], 8) if len(args) > 1 else None
        m = p.memory(lo, hi)
        for space, rows in (("I", m["i_space"]), ("D", m["d_space"])):
            if rows:
                print(f"--- {space}-space ---")
                for r in rows:
                    print(f"  {r['addr']}  {r['word']}  {r['ascii']:<2}  {r['rad50']}")
    elif cmd == "find":
        addr = int(args[0], 8)
        fp = p.find_pc(addr)
        print(f"address {fp['address']}:")
        for w in fp["windows"]:
            print(f"  window  {w['space']}-space {w['partition']} "
                  f"{w['lo']}-{w['hi']}")
        for s in fp["segments"]:
            print(f"  segment {s['name'] or '(root)'} base {s['base']} "
                  f"+{s['offset']} (blk {s['relative_block']})")
        for lib in fp["libraries"]:
            tail = (f"-> {lib['symbol']}" + (f"  {lib['source']}" if lib.get("source") else "")
                    if lib.get("symbol") else f"— {lib['note']}")
            print(f"  {lib['kind']} {lib['name']} ({lib['mode']}) "
                  f"base {lib['base']} +{lib['offset']}  {tail}")
        if not fp["windows"] and not fp["segments"] and not fp["libraries"]:
            print("  not in any window/segment/library")
    elif cmd == "fault":
        fa = p.fault()
        print(f"fault PC : {fa['fault_pc']}   {fa['abort_reason']}")
        print(f"PS       : {fa['ps_decode']}")
        if fa["mode"]["supervisor_involved"]:
            print(f"mode     : supervisor-mode library involved — {fa['mode']['note']}")
            for lib in fa["mode"]["mapped_libraries"]:
                print(f"           library {lib['name']}  base {lib['base']}  "
                      f"len {lib['length']}")
        if "wild_branch" in fa:
            print(f"wild br. : {fa['wild_branch']['note']}")
            if "jumped_from" in fa:
                j = fa["jumped_from"]
                print(f"jumped   : from call site {j['call_site']} "
                      f"(ret {j['return_addr']}, via {j['via']})")
            return
        fi = fa["faulting_instruction"]
        print(f"faulting : {fi['va']}  {fi['text']}")
        if fi.get("note"):
            print(f"           {fi['note']}")
        if "jumped_from" in fa:
            j = fa["jumped_from"]
            print(f"jumped   : from call site {j['call_site']} "
                  f"(ret {j['return_addr']}, via {j['via']})")
        if "odd_reference" in fa:
            print(f"odd ref  : {fa['odd_reference']['text']}")
        if "register_provenance" in fa:
            rp = fa["register_provenance"]
            print(f"loaded at: {rp['va']}  {rp['text']}")
            print(f"           {rp['note']}")
    elif cmd == "strings":
        st = p.strings()
        for label, rows in (("I ascii", st["i_space_ascii"]),
                            ("D ascii", st["d_space_ascii"]),
                            ("D rad50", st["d_space_rad50"])):
            for r in rows:
                print(f"  [{label}] {r['addr']}  {r['text']!r}")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="RSX-11M/M-PLUS post-mortem / snapshot dump analyzer")
    ap.add_argument("file", help="the .PMD listing (.PMD or .PMD.gz)")
    ap.add_argument("cmd", nargs="?", default="info",
                    choices=["info", "regs", "luns", "overlays", "stack",
                             "backtrace", "memory", "find", "fault", "strings"],
                    help="report to print (default info)")
    ap.add_argument("args", nargs="*", help="command arguments "
                    "(memory: lo hi; find: PC)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--raw", action="store_true",
                    help="memory: emit words as [addr, word] pairs")
    ap.add_argument("--suplib", action="append", default=[], metavar="NAME:LOW-HIGH",
                    help="supervisor/resident library mapping from the task "
                         "label block or .MAP (octal limits), e.g. "
                         "FCSRES:140000-177777 (repeatable). Used to place a "
                         "supervisor-mode PC the dump can't (see `fault` mode).")
    ap.add_argument("--symbols", metavar="FILE",
                    help="the task's own .MAP or *.symbol-table.json — resolves "
                         "the backtrace call sites and fault PC to module!symbol"
                         "+off (and source line for JSON).")
    ap.add_argument("--maps-dir", dest="maps_dir", metavar="DIR",
                    help="directory of .MAP / *.symbol-table.json artifacts, "
                         "indexed by region NAME; a --suplib library is looked "
                         "up here by name to symbolicate a supervisor-mode PC.")
    a = ap.parse_args(argv)

    task_syms = load_region(a.symbols) if a.symbols else None
    regions = load_maps_dir(a.maps_dir) if a.maps_dir else {}
    p = Pmd(a.file, suplibs=[parse_suplib(s) for s in a.suplib],
            regions=regions, task_syms=task_syms)
    if a.json:
        report = {
            "info": p.info,
            "regs": p.registers,
            "luns": p.luns_report,
            "overlays": p.overlays,
            "stack": p.stack_report,
            "backtrace": p.backtrace,
            "memory": lambda: p.memory(
                int(a.args[0], 8) if len(a.args) > 0 else None,
                int(a.args[1], 8) if len(a.args) > 1 else None, a.raw),
            "find": lambda: p.find_pc(int(a.args[0], 8)),
            "fault": p.fault,
            "strings": p.strings,
        }[a.cmd]()
        json.dump(report, sys.stdout, indent=1)
        print()
    else:
        _print_human(p, a.cmd, a.args)


if __name__ == "__main__":
    main()
