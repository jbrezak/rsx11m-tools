#!/usr/bin/env python3
"""
cda.py — RSX-11M-PLUS crash-dump analyzer (seed / preflight).

Reads a raw crash-dump disk image (the memory image written by the RSX crash
dump driver) plus the failed system's RSX11M.STB, and reports the volatile
registers and the current task — the first two pieces of a CDA listing.

This is the executable seed of the design in doc/cda.md. It
implements the layers that have been validated against real dumps
(tests/fixtures/crash.dsk.gz, CRASH1.dsk.gz + rsx11m.stb):

    DumpImage     block container (raw .dsk or gzipped .dsk.gz)
    SymbolTable   RSX11M.STB GSD parser (formatted-binary records)
    KernelSpace   kernel I/D-space VA->PA via the saved crash-stack PARs
    CrashDump     validation + volatile registers + current task

Key facts baked in (see doc/cda.md §2.5):
  * The memory image starts at image block 1 (CDA /BL:1 default).
  * The crash driver saves volatile state below $CRSST; layout from
    [9,8]CRASH.MAC (recovered from the BL87 system disk).
  * On a kernel-data-space (K$$DAS) Executive, only D-space APR0 (low core) is
    identity-mapped; SYSCM and ALL pool structures (TCB/PCB) must be read
    through the saved kernel D PARs. $SCMOF != 0 flags such a system.

CLI:
    python3 cda.py DUMP.dsk[.gz] --stb RSX11M.STB [--block N] [--json] CMD
    CMD = info | regs | task   (default: info)
"""
from __future__ import annotations

import argparse
import bisect
import gzip
import json
import re
import signal
import struct
import sys

try:  # don't traceback when piped into `head`
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
except (AttributeError, ValueError):
    pass

BLOCK = 512
RAD50 = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789"


def rad50_word(w: int) -> str:
    return RAD50[w // 1600] + RAD50[(w // 40) % 40] + RAD50[w % 40]


def octal(v):
    return None if v is None else f"{v:06o}"


# --------------------------------------------------------------------------- #
# SymbolTable — RSX11M.STB
# --------------------------------------------------------------------------- #
class SymbolTable:
    """Global symbols (GSD entry type 4) from an RSX object/symbol module."""

    def __init__(self, path: str):
        data = open(path, "rb").read()
        self.symbols: dict[str, int] = {}
        self.module = None
        self.version = None
        self._parse(data)
        if not self.symbols:
            raise ValueError(
                f"{path}: no GSD symbols found. If this was transferred by FTP, "
                "use block/image mode (TYPE I) — ASCII/record mode strips the "
                "FCS record-length words and the GSD will not parse."
            )

    def _parse(self, data: bytes):
        i, n = 0, len(data)
        while i + 2 <= n:
            count = struct.unpack_from("<H", data, i)[0]
            if count in (0, 0xFFFF):  # inter-record / block filler
                i = (i // BLOCK + 1) * BLOCK
                continue
            if i + 2 + count > n:
                break
            rec = data[i + 2 : i + 2 + count]
            i += 2 + count + (count & 1)
            if rec and rec[0] == 1:  # GSD
                for j in range(2, len(rec) - 7, 8):
                    n1, n2, flags, etype, val = struct.unpack_from("<HHBBH", rec, j)
                    name = (rad50_word(n1) + rad50_word(n2)).strip()
                    if etype == 0 and self.module is None:
                        self.module = name
                    elif etype == 6 and self.version is None:
                        self.version = name
                    elif etype == 4:
                        self.symbols[name] = val

    def __contains__(self, name):
        return name in self.symbols

    def __getitem__(self, name):
        return self.symbols[name]

    def get(self, name, default=None):
        return self.symbols.get(name, default)

    # Best-effort nearest-symbol (heuristic — the STB carries no psect/kind, so
    # this can land on a constant; authoritative symbolication is the extension's
    # rsx11m_find_pc against the task/exec MAP). Excludes structure-offset and
    # I/O-function-code symbols of the form X.YYY (letter(s) . letter).
    _OFFSET_SYM = re.compile(r"^[A-Z][A-Z0-9]{0,2}\.[A-Z]")

    def _sorted_addr_syms(self):
        cache = getattr(self, "_addr_syms", None)
        if cache is None:
            items = sorted((v, n) for n, v in self.symbols.items()
                           if v >= 0o1000 and not self._OFFSET_SYM.match(n))
            cache = (items, [v for v, _ in items])
            self._addr_syms = cache
        return cache

    def nearest(self, addr: int):
        items, vals = self._sorted_addr_syms()
        i = bisect.bisect_right(vals, addr) - 1
        if i < 0:
            return None
        v, n = items[i]
        return f"{n}+{addr - v:o}" if addr != v else n


# --------------------------------------------------------------------------- #
# Disasm — compact PDP-11 disassembler with effective-address computation
# --------------------------------------------------------------------------- #
_DBL = {0o1: "MOV", 0o2: "CMP", 0o3: "BIT", 0o4: "BIC", 0o5: "BIS", 0o6: "ADD", 0o16: "SUB"}
_DBLB = {0o11: "MOVB", 0o12: "CMPB", 0o13: "BITB", 0o14: "BICB", 0o15: "BISB"}
_SNG = {0o0050: "CLR", 0o0051: "COM", 0o0052: "INC", 0o0053: "DEC", 0o0054: "NEG",
        0o0055: "ADC", 0o0056: "SBC", 0o0057: "TST", 0o0060: "ROR", 0o0061: "ROL",
        0o0062: "ASR", 0o0063: "ASL", 0o0001: "JMP", 0o0003: "SWAB", 0o0067: "SXT",
        0o0065: "MFPI", 0o0066: "MTPI"}
_RNAME = ["R0", "R1", "R2", "R3", "R4", "R5", "SP", "PC"]


class Operand:
    """One PDP-11 operand: addressing mode + register (+ index/immediate word)."""
    def __init__(self, mode, reg, ext=None, ext_after_va=None, byte=False):
        self.mode, self.reg, self.ext, self.ext_after_va, self.byte = \
            mode, reg, ext, ext_after_va, byte

    @property
    def uses_ext(self):
        return self.mode in (6, 7) or (self.reg == 7 and self.mode in (2, 3, 6, 7))

    @property
    def is_register(self):
        return self.mode == 0

    def text(self):
        r = _RNAME[self.reg]
        x = self.ext or 0
        if self.reg == 7 and self.mode == 2: return f"#{x:06o}"
        if self.reg == 7 and self.mode == 3: return f"@#{x:06o}"
        if self.reg == 7 and self.mode == 6: return f"{((self.ext_after_va or 0) + x) & 0xFFFF:06o}(rel)"
        if self.reg == 7 and self.mode == 7: return f"@{((self.ext_after_va or 0) + x) & 0xFFFF:06o}(rel)"
        if self.mode == 0: return r
        if self.mode == 1: return f"({r})"
        if self.mode == 2: return f"({r})+"
        if self.mode == 3: return f"@({r})+"
        if self.mode == 4: return f"-({r})"
        if self.mode == 5: return f"@-({r})"
        if self.mode == 6: return f"{x:06o}({r})"
        return f"@{x:06o}({r})"

    def effective_address(self, regs, dread):
        """The memory EA this operand references given register values `regs`
        (R0..R5, SP, PC) and a data-space reader `dread`. None for a pure
        register operand or a PC-immediate (no data-memory address)."""
        size = 1 if self.byte else 2
        m, rn = self.mode, self.reg
        if rn == 7:
            if m == 2: return None                       # immediate
            if m == 3: return self.ext                    # @#absolute
            if m == 6: return (self.ext_after_va + self.ext) & 0xFFFF
            if m == 7: return dread((self.ext_after_va + self.ext) & 0xFFFF)
        r = regs[rn]
        if r is None: return None
        if m == 0: return None
        if m == 1: return r
        if m == 2: return r
        if m == 3: return dread(r)
        if m == 4: return (r - size) & 0xFFFF
        if m == 5: return dread((r - size) & 0xFFFF)
        if m == 6: return (r + self.ext) & 0xFFFF
        if m == 7: return dread((r + self.ext) & 0xFFFF)
        return None

    def writes_reg(self):
        """The register this operand modifies, if it is a register destination."""
        return self.reg if self.mode == 0 else None


class Insn:
    def __init__(self, va, nwords, mnemonic, ops, byte=False):
        self.va, self.nwords, self.mnemonic, self.ops, self.byte = va, nwords, mnemonic, ops, byte

    @property
    def end_va(self):
        return self.va + 2 * self.nwords

    def text(self):
        return f"{self.mnemonic} {','.join(o.text() for o in self.ops)}".strip()


def decode_insn(va, fetch):
    """Decode one instruction at `va`; `fetch(a)` reads the word at address a.
    Returns an Insn (operand ext words consumed as needed)."""
    w = fetch(va)
    consumed = 1  # words consumed so far (opcode)

    def take_ext():
        nonlocal consumed
        e = fetch(va + 2 * consumed)
        consumed += 1
        return e

    op = w >> 12
    if op in _DBL or op in _DBLB:
        name = _DBL.get(op) or _DBLB[op]; byte = op in _DBLB
        sm, sr, dm, dr = (w >> 9) & 7, (w >> 6) & 7, (w >> 3) & 7, w & 7
        s = Operand(sm, sr, byte=byte)
        if s.uses_ext: s.ext = take_ext(); s.ext_after_va = va + 2 * consumed
        d = Operand(dm, dr, byte=byte)
        if d.uses_ext: d.ext = take_ext(); d.ext_after_va = va + 2 * consumed
        return Insn(va, consumed, name, [s, d], byte)
    if (w >> 9) == 0o004:  # JSR
        sr, dm, dr = (w >> 6) & 7, (w >> 3) & 7, w & 7
        d = Operand(dm, dr)
        if d.uses_ext: d.ext = take_ext(); d.ext_after_va = va + 2 * consumed
        return Insn(va, consumed, "JSR", [Operand(0, sr), d])
    if (w >> 6) in _SNG:
        name = _SNG[w >> 6]; byte = bool((w >> 15) & 1) and (w >> 6) in _SNG
        dm, dr = (w >> 3) & 7, w & 7
        d = Operand(dm, dr)
        if d.uses_ext: d.ext = take_ext(); d.ext_after_va = va + 2 * consumed
        return Insn(va, consumed, name, [d])
    base = w & 0o177400
    BR = {0o000400: "BR", 0o001000: "BNE", 0o001400: "BEQ", 0o002000: "BGE",
          0o002400: "BLT", 0o003000: "BGT", 0o003400: "BLE", 0o100000: "BPL",
          0o100400: "BMI", 0o101000: "BHI", 0o101400: "BLOS", 0o102000: "BVC",
          0o102400: "BVS", 0o103000: "BCC", 0o103400: "BCS"}
    if base in BR:
        off = w & 0xFF; off = off - 256 if off >= 128 else off
        return Insn(va, 1, BR[base], [Operand(0, 7, ext=(va + 2 + 2 * off) & 0xFFFF)])
    if w == 0o000207: return Insn(va, 1, "RTS", [Operand(0, 7)])
    if (w & 0o177770) == 0o000200: return Insn(va, 1, "RTS", [Operand(0, w & 7)])
    if 0o104000 <= w <= 0o104377:  # EMT (with 8-bit code)
        return Insn(va, 1, f"EMT {w & 0o377:o}", [])
    if 0o104400 <= w <= 0o104777:  # TRAP (with 8-bit code)
        return Insn(va, 1, f"TRAP {w & 0o377:o}", [])
    _NOOP = {0o0: "HALT", 0o1: "WAIT", 0o2: "RTI", 0o3: "BPT", 0o4: "IOT",
             0o5: "RESET", 0o6: "RTT"}
    if w in _NOOP: return Insn(va, 1, _NOOP[w], [])
    return Insn(va, 1, ".WORD", [Operand(0, 0, ext=w)])


# --------------------------------------------------------------------------- #
# MapSymbols — RSX11M.MAP (TKB memory allocation map): address -> module+offset
# --------------------------------------------------------------------------- #
class MapSymbols:
    """Module-level symbolication from a TKB `.MAP`. Parses the per-module
    contribution rows (`base size size. NAME ident FILE.OLB;n`) into address
    ranges. Authoritative for addresses inside the mapped image; returns None
    above it (e.g. a loaded-driver PC in kernel APR5/6 needs that driver's map).
    """
    _ROW = re.compile(
        r"([0-7]{6})\s+([0-7]{6})\s+\d+\.\s+([A-Z0-9$.]{1,6})\s+\S+\s+(\S+\.(?:OLB|OBJ)\S*)"
    )

    def __init__(self, path: str):
        import os
        txt = open(path, "rb").read().decode("latin1")  # MAP carries FCS CC bytes
        mods = []
        for m in self._ROW.finditer(txt):
            base, size, name, fil = m.groups()
            mods.append((int(base, 8), int(size, 8), name, fil))
        mods.sort()
        self.mods = mods
        self.bases = [b for b, _, _, _ in mods]
        self.image_base = mods[0][0] if mods else 0
        self.image_top = (mods[-1][0] + mods[-1][1]) if mods else 0
        header = re.search(r"Partition name\s*:\s*(\S+)", txt)
        self.partition = header.group(1) if header else None
        # region name: the built task name (e.g. DR211M.TSK) else the file stem
        tn = re.search(r"(\S+)\.TSK", txt)
        self.name = (tn.group(1) if tn else
                     os.path.basename(path).split(".")[0]).upper()
        if not mods:
            raise ValueError(f"{path}: no module rows parsed — not a TKB .MAP?")

    def resolve(self, addr: int):
        i = bisect.bisect_right(self.bases, addr) - 1
        if i < 0:
            return None
        b, s, name, _ = self.mods[i]
        if addr < b + s:
            return f"{name}+{addr - b:o}" if addr != b else name
        return None  # in a gap or above the image


# --------------------------------------------------------------------------- #
# DumpImage — raw physical-memory container
# --------------------------------------------------------------------------- #
class DumpImage:
    def __init__(self, path: str, start_block: int = 1):
        if path.endswith(".gz"):
            self.data = gzip.open(path, "rb").read()
        else:
            self.data = open(path, "rb").read()
        self.start = start_block
        self.base = start_block * BLOCK

    @property
    def memsize(self) -> int:
        return max(0, len(self.data) - self.base)

    def word(self, pa: int) -> int | None:
        off = self.base + pa
        if off < 0 or off + 2 > len(self.data):
            return None
        return struct.unpack_from("<H", self.data, off)[0]

    def byte(self, pa: int) -> int | None:
        off = self.base + pa
        if off < 0 or off >= len(self.data):
            return None
        return self.data[off]


# --------------------------------------------------------------------------- #
# KernelSpace — VA -> PA via the saved crash-stack PARs
# --------------------------------------------------------------------------- #
#
# Crash-stack layout, bytes below $CRSST (from [9,8]CRASH.MAC):
CS = {
    "ps_after": 0,      # PS after crash
    "sp_k": 2,          # kernel SP at crash
    "pc": 4,            # PC prior to crash (== $CRUPC)
    "ps": 6,            # PS prior to crash (== $CRUST)
    "sp_u": 0o10,       # user SP
    "sp_s": 0o12,       # supervisor SP
    "cpuerr": 0o14,
    "memserr": 0o16,
    "memctl": 0o20,
    # R0..R5 at -022..-034 (R0 highest address)
    "mmr0": 0o36, "mmr1": 0o40, "mmr2": 0o42, "mmr3": 0o44,
    # kernel I PAR0 at -306 (PAR7 at -324); kernel D PAR0 at -326 (PAR7 at -344)
    "kipar0": 0o306,
    "kdpar0": 0o326,
    # user I PAR0 at -106 (PAR7 at -124); user D PAR0 at -126 (PAR7 at -144)
    "uipar0": 0o106,
    "udpar0": 0o126,
}

# SST fault codes pushed on the kernel stack by a synchronous system trap in
# system state (internals.txt Ch.10 "System Crashes", Table 18-2). After a
# non-IOT trap the Executive's SST handler (module SSTSR) pushes, top of stack
# down: byte-count, fault-code, then any trap-specific data, then the saved
# PC/PS/registers. The fault code names the trap; the byte count sizes the
# trap-specific block above the saved context.
SST_FAULT = {
    0o0:  ("odd address / NXM / bus timeout (trap through vector 4)", 4),
    0o2:  ("segment fault (memory management violation)", 0o12),
    0o4:  ("T-bit trace or BPT breakpoint", 4),
    0o6:  ("IOT instruction", 4),
    0o10: ("illegal or reserved instruction", 4),
    0o12: ("non-RSX EMT trap instruction", 6),
    0o16: ("floating-point exception", 0o16),
}

# The three crash sequences (internals.txt Ch.10 "Crash Sequences"). Only
# certain SSTs are legal in system state; any other software fault recognised in
# system state signals a crash through the processor trap mechanism.
#   IOT  — the Executive detected an inconsistent system state and executed IOT
#          (only in modules DRDSP / SSTSR); just PS and PC are pushed, R0-R5 are
#          NOT saved. This is the "pool link error" / consistency-check crash.
#   EMT  — an EMT or TRAP was attempted in system state; a directive-save runs,
#          then the Executive issues IOT and continues as for IOT.
#   SST  — any other trap (odd address, illegal instruction, memory-management
#          fault, floating-point) vectors to SSTSR, which pushes the fault-code
#          frame above and jumps to $CRASH.
# (Powerfail and parity-error traps do NOT crash the system.)

# CPU error register bits (11/44,70-class) — the trap cause when a crash came
# in as a processor abort (SST) rather than a bugcheck.
CPUERR_BITS = [
    (0o200, "illegal halt"), (0o100, "odd address"), (0o40, "non-existent memory"),
    (0o20, "unibus timeout"), (0o10, "yellow-zone stack"), (0o4, "red-zone stack"),
]


class KernelSpace:
    def __init__(self, image: DumpImage, sst: int, dspace: bool):
        self.img = image
        self.sst = sst
        self.dspace = dspace
        self.ipar = [image.word(sst - CS["kipar0"] - 2 * a) for a in range(8)]
        self.dpar = [image.word(sst - CS["kdpar0"] - 2 * a) for a in range(8)]
        # saved USER-mode PARs (the current task's mapping at crash)
        self.uipar = [image.word(sst - CS["uipar0"] - 2 * a) for a in range(8)]
        self.udpar = [image.word(sst - CS["udpar0"] - 2 * a) for a in range(8)]

    def reg(self, n: int) -> int | None:
        return self.img.word(self.sst - 0o22 - 2 * n)  # R0..R5

    def cs(self, name: str) -> int | None:
        return self.img.word(self.sst - CS[name])

    def _xlate(self, va: int, pars) -> int:
        apr = va >> 13
        return pars[apr] * 0o100 + (va & 0o17777)

    def iword(self, va: int) -> int | None:
        return self.img.word(self._xlate(va, self.ipar))

    def dword(self, va: int) -> int | None:
        """Kernel data-space read. On a K$$DAS system this relocates via the D
        PARs; otherwise low core is identity so raw works."""
        if self.dspace:
            return self.img.word(self._xlate(va, self.dpar))
        return self.img.word(va)


# --------------------------------------------------------------------------- #
# CrashDump — the analyzer
# --------------------------------------------------------------------------- #
T3_BITS = [
    (0o100000, "ACP"), (0o40000, "PMD"), (0o20000, "REM"), (0o10000, "PRV"),
    (0o2000, "SLV"), (0o400, "RST"), (0o200, "NSD"), (0o10, "MPC"),
    (0o4, "CMD"), (0o2, "SWS"),
]
# T.STAT (TS.*) and T.ST2 (T2.*) bits — from the exec TCB definition (values
# harvested from the on-disk DR*.LST symbol tables). TS.CIP / T2.CHK mean the
# task is mid-checkpoint (its pages may be moving), the residency caveat for a
# task-space read.
TS_BITS = [
    (0o100000, "EXE"), (0o40000, "RDN"), (0o20000, "MSG"), (0o10000, "CIP"),
    (0o4000, "RUN"), (0o2000, "RSW"), (0o1000, "STP"), (0o100, "CKR"),
]
T2_BITS = [
    (0o100000, "AST"), (0o40000, "DST"), (0o20000, "CHK"), (0o10000, "REX"),
    (0o4000, "SEF"), (0o1000, "SIO"), (0o400, "AFF"), (0o200, "HLT"),
    (0o100, "ABO"), (0o20, "STP"), (0o4, "SPN"), (0o1, "WFR"),
]
PS_MODE = {0: "kernel", 1: "super", 3: "user"}

# Bugcheck codes (xdt.txt Tables 2-1/2-2 = cda.txt Appendix D).
BF_FACILITY = {
    0o200: "terminal driver", 0o300: "exec general", 0o301: "XDT",
    0o302: "multiprocessing", 0o303: "pool/CORAL", 0o304: "error logging",
    0o305: "consistency check", 0o306: "INITL", 0o307: "DVINT", 0o310: "parity",
    0o311: "task exit/abort", 0o312: "QIO", 0o313: "seek optimization",
    0o314: "accounting", 0o315: "kernel AST", 0o316: "directives",
    0o317: "sanity timer",
}
BE_ERROR = {
    0o100: "odd address / trap 4", 0o102: "segment fault", 0o104: "BPT/T-bit",
    0o106: "IOT", 0o110: "illegal instruction", 0o112: "EMT", 0o114: "TRAP",
    0o116: "stack overflow", 0o200: "task with no parent aborted",
    0o201: "feature not in system", 0o202: "double fork",
    0o203: "ISR modified R0-R3", 0o204: "fatal hardware error",
    0o205: "CSR vanished in powerfail", 0o206: "database inconsistency",
    0o207: "ACP aborted", 0o210: "error-log header subpacket", 0o211: "no current task",
    0o300: "no pool", 0o301: "double deallocation", 0o302: "bad block size",
    0o303: "deallocated below pool", 0o304: "deallocation past end of pool",
    0o305: "fragment with invalid size", 0o400: "task locked to nonexistent flags",
}


class CrashDump:
    def __init__(self, image: DumpImage, syms: SymbolTable, execmap: "MapSymbols | None" = None,
                 region_maps: "list[MapSymbols] | None" = None):
        self.img = image
        self.S = syms
        self.execmap = execmap
        self.region_maps = region_maps or []
        self.scmof = image.word(syms["$SCMOF"]) if "$SCMOF" in syms else 0
        self.dspace = bool(self.scmof)
        self.kspace = KernelSpace(image, syms["$CRSST"], self.dspace)

    def symbolize(self, addr):
        """Best available symbol for a kernel address:
        1. exec MAP (module+offset) if the address is in the base exec image;
        2. for a frame above the exec image (kernel APR5/6, a windowed loadable
           region), the region's own map picked from the saved PAR + partition
           layout (§2.7 directive/driver windowing);
        3. else nearest STB global (heuristic, marked)."""
        if self.execmap:
            m = self.execmap.resolve(addr)
            if m:
                return m, "map"
        r = self._windowed_symbolize(addr)
        if r:
            return r
        n = self.S.nearest(addr)
        return (n, "stb-heuristic") if n else (None, None)

    # -- windowed (APR5/6) region symbolication --------------------------- #
    def _subpartition_of(self, block):
        """Name+base of the partition/subpartition containing physical `block`
        (64-byte units). Walks $PARHD → P.LNK and each P.SUB chain."""
        S, k = self.S, self.kspace
        need = ("$PARHD", "P.LNK", "P.NAM", "P.REL", "P.SIZE", "P.SUB")
        if not all(s in S for s in need):
            return None, None
        R = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789"
        r50 = lambda x: R[x // 1600] + R[(x // 40) % 40] + R[x % 40]
        pnm = lambda p: (r50(k.dword(p + S["P.NAM"])) + r50(k.dword(p + S["P.NAM"] + 2))).strip()
        best = (None, None)
        p = k.dword(S["$PARHD"])
        seen = set()
        while p and p not in seen and len(seen) < 64:
            seen.add(p)
            for node in (p, *self._sub_chain(p)):
                rel = k.dword(node + S["P.REL"])
                siz = k.dword(node + S["P.SIZE"])
                if rel is not None and rel <= block < rel + (siz or 0):
                    best = (pnm(node), rel)          # keep the tightest (subpartition wins)
            p = k.dword(p + S["P.LNK"])
        return best

    def _sub_chain(self, pcb):
        S, k = self.S, self.kspace
        out, seen = [], set()
        n = k.dword(pcb + S["P.SUB"])
        while n and n not in seen and len(seen) < 64:
            seen.add(n); out.append(n)
            n = k.dword(n + S["P.LNK"])
        return out

    def _windowed_symbolize(self, addr):
        """Resolve a kernel APR5/6 address to a windowed loadable region's map.
        Multiple directive images build at the same VA (120000), so the address
        alone is ambiguous — the saved PAR + the images' cumulative layout pick
        the one actually mapped (§2.7)."""
        if not self.region_maps or (self.execmap and addr < self.execmap.image_top):
            return None
        apr = addr >> 13
        if not (5 <= apr <= 6):
            return None
        par = self.kspace.ipar[apr]                  # physical base of the window (blocks)
        if not par:
            return None
        name, base = self._subpartition_of(par)
        if base is None:
            return None
        # Lay the region's images out from the subpartition base by cumulative
        # size (name order) and pick the one whose base == the saved PAR.
        imgs = sorted(self.region_maps, key=lambda m: m.name)
        cur = base
        for m in imgs:
            size_blocks = (m.image_top - m.image_base + 63) // 64
            if cur <= par < cur + size_blocks:
                res = m.resolve(addr)
                if res:
                    return res, f"map:{m.name}"
            cur += size_blocks
        return None

    # -- crash reason ------------------------------------------------------ #
    def crash_reason(self) -> dict:
        S, img = self.S, self.img
        fac = img.word(S["$BCFAC"]) if "$BCFAC" in S else 0
        err = img.word(S["$BCERR"]) if "$BCERR" in S else 0
        bcpc = img.word(S["$BCPC"]) if "$BCPC" in S else None
        if fac or err:
            # A bugcheck is the Executive's own consistency-check crash: it
            # detected an inconsistent system state and executed IOT (the IOT
            # crash sequence, internals.txt Ch.10).
            return {
                "bugcheck": True,
                "crash_sequence": "IOT (Executive consistency check)",
                "facility": octal(fac), "facility_name": BF_FACILITY.get(fac, "?"),
                "error": octal(err), "error_name": BE_ERROR.get(err, "?"),
                "bcpc": octal(bcpc), "bcpc_symbol": self.symbolize(bcpc)[0] if bcpc else None,
                "text": f"BUGCHECK {BF_FACILITY.get(fac, octal(fac))}: "
                        f"{BE_ERROR.get(err, octal(err))} at {octal(bcpc)}",
            }
        cpuerr = self.kspace.cs("cpuerr") or 0
        causes = [name for bit, name in CPUERR_BITS if cpuerr & bit]
        pc = self.img.word(S["$CRUPC"]) if "$CRUPC" in S else None
        if causes:
            # A processor abort (SST) that trapped to XDT, then saved via `X`.
            # E.g. CPUERR bit 6 => "odd address", matching XDT's OD:<pc>.
            sst = self._sst_from_cpuerr(cpuerr)
            out = {
                "bugcheck": False,
                "cpu_abort": True,
                "crash_sequence": "SST (trap in system state)",
                "cpuerr": octal(cpuerr),
                "causes": causes,
                "pc": octal(pc),
                "pc_symbol": self.symbolize(pc)[0] if pc else None,
                "text": f"CPU abort: {', '.join(causes)} at {octal(pc)} "
                        f"(no bugcheck; SST trapped to XDT, saved via X)",
            }
            if sst is not None:
                out["sst_fault_code"] = octal(sst)
                out["sst_trap"] = SST_FAULT[sst][0]
            return out
        # No bugcheck, no CPU abort — but a *software* trap (EMT/TRAP/IOT/BPT)
        # taken in system state also crashes, and sets neither (internals.txt
        # Ch.10 EMT/IOT crash sequences). Look at the instruction just before
        # the saved PC: these are all 1-word traps, so PC-2 is the instruction.
        trap = self._software_trap(pc)
        if trap:
            label, seq, sst = trap
            out = {
                "bugcheck": False,
                "cpu_abort": False,
                "software_trap": True,
                "crash_sequence": seq,
                "cpuerr": octal(cpuerr),
                "pc": octal(pc),
                "pc_symbol": self.symbolize(pc)[0] if pc else None,
                "trap_instruction": octal(self._ki_read(pc - 2)),
                "trap_va": octal(pc - 2),
                "text": f"{label} at {octal(pc - 2)} (PC advanced to {octal(pc)}); "
                        f"trapped to XDT, saved via X",
            }
            # EMT 374 is the RSX bugcheck trap (the BGCK$ macro). Its facility
            # and error codes follow it *inline* (the trap reached XDT before the
            # bugcheck handler could fill $BCFAC/$BCERR), so decode the two words
            # after the EMT. This is a real, usually *deliberate*, bugcheck —
            # e.g. "CRASH SYSTEM ON ACP ABORTS" in $ABTSK.
            if self._ki_read(pc - 2) == 0o104374:
                bfac, berr = self._ki_read(pc), self._ki_read(pc + 2)
                if bfac in BF_FACILITY or berr in BE_ERROR:
                    out["bugcheck"] = True
                    out["crash_sequence"] = "EMT-374 bugcheck (BGCK$, inline codes)"
                    out["facility"] = octal(bfac)
                    out["facility_name"] = BF_FACILITY.get(bfac, "?")
                    out["error"] = octal(berr)
                    out["error_name"] = BE_ERROR.get(berr, "?")
                    out["text"] = (f"BUGCHECK {BF_FACILITY.get(bfac, octal(bfac))}: "
                                   f"{BE_ERROR.get(berr, octal(berr))} "
                                   f"(BGCK$ EMT-374 at {octal(pc - 2)}, codes inline)")
                    return out
            if sst is not None:
                out["sst_fault_code"] = octal(sst)
                out["sst_trap"] = SST_FAULT[sst][0]
            return out
        return {
            "bugcheck": False,
            "cpu_abort": False,
            "crash_sequence": "forced / external (no trap recorded)",
            "cpuerr": octal(cpuerr),
            "text": "no bugcheck, CPU error register clear, and no trap "
                    "instruction before the PC — forced crash (XDT X) or "
                    "external HALT",
        }

    def _software_trap(self, pc):
        """Classify a system-state software-trap crash from the instruction at
        pc-2 (kernel I-space). Returns (label, crash_sequence, sst_code) or None.
        These traps are legal only in user state; in system state they crash."""
        if pc is None:
            return None
        w = self._ki_read(pc - 2)
        if 0o104000 <= w <= 0o104377:
            return (f"EMT {w & 0o377:03o} executed in system state",
                    "EMT (trap in system state)", 0o12)
        if 0o104400 <= w <= 0o104777:
            return (f"TRAP {w & 0o377:03o} executed in system state",
                    "TRAP (trap in system state)", None)
        if w == 0o000004:
            return ("IOT executed", "IOT (Executive consistency check)", 0o6)
        if w == 0o000003:
            return ("BPT breakpoint executed", "SST (BPT / T-bit)", 0o4)
        return None

    @staticmethod
    def _sst_from_cpuerr(cpuerr):
        """Map the CPU error register to the SST fault code (Table 18-2). Odd
        address, NXM, bus/UNIBUS timeout and stack violations all vector through
        4 -> SST code 0."""
        if cpuerr & (0o100 | 0o40 | 0o20 | 0o10 | 0o4):
            return 0o0
        return None

    # -- validation -------------------------------------------------------- #
    def validate(self) -> dict:
        S, img = self.S, self.img
        crdmp = img.byte(S["$CRDMP"])
        bn_hi, bn_lo = img.word(S["$CRSBN"]), img.word(S["$CRSBN"] + 2)
        crscs = img.word(S["$CRSCS"])
        expect = (bn_hi + bn_lo) & 0xFFFF
        tktcb = img.word(S["$TKTCB"])
        return {
            "crdmp": crdmp,
            "registers_saved": bool(crdmp),
            "crsbn": [octal(bn_hi), octal(bn_lo)],
            "crscs": octal(crscs),
            "crscs_ok": crscs == expect,
            "tktcb": octal(tktcb),
            "tktcb_in_range": tktcb is not None and img.word(tktcb) is not None,
            "kernel_data_space": self.dspace,
            "scmof": octal(self.scmof),
            "r5_equals_tktcb": self.kspace.reg(5) == tktcb,  # exec keeps cur TCB in R5
            "valid": bool(crdmp) and crscs == expect,
        }

    # -- volatile registers ------------------------------------------------ #
    def registers(self) -> dict:
        k = self.kspace
        ps = k.cs("ps")
        return {
            "pc": octal(k.cs("pc")), "ps": octal(ps),
            "ps_decode": self._ps(ps),
            "regs": [octal(k.reg(i)) for i in range(6)],
            "sp_k": octal(k.cs("sp_k")), "sp_s": octal(k.cs("sp_s")),
            "sp_u": octal(k.cs("sp_u")),
            "cpuerr": octal(k.cs("cpuerr")),
            "mmr0": octal(k.cs("mmr0")), "mmr3": octal(k.cs("mmr3")),
            "stkdp": octal(self.img.word(self.S["$STKDP"])),
            "state": self._state(self.img.word(self.S["$STKDP"])),
            "kernel_i_par": [octal(p) for p in k.ipar],
            "kernel_d_par": [octal(p) for p in k.dpar],
        }

    @staticmethod
    def _ps(ps):
        if ps is None:
            return None
        return {
            "cur_mode": PS_MODE.get(ps >> 14), "prev_mode": PS_MODE.get((ps >> 12) & 3),
            "priority": (ps >> 5) & 7, "tbit": bool((ps >> 4) & 1),
        }

    @staticmethod
    def _state(stkdp):
        if stkdp is None:
            return None
        s = stkdp if stkdp < 0o100000 else stkdp - 0o200000
        return "user" if s == 1 else "system" if s == 0 else "interrupt"

    # -- current task ------------------------------------------------------ #
    def current_task(self) -> dict:
        S, k = self.S, self.kspace
        tcb = self.img.word(S["$TKTCB"])
        if not tcb:
            return {"tktcb": octal(tcb), "name": None}
        name = rad50_word(k.dword(tcb + S["T.NAM"])) + rad50_word(k.dword(tcb + S["T.NAM"] + 2))
        pri = (k.dword(tcb + S["T.PRI"]) or 0) & 0xFF
        st3 = k.dword(tcb + S["T.ST3"])
        pcb = k.dword(tcb + S["T.PCB"]) if "T.PCB" in S else None
        part = None
        if pcb and "P.NAM" in S:
            part = rad50_word(k.dword(pcb + S["P.NAM"])) + rad50_word(k.dword(pcb + S["P.NAM"] + 2))
        return {
            "tktcb": octal(tcb),
            "name": name.strip(),
            "priority": pri,
            "partition": part.strip() if part else None,
            "t_st3": octal(st3),
            "is_acp": bool(st3 and st3 & 0o100000),
            "attributes": [n for b, n in T3_BITS if st3 and st3 & b],
        }

    # -- kernel stack ------------------------------------------------------ #
    def kernel_stack(self) -> dict:
        """The kernel stack at crash: words from SP(K) up to $STACK. Low core
        (D-space APR0, identity), so read raw. For a system-state crash these
        are the Executive's frames on behalf of the current task."""
        k = self.kspace
        spk = k.cs("sp_k")
        top = self.S.get("$STACK")
        words = []
        a = spk
        while a is not None and top and a < top:
            words.append({"addr": octal(a), "value": octal(self.img.word(a))})
            a += 2
        return {"sp_k": octal(spk), "stack_top": octal(top), "words": words}

    # -- backtrace --------------------------------------------------------- #
    def backtrace(self, symbolize: bool = True) -> dict:
        """Candidate call chain for the current task. Frame 0 is the fault PC
        ($CRUPC); the rest are code-looking words scanned off the kernel stack.

        This is a heuristic scan (the classic CDA approach is frame-structure
        interpretation), so it yields *candidates* — the authoritative step is
        to hand `pc_addresses` to the extension's rsx11m_find_pc against the
        matching task/exec symbol table."""
        S, k = self.S, self.kspace

        def frame(n, va, kind, frm=None):
            sym, src = self.symbolize(va) if symbolize else (None, None)
            d = {"n": n, "addr": octal(va), "kind": kind, "symbol": sym, "sym_source": src}
            if frm is not None:
                d["from"] = frm
            return d

        frames = [frame(0, self.img.word(S["$CRUPC"]), "fault-pc")]
        n = 1
        for wd in self.kernel_stack()["words"]:
            v = int(wd["value"], 8)
            if 0o1000 <= v < 0o160000 and not (v & 1):
                frames.append(frame(n, v, "stack-scan", wd["addr"]))
                n += 1
        return {
            "note": "heuristic stack scan; verify frames via rsx11m_find_pc",
            "frames": frames,
            # flat list for the find_pc handoff (octal strings, innermost first)
            "pc_addresses": [f["addr"] for f in frames],
        }

    # -- active (resident) tasks ------------------------------------------ #
    def active_tasks(self) -> dict:
        """Walk the active-task list ($ACTHD -> T.ACTL). These are the tasks in
        the system; each whose image is resident (not checkpointed out) can have
        its stack reconstructed (current task below; others via their header)."""
        S, k = self.S, self.kspace
        R = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789"
        r50 = lambda x: R[x // 1600] + R[(x // 40) % 40] + R[x % 40]
        cur = self.img.word(S["$TKTCB"])
        head = S["$ACTHD"]
        p = k.dword(head)
        tasks, seen = [], set()
        # Bounded only against a corrupt (looping) list; a real system has
        # well over 64 tasks, so the bound is generous.
        while p and p != head and p not in seen and len(seen) < 2048:
            seen.add(p)
            nm = (r50(k.dword(p + S["T.NAM"])) + r50(k.dword(p + S["T.NAM"] + 2))).strip()
            pcb = k.dword(p + S["T.PCB"]) if "T.PCB" in S else None
            part = None
            if pcb and "P.NAM" in S:
                part = (r50(k.dword(pcb + S["P.NAM"])) + r50(k.dword(pcb + S["P.NAM"] + 2))).strip()
            tstat = k.dword(p + S["T.STAT"]) if "T.STAT" in S else None
            st2 = k.dword(p + S["T.ST2"])
            tasks.append({
                "tcb": octal(p), "name": nm, "partition": part,
                "priority": (k.dword(p + S["T.PRI"]) or 0) & 0xFF,
                "t_st2": octal(st2),
                "state": [n for b, n in TS_BITS if tstat and tstat & b]
                         + [n for b, n in T2_BITS if st2 and st2 & b],
                "checkpointing": bool(tstat and tstat & 0o10000),  # TS.CIP only
                                                                   # (T2.CHK = merely checkpointable)
                "current": p == cur,
            })
            p = k.dword(p + S["T.ACTL"])
        return {"count": len(tasks), "current": octal(cur), "tasks": tasks}

    # -- is this address a live TCB? ---------------------------------------- #
    def tcb_status(self, addr: int) -> dict:
        """Classify `addr` against the Executive's two TCB lists: the system
        task list ($TSKHD -> T.TCBL) and the active task list ($ACTHD ->
        T.ACTL).  A pointer saved in some structure (a driver slot, a UCB, a
        port table) that is on neither list is a use-after-free: the TCB went
        back to pool when its task exited.  The raw name words are shown so a
        reused block is recognisable."""
        S, k = self.S, self.kspace
        R = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789"
        r50 = lambda x: R[x // 1600] + R[(x // 40) % 40] + R[x % 40]

        def walk(head_sym, link_sym):
            hd = S[head_sym]
            out, p, n = [], k.dword(hd), 0
            while p and p != hd and p not in out and n < 2048:  # a list may end at its head
                out.append(p)
                p = k.dword(p + S[link_sym])
                n += 1
            return out

        tcbl = walk("$TSKHD", "T.TCBL")
        actl = walk("$ACTHD", "T.ACTL")
        nm = None
        if addr in tcbl or addr in actl:
            nm = (r50(k.dword(addr + S["T.NAM"])) + r50(k.dword(addr + S["T.NAM"] + 2))).strip()
        raw = [k.dword(addr + 2 * i) for i in range(0, 8)] if not addr & 1 else None
        return {
            "addr": octal(addr),
            "on_task_list": addr in tcbl,
            "on_active_list": addr in actl,
            "name": nm,
            "live": addr in tcbl or addr in actl,
            "task_list_count": len(tcbl),
            "active_list_count": len(actl),
            "raw_words": [octal(w) if w is not None else None for w in raw] if raw else None,
            "note": ("on the Executive lists: a live TCB" if addr in tcbl or addr in actl
                     else "on neither list: freed or never a TCB (use-after-free if a "
                          "structure still points here)"),
        }

    # -- task virtual-space read (CDA /TASK=name:a[:n]) ------------------- #
    def read_task(self, name: str, addr: int, nbytes: int = 64,
                  space: str = "D") -> dict:
        """Dump `nbytes` of a *resident* task's virtual space starting at the
        16-bit virtual address `addr` — the analog of CDA's `/TASK=name:a:n`.

        A task's own partition is mapped contiguously from its physical base
        `P.REL + T.OFF` (verified: that sum equals the task's saved D-space APR0;
        LOADR.MAC loads exactly `P.REL(pcb)+T.OFF(tcb)` to reach a task's space).
        So APR i of the task maps physical block `base + i*0200`, valid while it
        stays within the partition `[P.REL, P.REL+P.SIZE)`. Addresses past that
        live in an *attached* region (resident library/common, typically the
        high APRs) and need window-block resolution — those are flagged, never
        silently mis-read."""
        S, k = self.S, self.kspace
        t = self._task_by_name(name)
        if t is None:
            return {"found": False, "name": name,
                    "note": f"no task named {name!r} in the active-task list"}
        tcb = int(t["tcb"], 8)
        pcb = k.dword(tcb + S["T.PCB"])
        prel = k.dword(pcb + S["P.REL"]) if pcb else 0
        toff = k.dword(tcb + S["T.OFF"])
        psize = k.dword(pcb + S["P.SIZE"]) if pcb else 0
        base = (prel + toff) & 0xFFFF if space == "D" else prel  # D APR0 = REL+OFF
        base_pa = base << 6
        resident = bool(prel) and base_pa < self.img.memsize
        out = {
            "found": True, "name": t["name"], "tcb": t["tcb"],
            "partition": t["partition"], "state": t["state"],
            "space": space, "start": octal(addr), "bytes": nbytes,
            "pcb": octal(pcb), "p_rel": octal(prel), "t_off": octal(toff),
            "resident": resident,
        }
        if t["checkpointing"]:
            out["warning"] = "task is mid-checkpoint (TS.CIP/T2.CHK) — its " \
                             "pages may be stale or moving in this dump"
        if not resident:
            out["note"] = "task is not resident (no valid P.REL, or its " \
                          "partition is outside the dumped memory) — cannot read"
            return out
        rows, va, end = [], addr & 0xFFFE, (addr + nbytes) & 0xFFFF
        while va < end:
            row_va, words = va, []
            for _ in range(4):
                if va >= end:
                    break
                par = (base + (va >> 13) * 0o200) & 0xFFFF
                if prel <= par < (prel + psize):
                    w = self.img.word((par << 6) + (va & 0o17777))
                    words.append(octal(w) if w is not None else "??????")
                else:
                    words.append("~attach")   # attached region — not translatable
                va += 2
            rows.append({"addr": octal(row_va), "words": words,
                         "ascii": self._ascii_words(words),
                         "rad50": " ".join(rad50_word(int(w, 8)) for w in words
                                           if w.isdigit())})
        out["rows"] = rows
        out["note"] = ("contiguous partition map (P.REL+T.OFF); '~att' marks "
                       "addresses in an attached region needing window blocks")
        return out

    def _task_by_name(self, name: str):
        """Find a task in the active list by name (case-insensitive; matches the
        3-char RAD50 name with or without the '...'/'Tnn' decoration)."""
        want = name.strip().upper().rstrip(".")
        best = None
        for t in self.active_tasks()["tasks"]:
            tn = t["name"].upper()
            if tn == name.strip().upper() or tn.rstrip(".") == want:
                return t
            if best is None and tn.startswith(want):
                best = t
        return best

    @staticmethod
    def _ascii_words(words):
        out = []
        for w in words:
            if not w.strip().isdigit():
                out.append("  ")
                continue
            v = int(w, 8)
            for b in (v & 0xFF, (v >> 8) & 0xFF):
                out.append(chr(b) if 0x20 <= b <= 0x7E else ".")
        return "".join(out)

    # -- current task user-space stack (PMD-style scan) -------------------- #
    def current_task_stack(self, symbolize: bool = True) -> dict:
        """Reconstruct the current task's USER stack and scan it for candidate
        return addresses — the same method PMD/analysis uses on a task dump,
        applied here via the user-mode PARs saved in the crash stack.

        The candidates feed the extension's rsx11m_find_pc against *this task's*
        own symbol-table.json (the exec STB can't name task code)."""
        k = self.kspace
        usp = k.cs("sp_u")

        def uread(va):  # user data-space read via saved user D PARs
            if va is None:
                return None
            return self.img.word(k.udpar[va >> 13] * 0o100 + (va & 0o17777))

        def mapped_code(va):  # even code-range word in a task-mapped I-space APR
            if va is None or va & 1 or not (0o1000 <= va < 0o160000):
                return False
            return k.uipar[va >> 13] not in (None, 0)

        words, cands = [], []
        for i in range(64):  # bounded window up the stack
            va = usp + 2 * i
            v = uread(va)
            if v is None:
                break
            words.append({"addr": octal(va), "value": octal(v)})
            if mapped_code(v):
                cands.append(octal(v))
        return {
            "note": "current task user stack; scan candidates -> rsx11m_find_pc "
                    "against THIS task's symbol-table.json",
            "user_sp": octal(usp),
            "user_i_par": [octal(p) for p in k.uipar],
            "words": words,
            "pc_addresses": cands,
        }

    # -- pool free-list check --------------------------------------------- #
    def pool_check(self, limit: int = 4096) -> dict:
        """Walk the dynamic-storage-region (pool) free list from $CRAVL and
        validate every link. A broken forward link is the classic 'Pool link
        error' crash (internals.txt Ch.10): a task overran an allocated block
        into the adjacent free block's link words, so the next allocation or
        deallocation follows a bad pointer and the Executive IOT-crashes. The
        free list is address-ordered [link, size(bytes)]; report the first block
        whose link/size is inconsistent, in CDA's own wording."""
        S, k = self.S, self.kspace
        if "$CRAVL" not in S:
            return {"available": False,
                    "note": "$CRAVL not in STB — cannot locate the pool free list"}
        head = S["$CRAVL"]
        node = k.dword(head)
        blocks, errors, seen = [], [], set()
        prev_end = None
        while node and limit > 0:
            limit -= 1
            fwd, size = k.dword(node), k.dword(node + 2)
            reason = None
            if node & 1:
                reason = "odd link pointer"
            elif node in seen:
                reason = "cycle in free list"
            elif fwd is None or size is None:
                reason = "unreadable block (link points outside memory)"
            elif size == 0 or size & 1:
                reason = "invalid block size"
            elif fwd and fwd <= node:
                reason = "forward pointer not ascending"
            elif prev_end is not None and node < prev_end:
                reason = "block overlaps the previous free block"
            if reason:
                errors.append({
                    "at": octal(node), "fwd_ptr": octal(fwd), "size": octal(size),
                    "reason": reason,
                    "note": f"Pool link error at {octal(node)} -- "
                            f"FWD ptr = {octal(fwd)}, Size = {octal(size)}",
                })
                break
            seen.add(node)
            blocks.append({"addr": octal(node), "fwd": octal(fwd), "size": octal(size)})
            prev_end = node + size
            node = fwd
        total = sum(int(b["size"], 8) for b in blocks)
        return {
            "available": True,
            "listhead": octal(head),
            "first_block": octal(k.dword(head)),
            "free_blocks": len(blocks),
            "free_bytes": total,
            "ok": not errors,
            "errors": errors,
            "blocks": blocks[:64],
            "note": "pool free list intact" if not errors else
                    "pool free list CORRUPT — a task overran an allocated block "
                    "into the free-list links (internals Ch.10 'Pool link error')",
        }

    # -- active devices (device list walk) --------------------------------- #
    def active_devices(self) -> list:
        """Walk the device list ($DEVHD → D.LNK); enumerate each unit's UCB.
        Used to name a corrupted structure a fault dereferenced."""
        S, k = self.S, self.kspace
        if not all(s in S for s in ("$DEVHD", "D.LNK", "D.UCB", "D.NAM", "D.UNIT")):
            return []
        out, seen = [], set()
        d = k.dword(S["$DEVHD"])
        while d and d not in seen and len(seen) < 128:
            seen.add(d)
            nm = k.dword(d + S["D.NAM"])
            dev = chr(nm & 0xFF) + chr((nm >> 8) & 0xFF)
            ucb0 = k.dword(d + S["D.UCB"])
            ucbl = k.dword(d + S["D.UCBL"]) if "D.UCBL" in S else 0
            lo = self.img.byte(self._kd_pa(d + S["D.UNIT"])) or 0
            hi = self.img.byte(self._kd_pa(d + S["D.UNIT"] + 1)) or 0
            for u in range(lo, hi + 1):
                ucb = ucb0 + (u - lo) * ucbl if ucbl else ucb0
                out.append({"ucb": octal(ucb), "device": f"{dev}{u}:", "_ucb": ucb})
            d = k.dword(d + S["D.LNK"])
        return out

    def _kd_pa(self, va):
        """Physical address of a kernel D-space VA (for byte reads)."""
        if self.dspace:
            return self.kspace.dpar[va >> 13] * 0o100 + (va & 0o17777)
        return va

    def _ucb_field(self, off):
        """Name(s) of the UCB field at byte offset `off` (from the STB U.* syms)."""
        names = [n for n, v in self.S.symbols.items() if v == off and n.startswith("U.")]
        return "/".join(sorted(names)) if names else None

    # -- automatic fault analysis (OD/NXM) --------------------------------- #
    def _ki_read(self, va):
        """Read a word from kernel I-space (for disassembly); 0 if unmapped."""
        return self.img.word(self.kspace.ipar[va >> 13] * 0o100 + (va & 0o17777)) or 0

    def _kd_read(self, va):
        """Read a word from kernel D-space (for operand data references)."""
        return self.kspace.dword(va) or 0

    def fault(self) -> dict:
        """For an odd-address/NXM crash: disassemble the faulting instruction
        (the one ending at $CRUPC, since the trap advances PC past it), compute
        each operand's effective address from the saved registers, flag the
        odd/NXM one, and trace the offending register's provenance."""
        k = self.kspace
        pc = self.img.word(self.S["$CRUPC"])
        regs = [k.reg(i) for i in range(6)] + [k.cs("sp_k"), pc]  # R0-R5, SP, PC
        reason = self.crash_reason()

        # This analysis is for odd-address / NXM aborts. A software-trap crash
        # (EMT/TRAP/IOT/BPT in system state) or a bugcheck has no odd EA to
        # compute — the trap instruction itself is the story, so defer to
        # crash_reason rather than force a spurious operand analysis.
        if reason.get("software_trap") or reason.get("bugcheck") \
                or not reason.get("cpu_abort"):
            trap_va = pc - 2 if reason.get("software_trap") else pc
            return {
                "crash_reason": reason,
                "fault_pc": octal(pc),
                "faulting_instruction": {
                    "va": octal(trap_va),
                    "text": decode_insn(trap_va, self._ki_read).text()
                            if reason.get("software_trap") else None,
                    "symbol": self.symbolize(trap_va)[0],
                },
                "note": "not an odd-address/NXM fault — see crash_reason "
                        "(software-trap or bugcheck crash)",
            }

        # The faulting instruction ends exactly at $CRUPC. Find it by trying
        # start alignments and keeping the decode that ends on pc.
        faulting = None
        for back in (2, 4, 6, 8, 10):
            va = pc - back
            ins = decode_insn(va, self._ki_read)
            if ins.end_va == pc:
                # prefer a decode whose memory operand EA is odd (the real fault)
                if any((o.effective_address(regs, self._kd_read) or 0) & 1
                       for o in ins.ops if not o.is_register):
                    faulting = ins
                    break
                faulting = faulting or ins
        if faulting is None:
            faulting = decode_insn(pc - 2, self._ki_read)

        # Which operand faults (odd EA for a word ref)?
        bad = None
        for o in faulting.ops:
            if o.is_register:
                continue
            ea = o.effective_address(regs, self._kd_read)
            if ea is not None and (ea & 1) and not faulting.byte:
                bad = (o, ea)
                break

        # Provenance: the last instruction before the fault that wrote the
        # register used in the faulting operand. Backward disassembly is
        # ambiguous (an index/immediate word can look like an opcode), so
        # disassemble *forward* from each start offset in a window and keep the
        # self-consistent alignment (one that lands exactly on faulting.va),
        # then take the last writer of the register in that stream.
        prov = None
        if bad:
            reg = bad[0].reg
            for back in range(0o40, 1, -2):        # widest context first
                cur = faulting.va - back
                stream = []
                while cur < faulting.va:
                    ins = decode_insn(cur, self._ki_read)
                    stream.append(ins)
                    cur = ins.end_va
                if cur != faulting.va:              # misaligned — reject
                    continue
                writers = [ins for ins in stream if any(o.writes_reg() == reg for o in ins.ops)]
                if writers:
                    prov = writers[-1]
                    break

        out = {
            "crash_reason": reason,
            "fault_pc": octal(pc),
            "faulting_instruction": {
                "va": octal(faulting.va), "text": faulting.text(),
                "symbol": self.symbolize(faulting.va)[0],
            },
            "registers": {f"R{i}": octal(regs[i]) for i in range(6)},
        }
        if bad:
            o, ea = bad
            out["odd_reference"] = {
                "operand": o.text(), "register": _RNAME[o.reg],
                "register_value": octal(regs[o.reg]),
                "effective_address": octal(ea),
                "text": f"{faulting.text()} — {o.text()} with {_RNAME[o.reg]}="
                        f"{octal(regs[o.reg])} -> EA {octal(ea)} (odd)",
            }
        if prov:
            out["register_provenance"] = {
                "va": octal(prov.va), "text": prov.text(),
                "symbol": self.symbolize(prov.va)[0],
                "note": f"{_RNAME[bad[0].reg]} loaded here — trace this source "
                        f"(a corrupt pointer/link)",
            }
            # Identify the corrupted structure + field: the register was loaded
            # from `off(base)`; name off as a UCB field and find the device whose
            # UCB holds the bad value there.
            src = prov.ops[0] if prov.mnemonic == "MOV" and prov.ops else None
            if bad and src is not None and src.mode == 6 and src.ext is not None:
                off = src.ext
                bad_val = regs[bad[0].reg]
                field = self._ucb_field(off)
                for dev in self.active_devices():
                    if self._kd_read(dev["_ucb"] + off) == bad_val:
                        out["corrupted_structure"] = {
                            "device": dev["device"], "ucb": dev["ucb"],
                            "field": field, "offset": octal(off),
                            "value": octal(bad_val),
                            "note": f"{dev['device']} UCB {field} (offset {octal(off)}) "
                                    f"= {octal(bad_val)} — not a valid pointer; the "
                                    f"driver's private UCB extension overlays this "
                                    f"exec field",
                        }
                        break
        return out

    def summary(self) -> dict:
        return {
            "build": {"module": self.S.module, "version": self.S.version,
                      "symbols": len(self.S.symbols),
                      "exec_map": self.execmap.partition if self.execmap else None},
            "crash_reason": self.crash_reason(),
            "validation": self.validate(),
            "registers": self.registers(),
            "current_task": self.current_task(),
            "backtrace": self.backtrace(),
            "user_backtrace": self.current_task_stack(),
            "active_tasks": self.active_tasks(),
        }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _print_human(dump: CrashDump, cmd: str):
    if cmd in ("info", "regs"):
        v = dump.validate(); r = dump.registers()
        print(f"build   : {dump.S.module} v{dump.S.version}  ({len(dump.S.symbols)} symbols)")
        print(f"valid   : {v['valid']}  ($CRDMP={v['crdmp']}, checksum "
              f"{'OK' if v['crscs_ok'] else 'MISMATCH'}, R5==$TKTCB={v['r5_equals_tktcb']})")
        if cmd == "info":
            print(f"reason  : {dump.crash_reason()['text']}")
        print(f"K-D-space: {v['kernel_data_space']}  ($SCMOF={v['scmof']})")
        print(f"PC/PS   : {r['pc']} / {r['ps']}  {r['ps_decode']}")
        print(f"state   : {r['state']}  ($STKDP={r['stkdp']})")
        print(f"R0-R5   : {' '.join(r['regs'])}")
        print(f"SP K/S/U: {r['sp_k']} {r['sp_s']} {r['sp_u']}   CPUERR={r['cpuerr']}"
              f"  MMR0={r['mmr0']} MMR3={r['mmr3']}")
    if cmd in ("info", "task"):
        t = dump.current_task()
        print(f"task    : {t['name']!r}  pri {t['priority']}  partition {t['partition']!r}")
        print(f"          ACP={t['is_acp']}  attrs={t['attributes']}  (T.ST3={t['t_st3']})")
    if cmd == "stack":
        ks = dump.kernel_stack()
        print(f"kernel stack  SP(K)={ks['sp_k']} .. $STACK={ks['stack_top']}:")
        for wd in ks["words"]:
            print(f"  {wd['addr']}: {wd['value']}")
    if cmd == "tasks":
        at = dump.active_tasks()
        print(f"active tasks ({at['count']}, current={at['current']}):")
        for t in at["tasks"]:
            cur = " *" if t["current"] else "  "
            print(f" {cur} {t['tcb']}  {t['name']:<7} pri {t['priority']:<3} "
                  f"part {t['partition']!r}")
    if cmd == "userbt":
        ub = dump.current_task_stack()
        print(f"current task user stack  SP(U)={ub['user_sp']}:")
        print(f"  ({ub['note']})")
        print(f"  find_pc addresses: {' '.join(ub['pc_addresses']) or '(none in window)'}")
    if cmd == "pool":
        p = dump.pool_check()
        if not p.get("available"):
            print(f"pool    : {p['note']}")
        else:
            print(f"pool free list ($CRAVL={p['listhead']} -> {p['first_block']}): "
                  f"{p['free_blocks']} blocks, {p['free_bytes']}. bytes free")
            print(f"  status: {'OK' if p['ok'] else 'CORRUPT'} — {p['note']}")
            for e in p["errors"]:
                print(f"  ** {e['note']}  ({e['reason']})")
    if cmd == "fault":
        fa = dump.fault()
        print(f"crash reason : {fa['crash_reason']['text']}")
        fi = fa["faulting_instruction"]
        print(f"faulting insn: {fi['va']}  {fi['text']}   [{fi['symbol']}]")
        if "odd_reference" in fa:
            print(f"odd reference: {fa['odd_reference']['text']}")
        if "register_provenance" in fa:
            rp = fa["register_provenance"]
            print(f"reg loaded at: {rp['va']}  {rp['text']}   [{rp['symbol']}]")
            print(f"               {rp['note']}")
        if "corrupted_structure" in fa:
            cs = fa["corrupted_structure"]
            print(f"corrupted    : {cs['note']}")
    if cmd in ("info", "backtrace"):
        bt = dump.backtrace()
        print(f"backtrace ({bt['note']}):")
        for fr in bt["frames"]:
            sym = ""
            if fr.get("symbol"):
                tag = "" if fr.get("sym_source") == "map" else "?"  # ? = heuristic STB
                sym = f"  {fr['symbol']}{tag}"
            src = f"  (from {fr['from']})" if fr.get("from") else ""
            print(f"  #{fr['n']:<2} {fr['addr']}  [{fr['kind']}]{sym}{src}")
        print(f"  find_pc addresses: {' '.join(bt['pc_addresses'])}")


def _print_task_vm(r: dict):
    if not r.get("found"):
        print(r["note"]); return
    print(f"TASK: {r['name']}  TCB {r['tcb']}  partition {r['partition']!r}  "
          f"state {' '.join(r['state']) or '-'}")
    print(f"  PCB {r['pcb']}  P.REL {r['p_rel']}  T.OFF {r['t_off']}  "
          f"resident {r['resident']}")
    if r.get("warning"):
        print(f"  WARNING: {r['warning']}")
    if not r.get("resident"):
        print(f"  {r['note']}"); return
    print(f"  {r['space']}-space virtual dump from {r['start']} for {r['bytes']}. bytes:")
    for row in r["rows"]:
        print(f"   {row['addr']}  {' '.join(row['words']):<31}  "
              f"{row['ascii']:<8}  {row['rad50']}")
    print(f"  ({r['note']})")


def main(argv=None):
    ap = argparse.ArgumentParser(description="RSX-11M-PLUS crash-dump analyzer (seed)")
    ap.add_argument("dump", help="crash image (.dsk or .dsk.gz)")
    ap.add_argument("--stb", required=True, help="RSX11M.STB of the failed system")
    ap.add_argument("--map", dest="mapfile", help="RSX11M.MAP for module-level "
                    "symbolication (authoritative for the exec image)")
    ap.add_argument("--maps-dir", dest="mapsdir", help="directory of loadable-region "
                    ".MAP files (drivers, directive images) for APR5/6 frame symbols")
    ap.add_argument("--block", type=int, default=1, help="start block (default 1)")
    ap.add_argument("--task", metavar="NAME:A[:N]", help="CDA /TASK= analog: "
                    "dump a resident task's virtual space at octal 16-bit "
                    "address A for N bytes (default 64), e.g. F11ACP:1000:40")
    ap.add_argument("--addr", metavar="OCTAL", help="address argument of the "
                    "`tcb` report")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("cmd", nargs="?", default="info",
                    choices=["info", "regs", "task", "stack", "backtrace",
                             "tasks", "userbt", "fault", "pool", "tcb"],
                    help="report to print (default info); place before --stb")
    a = ap.parse_args(argv)

    execmap = MapSymbols(a.mapfile) if a.mapfile else None
    region_maps = []
    if a.mapsdir:
        import glob
        for mp in sorted(glob.glob(f"{a.mapsdir}/*.[mM][aA][pP]")):
            try:
                region_maps.append(MapSymbols(mp))
            except Exception:
                pass
    dump = CrashDump(DumpImage(a.dump, a.block), SymbolTable(a.stb), execmap, region_maps)

    if a.task is not None:
        parts = a.task.split(":")
        name = parts[0]
        addr = int(parts[1], 8) if len(parts) > 1 and parts[1] else 0
        nbytes = int(parts[2], 8) if len(parts) > 2 and parts[2] else 64
        r = dump.read_task(name, addr, nbytes)
        if a.json:
            json.dump(r, sys.stdout, indent=1); print()
        else:
            _print_task_vm(r)
        return

    if a.cmd == "tcb":
        if not a.addr:
            ap.error("tcb needs --addr OCTAL")
        r = dump.tcb_status(int(a.addr, 8))
        if a.json:
            json.dump(r, sys.stdout, indent=1); print()
        else:
            print(f"{r['addr']}: {r['note']}")
            if r["name"]:
                print(f"  task {r['name']!r}  task list={r['on_task_list']}  "
                      f"active list={r['on_active_list']}")
            print(f"  lists: {r['task_list_count']} TCBs, {r['active_list_count']} active")
            if r["raw_words"]:
                print("  words: " + " ".join(str(w) for w in r["raw_words"]))
        return

    if a.json:
        out = {
            "info": dump.summary,
            "regs": lambda: {"validation": dump.validate(), "registers": dump.registers()},
            "task": dump.current_task,
            "stack": dump.kernel_stack,
            "backtrace": dump.backtrace,
            "tasks": dump.active_tasks,
            "userbt": dump.current_task_stack,
            "fault": dump.fault,
            "pool": dump.pool_check,
        }[a.cmd]()
        json.dump(out, sys.stdout, indent=1); print()
    else:
        _print_human(dump, a.cmd)


if __name__ == "__main__":
    main()
