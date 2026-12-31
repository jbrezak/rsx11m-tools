#!/usr/bin/env python3
"""
idl2ndr.py - Generate PDP-11 NDR parser tables from MS-RPC IDL

Converts Microsoft RPC IDL definitions to MACRO-11 NDR parser tables
for use with the NDRLIB parser library on RSX-11M.

Usage:
    python3 idl2ndr.py input.idl -r OperationName
    
Author: Generated for PDP-11 NDR Parser Project
Version: 2.0 - RPC context integration with rpclib.inc
"""

import re
import sys
import textwrap
import os
import argparse
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple
from enum import Enum


# ============================================================================
# RAD50 limits of the target (doc/idl2ndr.md 6)
# ============================================================================
#
# RAD50 limits of the target (doc/idl2ndr.md 6).
#
# A MACRO-11 symbol is upper case, made of A-Z, 0-9, '$' and '.', at most 6 characters (the first 6 are significant;
# the generated names never rely on more).  A generated Unix file name is lower case, RAD50 compatible, with a base of
# at most 9 characters and an extension of at most 3 (an ODS-1 NAME.TYP).

RAD50_SYMBOL_MAX = 6
RAD50_FILE_BASE_MAX = 9
RAD50_FILE_EXT_MAX = 3
_RAD50_SYMBOL = re.compile(r'^[A-Z$.][A-Z0-9$.]*$')
_RAD50_FILE = re.compile(r'^[a-z0-9$]+$')


def rad50_valid_symbol(name: str) -> bool:
    return 0 < len(name) <= RAD50_SYMBOL_MAX and bool(_RAD50_SYMBOL.match(name))


def rad50_valid_filename(name: str) -> bool:
    base, _, ext = name.partition('.')
    return (0 < len(base) <= RAD50_FILE_BASE_MAX and len(ext) <= RAD50_FILE_EXT_MAX and bool(_RAD50_FILE.match(base))
            and (not ext or bool(_RAD50_FILE.match(ext))))


# ============================================================================
# Names of generated code (doc/idl2ndr.md 6)
# ============================================================================
#
# Names of generated code: deterministic, order-independent, uniqueness-checked (doc/idl2ndr.md 6).
#
# Filename and symbol allocation are separate.  The unit is the STEM of an operation: the 1 to 3 characters in front of the
# role letters of its symbols and file names,
#
#         stem NSE  (NetrShareEnum)      files   nsec.mac nses.mac nse.inc      (<stem>c, <stem>s, <stem>)
#                                        symbols NSESQ NSESR NSESD NSESE NSESH  (<stem>S + the role letter)
#                                        data    NSE00.. NSEZ  NSERLV.. NSERSZ  NSEWSN.. NSEWSZ   (parameter block,
#                                                response area, decode workspace)
#
# A stem is allocated from the operation name alone.  Every operation has a list of candidate stems, best first, made from
# the CamelCase words of its name (initials, then more letters).  Allocation works in rounds over the SET of operations, so the
# order of the IDL does not matter: in round k an operation takes its k-th candidate when no other still unallocated
# operation wants the same one and it is not taken yet; the contested ones go on to their next candidate.  What is left after
# the last candidate gets a numeric tail, in the order of the operation names.  The ACF (<idl>.acf next to the IDL, this file) can
# pin a stem (`[rsx_stem(NSE)] NetrShareEnum();`) or the field-symbol prefix of a structure (`typedef [rsx_prefix(SHI1)] SHARE_INFO_1;`) so that the names
# an application is written against do not change when an operation is added to the IDL; a pinned name is checked like any
# other.  `rsx_serve` operations limit the operation table of the generated server metadata to the operations the
# application has a handler (<stem>SH) for; without any the table lists every generated operation.  Every symbol and file name the generator emits is registered here and a duplicate is an error.
def camel_words(name: str) -> List[str]:
    """NetrShareGetInfo -> [Netr, Share, Get, Info]; NetprPathType -> [Netpr, Path, Type]; DFS stays one word."""
    return re.findall(r'[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+', name.replace('_', ' ').replace(' ', ''))


def op_candidates(name: str) -> List[str]:
    """The 3-character stems of an operation, best first (upper case, A-Z0-9)."""
    words = [w.upper() for w in camel_words(name)] or [name.upper()]
    w0, rest = words[0], words[1:] or [words[0]]
    cands: List[str] = []

    def add(c: str):
        c = re.sub(r'[^A-Z0-9]', '', c)[:3]
        if len(c) == 3 and c not in cands:
            cands.append(c)

    add(''.join(w[0] for w in words[:3]))                       # NSE  Netr Share Enum
    add(w0[0] + rest[-1][0] + (rest[-2][0] if len(rest) > 1 else rest[-1][1:2] or 'X'))   # last two words
    add(w0[0] + ''.join(w[0] for w in rest[-2:]))               # initial + the last two initials
    add(w0[0] + rest[0][:2])                                    # N + first two letters of the second word
    add(w0[0] + rest[-1][:2])                                   # N + first two letters of the last word
    add(rest[0][:3])
    # then every pair of letters of the rest of the name behind the initial, nearest pairs first
    letters = ''.join(rest)
    pairs = sorted(((j - i, i, j) for i in range(len(letters)) for j in range(i + 1, len(letters))))
    for _span, i, j in pairs:
        add(w0[0] + letters[i] + letters[j])
    return cands


class Namer:
    """Allocates and checks the names of one interface."""

    def __init__(self, interface, acf=None):
        """acf: the attribute configuration file of the interface (this file): its rsx_stem and rsx_prefix
        attributes pin names, rsx_serve lists the operations with a handler."""
        self.interface = interface
        self.acf = acf
        self.pinned_ops: Dict[str, str] = acf.stem_pins() if acf else {}
        self.pinned_structs: Dict[str, str] = acf.prefix_pins() if acf else {}
        self.served: Optional[set] = acf.served() if acf else None   # operations in the server's table (None = all generated)
        ops = [o for n, o in interface.operations.items() if not n.startswith('Opnum')]
        self.stems = self._allocate([o.name for o in ops])
        self._symbols: Dict[str, str] = {}
        self._files: Dict[str, str] = {}
        self._struct_prefix: Dict[str, str] = {}

    def has_code(self, operation_name: str) -> bool:
        """False for an operation the ACF marks nocode (no stubs at all)."""
        return self.acf.has_code(operation_name) if self.acf else True

    # -- operation stems -----------------------------------------------------
    def _allocate(self, names: Iterable[str]) -> Dict[str, str]:
        names = sorted(set(names))
        taken: Dict[str, str] = {}
        out: Dict[str, str] = {}
        for n in names:                                         # pins first, and checked
            if n in self.pinned_ops:
                stem = self.pinned_ops[n]
                if not (1 <= len(stem) <= 3) or not rad50_valid_symbol(stem):
                    raise ValueError(f"ACF: stem {stem} of {n} is not 1 to 3 RAD50 characters")
                if stem in taken:
                    raise ValueError(f"ACF: stem {stem} is pinned for both {taken[stem]} and {n}")
                taken[stem] = n
                out[n] = stem
        cands = {n: op_candidates(n) for n in names if n not in out}
        for rnd in range(max((len(c) for c in cands.values()), default=0)):
            want: Dict[str, List[str]] = {}
            for n, c in cands.items():
                if n not in out and rnd < len(c) and c[rnd] not in taken:
                    want.setdefault(c[rnd], []).append(n)
            for stem, who in want.items():
                if len(who) == 1:                               # uncontested in this round
                    out[who[0]] = stem
                    taken[stem] = who[0]
        for n in names:                                         # a numeric tail for what is left
            if n not in out:
                base = (cands[n][0] if cands[n] else n.upper())[:2]
                for i in range(100):
                    stem = f"{base}{i % 10}" if i < 10 else f"{base[:1]}{i:02d}"
                    if stem not in taken and rad50_valid_symbol(stem):
                        out[n] = stem
                        taken[stem] = n
                        break
                else:
                    raise ValueError(f"no stem is left for {n}")
        assert len(set(out.values())) == len(out)
        return out

    def stem(self, operation_name: str) -> str:
        return self.stems[operation_name]

    # -- structure prefixes (the field symbols SHI1NM ...) ---------------------
    @staticmethod
    def struct_candidates(struct_name: str) -> List[str]:
        """The 4-character prefixes of a structure, best first: SHARE_INFO_1 -> SHI1 (two letters of the first word,
        the initial of the second, the digits); SHARE_INFO_1_CONTAINER -> SHI1, then SHC1 (the initial of the last word)."""
        words = [w for w in struct_name.strip('_').upper().split('_') if w]
        digits = ''.join(w for w in words if w.isdigit())
        letters = [re.sub(r'[^A-Z0-9]', '', w) for w in words if not w.isdigit()] or ['XX']
        first, last = letters[0], letters[-1]
        second = letters[1] if len(letters) > 1 else letters[0][2:] or 'X'
        cands: List[str] = []

        def add(head: str, tail: str = digits):
            room = 4 - len(head)
            c = head + (tail[-room:] if room > 0 else '')
            c = c[:4].ljust(4, '0')
            if rad50_valid_symbol(c) and c not in cands:
                cands.append(c)

        add(first[:2] + second[:1])
        add(first[:2] + last[:1])
        add(first[:1] + second[:1] + last[:1])
        add(first[:3])
        add(first[:2] + second[:2])
        letters_all = ''.join(letters)
        for a in range(len(letters_all)):
            for b in range(a + 1, len(letters_all)):
                add(letters_all[a] + letters_all[b], digits[-2:])
        return cands

    def _allocate_structs(self):
        """All structure prefixes at once, as a set (order independent): pins first, then rounds like the stems."""
        names = sorted({st.name.strip('_').upper() for st in self.interface.structs.values()})
        taken: Dict[str, str] = {}
        out: Dict[str, str] = {}
        for n in names:
            if n in self.pinned_structs:
                pre = self.pinned_structs[n]
                if len(pre) != 4 or not rad50_valid_symbol(pre):
                    raise ValueError(f"ACF: prefix {pre} of {n} is not 4 RAD50 characters")
                if pre in taken:
                    raise ValueError(f"ACF: prefix {pre} is pinned for both {taken[pre]} and {n}")
                taken[pre] = n
                out[n] = pre
        cands = {n: self.struct_candidates(n) for n in names if n not in out}
        for rnd in range(max((len(c) for c in cands.values()), default=0)):
            want: Dict[str, List[str]] = {}
            for n, c in cands.items():
                if n not in out and rnd < len(c) and c[rnd] not in taken:
                    want.setdefault(c[rnd], []).append(n)
            for pre, who in want.items():
                if len(who) == 1:
                    out[who[0]] = pre
                    taken[pre] = who[0]
        for n in names:
            if n not in out:
                base = (cands[n][0] if cands[n] else 'XXXX')[:3]
                for ch in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
                    if base + ch not in taken:
                        out[n] = base + ch
                        taken[base + ch] = n
                        break
                else:
                    raise ValueError(f"no field-symbol prefix is left for {n}")
        self._struct_prefix = out

    def struct_prefix(self, struct_name: str) -> str:
        """The 4-character prefix of the field offset symbols of a structure: pinned in the ACF or allocated."""
        if not self._struct_prefix:
            self._allocate_structs()
        key = struct_name.strip('_').upper()
        try:
            return self._struct_prefix[key]
        except KeyError:
            raise ValueError(f"unknown structure {struct_name}")

    # -- the registry --------------------------------------------------------
    def symbol(self, name: str, owner: str) -> str:
        """Register a symbol that other modules can see; the same owner may declare it again (an include file)."""
        if not rad50_valid_symbol(name):
            raise ValueError(f"{name} ({owner}) is not a RAD50 symbol of at most {RAD50_SYMBOL_MAX} characters")
        have = self._symbols.get(name)
        if have is not None and have != owner:
            raise ValueError(f"symbol {name} is declared by both {have} and {owner}")
        self._symbols[name] = owner
        return name

    def filename(self, name: str, owner: str) -> str:
        if not rad50_valid_filename(name):
            raise ValueError(f"{name} ({owner}) is not a RAD50 file name (base <= 9, extension <= 3)")
        have = self._files.get(name)
        if have is not None and have != owner:
            raise ValueError(f"file {name} is produced by both {have} and {owner}")
        self._files[name] = owner
        return name


# ============================================================================
# The attribute configuration file, ACF (doc/idl2ndr.md 3)
# ============================================================================
#
# Attribute configuration file (ACF) of an IDL interface (doc/idl2ndr.md 3).
#
# The ACF is the companion of the IDL that holds what is local to one implementation and not on the wire: the names
# pinned for the generated code, which operations get stubs, which ones the server has a handler for.  The IDL stays
# the text the interface owner published.  The grammar is the MIDL one:
#
#     [attributes] interface name                  /* interface-wide attributes */
#     {
#         [attributes] Operation([attributes] param, ...);       /* matched by NAME, never by position */
#         typedef [attributes] TypeName;
#     }
#
# A name the IDL does not contain is an error, as is an attribute the generator does not honour.  Attributes:
#
#     code, nocode          interface or operation: generate / do not generate the stubs (an operation overrides the header)
#     explicit_handle       interface: how the stubs find the binding (always the RPC context in R0; documentation only)
#     rsx_stem(NSE)         operation: 1 to 3 RAD50 characters, the stem of every file and symbol of the operation
#     rsx_serve             operation: the application supplies the handler <stem>SH; the server table lists it
#     rsx_overlay(OPG)      operation: its stubs and handler are in the overlay segment OPG; the server table then holds
#                           CALL trampolines (<stem>SDT, SHT, SET) in the root, since an overlay is only loaded by a CALL.
#                           Without the attribute the generator emits no trampoline and no overlay knowledge at all.
#     rsx_prefix(SHI1)      typedef: 4 RAD50 characters, the prefix of the field offset symbols of the structure

ACF_KNOWN = {
    # attribute: (place it may stand, takes a value)
    'code': ('interface operation', False),
    'nocode': ('interface operation', False),
    'explicit_handle': ('interface', False),
    'rsx_stem': ('operation', True),
    'rsx_serve': ('operation', False),
    'rsx_overlay': ('operation', True),
    'rsx_prefix': ('typedef', True),
}
ACF_UNSUPPORTED = {          # MIDL attributes with a meaning here that the generator has no code for
    'auto_handle', 'implicit_handle', 'comm_status', 'fault_status', 'represent_as', 'allocate', 'enable_allocate',
    'heap', 'in_line', 'out_of_line', 'ignore', 'call_as', 'byte_count', 'notify', 'notify_flag', 'optimize',
    'strict_context_handle', 'context_handle_serialize', 'context_handle_noserialize', 'async', 'handle',
}


class ACFError(ValueError):
    pass


class ACF:
    def __init__(self, path: str = '<acf>'):
        self.path = path
        self.interface: str = ''
        self.header: Dict[str, Optional[str]] = {}
        self.ops: Dict[str, Dict[str, Optional[str]]] = {}
        self.params: Dict[str, Dict[str, Dict[str, Optional[str]]]] = {}    # op -> param -> attributes
        self.types: Dict[str, Dict[str, Optional[str]]] = {}

    # -- the queries the generator makes ---------------------------------------
    def stem_pins(self) -> Dict[str, str]:
        return {n: a['rsx_stem'].upper() for n, a in self.ops.items() if 'rsx_stem' in a}

    def prefix_pins(self) -> Dict[str, str]:
        return {n.upper(): a['rsx_prefix'].upper() for n, a in self.types.items() if 'rsx_prefix' in a}

    def overlays(self) -> Dict[str, str]:
        return {n: a['rsx_overlay'].upper() for n, a in self.ops.items() if 'rsx_overlay' in a}

    def served(self) -> Optional[set]:
        """The operations with a handler; None when the ACF names none (every generated operation is served)."""
        s = {n for n, a in self.ops.items() if 'rsx_serve' in a}
        return s or None

    def has_code(self, op: str) -> bool:
        a = self.ops.get(op, {})
        if 'code' in a:
            return True
        if 'nocode' in a:
            return False
        return 'nocode' not in self.header

    # -- reading ---------------------------------------------------------------
    @classmethod
    def read(cls, path: str) -> 'ACF':
        with open(path) as fh:
            return cls.parse(fh.read(), path)

    @classmethod
    def parse(cls, text: str, path: str = '<acf>') -> 'ACF':
        return _ACFParser(text, path).run()

    def check(self, interface) -> None:
        """Every name the ACF mentions must be in the IDL (a typo must not silently do nothing)."""
        if self.interface and self.interface != interface.name:
            raise ACFError(f"{self.path}: interface {self.interface} is not the IDL's interface {interface.name}")
        for name in self.ops:
            if name not in interface.operations:
                raise ACFError(f"{self.path}: operation {name} is not in interface {interface.name}")
        for op, params in self.params.items():
            have = {p.name for p in interface.operations[op].parameters}
            for p in params:
                if p not in have:
                    raise ACFError(f"{self.path}: {op} has no parameter {p}")
        known = {k.strip('_').upper() for k in interface.structs}
        for t in self.types:
            if t.strip('_').upper() not in known:
                raise ACFError(f"{self.path}: type {t} is not defined in interface {interface.name}")


_ACF_TOKEN = re.compile(r'\s+|/\*.*?\*/|//[^\n]*|([A-Za-z_][A-Za-z0-9_]*|[0-9]+|"[^"\n]*"|[\[\](){},;])', re.S)


class _ACFParser:
    def __init__(self, text: str, path: str):
        self.path = path
        self.toks: List[Tuple[str, int]] = []
        line = 1
        pos = 0
        while pos < len(text):
            m = _ACF_TOKEN.match(text, pos)
            if not m:
                raise ACFError(f"{path}:{line}: unexpected character {text[pos]!r}")
            if m.group(1):
                self.toks.append((m.group(1), line))
            line += text.count('\n', pos, m.end())
            pos = m.end()
        self.i = 0
        self.acf = ACF(path)

    # token helpers
    def fail(self, msg: str):
        line = self.toks[min(self.i, len(self.toks) - 1)][1] if self.toks else 1
        raise ACFError(f"{self.path}:{line}: {msg}")

    def peek(self) -> str:
        return self.toks[self.i][0] if self.i < len(self.toks) else ''

    def take(self, want: Optional[str] = None) -> str:
        if self.i >= len(self.toks):
            self.fail(f"unexpected end of file{f', expected {want}' if want else ''}")
        tok = self.toks[self.i][0]
        if want is not None and tok != want:
            self.fail(f"expected '{want}', found '{tok}'")
        self.i += 1
        return tok

    def ident(self) -> str:
        tok = self.take()
        if not re.match(r'[A-Za-z_]', tok):
            self.i -= 1
            self.fail(f"expected a name, found '{tok}'")
        return tok

    def attributes(self, place: str) -> Dict[str, Optional[str]]:
        """[a, b(value), ...] or nothing."""
        attrs: Dict[str, Optional[str]] = {}
        if self.peek() != '[':
            return attrs
        self.take('[')
        while True:
            name = self.ident()
            value = None
            if self.peek() == '(':
                self.take('(')
                value = self.take()
                self.take(')')
            if name in ACF_UNSUPPORTED:
                self.i -= 1
                self.fail(f"attribute {name} is not supported by the generator (an unsupported attribute is an error, "
                          f"not a no-op)")
            if name not in ACF_KNOWN:
                self.i -= 1
                self.fail(f"unknown attribute {name}")
            where, takes = ACF_KNOWN[name]
            if place not in where.split():
                self.fail(f"attribute {name} does not apply to a {place}")
            if takes != (value is not None):
                self.fail(f"attribute {name} {'needs a (value)' if takes else 'takes no value'}")
            if name in attrs:
                self.fail(f"attribute {name} given twice")
            attrs[name] = value
            if self.peek() == ',':
                self.take(',')
                continue
            self.take(']')
            return attrs

    def run(self) -> ACF:
        a = self.acf
        a.header = self.attributes('interface')
        if 'code' in a.header and 'nocode' in a.header:
            self.fail("code and nocode on the interface")
        self.take('interface')
        a.interface = self.ident()
        self.take('{')
        while self.peek() != '}':
            if self.peek() == 'include':
                self.fail("include is not supported by the generator")
            if self.peek() == 'typedef':
                self.take('typedef')
                attrs = self.attributes('typedef')
                name = self.ident()
                self.take(';')
                if name in a.types:
                    self.fail(f"typedef {name} given twice")
                a.types[name] = attrs
                continue
            attrs = self.attributes('operation')
            if 'code' in attrs and 'nocode' in attrs:
                self.fail("code and nocode on one operation")
            name = self.ident()
            if name in a.ops:
                self.fail(f"operation {name} given twice")
            a.ops[name] = attrs
            self.take('(')
            params: Dict[str, Dict[str, Optional[str]]] = {}
            while self.peek() != ')':
                pattrs = self.attributes('parameter')
                pname = self.ident()
                if pname in params:
                    self.fail(f"parameter {pname} given twice")
                params[pname] = pattrs
                if self.peek() == ',':
                    self.take(',')
                elif self.peek() != ')':
                    self.fail(f"expected ',' or ')', found '{self.peek()}'")
            self.take(')')
            self.take(';')
            if params:
                a.params[name] = params
        self.take('}')
        if self.i != len(self.toks):
            self.fail("text after the closing brace")
        return a



# Helper to emit formatted assembly lines with column rules:
# - label starts at column 1 (no leading spaces)
# - opcode starts at column 4
# - operands start at column 12
# - comments start at column 24 (preceded by '; ')
def emit_line(f, label: str, opcode: str, operands: str = "", comment: str = ""):
    if label:
        f.write(f"{label}\n")
    # opcode field starts at col4 (3 spaces)
    opcode_field = opcode or ""
    # pad opcode to 8 chars so operands begin at col12
    opcode_field = opcode_field.ljust(8)
    operands_field = operands or ""
    operands_field = operands_field.ljust(12)
    line = "   " + opcode_field + operands_field
    if comment:
        line += " ; " + comment
    f.write(line.rstrip() + "\n")

# Write .MCALL lines with wrapping at column 72
def write_mcall(f, macros: List[str]):
    if not macros:
        return
    prefix = "   .MCALL "
    line = prefix
    first = True
    for m in macros:
        add = (m + ("," if True else ""))
        if len(line) + len(add) > 72:
            f.write(line.rstrip(',') + "\n")
            line = prefix + add
        else:
            line += add
    f.write(line.rstrip(',') + "\n")

# ============================================================================
# Data Structures
# ============================================================================

class Direction(Enum):
    IN = 1
    OUT = 2
    INOUT = 3

class NDRType(Enum):
    BYTE = "NDR.B"
    WORD = "NDR.W"
    LONG = "NDR.L"
    UNISTR = "NDR.US"
    POINTER = "NDR.PT"
    STRUCT = "NDR.ST"
    ARRAY = "NDR.AR"
    UNION = "NDR.UN"
    SKIP = "NDR.SK"
    ALIGN = "NDR.AL"

@dataclass
class IDLType:
    """Represents a type in IDL"""
    name: str
    base_type: str = ""
    is_pointer: bool = False
    is_string: bool = False
    is_array: bool = False
    array_size: Optional[str] = None
    size_is: Optional[str] = None
    switch_type: Optional[str] = None
    
@dataclass
class IDLField:
    """Represents a structure field or parameter"""
    name: str
    type_info: IDLType
    attributes: List[str] = field(default_factory=list)
    pointer_default_applied: bool = False
    
@dataclass
class IDLStruct:
    """Represents a structure definition"""
    name: str
    fields: List[IDLField] = field(default_factory=list)
    
@dataclass
class IDLUnion:
    """Represents a union definition"""
    name: str
    switch_type: str
    cases: Dict[str, IDLField] = field(default_factory=dict)
    
@dataclass
class IDLOperation:
    """Represents an RPC operation"""
    name: str
    opnum: int
    return_type: str
    parameters: List[IDLField] = field(default_factory=list)
    
@dataclass
class IDLInterface:
    """Represents an RPC interface"""
    name: str
    uuid: str
    version: str
    types: Dict[str, IDLType] = field(default_factory=dict)
    structs: Dict[str, IDLStruct] = field(default_factory=dict)
    unions: Dict[str, IDLUnion] = field(default_factory=dict)
    operations: Dict[str, IDLOperation] = field(default_factory=dict)
    pointer_default: Optional[str] = None

# ============================================================================
# IDL Parser
# ============================================================================

class IDLParser:
    """Parse MS-RPC IDL files"""
    
    def __init__(self):
        self.interface = None
        # Track generated 6-char symbols to ensure uniqueness
        self._used_symbols = set()

    def _make_6sym(self, base: str, suffix: Optional[str] = None) -> str:
        """Create a 6-character RAD-50-safe symbol from base name.

        If suffix is provided it will be appended (right-truncated) to make
        a 6-character symbol. Ensures uniqueness by adding numeric tail if
        needed.
        """
        # Keep only A-Z and 0-9 from base
        clean = re.sub(r'[^A-Z0-9]', '', base.upper())
        suffix_clean = (re.sub(r'[^A-Z0-9]', '', (suffix or '')).upper()) if suffix else ''
        # Desired length
        if suffix_clean:
            base_len = 6 - len(suffix_clean)
            if base_len < 0:
                # suffix too long, truncate
                candidate = suffix_clean[:6]
            else:
                candidate = (clean[:base_len] + suffix_clean).ljust(6, '0')
        else:
            candidate = clean[:6].ljust(6, '0')

        # Ensure uniqueness by numeric tailing if necessary
        if candidate not in self._used_symbols:
            self._used_symbols.add(candidate)
            return candidate

        # Try numeric tails
        for i in range(1, 10000):
            tail = str(i)
            if len(tail) >= 6:
                continue
            base_len = 6 - len(tail)
            cand = (clean[:base_len] + tail)
            if len(cand) < 6:
                cand = cand.ljust(6, '0')
            if cand not in self._used_symbols:
                self._used_symbols.add(cand)
                return cand

        # Fallback: return first 6 chars (may collide)
        return candidate
        # Note: parser state is maintained elsewhere
        
    def parse_file(self, filename: str) -> IDLInterface:
        """Parse an IDL file"""
        with open(filename, 'r') as f:
            content = f.read()
        return self.parse_content(content)
    
    def parse_content(self, content: str) -> IDLInterface:
        """Parse IDL content"""
        # Remove C-style comments
        content = re.sub(r'/\*.*?\*/', '', content, flags=re.DOTALL)
        content = re.sub(r'//.*?$', '', content, flags=re.MULTILINE)
        
        # Extract interface definition
        interface_match = re.search(
            r'interface\s+(\w+)\s*\{(.*)\}',
            content,
            re.DOTALL
        )
        
        if not interface_match:
            raise ValueError("No interface definition found")
        
        interface_name = interface_match.group(1)
        interface_body = interface_match.group(2)
        
        # Extract UUID and version
        uuid_match = re.search(r'uuid\(([^)]+)\)', content)
        version_match = re.search(r'version\(([^)]+)\)', content)
        
        self.interface = IDLInterface(
            name=interface_name,
            uuid=uuid_match.group(1) if uuid_match else "",
            version=version_match.group(1) if version_match else "",
            pointer_default='ptr'
        )
        # Detect pointer_default directive at interface level (e.g., pointer_default(unique))
        pd_match = re.search(r'pointer_default\(([^)]+)\)', content)
        if pd_match:
            self.interface.pointer_default = pd_match.group(1).strip()
        
        # Parse typedefs
        self._parse_typedefs(interface_body)
        
        # Parse operations
        self._parse_operations(interface_body)
        
        return self.interface
    
    @staticmethod
    def _matching_brace(text: str, open_idx: int) -> int:
        """Index of the '}' that closes the '{' at open_idx (-1 when it is not there)."""
        depth = 0
        for k in range(open_idx, len(text)):
            if text[k] == '{':
                depth += 1
            elif text[k] == '}':
                depth -= 1
                if depth == 0:
                    return k
        return -1

    def _lift_inline_unions(self, body: str) -> str:
        """A union declared in the middle of a structure ([switch_is(Level)] union _U { ... } Field;)
        becomes the union _U (and U) of the interface and the field's type is its name."""
        while True:
            m = re.search(r'(?:\[[^\]]*\]\s*)?union\s+(\w+)\s*\{', body)
            if not m:
                return body
            open_idx = m.end() - 1
            close_idx = self._matching_brace(body, open_idx)
            if close_idx < 0:
                return body
            attrs = re.match(r'\[[^\]]*\]', m.group(0))
            union = IDLUnion(name=m.group(1), switch_type='DWORD')
            self._parse_union_cases(body[open_idx + 1:close_idx], union)
            for alias in (m.group(1), m.group(1).lstrip('_')):
                self.interface.unions[alias] = union
            attr_text = attrs.group(0) + ' ' if attrs else ''
            body = body[:m.start()] + attr_text + m.group(1) + body[close_idx + 1:]

    def _parse_typedefs(self, content: str):
        """Parse the struct and union typedefs.  The body of a typedef is found by balanced braces, so
        structures that hold a union declaration and unions of structures need no special case."""
        for stmt in self._top_level_statements(content):
            if not stmt.startswith('typedef'):
                continue
            m = re.match(r'typedef\s+(?P<attrs>\[[^\]]*\]\s*)?(?P<kind>struct|union)\s*(?P<name>\w+)?\s*\{', stmt)
            if not m:
                continue                              # typedef of a scalar, a pointer or a handle
            open_idx = m.end() - 1
            close_idx = self._matching_brace(stmt, open_idx)
            if close_idx < 0:
                continue
            body = stmt[open_idx + 1:close_idx]
            aliases = [a.strip().strip('*').strip() for a in stmt[close_idx + 1:].split(',')]
            aliases = [a for a in aliases if a]
            name = m.group('name') or (aliases[0] if aliases else '')
            if m.group('kind') == 'struct':
                struct = IDLStruct(name=name)
                self._parse_struct_fields(self._lift_inline_unions(body), struct)
                for alias in aliases:
                    self.interface.structs[alias] = struct
            else:
                sw = re.search(r'switch_type\(([^)]+)\)', m.group('attrs') or '')
                union = IDLUnion(name=name, switch_type=sw.group(1) if sw else 'DWORD')
                self._parse_union_cases(body, union)
                for alias in aliases:
                    self.interface.unions[alias] = union

    def _parse_struct_fields(self, body: str, struct: IDLStruct):
        """Parse structure fields"""
        # Match field declarations
        field_pattern = r'\[([^\]]+)\]?\s*(\w+(?:\s+\w+)*)\s+(\*?\s*\w+)\s*;'
        
        for line in body.split(';'):
            line = line.strip()
            if not line:
                continue
                
            # Extract attributes
            attrs = []
            attr_match = re.search(r'\[([^\]]+)\]', line)
            if attr_match:
                attrs = [a.strip() for a in attr_match.group(1).split(',')]
                line = re.sub(r'\[([^\]]+)\]', '', line).strip()
            
            # Parse type and name
            parts = line.split()
            if len(parts) >= 2:
                type_parts = parts[:-1]
                field_name = parts[-1].strip('*')
                
                is_pointer = '*' in line
                type_name = ' '.join(type_parts)
                
                type_info = IDLType(
                    name=type_name,
                    is_pointer=is_pointer,
                    is_string='string' in attrs,
                    size_is=next((a.split('(')[1].rstrip(')') for a in attrs if 'size_is' in a), None)
                )
                
                field = IDLField(
                    name=field_name,
                    type_info=type_info,
                    attributes=attrs
                )
                struct.fields.append(field)
    
    def _parse_union_cases(self, body: str, union: IDLUnion):
        """Parse union cases"""
        case_pattern = r'\[case\(([^)]+)\)\]\s*([^;]+);'
        for match in re.finditer(case_pattern, body):
            case_value = match.group(1).strip()
            case_type = match.group(2).strip()
            
            # Parse the type
            parts = case_type.split()
            if len(parts) >= 2:
                type_name = ' '.join(parts[:-1])
                field_name = parts[-1].strip('*')
                
                type_info = IDLType(
                    name=type_name,
                    is_pointer='*' in case_type
                )
                
                field = IDLField(
                    name=field_name,
                    type_info=type_info
                )
                
                union.cases[case_value] = field
    
    @staticmethod
    def _top_level_statements(content: str):
        """Split an interface body into its top-level statements: text up to a ';'
        that is not inside (), [] or {} (typedefs with bodies, attribute lists with
        arguments such as switch_is(Level) and parameter lists stay in one piece)."""
        depth = 0
        cur = []
        for ch in content:
            if ch in '([{':
                depth += 1
            elif ch in ')]}':
                depth -= 1
            if ch == ';' and depth == 0:
                stmt = ''.join(cur).strip()
                if stmt:
                    yield stmt
                cur = []
            else:
                cur.append(ch)
        stmt = ''.join(cur).strip()
        if stmt:
            yield stmt

    def _parse_operations(self, content: str):
        """Parse RPC operations.

        An operation is a top-level statement ``[attrs] type Name ( params )``.  The
        operation number is explicit with ``[procnum(n)]`` (or the historical
        ``OP=n``); without it the number is the position of the operation in the
        interface, counted from 0 (the published Microsoft IDLs, MS-SRVS among them,
        give no numbers: Opnum0NotUsedOnWire, ... keep the places of the unused
        ones).  The scan is by balanced brackets, not by a pattern over the text, so
        attributes with arguments (``[in, switch_is(Level)]``) are part of a
        parameter and every operation is counted."""
        op_pattern = re.compile(r'^(?:OP\s*=\s*(\d+)\s+)?'
                                r'(?:\[(?P<attrs>(?:[^\[\]]|\[[^\]]*\])*)\]\s*)?'
                                r'(\w+)\s+(\w+)\s*\((.*)\)\s*$', re.DOTALL)
        opnum = 0
        for stmt in self._top_level_statements(content):
            if stmt.startswith('typedef'):
                continue
            match = op_pattern.match(stmt)
            if not match:
                continue
            explicit_opnum = match.group(1)
            if match.group('attrs'):
                pm = re.search(r'procnum\(\s*(\d+)\s*\)', match.group('attrs'))
                if pm:
                    explicit_opnum = pm.group(1)
            if explicit_opnum:
                opnum = int(explicit_opnum)
            return_type, op_name, params_str = match.group(3), match.group(4), match.group(5)
            operation = IDLOperation(name=op_name, opnum=opnum, return_type=return_type)
            self._parse_parameters(params_str, operation)
            self.interface.operations[op_name] = operation
            opnum += 1

    def _parse_parameters(self, params_str: str, operation: IDLOperation):
        """Parse operation parameters"""
        # Split by comma, but respect brackets
        params = []
        current = ""
        bracket_depth = 0
        
        for char in params_str:
            if char == '[':
                bracket_depth += 1
            elif char == ']':
                bracket_depth -= 1
            elif char == ',' and bracket_depth == 0:
                params.append(current.strip())
                current = ""
                continue
            current += char
        
        if current.strip():
            params.append(current.strip())
        
        for param in params:
            # Extract attributes
            attrs = []
            attr_match = re.search(r'\[([^\]]+)\]', param)
            if attr_match:
                attrs = [a.strip() for a in attr_match.group(1).split(',')]
                param = re.sub(r'\[([^\]]+)\]', '', param).strip()
            
            # Parse type and name
            parts = param.split()
            if len(parts) >= 2:
                type_parts = parts[:-1]
                param_name = parts[-1].strip('*')
                
                is_pointer = '*' in param
                type_name = ' '.join(type_parts)
                if not is_pointer and type_name.startswith('LP') and self.interface and type_name[2:] in self.interface.structs:
                    is_pointer = True
                
                type_info = IDLType(
                    name=type_name,
                    is_pointer=is_pointer,
                    is_string=('string' in attrs) or (type_name == 'wchar_t'),
                    size_is=next((a.split('(')[1].rstrip(')') for a in attrs if 'size_is' in a), None)
                )
                
                field = IDLField(
                    name=param_name,
                    type_info=type_info,
                    attributes=attrs
                )

                # Apply interface-level pointer_default if this is a pointer and
                # no explicit [unique] or [ptr] attribute was provided.
                if is_pointer and not any(a in attrs for a in ('unique', 'ptr')):
                    if self.interface and getattr(self.interface, 'pointer_default', None):
                        field.attributes.append(self.interface.pointer_default)
                        field.pointer_default_applied = True
                    else:
                        # No pointer_default defined: warn and apply 'ptr' conservative default
                        print(f"WARNING: No pointer_default defined; applying 'ptr' to parameter {param_name}")
                        field.attributes.append('ptr')
                        field.pointer_default_applied = True

                operation.parameters.append(field)

# ============================================================================
# NDR Table Generator
# ============================================================================

VERSION = "2.0"


class NDRTableGenerator:
    """Generate MACRO-11 NDR parser tables from IDL"""
    
    def __init__(self, interface: IDLInterface, namer: Optional[Namer] = None):
        self.interface = interface
        self.namer = namer or Namer(interface)
        self.stem = ''                # the allocated stem of the operation being generated (_use_op)
        self.op_data_sym = {}         # operation -> the response-area symbol of its data pointer (<stem>RDA)
        self.type_map = {
            'BYTE': 'NDR.B',
            'WORD': 'NDR.W',
            'DWORD': 'NDR.L',
            'LONG': 'NDR.L',
            'unsigned long': 'NDR.L',
            'wchar_t': 'NDR.W',
        }
        # Track generated 6-char symbols to ensure uniqueness within this generator
        self._used_symbols = set()
        self._lbl_counter = 1
        self.stub_prefix = ''         # <stem>S: the symbols of the modules (NSESQ ...), set by _use_op
        self.include_name = ''        # <stem>: nse.inc, set by _use_op
        # Request stub stack layout (bytes)
        self._req_tbl_bytes = 100
        self._req_scratch_words = 4
        self._req_scratch_base = self._req_tbl_bytes
        self._req_counter_off = self._req_tbl_bytes + (self._req_scratch_words * 2)
        self._req_alloc_bytes = self._req_counter_off + 2
        self._req_buf_off = self._req_alloc_bytes
        self._req_param_off = self._req_alloc_bytes + 2
        self._req_ctx_off = self._req_alloc_bytes + 4

    def _next_local_label(self) -> str:
        """Generate a numeric MACRO-11 local label.

        Each routine starts a fresh LSB block.  Labels start at 10$ and step
        by 10; 90$-99$ are reserved for the return paths and 64$-127$ belong
        to MACRO-11's own macro-expansion labels, so after 60$ the sequence
        continues at 130$ (MACRO-11 Programming Rules, 2.6).
        """
        n = self._lbl_counter
        self._lbl_counter += 1
        value = n * 10 if n <= 6 else 130 + (n - 7) * 10
        return f"{value}$"

    def _use_op(self, operation: IDLOperation):
        """Select the operation: every name is derived from its allocated stem (doc/idl2ndr.md 5, 6)."""
        self.stem = self.namer.stem(operation.name)
        self.stub_prefix = self.stem + 'S'
        self.include_name = self.stem.lower()

    def _traceability(self, f, operation: IDLOperation, role: str):
        """Source traceability (doc/idl2ndr.md 6): the target names lose the meaning of the source."""
        f.write(f"; IDL interface: {self.interface.name}\n")
        f.write(f"; IDL operation: {operation.name} (opnum {operation.opnum})\n")
        f.write(f"; Generated role: {role}\n")
        f.write(f"; Allocated stem: {self.stem}\n")

    def _begin_routine(self, f):
        """Start an independent local-symbol block for one routine."""
        self._lbl_counter = 1
        f.write("\t.ENABL\tLSB\n")

    def _stub_symbol(self, suffix: str) -> str:
        """Return the stable standalone public entry-point name."""
        return f"{self.stub_prefix[:5]}{suffix}"

    def _resolve_struct_name(self, type_name: str) -> Optional[str]:
        """Resolve a type name to a struct name if known (handles LP* typedefs)."""
        clean = type_name.replace('*', '').strip()
        if clean.startswith('LP') and clean[2:] in self.interface.structs:
            return clean[2:]
        if clean in self.interface.structs:
            return clean
        return None

    def _suffix_for_field(self, field_name: str) -> str:
        """Generate a short suffix for output symbols (6-char unique names)."""
        key = re.sub(r'[^A-Z0-9]', '', field_name.upper())
        mapping = {
            'LEVEL': 'LV',
            'ENTRIESREAD': 'EN',
            'TOTALENTRIES': 'TO',
            'RESUMEHANDLE': 'RE',
            'STATUS': 'ST',
            'RETURNSTATUS': 'ST',
            'RETURNCODE': 'ST',
            'RETURNVALUE': 'ST',
            'NETNAME': 'NM',
            'NAME': 'NM',
            'REMARK': 'RM',
            'TYPE': 'TY',
            'PERMISSIONS': 'PM',
            'MAXUSES': 'MX',
            'CURRENTUSES': 'CU',
            'PATH': 'PT',
            'PASSWD': 'PW',
            'PASSWORD': 'PW',
            'DATA': 'DA',
            'DATAPTR': 'DA',
            'DATAPOINTER': 'DA',
            'SIZE': 'SZ',
            'SIZ': 'SZ',
            'FLAGS': 'FL',
        }
        if key in mapping:
            return mapping[key]
        for k, v in mapping.items():
            if key.endswith(k):
                return v
        return key[:2] if len(key) >= 2 else key

    def _struct_elem_size(self, struct_name: str) -> Optional[int]:
        """Compute element size in bytes for array of structs (DWORD-based)."""
        struct = self.interface.structs.get(struct_name)
        if not struct:
            return None
        size = 0
        for field in struct.fields:
            type_name = field.type_info.name
            is_ptr_name = (
                type_name.startswith('LP') and type_name[2:] in self.interface.structs
            ) or (
                type_name.startswith('P') and type_name[1:] in self.interface.structs
            )
            if field.type_info.is_pointer or is_ptr_name:
                size += 2		# native pointer: one PDP-11 word
            elif type_name in ('DWORD', 'unsigned long', 'NET_API_STATUS'):
                size += 4
            else:
                return None
        return size if size > 0 else None

    def _fmt_dec(self, value: int) -> str:
        """Format decimal constant for MACRO-11 (trailing dot)."""
        return f"{value}."

    def _emit_copy_dword(self, f, base_reg: str, offset: int):
        """Emit code to copy a DWORD from base_reg+offset into output buffer."""
        emit_line(f, "", "MOV", f"{offset}.({base_reg}),R2")
        emit_line(f, "", "MOV", "R2,(R5)+")
        emit_line(f, "", "MOV", f"{offset + 2}.({base_reg}),R2")
        emit_line(f, "", "MOV", "R2,(R5)+")

    def _emit_zero_ptr(self, f):
        """Emit code to store a NULL NDR pointer (2 words)."""
        emit_line(f, "", "CLR", "(R5)+")
        emit_line(f, "", "CLR", "(R5)+")

    def _emit_far_branch(self, f, cond: str, target: str):
        """Emit a far-safe conditional branch using branch-over-jmp."""
        invert = {
            "BEQ": "BNE",
            "BNE": "BEQ",
            "BHI": "BLOS",
            "BLOS": "BHI",
            "BHIS": "BLO",
            "BLO": "BHIS",
            "BGT": "BLE",
            "BLE": "BGT",
            "BGE": "BLT",
            "BLT": "BGE",
        }
        inv = invert.get(cond)
        if not inv:
            emit_line(f, "", cond, target)
            return
        skip = self._next_local_label()
        emit_line(f, "", inv, skip)
        emit_line(f, "", "JMP", target)
        emit_line(f, f"{skip}:", "", "", "")

    def _emit_req_align4(self, f, scratch: str = "R2"):
        """Emit 4-byte alignment relative to stub start (R3)."""
        lbl = self._next_local_label()
        emit_line(f, "", "MOV", f"R5,{scratch}", "Align to 4-byte boundary")
        emit_line(f, "", "SUB", f"R3,{scratch}", "Offset from stub start")
        emit_line(f, "", "BIT", f"#2,{scratch}", "")
        emit_line(f, "", "BEQ", lbl)
        emit_line(f, "", "ADD", "#2,R5", "Pad to 4-byte boundary")
        emit_line(f, f"{lbl}:", "", "", "")

    def _req_sp(self, offset: int) -> str:
        """Format a request-stub stack slot reference."""
        return f"{self._fmt_dec(offset)}(SP)"

    def _req_scratch(self, idx: int) -> str:
        """Address of a request-stub scratch slot (word index)."""
        return self._req_sp(self._req_scratch_base + (idx * 2))

    def _emit_request_pointer(self, f, base_reg: str, field_offset: int, type_info: IDLType):
        """Emit request marshaling for a pointer field inside a struct."""
        type_name = type_info.name
        struct_name = self._resolve_struct_name(type_name)
        end_lbl = self._next_local_label()
        null_lbl = self._next_local_label()

        emit_line(f, "", "MOV", f"{field_offset}.({base_reg}),R0")
        emit_line(f, "", "TST", "R0")
        self._emit_far_branch(f, "BEQ", null_lbl)

        # Allocate referent ID
        emit_line(f, "", "MOV", f"{self._req_sp(self._req_counter_off)},R2", "Get referent counter")
        emit_line(f, "", "INC", f"{self._req_sp(self._req_counter_off)}", "Increment counter")
        emit_line(f, "", "ASL", "R2", "Counter * 4 for referent ID")
        emit_line(f, "", "ASL", "R2")
        emit_line(f, "", "MOV", "R2,(R5)+", "Referent ID (low)")
        emit_line(f, "", "MOV", "#2,(R5)+", "Referent ID (high) base=0x0002")

        if struct_name:
            emit_line(f, "", "CLR", "(R4)+", "No deferred data (inline marshal)")
            emit_line(f, "", "CLR", "(R4)+", "No marshal index")
            self._write_request_struct_fields(f, struct_name, "R0", 0)
        elif type_info.is_string:
            emit_line(f, "", "CLR", "(R4)+", "No deferred data (inline marshal)")
            emit_line(f, "", "CLR", "(R4)+", "No marshal index")
            self._emit_req_align4(f)
            emit_line(f, "", "MOV", "R5,R2", "Header start")
            emit_line(f, "", "ADD", "#12.,R5", "Reserve NDR string header")
            emit_line(f, "", "MOV", "R2," + self._req_scratch(0), "Save header ptr")
            emit_line(f, "", "MOV", "R5,R1", "Buffer to R1")
            emit_line(f, "", "CLR", "R2", "Flags")
            emit_line(f, "", "CALL", "ATOU", "ASCII to Unicode")
            emit_line(f, "", "MOV", self._req_scratch(0) + ",R2", "Restore header ptr")
            emit_line(f, "", "MOV", "R0,R1", "Char count")
            emit_line(f, "", "INC", "R1", "Include null")
            emit_line(f, "", "MOV", "R1,(R2)+", "Max count low")
            emit_line(f, "", "CLR", "(R2)+", "Max count high")
            emit_line(f, "", "CLR", "(R2)+", "Offset low")
            emit_line(f, "", "CLR", "(R2)+", "Offset high")
            emit_line(f, "", "MOV", "R1,(R2)+", "Actual count low")
            emit_line(f, "", "CLR", "(R2)+", "Actual count high")
            emit_line(f, "", "ASL", "R1", "Bytes = chars*2")
            emit_line(f, "", "ADD", "R1,R5", "Advance buffer ptr")
            self._emit_req_align4(f)
        else:
            emit_line(f, "", "CLR", "(R4)+", "No deferred data (inline marshal)")
            emit_line(f, "", "CLR", "(R4)+", "No marshal index")

        emit_line(f, "", "JMP", end_lbl)
        emit_line(f, f"{null_lbl}:", "", "", "")
        self._emit_zero_ptr(f)
        emit_line(f, f"{end_lbl}:", "", "", "")

        # base_reg remains intact

    def _find_switch_field(self, union_field: IDLField) -> Optional[str]:
        """Extract switch_is field name from attributes."""
        for attr in union_field.attributes:
            if attr.startswith('switch_is'):
                m = re.search(r'switch_is\(([^)]+)\)', attr)
                if m:
                    return m.group(1).strip()
        return None

    def _union_case_size(self, union: IDLUnion) -> int:
        """Compute max case size in bytes for union cases."""
        sizes: List[int] = []
        for case_field in union.cases.values():
            if case_field.type_info.is_pointer or case_field.type_info.name.endswith('*'):
                sizes.append(2)		# native pointer: one PDP-11 word
                continue
            case_name = self._resolve_struct_name(case_field.type_info.name)
            if case_name:
                sz = self._struct_elem_size(case_name)
                if sz:
                    sizes.append(sz)
        return max(sizes) if sizes else 0

    def _write_request_struct_fields(self, f, struct_name: str, base_reg: str, base_offset: int = 0) -> int:
        """Emit request marshaling for a struct's fields. Returns size in bytes."""
        struct = self.interface.structs.get(struct_name)
        if not struct:
            return 0

        offset = 0
        for field in struct.fields:
            type_name = field.type_info.name
            field_offset = base_offset + offset

            if field.type_info.is_pointer or field.type_info.is_string or type_name.startswith('LP'):
                self._emit_request_pointer(f, base_reg, field_offset, field.type_info)
                offset += 2		# native pointer: one PDP-11 word
                continue

            if type_name in ('DWORD', 'unsigned long', 'NET_API_STATUS'):
                self._emit_copy_dword(f, base_reg, field_offset)
                offset += 4
                continue

            if type_name in self.interface.unions:
                union = self.interface.unions.get(type_name)
                if not union:
                    continue

                switch_name = self._find_switch_field(field)
                switch_offset = 0
                if switch_name:
                    # compute offset of switch field within struct
                    tmp_offset = 0
                    for sf in struct.fields:
                        if sf.name == switch_name:
                            switch_offset = tmp_offset
                            break
                        tmp_offset += self._calculate_field_size(sf)

                # Emit union discriminant before arm (matches on-wire encoding)
                self._emit_copy_dword(f, base_reg, base_offset + switch_offset)

                # emit switch on low word of discriminator
                emit_line(f, "", "MOV", f"{base_offset + switch_offset}.({base_reg}),R2")
                lbl_done = self._next_local_label()
                case_labels = []
                for case_val in union.cases.keys():
                    try:
                        case_num = int(case_val, 0)
                    except ValueError:
                        continue
                    lbl_case = self._next_local_label()
                    case_labels.append((case_val, lbl_case))
                    emit_line(f, "", "CMP", f"R2,#{self._fmt_dec(case_num)}")
                    self._emit_far_branch(f, "BEQ", lbl_case)
                lbl_default = self._next_local_label()
                emit_line(f, "", "JMP", lbl_default)

                # per-case marshaling
                for case_val, lbl_case in case_labels:
                    emit_line(f, f"{lbl_case}:", "", "", f"Union case {case_val}")
                    case_field = union.cases.get(case_val)
                    if case_field:
                        if case_field.type_info.is_pointer or case_field.type_info.name.endswith('*'):
                            # Union arm is a pointer: marshal pointer value from struct
                            self._emit_request_pointer(f, base_reg, field_offset, case_field.type_info)
                        else:
                            case_name = self._resolve_struct_name(case_field.type_info.name)
                            if case_name:
                                self._write_request_struct_fields(f, case_name, base_reg, field_offset)
                            elif case_field.type_info.name in ('DWORD', 'unsigned long', 'NET_API_STATUS'):
                                self._emit_copy_dword(f, base_reg, field_offset)
                            else:
                                # Fallback: zero pointer-sized slot
                                self._emit_zero_ptr(f)
                    emit_line(f, "", "JMP", lbl_done)

                # default: zero out max case size
                emit_line(f, f"{lbl_default}:", "", "", "Union default")
                # wire size of an arm: a 4-byte referent (the native slot is a word)
                max_sz = max(4, self._union_case_size(union))
                for _ in range(max_sz // 2):
                    emit_line(f, "", "CLR", "(R5)+")
                emit_line(f, f"{lbl_done}:", "", "", "")

                offset += self._union_case_size(union)
                continue

            if type_name in self.interface.structs:
                # Inline nested struct: marshal its fields
                nested_sz = self._write_request_struct_fields(f, type_name, base_reg, field_offset)
                offset += nested_sz
                continue

            # Default: treat as word
            emit_line(f, "", "MOV", f"{field_offset}.({base_reg}),R2")
            emit_line(f, "", "MOV", "R2,(R5)+")
            offset += 2

        return offset

    def _find_enum_container_info(self, enum_struct: IDLStruct) -> Tuple[Optional[str], Optional[int]]:
        """Find EntriesRead field name and max element size from an enum struct."""
        level_field = next((f for f in enum_struct.fields if f.name.lower() == 'level'), None)
        union_field = next(
            (
                f for f in enum_struct.fields
                if any(a.startswith('switch_is') for a in f.attributes)
                and f.type_info.name in self.interface.unions
            ),
            None
        )
        if not level_field or not union_field:
            return None, None

        union = self.interface.unions.get(union_field.type_info.name)
        if not union:
            return None, None

        entries_name = None
        elem_sizes: List[int] = []
        for case_field in union.cases.values():
            cont_name = self._resolve_struct_name(case_field.type_info.name)
            if not cont_name:
                continue
            cont_struct = self.interface.structs.get(cont_name)
            if not cont_struct:
                continue
            entries_field = next((f for f in cont_struct.fields if f.name.lower() == 'entriesread'), None)
            buffer_field = next(
                (f for f in cont_struct.fields if f.type_info.size_is and f.type_info.size_is == (entries_field.name if entries_field else "")),
                None
            )
            if entries_field and buffer_field:
                entries_name = entries_field.name
                buf_struct_name = self._resolve_struct_name(buffer_field.type_info.name)
                if buf_struct_name:
                    sz = self._struct_elem_size(buf_struct_name)
                    if sz:
                        elem_sizes.append(sz)

        elem_size = max(elem_sizes) if elem_sizes else None
        return entries_name, elem_size

    def _get_union_dispatch_cases(self, enum_struct: IDLStruct) -> Tuple[Optional[str], List[Tuple[int, str]]]:
        """Build (case_val, struct_table) dispatch cases for a union container."""
        union_field = next(
            (
                f for f in enum_struct.fields
                if any(a.startswith('switch_is') for a in f.attributes)
                and f.type_info.name in self.interface.unions
            ),
            None
        )
        if not union_field:
            return None, []

        union_name = union_field.type_info.name
        union = self.interface.unions.get(union_name)
        if not union:
            return None, []

        cases: List[Tuple[int, str]] = []
        for case_val, case_field in union.cases.items():
            try:
                case_num = int(case_val, 0)
            except ValueError:
                continue

            cont_name = self._resolve_struct_name(case_field.type_info.name)
            if not cont_name:
                continue
            cont_struct = self.interface.structs.get(cont_name)
            if not cont_struct:
                continue

            entries_field = next((f for f in cont_struct.fields if f.name.lower() == 'entriesread'), None)
            if not entries_field:
                continue

            buffer_field = next(
                (f for f in cont_struct.fields if f.type_info.size_is and f.type_info.size_is == entries_field.name),
                None
            )
            if not buffer_field:
                continue

            buf_struct_name = self._resolve_struct_name(buffer_field.type_info.name)
            if not buf_struct_name:
                continue

            cases.append((case_num, self._struct_table_name(buf_struct_name)))

        return union_name, cases

    def _get_hybrid_spec(self, operation: IDLOperation) -> Optional[Dict]:
        """Derive hybrid output spec from IDL (no operation-specific rules)."""
        info_param = None
        enum_struct = None

        for param in operation.parameters:
            if 'out' in param.attributes or 'in,out' in param.attributes:
                base_name = self._resolve_struct_name(param.type_info.name)
                if base_name and (param.type_info.is_pointer or param.type_info.name.startswith('LP')):
                    struct = self.interface.structs.get(base_name)
                    if not struct:
                        continue
                    entries_name, elem_size = self._find_enum_container_info(struct)
                    level_field = next((f for f in struct.fields if f.name.lower() == 'level'), None)
                    if level_field and entries_name and elem_size:
                        info_param = param
                        enum_struct = struct
                        break

        if not info_param or not enum_struct:
            return None

        entries_name, elem_size = self._find_enum_container_info(enum_struct)
        if not entries_name or not elem_size:
            return None

        union_name, dispatch_cases = self._get_union_dispatch_cases(enum_struct)
        if not dispatch_cases or not union_name:
            return None

        # Determine if the union container array is conformant-only
        array_conformant_only = True
        for case_field in self.interface.unions.get(union_name).cases.values():
            cont_name = self._resolve_struct_name(case_field.type_info.name)
            if not cont_name:
                continue
            cont_struct = self.interface.structs.get(cont_name)
            if not cont_struct:
                continue
            entries_field = next((f for f in cont_struct.fields if f.name.lower() == 'entriesread'), None)
            buffer_field = next(
                (f for f in cont_struct.fields if f.type_info.size_is and f.type_info.size_is == (entries_field.name if entries_field else "")),
                None
            )
            if buffer_field and not self._is_conformant_only_array(buffer_field):
                array_conformant_only = False
                break

        prefix = self.namer.stem(operation.name) + 'R'          # response area: NSER + LV ...
        used_symbols: set = set()

        # Every IDL DWORD is a full 32-bit slot in the native output area
        # (low word first); the data area pointer is one word.
        fields: List[Tuple[str, str, Optional[str], int]] = []
        fields.append((self._suffix_for_field('Level'), 'Level (DWORD)', 'Level', 4))
        fields.append((self._suffix_for_field(entries_name), 'EntriesRead (DWORD)', entries_name, 4))

        for param in operation.parameters:
            if param is info_param:
                continue
            if 'out' in param.attributes or 'in,out' in param.attributes:
                suffix = self._suffix_for_field(param.name)
                is_dw = 'DWORD' in param.type_info.name.upper()
                desc = f"{param.name} {'DWORD' if is_dw else param.type_info.name} value"
                fields.append((suffix, desc, param.name, 4 if is_dw else 2))

        symbols = []
        entries_sym = None
        field_map: Dict[str, str] = {}
        offset = 0
        for idx, (suffix, desc, field_name, fsize) in enumerate(fields):
            sym = self._make_output_symbol(prefix, suffix, used_symbols)
            symbols.append((sym, offset, desc, fsize))
            if field_name:
                field_map[field_name] = sym
            if idx == 1:
                entries_sym = sym
            offset += fsize

        status_sym = self._make_output_symbol(prefix, 'ST', used_symbols)
        data_sym = self._make_output_symbol(prefix, 'DA', used_symbols)
        size_sym = self._make_output_symbol(prefix, 'SZ', used_symbols)

        if not entries_sym:
            return None

        return {
            'prefix': prefix,
            'symbols': symbols,
            'entries_sym': entries_sym,
            'field_map': field_map,
            'status_sym': status_sym,
            'data_sym': data_sym,
            'size_sym': size_sym,
            'elem_size': elem_size,
            'enum_struct': enum_struct,
            'dispatch_cases': dispatch_cases,
            'union_name': union_name,
            'array_conformant_only': array_conformant_only,
        }

    def _is_conformant_only_array(self, field: IDLField) -> bool:
        """Return True if the array is conformant-only (size_is only)."""
        varying_attrs = ('length_is', 'max_is', 'min_is', 'first_is', 'last_is', 'offset_is')
        for attr in field.attributes:
            if any(attr.startswith(prefix) for prefix in varying_attrs):
                return False
        return True

    def _dispatch_table_name(self, union_name: str) -> str:
        """Generate a 6-char dispatch table name for a union."""
        base = self._struct_table_name(union_name)
        if base.endswith('TB'):
            base = base[:-2]
        name = f"{base}DTB"
        return name[:6]

    def _make_6sym(self, base: str, suffix: Optional[str] = None) -> str:
        """Create a 6-character RAD-50-safe symbol from base name.

        If suffix is provided it will be appended (right-truncated) to make
        a 6-character symbol. Ensures uniqueness by adding numeric tail if
        needed.
        """
        clean = re.sub(r'[^A-Z0-9]', '', base.upper())
        suffix_clean = (re.sub(r'[^A-Z0-9]', '', (suffix or '')).upper()) if suffix else ''
        if suffix_clean:
            base_len = 6 - len(suffix_clean)
            if base_len < 0:
                candidate = suffix_clean[:6]
            else:
                candidate = (clean[:base_len] + suffix_clean).ljust(6, '0')
        else:
            candidate = clean[:6].ljust(6, '0')

        if candidate not in self._used_symbols:
            self._used_symbols.add(candidate)
            return candidate

        for i in range(1, 10000):
            tail = str(i)
            if len(tail) >= 6:
                continue
            base_len = 6 - len(tail)
            cand = (clean[:base_len] + tail)
            if len(cand) < 6:
                cand = cand.ljust(6, '0')
            if cand not in self._used_symbols:
                self._used_symbols.add(cand)
                return cand

        return candidate
        
    def generate_response_table(self, operation_name: str, output_file: str):
        """Generate parser table for an operation's response"""
        
        if operation_name not in self.interface.operations:
            raise ValueError(f"Operation {operation_name} not found")
        
        operation = self.interface.operations[operation_name]
        
        with open(output_file, 'w') as f:
            self._write_header(f, operation)
            self._write_response_stub(f, operation)
            self._write_response_table(f, operation)
            self._write_request_stub(f, operation)
            self._write_helper_tables(f, operation)
            
            # Add marshal helpers for request stub
            self._write_marshal_helpers(f, operation)

    def _write_file_header(self, f, operation: IDLOperation, output_file: str):
        """Write comprehensive file header"""
        # Build authoritative header here to avoid duplicated includes
        title = f"{self.stem}C - {operation.name} Standalone Stubs"
        f.write(f"\t.TITLE\t{title}\n")
        # Add .IDENT with interface version in /V<major>.<minor>/ format
        ver_parts = (self.interface.version or '0.0').split('.')
        ver_major = ver_parts[0] if len(ver_parts) > 0 else '0'
        ver_minor = ver_parts[1] if len(ver_parts) > 1 else '0'
        f.write(f"\t.IDENT\t/V{ver_major}.{ver_minor}/\n")
        f.write(f";\n")
        f.write(f"; Generated by idl2ndr.py version {VERSION}\n")
        self._traceability(f, operation, "client request encoder (SQ), client response decoder (SR)")
        f.write(f"; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f";\n")
        # Standard includes: only .INC files are included; macro libraries declared with .LIBRARY
        f.write(f"\t.INCLUDE\t/NDRLIB.INC/\n")
        f.write(f"\t.INCLUDE\t/RPCLIB.INC/\n")
        # Macro libraries
        f.write(f"\t.LIBRARY\t/LB:[1,1]BQTMAC/\n")
        f.write(f"\t.LIBRARY\t/RPCMAC/\n")
        # (Error codes are defined in src/rpc/ndrlib.inc)
        # .MCALL for macros used by generated stubs (wrapped to 72 cols)
        mcalls = [
            "PUSH","POP","RETURN",
            # NDR table macros
            "NDRTBL","NDREND","NDRSKP","NDRPAD","NDRALG","NDRBYT","NDRWRD","NDRCMT","NDRFLD",
            "NDRLNG","NDRSTR","NDRUCS","NDRLOP","NDRARR","NDRUNN","NDRDUN","NDRDEN","NDRRFL","NDRSKZ",
            # RPC helper macros
            "RPCSKP","RPCLVL","RPCREF","RPCCNT","RPCPTR","RPCMAX","RPCOFF","RPCACT","RPCARR",
            # Debug macros
            ".MSG"
        ]
        write_mcall(f, mcalls)

        # Include the parameter block .INC (lowercase filename) so stubs can use offsets
        mangled = self.stem
        f.write(f"\t.INCLUDE /{self.include_name}.inc/\n")
        f.write("\n")
        f.write(f"; Common stub constants\n")
        f.write(f"RPCSKL = 24.\n")
        f.write("\n")

    def _make_output_symbol(self, base: str, field_name: str, used_symbols: set) -> str:
        """Generate a unique 6-character symbol for output structure fields."""
        clean_base = base.upper()
        max_suffix_len = max(1, 6 - len(clean_base))
        suffix = field_name.upper()[:max_suffix_len]
        if field_name.upper() == 'SIZ' and max_suffix_len >= 2:
            suffix = 'SZ'
        candidate = f"{clean_base}{suffix}"
        if candidate not in used_symbols:
            used_symbols.add(candidate)
            return candidate

        # Try numeric tailing similar to request parameter naming
        for i in range(1, 100):
            digit = str(i)
            if len(digit) > max_suffix_len:
                break
            prefix_len = max_suffix_len - len(digit)
            candidate_suffix = (suffix[:prefix_len] if prefix_len > 0 else "") + digit
            candidate = f"{clean_base}{candidate_suffix}"
            if candidate not in used_symbols:
                used_symbols.add(candidate)
                return candidate

        # Fallback to general 6-character symbol generator
        idx = 0
        while True:
            fallback = self._make_6sym(clean_base + field_name + (str(idx) if idx else ""))
            if fallback not in used_symbols:
                used_symbols.add(fallback)
                return fallback
            idx += 1

    def _write_uuid_section(self, f):
        """Write UUID and version section"""
        # Parse UUID string into bytes
        uuid_str = (self.interface.uuid or '').replace('-', '')
        uuid_bytes = [uuid_str[i:i+2] for i in range(0, len(uuid_str), 2)] if uuid_str else []

        # Parse version
        version_parts = (self.interface.version or '').split('.')
        major = int(version_parts[0]) if len(version_parts) > 0 and version_parts[0].isdigit() else 0
        minor = int(version_parts[1]) if len(version_parts) > 1 and version_parts[1].isdigit() else 0

        # Shortened 6-char symbols: first 5 chars + U/V (RAD-50 compliant)
        base = (self.interface.name[:5].upper())
        uuid_label = f"{base}U"
        vers_label = f"{base}V"
        f.write(f"\t.PSECT\t$$UUID,D,RO\n\n")
        f.write(f"; Interface UUID and version for RPC bind\n")
        f.write(f"; Full Interface: {self.interface.name}\n")
        f.write(f"; UUID: {self.interface.uuid}\n")
        f.write(f"; Version: {self.interface.version}\n")
        f.write(f";\n")

        # UUID bytes (16 bytes)
        f.write(f"{uuid_label}::\n")
        if uuid_bytes:
            f.write(f"\t.BYTE\t")
            for i, byte in enumerate(uuid_bytes[:16]):
                if i > 0:
                    f.write(",")
                try:
                    f.write(f"{int(byte, 16):03o}")
                except Exception:
                    f.write("000")
            f.write("\n\n")
        else:
            f.write(f"\t.BYTE\t000,000,000,000,000,000,000,000,000,000,000,000,000,000\n\n")

        # Version words
        f.write(f"{vers_label}::\n")
        f.write(f"\t.WORD\t{major}\t\t; Major version\n")
        f.write(f"\t.WORD\t{minor}\t\t; Minor version\n\n")

    def _write_param_block_inc(self, f, operation: IDLOperation):
        """Write parameter block include file"""
        mangled = self.stem

        f.write(f";\n")
        f.write(f"; Parameter block offsets for {operation.name}\n")
        f.write(f"; Generated by idl2ndr.py version {VERSION}\n")
        f.write(f"; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f";\n")
        f.write(f"; Include in application code to use {self._stub_symbol('Q')} stub\n")
        f.write(f";\n")
        f.write(f"; Usage:\n")
        f.write(f";   .INCLUDE /{self.include_name}.inc/\n")
        f.write(f";\n\n")
        params = [p for p in operation.parameters if ('in' in p.attributes) or ('out' in p.attributes)]

        if not params:
            f.write(f"; No parameters\n")
            psz_sym = mangled + 'Z'
            f.write(f"{psz_sym}\t=\t0.\n")
            return

        f.write(f"; Parameter block layout (word pointers and inline values):\n")
        f.write(f";\n")

        # Generate 6-char RAD50-compliant symbol names for each parameter
        # Use first 4 chars of mangled name + 2-digit index (00..99)
        base4 = mangled
        offset = 0
        for i, param in enumerate(params):
            param_sym = f"{base4}{i:02d}"
            nullable = " (can be NULL)" if (param.type_info.is_pointer and not getattr(param.type_info, 'is_unique', False)) else ""

            # Determine size in bytes for the parameter block entry
            # Pointer entries occupy 2 bytes (word pointer)
            # DWORD (32-bit) occupies 4 bytes (two words)
            is_ptr_name = (
                param.type_info.name.startswith('LP') and param.type_info.name[2:] in self.interface.structs
            ) or (
                param.type_info.name.startswith('P') and param.type_info.name[1:] in self.interface.structs
            )
            if getattr(param.type_info, 'is_pointer', False) or is_ptr_name:
                size_bytes = 2
            elif 'DWORD' in param.type_info.name:
                size_bytes = 4
            else:
                # default to word-sized entries
                size_bytes = 2

            # Emit explicit decimal byte offsets
            if getattr(param.type_info, 'is_string', False):
                f.write(f"{param_sym}\t=\t{offset}.\t; {param.name} WORD -> ASCIZ string{nullable}\n")
            else:
                f.write(f"{param_sym}\t=\t{offset}.\t; {param.name} {param.type_info.name}{nullable}\n")

            offset += size_bytes

        # Total parameter block size in bytes (5-char Z symbol)
        psz_sym = mangled + 'Z'
        f.write(f"{psz_sym}\t=\t{offset}.\t; {len(params)} parameter{'s' if len(params) != 1 else ''}\n")

        f.write(f"\n; Output structure (hybrid buffer fixed area + data pointer)\n")
        f.write(f";--------------------------------------------------------------------\n")
        f.write(f"; Fixed area offsets for the hybrid parsers (level, counts, status, data)\n")
        f.write(f";\n")
        hybrid_spec = self._get_hybrid_spec(operation)
        if not hybrid_spec:
            f.write(f"; No hybrid output fields defined for {operation.name}\n")
            return

        offset = 0
        for sym, off, desc, fsize in hybrid_spec['symbols']:
            f.write(f"{sym}\t=\t{off}.\t; {desc}\n")
            offset = off + fsize

        f.write(f"{hybrid_spec['status_sym']}\t=\t{offset}.\t; Return status (DWORD)\n")
        offset += 4
        f.write(f"{hybrid_spec['data_sym']}\t=\t{offset}.\t; Data area pointer (word): first SHARE_INFO element\n")
        offset += 2
        f.write(f"{hybrid_spec['size_sym']}\t=\t{offset}.\t; Fixed structure size (bytes)\n")
        f.write(f"\n; Recommended buffer allocation:\n")
        f.write(f";   OUTBUF:  .BLKW  {hybrid_spec['size_sym']}/2    ; Fixed area words\n")
        f.write(f";   DATABUF: .BLKB  2000.              ; Data area for strings/arrays\n")
        f.write(f"; Initialize data pointer:\n")
        f.write(f";   MOV     #OUTBUF,R0\n")
        f.write(f";   ADD     #{hybrid_spec['data_sym']},R0\n")
        f.write(f";   MOV     #DATABUF,(R0)\n")

        # Structure field offsets for data area parsing
        f.write(f"\n; Structure Field Offsets (data area)\n")
        f.write(f";--------------------------------------------------------------------\n")
        referenced = set()
        for param in operation.parameters:
            if 'out' in param.attributes or 'in,out' in param.attributes:
                self._find_referenced_structs(param.type_info.name, referenced)
        for struct_name in sorted(referenced):
            struct = self.interface.structs.get(struct_name)
            if struct:
                self._write_struct_field_offsets(f, struct)

    def _struct_prefix_for_offsets(self, struct_name: str) -> str:
        """The 4-character prefix of a structure's field offset symbols (Namer: pinned in the names file or
        made from the structure name, unique within the interface)."""
        return self.namer.struct_prefix(struct_name)

    def _write_struct_field_offsets(self, f, struct: IDLStruct):
        """Write field offset symbols for a structure in the data area layout."""
        prefix = self._struct_prefix_for_offsets(struct.name)
        f.write(f"\n; {struct.name} field offsets\n")
        offset = 0
        for field in struct.fields:
            suffix = self._suffix_for_field(field.name)
            symbol = f"{prefix}{suffix}"
            f.write(f"{symbol}\t=\t{offset}.\t; {field.name} ({field.type_info.name})\n")
            if field.type_info.is_pointer or field.type_info.is_string:
                offset += 2
            elif field.type_info.name in ('DWORD', 'unsigned long', 'NET_API_STATUS'):
                offset += 4
            else:
                offset += 2
        # Native structures are word aligned only: the wire alignment (4) is
        # NDR's business and never changes the PDP-11 layout.
        offset = (offset + 1) & ~1
        size_sym = f"{prefix}SZ"
        f.write(f"{size_sym}\t=\t{offset}.\t; Structure size\n")


    def generate_stub(self, operation_name: str, output_dir: str):
        """Client and server stubs of an enum operation (doc/idl2ndr.md 2): <stem>c.mac (SQ, SR),
        <stem>s.mac (SD, SE), <stem>.inc (the native ABI).  Raises ValueError, before anything is written,
        when the server generator cannot express the operation."""
        if operation_name not in self.interface.operations:
            raise ValueError(f"Operation {operation_name} not found")
        operation = self.interface.operations[operation_name]
        self._use_op(operation)
        plan = self._server_plan(operation)          # the refusal comes before a file exists
        self.op_data_sym[operation.name] = plan['hybrid']['data_sym']
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        stem = self.stem.lower()
        owner = operation.name
        output_file = destination / self.namer.filename(f"{stem}c.mac", owner)
        inc_file = destination / self.namer.filename(f"{stem}.inc", owner)
        server_file = destination / self.namer.filename(f"{stem}s.mac", owner)
        for role in 'QRDEH':
            self.namer.symbol(f"{self.stub_prefix}{role}", owner)
        with output_file.open('w') as f:
            self._write_file_header(f, operation, output_file)
            self._write_uuid_section(f)
            # Emit parser tables and structures in a local read-only psect
            f.write(f"\t.PSECT\t$NDR,D,RO,LCL\n\n")
            self._write_response_table(f, operation)
            self._write_helper_tables(f, operation)
            f.write(f"\t.PSECT\tCODE,I,RO\n\n")
            # Then emit stubs
            self._write_response_stub(f, operation)
            self._write_request_stub(f, operation)
            # Add marshal helpers for request stub
            self._write_marshal_helpers(f, operation)

            # Final assembler directive
            f.write(".END\n")
        with inc_file.open('w') as f:
            self._write_param_block_inc(f, operation)
            self._write_server_inc(f, operation)
        with server_file.open('w') as f:
            self._write_server_module(f, operation, plan)
        return [str(output_file), str(inc_file), str(server_file)]

    def generate_operation(self, operation_name: str, output_dir: str):
        """Generate every role of one operation with the emitters of its shape.  Returns the files;
        raises ValueError (the reason) for a shape no emitter handles -- nothing is silently skipped."""
        if operation_name not in self.interface.operations:
            raise ValueError(f"Operation {operation_name} not found")
        operation = self.interface.operations[operation_name]
        self._use_op(operation)
        if self._get_hybrid_spec(operation):
            return self.generate_stub(operation_name, output_dir)
        info = InfoOp(self, operation, emit_line, write_mcall, VERSION)     # ValueError: not this shape either
        self.op_data_sym[operation.name] = f"{info.stem}RDA"
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        return info.generate(destination)

    def write_interface(self, output_dir: str, operations):
        """The interface-wide metadata (<interface>s.mac): UUID, version, address and the operation table of every
        operation that was generated."""
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        meta_file = destination / self.namer.filename(f"{self.interface.name.lower()[:8]}s.mac", self.interface.name)
        served = self.namer.served
        table = [o for o in operations if served is None or o.name in served]
        with meta_file.open('w') as f:
            self._write_interface_module(f, table)
        inc_file = destination / self.namer.filename(f"{self.interface.name.lower()[:8]}.inc", self.interface.name)
        with inc_file.open('w') as f:
            self._write_interface_inc(f, table)
        return str(meta_file)

    def _write_interface_inc(self, f, operations):
        """The interface include file: the operation table row layout and the work area one request needs, the
        largest of any served operation (the dispatcher keeps the parameter block, the decode workspace and the
        native result of one call on its stack)."""
        base = self.interface.name[:4].upper()
        f.write(f"; {self.interface.name}: the operation table and the work area of the dispatcher\n;\n")
        f.write(f"; Generated by idl2ndr.py version {VERSION}\n")
        f.write(f"; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n;\n")
        f.write("; Row of the operation table (<interface>SO): opnum, decoder (SD), handler (SH), encoder (SE), the\n")
        f.write("; offset of the data area pointer in the native result.\n")
        f.write(f"{base}RW\t=\t10.\t; row size (bytes)\n")
        f.write(f"{base}RD\t=\t8.\t; offset of the data area offset\n;\n")
        ops = sorted(operations, key=lambda o: o.opnum)
        for op in ops:
            f.write(f"\t.INCLUDE\t/{self.namer.stem(op.name).lower()}.inc/\n")
        f.write("\n; the largest parameter block, decode workspace and native result of the served operations\n")
        for tag, suffix in (("PZ", "Z"), ("WZ", "WSZ"), ("RZ", "RSZ")):
            f.write(f"{base}{tag}\t=\t0\n")
            for op in ops:
                sym = f"{self.namer.stem(op.name)}{suffix}"
                f.write(f"\t.IF GT,{sym}-{base}{tag}\n{base}{tag}\t=\t{sym}\n\t.ENDC\n")
        f.write("\n")

    def _write_response_stub(self, f, operation: IDLOperation):
        """Write response stub that validates RPC header and calls parser"""
        # 6-character unique stub symbol (last char 'R' for response)
        self._begin_routine(f)
        stub_name = self._stub_symbol('R')
        hybrid_spec = self._get_hybrid_spec(operation)
        
        # Emit SBTTL directive with stub name and description (assembler-visible)
        f.write(f"   .SBTTL\t{stub_name} - {operation.name} Response Stub\n\n")
        f.write(f"; Response stub for {operation.name} (opnum {operation.opnum})\n")
        f.write(f"; Validates RPC response header and calls NDR parser\n")
        f.write(f";\n")
        f.write(f"; RPC Context structure (defined in RPCLIB.INC):\n")
        f.write(f";\n")
        f.write(f"; Entry:\n")
        f.write(f";   R0 = Pointer to RPC context\n")
        f.write(f";   R1 = Pointer to response buffer (starts at RPC header)\n")
        f.write(f";   R2 = Length of response\n")
        f.write(f";   R3 = Pointer to output buffer\n")
        f.write(f";\n")
        f.write(f"; Exit:\n")
        f.write(f";   Success: C=0, R0=parsed result value\n")
        f.write(f";   Error:   C=1, R0=error code\n")
        f.write(f";                 R1=error data\n")
        f.write(f";\n")
        f.write(f"; Error codes (from NDRLIB.INC):\n")
        f.write(f";   ERR.RV = RPC version mismatch\n")
        f.write(f";   ERR.PK = Wrong packet type (data=packet type)\n")
        f.write(f";   ERR.DR = Data representation error\n")
        f.write(f";   ERR.FA = RPC fault (data=status code)\n")
        f.write(f";   ERR.FG = Fragmented response (not supported)\n")
        f.write(f";   1-6 = Parse error (ERR.xx)\n")
        f.write(f";\n")
        # Emit label and prologue using formatted lines
        emit_line(f, f"{stub_name}::", "", "", "")
        f.write(f"; Save callee-saved registers using BQTMAC PUSH macro\n")
        emit_line(f, "", "PUSH", "<R5,R4,R3>")
        f.write("\n")
        f.write(f"; Save RPC context and parameters\n")
        emit_line(f, "", "MOV", "R0,-(SP)", "Save RPC context pointer")
        emit_line(f, "", "MOV", "R1,R5", "RPC header pointer")
        emit_line(f, "", "MOV", "R2,R4", "Response length")
        emit_line(f, "", "MOV", "R3,-(SP)", "Save output buffer")
        if hybrid_spec:
            emit_line(f, "", "CLR", "-(SP)", "ctx4: referent count")
            emit_line(f, "", "CLR", "-(SP)", "ctx2: referent table pointer")
            emit_line(f, "", "CLR", "-(SP)", "ctx0: current data pointer")
        f.write("\n")
        f.write(f"; Validate RPC header\n")
        lbl_ver_err = self._next_local_label()
        emit_line(f, "", "CMPB", "(R5),#5", "Version 5?")
        emit_line(f, "", "BNE", lbl_ver_err)
        f.write("\n")
        f.write(f"; Check packet type\n")
        lbl_pkt_ok = self._next_local_label()
        lbl_fault = self._next_local_label()
        lbl_type_err = self._next_local_label()
        emit_line(f, "", "MOVB", "2.(R5),R0", "Packet type")
        emit_line(f, "", "BIC", "#177400,R0", "Clear high byte")
        emit_line(f, "", "CMP", "R0,#2", "Response?")
        emit_line(f, "", "BEQ", lbl_pkt_ok)
        emit_line(f, "", "CMP", "R0,#3", "Fault?")
        emit_line(f, "", "BEQ", lbl_fault)
        emit_line(f, "", "MOV", "R0,R1", "Save packet type for error")
        emit_line(f, "", "BR", lbl_type_err)
        emit_line(f, f"{lbl_pkt_ok}:", "", "", "")
        f.write("\n")
        f.write(f"; Check data representation\n")
        emit_line(f, "", "CMPB", "4.(R5),#20", "Little-endian IEEE")
        lbl_data_err = self._next_local_label()
        emit_line(f, "", "BNE", lbl_data_err)
        f.write("\n")
        # RPC header length accounted for by RPCSKL when advancing to stub

        f.write(f"; Check fragment flags - must be complete (first+last)\n")
        emit_line(f, "", "MOVB", "3(R5),R0", "Flags byte")
        emit_line(f, "", "BIC", "#177774,R0", "Isolate frag bits")
        emit_line(f, "", "CMP", "R0,#3", "Both set?")
        lbl_frag_err = self._next_local_label()
        emit_line(f, "", "BNE", lbl_frag_err, "Fragmented")
        f.write("\n")

        f.write(f"; Update RPC context from response header\n")
        ctx_off = "8.(SP)" if hybrid_spec else "2(SP)"
        emit_line(f, "", "MOV", f"{ctx_off},R0", "Get RPC context")
        emit_line(f, "", "MOV", "12.(R5),R1", "Call ID from response")
        emit_line(f, "", "MOV", "R1,RPCID(R0)", "Update context")
        emit_line(f, "", "MOV", "20.(R5),R1", "Context ID")
        emit_line(f, "", "MOV", "R1,RPCTX(R0)", "Update context")
        f.write("\n")
        f.write(f"; Skip RPC header and call parser\n")
        emit_line(f, "", "ADD", "#RPCSKL,R5", "Point past RPC header")
        emit_line(f, "", "SUB", "#RPCSKL,R4", "Adjust length")
        emit_line(f, "", "MOV", "R5,R1", "Buffer for parser")
        emit_line(f, "", "MOV", "R4,R2", "Length")
        emit_line(f, "", "MOV", f"#{self._table_name(operation.name)},R3", "Parse table")
        outbuf_off = "6.(SP)" if hybrid_spec else "(SP)"
        emit_line(f, "", "MOV", f"{outbuf_off},R4", "Output buffer")
        hybrid_spec = self._get_hybrid_spec(operation)
        if hybrid_spec:
            emit_line(f, "", "MOV", "R4,R0", "Context = &data area pointer")
            emit_line(f, "", "ADD", f"#{hybrid_spec['data_sym']},R0", "")
            emit_line(f, "", "MOV", "(R0),R5", "Base data area")
            emit_line(f, "", "MOV", "R5,(SP)", "ctx0: current data pointer")
            emit_line(f, "", "CLR", "2.(SP)", "ctx2: referent table pointer")
            emit_line(f, "", "CLR", "4.(SP)", "ctx4: referent count")
            emit_line(f, "", "MOV", "SP,R0", "Context = &ctx0")
        else:
            emit_line(f, "", "CLR", "R0", "No context")
        emit_line(f, "", "CALL", "NDRPAR")
        lbl_parse_err = self._next_local_label()
        emit_line(f, "", "BCS", lbl_parse_err, "Parse error")
        f.write("\n")

        f.write(f"; Success - R0 has result\n")
        emit_line(f, "", "CLR", "R2", "Success flag")
        lbl_exit = "90$"
        emit_line(f, "", "BR", lbl_exit)
        f.write("\n")
        emit_line(f, f"{lbl_ver_err}:", "", "", "Version error -> set R0 and exit")
        emit_line(f, "", "MOV", "#ERR.RV,R0")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        lbl_err_exit = self._next_local_label()
        emit_line(f, "", "BR", lbl_err_exit)
        f.write("\n")
        emit_line(f, f"{lbl_type_err}:", "", "", "Packet type error")
        emit_line(f, "", "MOV", "#ERR.PK,R0")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        emit_line(f, "", "BR", lbl_err_exit)
        f.write("\n")
        emit_line(f, f"{lbl_data_err}:", "", "", "Data representation error")
        emit_line(f, "", "MOV", "#ERR.DR,R0")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        emit_line(f, "", "BR", lbl_err_exit)
        f.write("\n")
        emit_line(f, f"{lbl_fault}:", "", "", "RPC fault")
        emit_line(f, "", "MOV", "#ERR.FA,R0")
        emit_line(f, "", "MOV", "24.(R5),R1", "Fault status code from response (low word)")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        emit_line(f, "", "BR", lbl_err_exit)
        f.write("\n")
        emit_line(f, f"{lbl_frag_err}:", "", "", "Fragmented response")
        emit_line(f, "", "MOV", "#ERR.FG,R0")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        emit_line(f, "", "BR", lbl_err_exit)
        f.write("\n")
        emit_line(f, f"{lbl_parse_err}:", "", "", "Parse error (R0 already has code)")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        f.write("\n")
        emit_line(f, f"{lbl_err_exit}:", "", "", "Error exit")
        f.write("\n")
        emit_line(f, f"{lbl_exit}:", "", "", "Common exit")
        f.write(f"; Restore callee-saved registers using POP macro\n")
        if hybrid_spec:
            emit_line(f, "", "TST", "(SP)+", "Discard ctx4")
            emit_line(f, "", "TST", "(SP)+", "Discard ctx2")
            emit_line(f, "", "TST", "(SP)+", "Discard ctx0")
        emit_line(f, "", "TST", "(SP)+", "Discard output buffer")
        emit_line(f, "", "TST", "(SP)+", "Discard RPC context")
        emit_line(f, "", "POP", "<R3,R4,R5>")
        lbl_ok = self._next_local_label()
        emit_line(f, "", "TST", "R2", "Set carry from error flag")
        emit_line(f, "", "BEQ", lbl_ok)
        emit_line(f, "", "SEC", "")
        emit_line(f, "", "RETURN", "")
        emit_line(f, f"{lbl_ok}:", "")
        emit_line(f, "", "CLC", "")
        emit_line(f, "", "RETURN", "")
        f.write("\n")
        
    def _write_request_stub(self, f, operation: IDLOperation):
        """Write request stub that marshals [in] parameters"""
        # 6-character unique stub symbol (last char 'Q' for request)
        self._begin_routine(f)
        stub_name = self._stub_symbol('Q')
        
        # Emit SBTTL directive with stub name and description (assembler-visible)
        f.write(f"   .SBTTL\t{stub_name} - {operation.name} Request Stub\n\n")
        f.write(f"; Request stub for {operation.name} (opnum {operation.opnum})\n")
        f.write(f"; Marshals [in] parameters into RPC/NDR request\n")
        f.write(f";\n")
        f.write(f"; RPC Context structure (defined in RPCLIB.INC):\n")
        f.write(f";\n")
        f.write(f"; Entry:\n")
        f.write(f";   R0 = Pointer to RPC context\n")
        f.write(f";   R1 = Pointer to parameter block\n")
        f.write(f";   R2 = Buffer pointer for request\n")
        f.write(f";   R3 = Buffer size available\n")
        f.write(f";\n")
        f.write(f"; Recommended buffer size >= RPCTZ\n")
        f.write(f";\n")
        f.write(f"; Exit:\n")
        f.write(f";   Success: C=0, R0=request length\n")
        f.write(f";   Error:   C=1, R0=error, R1=required size\n")
        f.write(f";\n")
        f.write(f"; Error codes:\n")
        f.write(f";   ERR.BF = Buffer too small\n")
        f.write(f";   ERR.FG = Would need fragmentation\n")
        f.write(f";   ERR.NU = Unique pointer is NULL\n")
        f.write(f";\n")
        # Parameter block include (mangled name matches .inc generation)
        mangled = self.stem

        # Emit label once and prologue using formatted lines
        emit_line(f, f"{stub_name}::", "", "", "")
        f.write(f"; Save callee-saved registers using BQTMAC PUSH macro\n")
        emit_line(f, "", "PUSH", "<R5,R4,R3>")
        f.write(f"\n")
        f.write(f"; Save RPC context and parameters\n")
        emit_line(f, "", "MOV", "R0,-(SP)", "RPC context")
        emit_line(f, "", "MOV", "R1,-(SP)", "Param block")
        emit_line(f, "", "MOV", "R2,R5", "Buffer pointer")
        emit_line(f, "", "MOV", "R3,-(SP)", "Buffer size")
        emit_line(f, "", "MOV", "R5,R3", "Save start")
        f.write(f"\n")
        f.write(f"; Build RPC header (24 bytes)\n")
        emit_line(f, "", "MOV", "4(SP),R0", "Get RPC context")
        emit_line(f, "", "MOV", "#5,R1", "Version 5")
        emit_line(f, "", "MOVB", "R1,(R5)+")
        emit_line(f, "", "CLR", "R1", "Minor 0")
        emit_line(f, "", "MOVB", "R1,(R5)+")
        emit_line(f, "", "CLR", "R1", "Type 0")
        emit_line(f, "", "MOVB", "R1,(R5)+")
        emit_line(f, "", "MOV", "#3,R1", "Flags 3")
        emit_line(f, "", "MOVB", "R1,(R5)+")
        emit_line(f, "", "MOV", "#20,R1", "Data rep")
        emit_line(f, "", "MOVB", "R1,(R5)+")
        emit_line(f, "", "CLRB", "(R5)+", "Data rep[1]")
        emit_line(f, "", "CLRB", "(R5)+", "Data rep[2]")
        emit_line(f, "", "CLRB", "(R5)+", "Data rep[3]")
        emit_line(f, "", "CLR", "(R5)+", "Frag length (fill later)")
        emit_line(f, "", "CLR", "(R5)+", "Auth length = 0")
        emit_line(f, "", "MOV", "RPCID(R0),R1", "Call ID")
        emit_line(f, "", "MOV", "R1,(R5)+")
        emit_line(f, "", "CLR", "(R5)+")
        emit_line(f, "", "INC", "RPCID(R0)", "Increment")
        emit_line(f, "", "CLR", "(R5)+", "Alloc hint")
        emit_line(f, "", "CLR", "(R5)+")
        emit_line(f, "", "MOV", "RPCTX(R0),(R5)+", "Context ID")
        emit_line(f, "", "MOV", f"#{self._fmt_dec(operation.opnum)},(R5)+", "Opnum")
        f.write(f"\n")
        # Initialize referent tracking system
        f.write(f"; Initialize referent tracking for two-phase encoding\n")
        emit_line(f, "", "SUB", f"#{self._fmt_dec(self._req_alloc_bytes)},SP", "Allocate referent table + scratch + counter")
        emit_line(f, "", "MOV", "SP,R4", "R4 = referent table base")
        emit_line(f, "", "CLR", self._req_sp(self._req_counter_off), "Referent counter")
        emit_line(f, "", "MOV", self._req_sp(self._req_param_off) + ",R0", "Get param block")
        f.write(f"\n")
        f.write(f";========================================\n")
        f.write(f"; PHASE 1: Marshal structures with referent IDs\n")
        f.write(f";========================================\n")
        f.write(f"\n")
        # Initialize two-phase referent marshaling and generate parameter marshalling
        f.write(f"; This stub uses TWO-PHASE NDR encoding:\n")
        f.write(f";   Phase 1: Marshal structures with referent IDs\n")
        f.write(f";   Phase 2: Marshal deferred pointer data\n")
        f.write(f";\n")

        # Marshal comment lines start in column 1
        f.write(f"; For each [in] parameter:\n")
        f.write(f";   - If pointer: allocate referent ID, store in structure\n")
        f.write(f";   - If embedded: store value directly\n")
        f.write(f";   - Track pointers in referent table for Phase 2\n")
        f.write(f"\n")

        # Generate parameter marshaling for [in] parameters
        mangled = self.stem
        io_params = [
            (i, p) for i, p in enumerate(operation.parameters)
            if ('in' in p.attributes)
        ]
        base4 = mangled
        # Use well-known stub exit label to restore stack (per user request)
        exit_lbl = "90$"

        # Track which parameters need deferred marshaling
        deferred_params = []
        for i, param in io_params:
            # param symbol matches .INC: base4 + index
            param_sym = f"{base4}{i:02d}"
            out_only = ('out' in param.attributes) and ('in' not in param.attributes)
            struct_name = self._resolve_struct_name(param.type_info.name)
            unique_attr = 'unique' in param.attributes
            unique_explicit = unique_attr and not getattr(param, 'pointer_default_applied', False)
            is_ref_param = (
                param.type_info.is_pointer
                and struct_name is not None
                and ('in' in param.attributes)
                and ('out' in param.attributes)
                and (not unique_explicit)
            )

            # Reload param block pointer (R0 may be clobbered by nested marshaling)
            emit_line(f, "", "MOV", self._req_sp(self._req_param_off) + ",R0", "Reload param block")

            f.write(f"; {param.name}: {param.type_info.name}\n")
            f.write(f"; Load parameter from parameter block: {param_sym}(R0)\n")

            # Emit marshaling based on type
            src_operand = param_sym + "(R0)"
            src_sym = param_sym
            # Check if this parameter needs referent encoding
            needs_referent = param.type_info.is_pointer or param.type_info.is_string

            if is_ref_param:
                err_lbl = self._next_local_label()
                ok_lbl = self._next_local_label()
                f.write(f"; [ref] pointer parameter - marshal struct inline (no referent)\n")
                emit_line(f, "", "MOV", f"{src_operand},R1", "Get pointer from param block")
                emit_line(f, "", "TST", "R1")
                self._emit_far_branch(f, "BEQ", err_lbl)
                self._emit_req_align4(f)
                self._write_request_struct_fields(f, struct_name, "R1", 0)
                emit_line(f, "", "JMP", ok_lbl)
                emit_line(f, f"{err_lbl}:", "", "", "")
                emit_line(f, "", "MOV", "#ERR.NU,R0", "Unique pointer cannot be NULL")
                emit_line(f, "", "MOV", "#1,R2", "Error flag")
                emit_line(f, "", "JMP", exit_lbl)
                emit_line(f, f"{ok_lbl}:", "", "", "")
                continue

            if needs_referent:
                # PHASE 1: Store referent ID, track for Phase 2
                err_lbl = self._next_local_label()
                lbl_end = self._next_local_label()

                f.write(f"; Pointer parameter - allocate referent ID\n")
                emit_line(f, "", "MOV", f"{src_operand},R1", "Get pointer from param block")
                emit_line(f, "", "TST", "R1")

                # Check if NULL is allowed (unique pointers allow NULL)
                if 'unique' in param.attributes:
                    f.write(f"; NULL allowed for [unique] - store zero referent\n")
                    null_lbl = self._next_local_label()
                    emit_line(f, "", "BNE", null_lbl)
                    emit_line(f, "", "CLR", "(R5)+", "NULL referent ID (low)")
                    emit_line(f, "", "CLR", "(R5)+", "NULL referent ID (high)")
                    emit_line(f, "", "JMP", lbl_end)
                    emit_line(f, f"{null_lbl}:", "", "", "Non-NULL pointer")
                else:
                    emit_line(f, "", "BEQ", err_lbl, "NULL not allowed for [ptr]")

                # Allocate referent ID
                f.write(f"; Allocate unique referent ID\n")
                emit_line(f, "", "MOV", self._req_sp(self._req_counter_off) + ",R2", "Get referent counter")
                emit_line(f, "", "INC", self._req_sp(self._req_counter_off), "Increment counter")
                emit_line(f, "", "ASL", "R2", "Counter * 4 for referent ID")
                emit_line(f, "", "ASL", "R2")

                # Store referent ID as low/high words: low = (counter<<2), high = base high (0x0002)
                emit_line(f, "", "MOV", "R2,(R5)+", "Referent ID (low)")
                emit_line(f, "", "MOV", "#2,(R5)+", "Referent ID (high) base=0x0002")

                if not out_only:
                    struct_name = self._resolve_struct_name(param.type_info.name)
                    if struct_name:
                        f.write(f"; Marshal pointed structure inline: {struct_name}\n")
                        # Keep referent table aligned but skip deferred marshal
                        emit_line(f, "", "CLR", "(R4)+", "No deferred data (inline marshal)")
                        emit_line(f, "", "CLR", "(R4)+", "No marshal index")
                        self._write_request_struct_fields(f, struct_name, "R1", 0)
                    elif param.type_info.is_string:
                        f.write(f"; Marshal string parameter immediately: {param.name}\n")
                        # Keep referent table aligned even when marshaled immediately
                        emit_line(f, "", "CLR", "(R4)+", "No deferred data (immediate marshal)")
                        emit_line(f, "", "CLR", "(R4)+", "No marshal index")
                        emit_line(f, "", "MOV", "R0," + self._req_scratch(0), "Save param block ptr")
                        self._emit_req_align4(f)
                        emit_line(f, "", "MOV", "R5,R2", "Header start")
                        emit_line(f, "", "ADD", "#12.,R5", "Reserve NDR string header")
                        emit_line(f, "", "MOV", "R2," + self._req_scratch(1), "Save header ptr")
                        emit_line(f, "", "MOV", "R1,R0", "String pointer to R0")
                        emit_line(f, "", "MOV", "R5,R1", "Buffer to R1")
                        emit_line(f, "", "CLR", "R2", "Flags")
                        emit_line(f, "", "CALL", "ATOU", "ASCII to Unicode")
                        emit_line(f, "", "MOV", self._req_scratch(1) + ",R2", "Restore header ptr")
                        emit_line(f, "", "MOV", "R0,R1", "Char count")
                        emit_line(f, "", "INC", "R1", "Include null")
                        emit_line(f, "", "MOV", "R1,(R2)+", "Max count low")
                        emit_line(f, "", "CLR", "(R2)+", "Max count high")
                        emit_line(f, "", "CLR", "(R2)+", "Offset low")
                        emit_line(f, "", "CLR", "(R2)+", "Offset high")
                        emit_line(f, "", "MOV", "R1,(R2)+", "Actual count low")
                        emit_line(f, "", "CLR", "(R2)+", "Actual count high")
                        emit_line(f, "", "ASL", "R1", "Bytes = chars*2")
                        emit_line(f, "", "ADD", "R1,R5", "Advance buffer ptr")
                        self._emit_req_align4(f)
                        emit_line(f, "", "MOV", self._req_scratch(0) + ",R0", "Restore param block")
                    elif 'DWORD' in param.type_info.name.upper():
                        f.write(f"; Marshal DWORD pointer inline: {param.name}\n")
                        emit_line(f, "", "CLR", "(R4)+", "No deferred data (inline marshal)")
                        emit_line(f, "", "CLR", "(R4)+", "No marshal index")
                        self._emit_req_align4(f)
                        emit_line(f, "", "MOV", "(R1),R2", "Low word")
                        emit_line(f, "", "MOV", "2(R1),R1", "High word")
                        emit_line(f, "", "MOV", "R2,(R5)+")
                        emit_line(f, "", "MOV", "R1,(R5)+")
                    else:
                        # Save in referent table for Phase 2
                        f.write(f"; Track in referent table for deferred marshaling\n")
                        emit_line(f, "", "MOV", "R1,(R4)+", "Save data pointer")
                        emit_line(f, "", "MOV", f"#{i},(R4)+", "Save param index/type")

                        # Remember to process this in Phase 2
                        deferred_params.append((i, param))
                else:
                    # Out-only pointer: keep table count aligned, but skip marshal
                    emit_line(f, "", "CLR", "(R4)+", "No data pointer")
                    emit_line(f, "", "CLR", "(R4)+", "No marshal index")

                emit_line(f, "", "JMP", lbl_end)

                # NULL error for non-unique pointers
                if 'unique' not in param.attributes:
                    emit_line(f, f"{err_lbl}:", "", "", "")
                    emit_line(f, "", "MOV", "#ERR.NU,R0", "Unique pointer cannot be NULL")
                    emit_line(f, "", "MOV", "#1,R2", "Error flag")
                    emit_line(f, "", "JMP", exit_lbl)

                emit_line(f, f"{lbl_end}:", "", "", "")

            elif getattr(param.type_info, 'is_string', False):
                # Legacy string handling - replaced by referent encoding above
                # String: parameter block contains a word pointer to ASCIZ; convert to UTF-16 and copy
                err_lbl = self._next_local_label()
                lbl_end = self._next_local_label()
                emit_line(f, "", "MOV", f"{src_operand},R1")
                emit_line(f, "", "TST", "R1")
                if 'unique' in param.attributes:
                    emit_line(f, "", "BEQ", lbl_end)
                else:
                    emit_line(f, "", "BEQ", err_lbl)
                # Prepare ATOU without clobbering the parameter-block pointer (R0)
                emit_line(f, "", "MOV", "R0," + self._req_scratch(0), "Save param block")
                emit_line(f, "", "MOV", "R1,R0")
                emit_line(f, "", "MOV", "R5,R1")
                emit_line(f, "", "CLR", "R2")
                emit_line(f, "", "CALL", "ATOU")
                emit_line(f, "", "ADD", "#2,R1", "Past 0x0000 written by ATOU")
                emit_line(f, "", "MOV", "R1,R5")
                emit_line(f, "", "MOV", self._req_scratch(0) + ",R0", "Restore param block")
                # Success path: skip the unique-null error block
                emit_line(f, "", "JMP", lbl_end)
                emit_line(f, f"{err_lbl}:", "", "", "")
                emit_line(f, "", "MOV", "#ERR.NU,R0", "Unique pointer cannot be NULL")
                emit_line(f, "", "MOV", "#1,R2", "Error flag")
                emit_line(f, "", "JMP", exit_lbl)
                emit_line(f, f"{lbl_end}:", "", "", "")
            elif 'DWORD' in param.type_info.name and not param.type_info.is_pointer:
                # Emit 32-bit value: copy low/high words from parameter block
                emit_line(f, "", "MOV", f"{src_operand},R2")
                emit_line(f, "", "MOV", "R2,(R5)+")
                emit_line(f, "", "MOV", f"{src_sym}+2(R0),R2")
                emit_line(f, "", "MOV", "R2,(R5)+")
            elif 'DWORD' in param.type_info.name and param.type_info.is_pointer:
                # pointer-to-dword: pointer in param block points to a 4-byte DWORD.
                # If the pointer is 'unique' it must not be NULL (error if NULL).
                err_lbl = self._next_local_label()
                lbl_end = self._next_local_label()
                emit_line(f, "", "MOV", f"{src_operand},R1")
                emit_line(f, "", "TST", "R1")
                if 'unique' in param.attributes:
                    emit_line(f, "", "BEQ", lbl_end)
                else:
                    emit_line(f, "", "BEQ", err_lbl)
                # Dereference 32-bit value and copy low/high words into buffer
                emit_line(f, "", "MOV", "(R1),R2")
                emit_line(f, "", "MOV", "1(R1),R1")
                emit_line(f, "", "MOV", "R2,(R5)+")
                emit_line(f, "", "MOV", "R1,(R5)+")
                emit_line(f, "", "JMP", lbl_end)
                emit_line(f, f"{err_lbl}:", "", "", "")
                emit_line(f, "", "MOV", "#ERR.NU,R0", "Unique pointer cannot be NULL")
                emit_line(f, "", "MOV", "#1,R2", "Error flag")
                emit_line(f, "", "JMP", exit_lbl)
                emit_line(f, f"{lbl_end}:", "", "", "")
            elif param.type_info.is_pointer:
                # Generic pointer with optional [ptr] attribute already handled above
                err_lbl = self._next_local_label()
                lbl_end = self._next_local_label()
                emit_line(f, "", "MOV", f"{src_operand},R1")
                emit_line(f, "", "TST", "R1")
                if 'unique' in param.attributes:
                    emit_line(f, "", "BEQ", lbl_end)
                else:
                    emit_line(f, "", "BEQ", err_lbl)
                # Copy pointer word to buffer and clear high word
                emit_line(f, "", "MOV", f"{src_operand},(R5)+")
                emit_line(f, "", "CLR", "(R5)+")
                # If non-null, emit deep marshal for known struct or string
                if param.type_info.name in self.interface.structs or (param.type_info.name.startswith('LP') and param.type_info.name[2:] in self.interface.structs):
                    base_struct = param.type_info.name[2:] if param.type_info.name.startswith('LP') else param.type_info.name
                    emit_line(f, "", ";", "", f"deep marshal pointed structure {base_struct}")
                    emit_line(f, "", ";", "", "TODO: generate deep-structure marshalling here")
                else:
                    emit_line(f, "", ";", "", "deep marshal: unknown pointed type - caller must implement")
                emit_line(f, "", "JMP", lbl_end)
                emit_line(f, f"{err_lbl}:", "", "", "")
                emit_line(f, "", "MOV", "#ERR.NU,R0", "Unique pointer cannot be NULL")
                emit_line(f, "", "MOV", "#1,R2", "Error flag")
                emit_line(f, "", "JMP", exit_lbl)
                emit_line(f, f"{lbl_end}:", "", "", "")
            elif param.type_info.name in self.interface.structs:
                # Inline structure (or LP* typedef to struct)
                struct_name = param.type_info.name
                is_lp_struct = struct_name.startswith('LP') and struct_name[2:] in self.interface.structs
                if is_lp_struct:
                    base_struct = struct_name[2:]
                    err_lbl = self._next_local_label()
                    lbl_end = self._next_local_label()
                    emit_line(f, "", ";", "", f"Marshal pointer to structure {base_struct}")
                    emit_line(f, "", "MOV", f"{src_operand},R1", "Struct pointer")
                    emit_line(f, "", "TST", "R1")
                    if 'unique' in param.attributes:
                        self._emit_far_branch(f, "BEQ", lbl_end)
                    else:
                        self._emit_far_branch(f, "BEQ", err_lbl)
                    # Allocate referent ID
                    emit_line(f, "", "MOV", self._req_sp(self._req_counter_off) + ",R2", "Get referent counter")
                    emit_line(f, "", "INC", self._req_sp(self._req_counter_off), "Increment counter")
                    emit_line(f, "", "ASL", "R2", "Counter * 4 for referent ID")
                    emit_line(f, "", "ASL", "R2", "")
                    emit_line(f, "", "MOV", "R2,(R5)+", "Referent ID (low)")
                    emit_line(f, "", "MOV", "#2,(R5)+", "Referent ID (high)")
                    # Marshal struct fields inline from caller buffer
                    self._write_request_struct_fields(f, base_struct, "R1", 0)
                    emit_line(f, "", "JMP", lbl_end)
                    if 'unique' not in param.attributes:
                        emit_line(f, f"{err_lbl}:", "", "", "")
                        emit_line(f, "", "MOV", "#ERR.NU,R0", "Unique pointer cannot be NULL")
                        emit_line(f, "", "MOV", "#1,R2", "Error flag")
                        emit_line(f, "", "JMP", exit_lbl)
                    emit_line(f, f"{lbl_end}:", "", "", "")
                else:
                    emit_line(f, "", ";", "", f"Marshal inline structure {param.type_info.name}")
                    struct = self.interface.structs[struct_name]
                    offset = 0
                    for field in struct.fields:
                        tname = field.type_info.name
                        if field.type_info.is_pointer or field.type_info.is_string or tname in self.interface.unions:
                            emit_line(f, "", "CLR", "(R5)+", "NULL pointer/union")
                            emit_line(f, "", "CLR", "(R5)+", "")
                            offset += 2		# native pointer: one PDP-11 word
                        elif tname in ('DWORD', 'unsigned long', 'NET_API_STATUS'):
                            off0 = f"{offset}."
                            off2 = f"{offset+2}."
                            emit_line(f, "", "MOV", f"{off0}(R0),R2")
                            emit_line(f, "", "MOV", f"{off2}(R0),R3")
                            emit_line(f, "", "MOV", "R2,(R5)+")
                            emit_line(f, "", "MOV", "R3,(R5)+")
                            offset += 4
                        else:
                            off0 = f"{offset}."
                            emit_line(f, "", "MOV", f"{off0}(R0),(R5)+")
                            offset += 2
            else:
                # Default: copy a word into the buffer
                emit_line(f, "", "MOV", f"{src_operand},(R5)+")

        f.write(f"\n")
        # PHASE 2: Marshal deferred data
        if deferred_params:
            f.write(f"\n")
            f.write(f";========================================\n")
            f.write(f"; PHASE 2: Marshal deferred pointer data\n")
            f.write(f";========================================\n")
            f.write(f"\n")
            f.write(f"; Process referent table - marshal actual data for each pointer\n")
            
            # Get referent count and table base
            emit_line(f, "", "MOV", self._req_sp(self._req_counter_off) + ",R2", "Get referent count")
            done_lbl = self._next_local_label()
            emit_line(f, "", "BEQ", done_lbl, "No referents to marshal")
            emit_line(f, "", "MOV", "SP,R4", "Reset to table base")
            
            # Loop through referent table
            defer_loop = self._next_local_label()
            skip_lbl = self._next_local_label()
            emit_line(f, f"{defer_loop}:", "", "", "Deferred marshal loop")
            emit_line(f, "", "MOV", "(R4)+,R1", "Get data pointer")
            emit_line(f, "", "MOV", "(R4)+,R0", "Get param index/type")
            emit_line(f, "", "TST", "R1")
            emit_line(f, "", "BEQ", skip_lbl, "NULL - skip")
            
            # Dispatch on parameter type
            f.write(f"; Dispatch on parameter type for marshaling\n")
            
            for i, param in deferred_params:
                type_name = param.type_info.name
                next_check = self._next_local_label()
                
                emit_line(f, "", "CMP", f"R0,#{self._fmt_dec(i)}")
                emit_line(f, "", "BNE", next_check)
                
                # Generate marshal code based on type
                if param.type_info.is_string:
                    f.write(f"; Marshal string parameter: {param.name}\n")
                    emit_line(f, "", "MOV", "R2," + self._req_scratch(0), "Save referent count")
                    emit_line(f, "", "MOV", "R0," + self._req_scratch(1), "Save param block ptr")
                    emit_line(f, "", "MOV", "R1,R0", "String pointer to R0")
                    self._emit_req_align4(f)
                    emit_line(f, "", "MOV", "R5,R2", "Header start")
                    emit_line(f, "", "ADD", "#12.,R5", "Reserve NDR string header")
                    emit_line(f, "", "MOV", "R2," + self._req_scratch(2), "Save header ptr")
                    emit_line(f, "", "MOV", "R4," + self._req_scratch(3), "Save referent table ptr")
                    emit_line(f, "", "MOV", "R5,R1", "Buffer to R1")
                    emit_line(f, "", "CLR", "R2", "Flags")
                    emit_line(f, "", "CALL", "ATOU", "ASCII to Unicode")
                    emit_line(f, "", "MOV", self._req_scratch(3) + ",R4", "Restore referent table ptr")
                    emit_line(f, "", "MOV", self._req_scratch(2) + ",R2", "Restore header ptr")
                    emit_line(f, "", "MOV", "R0,R1", "Char count")
                    emit_line(f, "", "INC", "R1", "Include null")
                    emit_line(f, "", "MOV", "R1,(R2)+", "Max count low")
                    emit_line(f, "", "CLR", "(R2)+", "Max count high")
                    emit_line(f, "", "CLR", "(R2)+", "Offset low")
                    emit_line(f, "", "CLR", "(R2)+", "Offset high")
                    emit_line(f, "", "MOV", "R1,(R2)+", "Actual count low")
                    emit_line(f, "", "CLR", "(R2)+", "Actual count high")
                    emit_line(f, "", "ASL", "R1", "Bytes = chars*2")
                    emit_line(f, "", "ADD", "R1,R5", "Advance buffer ptr")
                    self._emit_req_align4(f)
                    emit_line(f, "", "MOV", self._req_scratch(1) + ",R0", "Restore param block")
                    emit_line(f, "", "MOV", self._req_scratch(0) + ",R2", "Restore referent count")
                
                elif 'DWORD' in type_name:
                    f.write(f"; Marshal DWORD pointer: {param.name}\n")
                    self._emit_req_align4(f, scratch="R0")
                    emit_line(f, "", "MOV", "(R1),R0", "Low word")
                    emit_line(f, "", "MOV", "2(R1),R1", "High word")
                    emit_line(f, "", "MOV", "R0,(R5)+")
                    emit_line(f, "", "MOV", "R1,(R5)+")
                
                elif type_name in self.interface.structs:
                    f.write(f"; Marshal structure pointer: {param.name}\n")
                    emit_line(f, "", "MOV", "R0," + self._req_scratch(0), "Save R0")
                    emit_line(f, "", "MOV", "R2," + self._req_scratch(1), "Save R2")
                    emit_line(f, "", "MOV", "R1,R0", "Struct ptr to R0")
                    emit_line(f, "", "MOV", "R5,R1", "Buffer to R1")
                    emit_line(f, "", "CALL", f"MAR{type_name[:3].upper()}", "Marshal struct")
                    emit_line(f, "", "MOV", "R1,R5", "Update buffer")
                    emit_line(f, "", "MOV", self._req_scratch(1) + ",R2", "Restore R2")
                    emit_line(f, "", "MOV", self._req_scratch(0) + ",R0", "Restore R0")
                
                else:
                    f.write(f"; TODO: Marshal {type_name}\n")
                    emit_line(f, "", "NOP", "", f"Unsupported type: {type_name}")
                
                emit_line(f, "", "BR", skip_lbl)
                emit_line(f, f"{next_check}:", "", "", "")
            
            # Next referent
            emit_line(f, f"{skip_lbl}:", "", "", "Next referent or skip NULL")
            emit_line(f, "", "DEC", "R2")
            emit_line(f, "", "BNE", defer_loop)
            
            emit_line(f, f"{done_lbl}:", "", "", "End deferred marshaling")
        
        # Clean up referent table
        f.write(f"\n")
        f.write(f"\n")

        buferr_lbl = self._next_local_label()
        frgerr_lbl = self._next_local_label()
        f.write(f"; Calculate length and check limits\n")
        emit_line(f, "", "MOV", "R5,R0", "Current pos")
        emit_line(f, "", "SUB", "R3,R0", "Length")
        emit_line(f, "", "CMP", f"R0,{self._req_sp(self._req_buf_off)}", "vs buffer")
        emit_line(f, "", "BHI", buferr_lbl)
        emit_line(f, "", "MOV", f"{self._req_sp(self._req_ctx_off)},R1", "RPC context")
        emit_line(f, "", "CMP", "R0,RPCTZ(R1)", "vs RPCTZ")
        emit_line(f, "", "BHI", frgerr_lbl)
        emit_line(f, "", "MOV", "R0,8.(R3)", "Fill frag len")
        emit_line(f, "", "MOV", "R0,R1", "Stub length")
        emit_line(f, "", "SUB", "#24.,R1", "")
        emit_line(f, "", "MOV", "R1,16.(R3)", "Alloc hint")
        emit_line(f, "", "CLR", "R2", "Success flag")
        emit_line(f, "", "JMP", exit_lbl)
        f.write(f"\n")
        emit_line(f, f"{buferr_lbl}:", "", "", "Buffer error")
        emit_line(f, "", "MOV", "#ERR.BF,R0")
        emit_line(f, "", "MOV", "R5,R1")
        emit_line(f, "", "SUB", "R3,R1")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        emit_line(f, "", "JMP", exit_lbl)
        f.write(f"\n")
        emit_line(f, f"{frgerr_lbl}:", "", "", "Frag error")
        emit_line(f, "", "MOV", "#ERR.FG,R0")
        emit_line(f, "", "MOV", "R0,R1")
        emit_line(f, "", "MOV", "#1,R2", "Error flag")
        emit_line(f, "", "JMP", exit_lbl)
        f.write(f"\n")
        f.write(f"{exit_lbl}:\t; Exit - restore callee-saved registers and return\n")
        emit_line(f, "", "ADD", f"#{self._fmt_dec(self._req_alloc_bytes)},SP", "Free referent table + scratch + counter")
        emit_line(f, "", "TST", "(SP)+", "Discard size")
        emit_line(f, "", "TST", "(SP)+", "Discard params")
        emit_line(f, "", "TST", "(SP)+", "Discard context")
        f.write(f"\tPOP\t<R3,R4,R5>\n")
        emit_line(f, "", "TST", "R2", "Set carry from error flag")
        lbl_ok = self._next_local_label()
        emit_line(f, "", "BEQ", lbl_ok)
        emit_line(f, "", "SEC", "")
        emit_line(f, "", "RETURN", "")
        emit_line(f, f"{lbl_ok}:", "", "", "")
        emit_line(f, "", "CLC", "")
        emit_line(f, "", "RETURN", "")
        f.write(f"\n")
    
    def _write_header(self, f, operation: IDLOperation):
        """Write file header"""
        f.write(f"\t.TITLE /{operation.name}/\n")
        f.write(f";\n")
        f.write(f"; Generated by idl2ndr.py\n")
        f.write(f"; NDR Parser Tables for {operation.name}\n")
        f.write(f"; Generated from IDL interface {self.interface.name}\n")
        f.write(f"; Operation Number: {operation.opnum}\n")
        f.write(f";\n")
        f.write(f"; UUID: {self.interface.uuid}\n")
        f.write(f"; Version: {self.interface.version}\n")
        f.write(f";\n\n")
        f.write(f"\t.INCLUDE /NDRLIB.INC/\n")
        f.write(f"\t.INCLUDE /RPCLIB.INC/\n")
        f.write(f"\n")

    def _write_marshal_helpers(self, f, operation: IDLOperation):
        """Write helper routines for marshaling complex types"""
        f.write(f"\n")
        f.write(f";========================================\n")
        f.write(f"; Marshal Helper Routines\n")
        f.write(f";========================================\n")
        f.write(f"\n")
        
        # Collect unique types that need helpers
        in_params = [p for p in operation.parameters if 'in' in p.attributes]
        struct_types = set()
        
        for param in in_params:
            type_name = param.type_info.name
            if type_name in self.interface.structs:
                struct_types.add(type_name)
        
        # Generate marshal routine for each structure type
        for struct_name in sorted(struct_types):
            self._write_struct_marshal_helper(f, struct_name)
    
    def _write_struct_marshal_helper(self, f, struct_name: str):
        """Write marshal helper for a structure"""
        if struct_name not in self.interface.structs:
            return
        
        struct = self.interface.structs[struct_name]
        helper_name = f"MAR{struct_name[:3].upper()}"
        
        f.write(f";+\n")
        f.write(f"; {helper_name} - Marshal {struct_name} structure\n")
        f.write(f";\n")
        f.write(f"; Entry:\n")
        f.write(f";   R0 = Pointer to structure\n")
        f.write(f";   R1 = Buffer pointer\n")
        f.write(f";\n")
        f.write(f"; Exit:\n")
        f.write(f";   R1 = Updated buffer pointer\n")
        f.write(f";-\n")
        self._begin_routine(f)
        emit_line(f, f"{helper_name}:", "", "", "")
        emit_line(f, "", "PUSH", "<R2,R3,R4>")
        
        offset = 0
        for field in struct.fields:
            type_name = field.type_info.name
            f.write(f"; {field.name}: {type_name}\n")
            
            if type_name == 'DWORD':
                emit_line(f, "", "MOV", f"{offset}(R0),R2")
                emit_line(f, "", "MOV", f"{offset+2}(R0),R3")
                emit_line(f, "", "MOV", "R2,(R1)+")
                emit_line(f, "", "MOV", "R3,(R1)+")
                offset += 4
            
            elif field.type_info.is_pointer:
                emit_line(f, "", "MOV", f"{offset}(R0),R2", "Pointer")
                emit_line(f, "", "MOV", "R2,(R1)+", "Store referent ID")
                emit_line(f, "", "CLR", "(R1)+")
                offset += 2
            
            else:
                emit_line(f, "", "MOV", f"{offset}(R0),(R1)+")
                offset += 2
        
        emit_line(f, "", "POP", "<R4,R3,R2>")
        emit_line(f, "", "RETURN")
        f.write(f"\n")
    
    def _write_response_table(self, f, operation: IDLOperation):
        """Write main response parser table"""
        if self._get_hybrid_spec(operation):
            self._write_hybrid_response_table(f, operation)
            return

        f.write(f"; Main response table for {operation.name}\n")
        f.write(f"{self._table_name(operation.name)}:\n")
        
        # The response entry already skips the RPC header (RPCSKL = 24.).
        f.write(f"\t; RPC header and stub header already skipped\n\n")
        
        # Parse output parameters
        f.write(f"\t; Parse output parameters\n")
        for param in operation.parameters:
            if 'out' in param.attributes or 'in,out' in param.attributes:
                self._write_parameter(f, param)
        
        # Return value
        if operation.return_type != 'void':
            f.write(f"\t; Return value\n")
            f.write(f"\tNDRLNG\t\t\t; {operation.return_type}\n")
        
        f.write(f"\tNDREND\n\n")

    def _write_hybrid_response_table(self, f, operation: IDLOperation):
        """Write response table that drives the hybrid NETR output buffer"""
        hybrid_spec = self._get_hybrid_spec(operation)
        if not hybrid_spec:
            return
        f.write(f"; Main response table for {operation.name} (hybrid output)\n")
        f.write(f"\tNDRTBL\t{self._table_name(operation.name)}\n")
        f.write(f"\t; RPC header and stub header already skipped\n\n")
        f.write(f"\tNDRCMT\t<Parse InfoStruct (union container)>\n")
        self._write_union_container_table(f, hybrid_spec)
        f.write(f"\n")

        # Flush deferred referents before parsing trailing output parameters
        f.write(f"\tNDRRFL\n")
        f.write(f"\n")

        f.write(f"\tNDRCMT\t<Parse remaining output parameters>\n")
        for param in operation.parameters:
            if param.name == 'InfoStruct':
                continue
            if 'out' in param.attributes or 'in,out' in param.attributes:
                out_sym = hybrid_spec['field_map'].get(param.name)
                if out_sym and param.type_info.is_pointer:
                    is_out_only = ('out' in param.attributes) and ('in' not in param.attributes)
                    is_dword_ptr = 'DWORD' in param.type_info.name.upper()
                    use_ref_ptr = is_out_only and is_dword_ptr and getattr(param, 'pointer_default_applied', False)
                    if not use_ref_ptr:
                        f.write(f"\tRPCREF\t\t\t; {param.name} referent\n")
                    f.write(f"\tNDRLNG\tACT.ST,{out_sym}\t; {param.name}\n")
                elif out_sym:
                    f.write(f"\tNDRLNG\tACT.ST,{out_sym}\t; {param.name}\n")
                else:
                    self._write_parameter(f, param)

        if operation.return_type != 'void':
            f.write(f"\t; Return value\n")
            f.write(f"\tNDRLNG\tACT.ST,{hybrid_spec['status_sym']}\t; {operation.return_type}\n")

        f.write(f"\tNDREND\n\n")

    def _write_union_container_table(self, f, hybrid_spec: Dict):
        """Emit table entries for union containers (Level/Entries/Array)."""
        level_sym = hybrid_spec['symbols'][0][0]
        f.write(f"\tNDRCMT\t<InfoStruct referent>\n")
        f.write(f"\tRPCREF\n")
        f.write(f"\tRPCLVL\tACT.LV,{level_sym}\n")
        f.write(f"\tNDRCMT\t<Container referent>\n")
        f.write(f"\tRPCREF\n")
        f.write(f"\tRPCCNT\tACT.CN,{hybrid_spec['entries_sym']}\n")
        f.write(f"\tNDRCMT\t<Array pointer referent>\n")
        f.write(f"\tRPCREF\n")
        # An empty list has a NULL array pointer: no MaxCount, no elements
        skip = 2 if hybrid_spec.get('array_conformant_only', False) else 4
        f.write(f"\tNDRSKZ\t{skip}.\t; none of the following when EntriesRead is 0\n")
        f.write(f"\tRPCMAX\n")
        if not hybrid_spec.get('array_conformant_only', False):
            f.write(f"\tRPCOFF\n")
            f.write(f"\tRPCACT\n")
        union_name = hybrid_spec['union_name']
        disp_name = self._dispatch_table_name(union_name)
        f.write(f"\tNDRUNN\t{disp_name}\t; Union elements\n")
    
    def _write_parameter(self, f, param: IDLField):
        """Write parser code for a parameter"""
        type_name = param.type_info.name

        # Prefer handling pointer typedefs like 'LPTYPE' first so we
        # resolve the base structure name (avoid emitting table names
        # derived from pointer-typedef symbols like 'LPSHARE_...').
        if type_name.startswith('LP') and type_name[2:] in self.interface.structs:
            # Pointer typedef
            base_type = type_name[2:]
            f.write(f"\t; {param.name}: {type_name}\n")
            f.write(f"\tNDRSTR\t{self._struct_table_name(base_type)}\n")

        # Check if it's a known structure (non-pointer or direct struct name)
        elif type_name in self.interface.structs:
            struct = self.interface.structs[type_name]
            if param.type_info.is_pointer:
                # It's a pointer to a structure - may need referent
                f.write(f"\t; {param.name}: {type_name} *\n")
                f.write(f"\tNDRSTR\t{self._struct_table_name(type_name)}\n")
            else:
                f.write(f"\t; {param.name}: {type_name}\n")
                f.write(f"\tNDRSTR\t{self._struct_table_name(type_name)}\n")
        
        elif 'DWORD' in type_name:
            f.write(f"\t; {param.name}: DWORD\n")
            if param.type_info.is_pointer:
                f.write(f"\tNDRLNG\t\t\t; Pointer/value\n")
            else:
                f.write(f"\tNDRLNG\n")
        
        else:
            f.write(f"\t; {param.name}: {type_name}\n")
            f.write(f"\t; TODO: Unknown type\n")
    
    def _write_helper_tables(self, f, operation: IDLOperation):
        """Write helper tables for structures"""
        f.write(f"; Structure parser tables\n\n")

        hybrid_spec = self._get_hybrid_spec(operation)
        if hybrid_spec and hybrid_spec.get('dispatch_cases'):
            table_to_struct = {
                self._struct_table_name(name): name for name in self.interface.structs
            }
            for name in self.interface.structs:
                lp_name = f"LP{name}"
                table_to_struct[self._struct_table_name(lp_name)] = name
            union_name = hybrid_spec['union_name']
            disp_name = self._dispatch_table_name(union_name)
            f.write(f"; Dispatch table for {union_name}\n")
            f.write(f"\tNDRTBL\t{disp_name}\n")
            for case_num, table_name in hybrid_spec['dispatch_cases']:
                struct_name = table_to_struct.get(table_name, table_name)
                f.write(f"\tNDRDUN\t{self._fmt_dec(case_num)}, {table_name}\t; {struct_name}\n")
            f.write(f"\tNDRDEN\n\n")

        # Find all structures referenced by this operation
        referenced_structs = set()
        for param in operation.parameters:
            if 'out' in param.attributes or 'in,out' in param.attributes:
                self._find_referenced_structs(param.type_info.name, referenced_structs)
        
        # The hybrid response table walks only the dispatched element
        # structures; the enum struct and the containers are decoded by the
        # table itself, so tables for them would be dead data.
        if hybrid_spec and hybrid_spec.get('dispatch_cases'):
            used = set()
            for _, table_name in hybrid_spec['dispatch_cases']:
                struct_name = table_to_struct.get(table_name)
                if struct_name:
                    used.add(struct_name)
            referenced_structs = {n for n in referenced_structs
                                  if self.interface.structs.get(n) is not None
                                  and any(self.interface.structs[n] is self.interface.structs.get(u)
                                          for u in used)}

        # Generate table for each structure
        for struct_name in sorted(referenced_structs):
            if struct_name in self.interface.structs:
                self._write_struct_table(f, self.interface.structs[struct_name])
    
    def _find_referenced_structs(self, type_name: str, referenced: set):
        """Recursively find all referenced structures"""
        clean = type_name.replace('*', '').strip()
        if type_name.startswith('LP'):
            type_name = type_name[2:]
        
        if clean in self.interface.unions:
            union = self.interface.unions[clean]
            for field in union.cases.values():
                self._find_referenced_structs(field.type_info.name, referenced)
            return

        if clean in self.interface.structs:
            if clean not in referenced:
                referenced.add(clean)
                # Recursively check fields
                struct = self.interface.structs[clean]
                for field in struct.fields:
                    self._find_referenced_structs(field.type_info.name, referenced)
    
    def _write_struct_table(self, f, struct: IDLStruct):
        """Write parser table for a structure"""
        f.write(f"; Structure: {struct.name}\n")
        f.write(f"\tNDRTBL\t{self._struct_table_name(struct.name)}\n")
        offset = 0
        for field in struct.fields:
            self._write_struct_field_enhanced(f, field, offset)
            offset += self._calculate_field_size(field)

        # No NDRPAD: a native pad is not wire data (NDRPAD skips input bytes)
        f.write(f"\tNDREND\n\n")

    def _calculate_field_size(self, field: IDLField) -> int:
        """Calculate field size in bytes for output layout."""
        type_name = field.type_info.name
        is_ptr_name = (
            type_name.startswith('LP') and type_name[2:] in self.interface.structs
        ) or (
            type_name.startswith('P') and type_name[1:] in self.interface.structs
        )
        if field.type_info.is_pointer or field.type_info.is_string or is_ptr_name:
            return 2
        if type_name in ('DWORD', 'unsigned long', 'NET_API_STATUS'):
            return 4
        if type_name in self.interface.unions:
            return self._union_case_size(self.interface.unions[type_name]) or 2
        return 2

    def _write_struct_field_enhanced(self, f, field: IDLField, offset: int):
        """Write parser code for a structure field with offsets."""
        type_name = field.type_info.name
        f.write(f"\tNDRFLD\t<{field.name}>,<{type_name}>\n")

        # Array of structures via size_is
        if field.type_info.size_is and (field.type_info.is_pointer or type_name.startswith('LP')):
            base_type = self._resolve_struct_name(type_name)
            if base_type and base_type in self.interface.structs:
                f.write(f"\tRPCREF\tACT.DA,{offset}.\n")
                f.write(f"\tRPCARR\t{self._struct_table_name(base_type)}\n")
                return

        if field.type_info.is_string and 'wchar_t' in type_name:
            f.write(f"\tRPCREF\tACT.DA,{offset}.\n")
            return

        if type_name in ('DWORD', 'unsigned long', 'NET_API_STATUS'):
            f.write(f"\tNDRLNG\tACT.ST,{offset}.\n")
            return

        if type_name in self.interface.unions:
            f.write(f"\tNDRLNG\tACT.ST,{offset}.\n")
            return

        if type_name in self.interface.structs:
            if field.type_info.is_pointer:
                f.write(f"\tRPCREF\t\t\t\n")
                f.write(f"\tNDRSTR\t{self._struct_table_name(type_name)}\n")
            else:
                f.write(f"\tNDRSTR\t{self._struct_table_name(type_name)}\n")
            return

        if type_name.startswith('LP'):
            f.write(f"\tRPCREF\t\t\t\n")
            return

        f.write(f"\tNDRWRD\tACT.ST,{offset}.\n")
    
    # ------------------------------------------------------------------
    # Server side: SD (decode request) and SE (encode response)
    # ------------------------------------------------------------------
    # The server never uses the table-driven NDRPAR on untrusted bytes:
    # SD and SE are straight-line code over the bounded NDRSTM cursor
    # routines (NSRLNG/NSRSTR for input, NSWLNG/NSWREF/NSWSTR for output),
    # so every read and write is checked against the stub limit first.
    #
    # Native representations (one per direction, shared with the client):
    #   request   the parameter block NETRnn (what NSESQ encodes, what NSESD
    #             fills in), with the structures it points to in a caller
    #             supplied workspace (NETWxx offsets in the .inc)
    #   response  the hybrid output area NETRLV.. + data area (what NSESR
    #             decodes, what NSESE encodes)
    #
    # Code shape: the body of each stub is a local subroutine that returns
    # carry set with R0 = ERR.xx straight away (BCC over a RETURN), so no
    # branch has to reach a far exit label and the 8-bit branch range is
    # never an issue; the public entry only owns the frame.

    def _dword_name(self, type_name: str) -> bool:
        return type_name in ('DWORD', 'unsigned long', 'NET_API_STATUS')

    def _server_plan(self, operation: IDLOperation) -> Dict:
        """Classify the parameters and the enum union; raise on shapes the
        server generator does not handle (there is no silent fallback)."""
        hybrid = self._get_hybrid_spec(operation)
        if not hybrid:
            raise ValueError(f"{operation.name}: server stubs need the enum/union response shape")
        steps = []          # request decode steps in wire order
        for i, p in enumerate(operation.parameters):
            ia = 'in' in p.attributes
            oa = 'out' in p.attributes
            tname = p.type_info.name
            sym = f"{self.stem}{i:02d}"
            resolved = self._resolve_struct_name(tname)
            explicit_unique = 'unique' in p.attributes and not getattr(p, 'pointer_default_applied', False)
            if ia and p.type_info.is_string and not oa:
                steps.append(('str', p, sym, explicit_unique))
            elif ia and oa and resolved and self.interface.structs[resolved] is hybrid['enum_struct']:
                steps.append(('enum', p, sym, False))
            elif ia and not oa and self._dword_name(tname) and not p.type_info.is_pointer:
                steps.append(('dw', p, sym, False))
            elif oa and not ia and 'DWORD' in tname.upper() and p.type_info.is_pointer:
                steps.append(('dwout', p, sym, False))
            elif ia and oa and 'DWORD' in tname.upper() and p.type_info.is_pointer and explicit_unique:
                steps.append(('dwio', p, sym, False))
            else:
                raise ValueError(f"{operation.name}: parameter {p.name}: shape not supported by the server generator")
        union = self.interface.unions[hybrid['union_name']]
        arms = []
        layouts = set()
        for case_val, case_field in union.cases.items():
            case_num = int(case_val, 0)
            cont_name = self._resolve_struct_name(case_field.type_info.name)
            cont = self.interface.structs[cont_name]
            ent = next(fl for fl in cont.fields if fl.name.lower() == 'entriesread')
            buf = next(fl for fl in cont.fields if fl.type_info.size_is == ent.name)
            elem_name = self._resolve_struct_name(buf.type_info.name)
            elem = self.interface.structs[elem_name]
            cpre = self._struct_prefix_for_offsets(cont.name)
            epre = self._struct_prefix_for_offsets(elem.name)
            off = 0
            cfields = {}
            for fl in cont.fields:
                cfields[fl.name] = off
                off += self._calculate_field_size(fl)
            layouts.add((cfields[ent.name], cfields[buf.name]))
            efields = []
            off = 0
            for fl in elem.fields:
                sz = self._calculate_field_size(fl)
                sym = f"{epre}{self._suffix_for_field(fl.name)}"
                if fl.type_info.is_pointer and fl.type_info.is_string and 'wchar_t' in fl.type_info.name:
                    efields.append(('str', sym, off))
                elif self._dword_name(fl.type_info.name) and not fl.type_info.is_pointer:
                    efields.append(('dw', sym, off))
                else:
                    raise ValueError(f"{operation.name}: element field {fl.name}: shape not supported")
                off += sz
            arms.append({
                'case': case_num, 'cont': cont,
                'ent_sym': f"{cpre}{self._suffix_for_field(ent.name)}",
                'elem_size_sym': f"{epre}SZ", 'efields': efields,
            })
        if len(layouts) != 1:
            raise ValueError(f"{operation.name}: containers differ in layout; the server decoder needs one shared layout")
        return {'hybrid': hybrid, 'steps': steps, 'arms': arms}

    def _native_size(self, struct: IDLStruct) -> int:
        off = 0
        for fl in struct.fields:
            off += self._calculate_field_size(fl)
        return (off + 1) & ~1

    def _server_workspace(self, operation: IDLOperation, plan: Dict) -> Dict:
        """Workspace layout (bytes) NSESD fills: name, enum struct, container,
        resume handle, total entries.  Sizes come from the native layout."""
        base = self.stem + 'W'
        enum_param = next(p for k, p, s, u in plan['steps'] if k == 'enum')
        enum_struct = self.interface.structs[self._resolve_struct_name(enum_param.type_info.name)]
        cont_size = max(self._native_size(a['cont']) for a in plan['arms'])
        name_len = 66
        ws = {}
        cur = 0
        for key, sz in (('SN', name_len), ('EI', self._native_size(enum_struct)),
                        ('CN', cont_size), ('RH', 4), ('TE', 4)):
            ws[key] = (f"{base}{key}", cur, sz)
            cur += sz
        ws['SZ'] = (f"{base}SZ", cur, 0)
        ws['SL'] = (f"{base}SL", name_len, 0)
        ws['enum_pre'] = self._struct_prefix_for_offsets(enum_struct.name)
        ws['enum_struct'] = enum_struct
        return ws

    def _write_server_inc(self, f, operation: IDLOperation):
        """Append the SD workspace layout to the .inc."""
        try:
            plan = self._server_plan(operation)
        except ValueError:
            return
        ws = self._server_workspace(operation, plan)
        f.write("\n; Server request workspace (NSESD fills it; the caller supplies\n")
        f.write(f"; {ws['SZ'][0]} bytes, word aligned): the structures that the parameter\n")
        f.write("; block pointers refer to.  Cleared by NSESD.\n")
        f.write(";--------------------------------------------------------------------\n")
        for key, what in (('SN', 'ServerName ASCIZ'), ('EI', 'SHARE_ENUM_STRUCT'),
                          ('CN', 'info container'), ('RH', 'ResumeHandle DWORD'),
                          ('TE', 'TotalEntries DWORD')):
            sym, off, sz = ws[key]
            f.write(f"{sym}\t=\t{off}.\t; {what} ({sz} bytes)\n")
        f.write(f"{ws['SL'][0]}\t=\t{ws['SL'][1]}.\t; ServerName capacity (characters + NUL)\n")
        f.write(f"{ws['SZ'][0]}\t=\t{ws['SZ'][1]}.\t; Workspace size (bytes)\n")

    # -- small emit helpers -------------------------------------------------
    def _lab(self, f, name: str):
        f.write(f"{name}:\n")

    def _chk(self, f):
        """Return at once, C set and R0 = ERR.xx, when the call just made failed."""
        ok = self._next_local_label()
        emit_line(f, "", "BCC", ok)
        emit_line(f, "", "RETURN", "")
        self._lab(f, ok)

    def _call(self, f, routine: str, comment: str = ""):
        emit_line(f, "", "CALL", routine, comment)
        self._chk(f)

    def _clear_words(self, f, ptr_reg: str, size_sym: str, what: str):
        lp = self._next_local_label()
        emit_line(f, "", "MOV", f"{ptr_reg},R0", what)
        emit_line(f, "", "MOV", f"#{size_sym}/2,R1")
        self._lab(f, lp)
        emit_line(f, "", "CLR", "(R0)+")
        emit_line(f, "", "SOB", f"R1,{lp}")

    def _fail(self, f, code: str):
        emit_line(f, "", "MOV", f"#{code},R0")
        emit_line(f, "", "SEC", "")
        emit_line(f, "", "RETURN", "")

    def _write_sd(self, f, operation: IDLOperation, plan: Dict):
        ws = self._server_workspace(operation, plan)
        stub = self._stub_symbol('D')
        body = stub[:5] + 'B'
        pz = f"{self.stem}Z"
        self._begin_routine(f)
        f.write(f"   .SBTTL\t{stub} - {operation.name} Server Request Decoder\n\n")
        f.write(f"; Decodes the NDR request stub of {operation.name} (opnum {operation.opnum}) into\n")
        f.write("; the native parameter block.  Every read is bounds checked (NDRSTM).\n;\n")
        f.write("; Entry:\n;   R1 = stub address (even), R2 = stub length\n")
        f.write(f";   R3 = parameter block ({pz} bytes, cleared here)\n")
        f.write(f";   R4 = workspace ({ws['SZ'][0]} bytes, word aligned, cleared here)\n")
        f.write("; Exit:\n;   C clear: parameter block filled, its pointers refer to the workspace\n")
        f.write(";   C set:   R0 = ERR.OV truncated, ERR.BD inconsistent count or discriminant,\n")
        f.write(";            ERR.SL name too long, ERR.UT unsupported (a Level without an arm,\n")
        f.write(";            a client-supplied array)\n;\n")
        self._lab(f, f"{stub}:")
        emit_line(f, "", "PUSH", "<R5,R4,R3>")
        emit_line(f, "", "SUB", "#NSSZ,SP", "stream control block")
        emit_line(f, "", "MOV", "SP,R5")
        emit_line(f, "", "MOV", "R1,R0", "stub address")
        emit_line(f, "", "MOV", "R2,R1", "stub length")
        emit_line(f, "", "CALL", "NSINI")
        emit_line(f, "", "BCS", "90$")
        emit_line(f, "", "CALL", body)
        emit_line(f, "", "BCS", "90$")
        emit_line(f, "", "ADD", "#NSSZ,SP")
        emit_line(f, "", "POP", "<R3,R4,R5>")
        emit_line(f, "", "CLC", "")
        emit_line(f, "", "RETURN", "")
        self._lab(f, "90$")
        emit_line(f, "", "ADD", "#NSSZ,SP")
        emit_line(f, "", "POP", "<R3,R4,R5>")
        emit_line(f, "", "SEC", "")
        emit_line(f, "", "RETURN", "")
        f.write("\n")
        self._lab(f, body)
        f.write("; Clear the parameter block and the workspace: no stale byte is ever used\n")
        self._clear_words(f, "R3", pz, "parameter block")
        self._clear_words(f, "R4", ws['SZ'][0], "workspace")
        for kind, p, sym, uniq in plan['steps']:
            f.write(f"\n; {p.name}\n")
            if kind == 'str':
                skip = self._next_local_label()
                if uniq:
                    self._call(f, "NSRLNG", "referent")
                    emit_line(f, "", "BIS", "R1,R0")
                    emit_line(f, "", "BEQ", skip, "NULL: leave the pointer 0")
                sn = ws['SN'][0]
                emit_line(f, "", "MOV", "R4,R0")
                if ws['SN'][1]:
                    emit_line(f, "", "ADD", f"#{sn},R0")
                emit_line(f, "", "MOV", f"#{ws['SL'][0]},R1")
                self._call(f, "NSRSTR", "bounded UCS-2 -> ASCIZ")
                if ws['SN'][1]:
                    emit_line(f, "", "MOV", "R4,R0")
                    emit_line(f, "", "ADD", f"#{sn},R0")
                    emit_line(f, "", "MOV", f"R0,{sym}(R3)")
                else:
                    emit_line(f, "", "MOV", f"R4,{sym}(R3)", "ServerName -> workspace")
                self._lab(f, skip)
            elif kind == 'enum':
                struct = ws['enum_struct']
                pre = ws['enum_pre']
                lv_sym = f"{pre}LV"
                sh_sym = next(f"{pre}{self._suffix_for_field(fl.name)}" for fl in struct.fields
                              if fl.type_info.name in self.interface.unions)
                ei = ws['EI'][0]
                bad = self._next_local_label()
                ut = self._next_local_label()
                nxt = self._next_local_label()
                self._call(f, "NSRLNG", "Level")
                emit_line(f, "", "MOV", "R4,R2")
                emit_line(f, "", "ADD", f"#{ei},R2")
                emit_line(f, "", "MOV", f"R0,{lv_sym}(R2)")
                emit_line(f, "", "MOV", f"R1,{lv_sym}+2(R2)")
                emit_line(f, "", "MOV", f"R2,{sym}(R3)", "InfoStruct -> workspace")
                self._call(f, "NSRLNG", "union discriminant")
                emit_line(f, "", "MOV", "R4,R2")
                emit_line(f, "", "ADD", f"#{ei},R2")
                emit_line(f, "", "CMP", f"R0,{lv_sym}(R2)")
                emit_line(f, "", "BNE", bad, "must equal Level")
                emit_line(f, "", "CMP", f"R1,{lv_sym}+2(R2)")
                emit_line(f, "", "BNE", bad)
                emit_line(f, "", "TST", "R1")
                emit_line(f, "", "BNE", ut)
                ok = self._next_local_label()
                for idx, arm in enumerate(plan['arms']):
                    if arm['case'] == 0:
                        emit_line(f, "", "TST", "R0")
                    else:
                        emit_line(f, "", "CMP", f"R0,#{arm['case']}.")
                    if idx == len(plan['arms']) - 1:
                        emit_line(f, "", "BNE", ut, "Level without an arm")
                    else:
                        emit_line(f, "", "BEQ", ok)
                self._lab(f, ok)
                nocont = self._next_local_label()
                self._call(f, "NSRLNG", "container referent")
                emit_line(f, "", "BIS", "R1,R0")
                emit_line(f, "", "BEQ", nocont, "NULL container: union pointer stays 0")
                emit_line(f, "", "MOV", "R4,R0")
                emit_line(f, "", "ADD", f"#{ws['CN'][0]},R0")
                emit_line(f, "", "MOV", "R4,R2")
                emit_line(f, "", "ADD", f"#{ei},R2")
                emit_line(f, "", "MOV", f"R0,{sh_sym}(R2)", "union pointer -> container")
                ent = plan['arms'][0]['ent_sym']
                self._call(f, "NSRLNG", "EntriesRead")
                emit_line(f, "", "MOV", "R4,R2")
                emit_line(f, "", "ADD", f"#{ws['CN'][0]},R2")
                emit_line(f, "", "MOV", f"R0,{ent}(R2)")
                emit_line(f, "", "MOV", f"R1,{ent}+2(R2)")
                self._call(f, "NSRLNG", "Buffer referent")
                emit_line(f, "", "BIS", "R1,R0")
                emit_line(f, "", "BNE", ut, "a client-supplied array is not accepted")
                emit_line(f, "", "BR", nxt)
                self._lab(f, bad)
                self._fail(f, "ERR.BD")
                self._lab(f, ut)
                self._fail(f, "ERR.UT")
                self._lab(f, nocont)
                self._lab(f, nxt)
            elif kind == 'dw':
                self._call(f, "NSRLNG")
                emit_line(f, "", "MOV", f"R0,{sym}(R3)")
                emit_line(f, "", "MOV", f"R1,{sym}+2(R3)")
            elif kind == 'dwout':
                emit_line(f, "", "MOV", "R4,R0")
                emit_line(f, "", "ADD", f"#{ws['TE'][0]},R0")
                emit_line(f, "", "MOV", f"R0,{sym}(R3)", "[out] DWORD -> workspace")
            elif kind == 'dwio':
                skip = self._next_local_label()
                self._call(f, "NSRLNG", "referent")
                emit_line(f, "", "BIS", "R1,R0")
                emit_line(f, "", "BEQ", skip, "NULL: pointer stays 0")
                self._call(f, "NSRLNG", "value")
                emit_line(f, "", "MOV", "R4,R2")
                emit_line(f, "", "ADD", f"#{ws['RH'][0]},R2")
                emit_line(f, "", "MOV", "R0,(R2)")
                emit_line(f, "", "MOV", "R1,2(R2)")
                emit_line(f, "", "MOV", f"R2,{sym}(R3)")
                self._lab(f, skip)
        f.write("\n; Trailing bytes after the last parameter are padding: ignored\n")
        emit_line(f, "", "CLC", "")
        emit_line(f, "", "RETURN", "")
        f.write("\n")

    def _write_se(self, f, operation: IDLOperation, plan: Dict):
        hy = plan['hybrid']
        stub = self._stub_symbol('E')
        body = stub[:5] + 'B'
        fm = hy['field_map']
        lv = hy['symbols'][0][0]
        en = hy['entries_sym']
        da = hy['data_sym']
        st = hy['status_sym']
        total_sym = next((fm[p.name] for k, p, s, u in plan['steps'] if k == 'dwout'), None)
        resume_sym = next((fm[p.name] for k, p, s, u in plan['steps'] if k == 'dwio'), None)
        # frame behind the stream block: native result is R4; pdu, context,
        # element pointer and remaining count live in the frame
        fr_pdu, fr_ctx, fr_dsc = 8, 10, 12
        frsz = 14
        self._begin_routine(f)
        f.write(f"   .SBTTL\t{stub} - {operation.name} Server Response Encoder\n\n")
        f.write("; Encodes the native result (the hybrid output area NSESR fills) as the\n")
        f.write(f"; NDR response of {operation.name}, RPC header included (RPCRSI/RPCRSF).\n")
        f.write("; Every write is bounds checked (NDRSTM).  A [unique] [in,out] handle is\n")
        f.write("; always sent as a present pointer.  The caller guarantees the element array\n")
        f.write(f"; ({da} -> first element, {hy['size_sym']} is the fixed area) holds\n")
        f.write(f"; {en} elements of the size of the Level's SHARE_INFO.\n;\n")
        f.write("; Entry:\n;   R0 = RPC context (call id and context id from the request)\n")
        f.write(";   R1 = native result\n")
        f.write(";   R2 = response PDU buffer (word aligned), R3 = its capacity\n")
        f.write("; Exit:\n;   C clear: R0 = PDU length (frag length)\n")
        f.write(";   C set:   R0 = ERR.OV does not fit, ERR.BD inconsistent result\n;\n")
        self._lab(f, f"{stub}:")
        emit_line(f, "", "PUSH", "<R5,R4,R3>")
        emit_line(f, "", "SUB", f"#{frsz}.,SP", "stream block + frame")
        emit_line(f, "", "MOV", "SP,R5")
        emit_line(f, "", "MOV", "R1,R4", "R4 = native result")
        emit_line(f, "", "MOV", f"R2,{fr_pdu}.(R5)")
        emit_line(f, "", "MOV", f"R0,{fr_ctx}.(R5)")
        emit_line(f, "", "CALL", "RPCRSI", "header; R2 = stub area, R3 = room")
        emit_line(f, "", "BCS", "90$")
        emit_line(f, "", "MOV", "R2,R0")
        emit_line(f, "", "MOV", "R3,R1")
        emit_line(f, "", "CALL", "NSINI")
        emit_line(f, "", "BCS", "90$")
        emit_line(f, "", "MOV", f"{fr_ctx}.(R5),R0")
        emit_line(f, "", "MOV", "RPCRI(R0),NS.REF(R5)", "first referent id")
        emit_line(f, "", "CALL", body)
        emit_line(f, "", "BCS", "90$")
        emit_line(f, "", "MOV", "NS.PTR(R5),R1")
        emit_line(f, "", "SUB", "NS.BAS(R5),R1", "stub length")
        emit_line(f, "", "MOV", f"{fr_ctx}.(R5),R0")
        emit_line(f, "", "MOV", f"{fr_pdu}.(R5),R2")
        emit_line(f, "", "CALL", "RPCRSF", "frag length, alloc hint; R0 = PDU length")
        emit_line(f, "", "BCS", "90$")
        emit_line(f, "", "ADD", f"#{frsz}.,SP")
        emit_line(f, "", "POP", "<R3,R4,R5>")
        emit_line(f, "", "CLC", "")
        emit_line(f, "", "RETURN", "")
        self._lab(f, "90$")
        emit_line(f, "", "ADD", f"#{frsz}.,SP")
        emit_line(f, "", "POP", "<R3,R4,R5>")
        emit_line(f, "", "SEC", "")
        emit_line(f, "", "RETURN", "")
        f.write("\n")

        def dw(sym):
            emit_line(f, "", "MOV", f"{sym}(R4),R0")
            emit_line(f, "", "MOV", f"{sym}+2(R4),R1")
            self._call(f, "NSWLNG")

        # ---- the body: Level, arm, remaining outputs, return value
        # The arms differ only in the structure of an element: one descriptor per arm (NSWARR) and one
        # container routine for all of them, instead of one unrolled routine per arm.
        desc_names = [f"{stub[:4]}T{chr(65 + i)}" for i in range(len(plan['arms']))]
        container = stub[:5] + 'A'
        self._lab(f, body)
        f.write("; Level and union discriminant\n")
        dw(lv)
        dw(lv)
        tail, do = self._next_local_label(), self._next_local_label()
        emit_line(f, "", "TST", f"{lv}+2(R4)")
        emit_line(f, "", "BNE", tail, "a wide level has no arm")
        for arm, name in zip(plan['arms'], desc_names):
            nxt = self._next_local_label()
            if arm['case'] == 0:
                emit_line(f, "", "TST", f"{lv}(R4)")
            else:
                emit_line(f, "", "CMP", f"{lv}(R4),#{arm['case']}.")
            emit_line(f, "", "BNE", nxt)
            emit_line(f, "", "MOV", f"#{name},R2", f"arm {arm['case']}: its descriptor")
            emit_line(f, "", "BR", do)
            self._lab(f, nxt)
        emit_line(f, "", "BR", tail, "a Level without an arm")
        self._lab(f, do)
        self._call(f, container, "container and elements")
        self._lab(f, tail)
        f.write("\n; remaining [out] values and the return value\n")
        if total_sym:
            dw(total_sym)
        if resume_sym:
            emit_line(f, "", "MOV", "#1,R0")
            self._call(f, "NSWREF", "ResumeHandle: present")
            dw(resume_sym)
        dw(st)
        emit_line(f, "", "CLC", "")
        emit_line(f, "", "RETURN", "")
        f.write("\n")

        # ---- the container of an arm (R2 -> its descriptor), then the elements (NSWARR)
        self._begin_routine(f)
        f.write("; the container: referent, EntriesRead, Buffer referent, MaxCount, then the elements\n")
        self._lab(f, container)
        bad_en = self._next_local_label()
        empty = self._next_local_label()
        begin = self._next_local_label()
        emit_line(f, "", "BR", begin)
        self._lab(f, bad_en)
        self._fail(f, "ERR.BD")
        self._lab(f, empty)
        emit_line(f, "", "CLC", "")
        emit_line(f, "", "RETURN", "")
        self._lab(f, begin)
        emit_line(f, "", "MOV", f"R2,{fr_dsc}.(R5)", "the descriptor")
        emit_line(f, "", "MOV", "#1,R0")
        self._call(f, "NSWREF", "container referent (present)")
        dw(en)
        emit_line(f, "", "TST", f"{en}+2(R4)")
        emit_line(f, "", "BNE", bad_en, "EntriesRead above 16 bits")
        emit_line(f, "", "MOV", f"{en}(R4),R0")
        self._call(f, "NSWREF", "Buffer referent (NULL when empty)")
        emit_line(f, "", "TST", f"{en}(R4)")
        emit_line(f, "", "BEQ", empty)
        emit_line(f, "", "TST", f"{da}(R4)")
        emit_line(f, "", "BEQ", bad_en, "elements promised, no data")
        emit_line(f, "", "MOV", f"{en}(R4),R0")
        emit_line(f, "", "CLR", "R1")
        self._call(f, "NSWLNG", "MaxCount")
        emit_line(f, "", "MOV", f"{da}(R4),R0", "the first element")
        emit_line(f, "", "MOV", f"{en}(R4),R1", "how many")
        emit_line(f, "", "MOV", f"{fr_dsc}.(R5),R2")
        emit_line(f, "", "JMP", "NSWARR", "both passes; the carry is theirs")
        f.write("\n")

        # ---- the descriptors (read-only data, a psect of its own: doc/idl2ndr.md 8)
        f.write(f"; descriptors of the elements: size, then kind (S string, D DWORD) and offset per field\n")
        f.write(f"\t.PSECT\t{self.stem}DT,D,RO\n")
        for arm, name in zip(plan['arms'], desc_names):
            f.write(f"{name}:\t.WORD\t{arm['elem_size_sym']}\n")
            for kind, sym, off in arm['efields']:
                f.write(f"\t.BYTE\t{ord('S' if kind == 'str' else 'D'):o},{sym}\n")
            f.write("\t.BYTE\t0\n\t.EVEN\n")
        f.write("\t.PSECT\tCODE,I,RO\n\n")

    def _write_server_module(self, f, operation: IDLOperation, plan: Dict):
        ver = (self.interface.version or '0.0').split('.')
        f.write(f"\t.TITLE\t{self.stub_prefix} - {operation.name} Server Stubs\n")
        f.write(f"\t.IDENT\t/V{ver[0]}.{ver[1] if len(ver) > 1 else '0'}/\n;\n")
        f.write(f"; Generated by idl2ndr.py version {VERSION}\n")
        self._traceability(f, operation, "server request decoder (SD), server response encoder (SE)")
        f.write(f"; Natural stems: SD, SE; allocated: {self._stub_symbol('D')}, {self._stub_symbol('E')}\n")
        f.write(f"; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n;\n")
        f.write("\t.INCLUDE\t/NDRLIB.INC/\n\t.INCLUDE\t/RPCLIB.INC/\n")
        f.write("\t.LIBRARY\t/LB:[1,1]BQTMAC/\n")
        write_mcall(f, ["PUSH", "POP", "RETURN", "CALL"])
        f.write(f"\t.INCLUDE /{self.include_name}.inc/\n\n")
        f.write("\t.PSECT\tCODE,I,RO\n\n")
        self._write_sd(f, operation, plan)
        self._write_se(f, operation, plan)
        f.write(".END\n")

    def _write_interface_module(self, f, operations):
        """Interface-wide server metadata (linked into the server only)."""
        name = self.interface.name
        base = name[:4].upper()
        uuid_str = (self.interface.uuid or '').replace('-', '')
        ub = [uuid_str[i:i + 2] for i in range(0, len(uuid_str), 2)]
        vp = (self.interface.version or '0.0').split('.')
        f.write(f"\t.TITLE\t{base}S - {name} server interface metadata\n")
        f.write(f"\t.IDENT\t/V{vp[0]}.{vp[1] if len(vp) > 1 else '0'}/\n;\n")
        f.write(f"; Generated by idl2ndr.py version {VERSION}\n")
        f.write(f"; Source IDL: {name}   UUID {self.interface.uuid}   version {self.interface.version}\n")
        f.write(f"; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n;\n")
        f.write("; The bind code compares the UUID and version; the dispatcher walks the\n")
        f.write("; operation table: opnum, decoder (SD), handler (SH), encoder (SE), the offset of the data\n")
        f.write("; area pointer in the response area.\n")
        f.write("; The handlers (SH) are supplied by the application.  Layout of the\n")
        f.write("; interface block (RPCLIB.INC IF.*): UUID, major, minor, ASCIZ address.\n;\n")
        if self.namer.acf and self.namer.acf.overlays():
            f.write("\t.LIBRARY\t/LB:[1,1]BQTMAC/\n\t.MCALL\tCALL, RETURN\n")
        f.write("; the data area offset of an operation is a symbol of its include file\n")
        for op in sorted(operations, key=lambda o: o.opnum):
            f.write(f"\t.INCLUDE\t/{self.namer.stem(op.name).lower()}.inc/\n")
        f.write("\n\t.PSECT\t$SVR,D,RO,LCL\n\n")
        f.write(f"{base}SU::\n\t.BYTE\t" + ",".join(f"{int(b, 16):03o}" for b in ub[:16]) + "\n")
        f.write(f"{base}SV::\n\t.WORD\t{int(vp[0])},{int(vp[1]) if len(vp) > 1 else 0}\t; major, minor\n")
        f.write(f"{base}SA::\n\t.ASCIZ\t/\\PIPE\\{name}/\t; secondary address (bind ack)\n\t.EVEN\n")
        f.write(f"{base}SO::\t\t\t; operation table, 0-terminated\n")
        ops = sorted(operations, key=lambda o: o.opnum)
        overlays = self.namer.acf.overlays() if self.namer.acf else {}
        for op in ops:
            pre = self.namer.stem(op.name) + 'S'
            rda = self.op_data_sym.get(op.name, '0')
            via = 'T' if op.name in overlays else ''
            f.write(f"\t.WORD\t{op.opnum}.,{pre}D{via},{pre}H{via},{pre}E{via},{rda}\t; {op.name}\n")
        f.write("\t.WORD\t0\n\n")
        tramp = [op for op in ops if op.name in overlays]
        if tramp:
            f.write("; An operation the ACF puts in an overlay segment (rsx_overlay) has CALL trampolines here: an overlay is\n")
            f.write("; loaded by a CALL to its entry point, never by an indirect jump to an address in the table.\n")
            f.write("\t.PSECT\tCODE,I,RO\n\n")
            for op in tramp:
                pre = self.namer.stem(op.name) + 'S'
                for role in 'DHE':
                    f.write(f"{pre}{role}T::\tCALL\t{pre}{role}\t; {op.name}, segment {overlays[op.name]}\n\tRETURN\n")
            f.write("\n")
        f.write(".END\n")

    def _table_name(self, op_name: str) -> str:
        """The response parser table of an operation: <stem>RTB (NSERTB)."""
        return self.namer.stem(op_name) + 'RTB'

    def _struct_table_name(self, struct_name: str) -> str:
        """Generate table name from structure name"""
        base = self._resolve_struct_name(struct_name)
        if base:
            struct_name = base
        # SHARE_INFO_1_CONTAINER -> SI1CTB
        parts = struct_name.split('_')
        if len(parts) > 1:
            # Take first letter of first few parts
            abbr = ''.join(p[0] for p in parts if p and not p.isdigit())
            # Add any numeric parts
            nums = ''.join(p for p in parts if p and p.isdigit())
            result = (abbr + nums)[:5] + 'TB'
            return result.upper()
        # Fallback for names without underscores
        return (struct_name[:5] + 'TB').upper()

# ============================================================================
# The "info" shape of an operation (doc/idl2ndr.md 8)
# ============================================================================
#
# Stub generator for operations of the "info" shape (used by tools/idl2ndr.py).
#
# The shape: [in] strings and DWORDs, ONE [out] union that is switched by one of the [in] DWORDs and whose arms are
# pointers to information structures, and a NET_API_STATUS return value.  In MS-SRVS: NetrShareGetInfo (SHARE_INFO),
# NetrServerGetInfo (SERVER_INFO), NetrFileGetInfo (FILE_INFO).
#
#         NET_API_STATUS NetrShareGetInfo(
#             [in,string,unique] SRVSVC_HANDLE ServerName,     -> 'str' (a referent id on the wire)
#             [in,string] WCHAR * NetName,                     -> 'str' (a top-level [ref] pointer: no referent id)
#             [in] DWORD Level,                                -> 'dw'
#             [out,switch_is(Level)] LPSHARE_INFO InfoStruct); -> the union
#
# Wire (NDR32): the request is the strings and the DWORD in order; the response is the union -- the discriminant, then
# the arm's referent id, then the information structure (DWORDs inline, a referent id for every string), then the
# deferred strings in field order -- and the status.
#
# Four roles are generated, one routine each, from the same description (doc/idl2ndr.md 4):
#
#     SQ  client request encoder    <stem>SQ   R0 = RPC context, R1 = parameter block, R2 = buffer, R3 = capacity
#     SR  client response decoder   <stem>SR   R0 = RPC context, R1 = response PDU, R2 = its length, R3 = response area
#     SD  server request decoder    <stem>SD   R1 = stub, R2 = its length, R3 = parameter block, R4 = workspace
#     SE  server response encoder   <stem>SE   R0 = RPC context, R1 = response area, R2 = PDU buffer, R3 = capacity
#
# all through the bounded stream routines of NDRSTM: nothing from the wire is trusted, every count is checked before it is
# used.  Arms whose structure holds a field these emitters cannot express (a security descriptor, an array) are left out
# and listed in the file headers; a Level without an arm is ERR.UT when decoded and a NULL arm when encoded (the handler
# answers it with an error status).
#
# The names (all RAD50, 6 characters at most) come from the stem the Namer allocated to the operation (<stem> below;
# NSG for NetrShareGetInfo): <stem>S = the module (<stem>SD <stem>SE <stem>SH <stem>SQ <stem>SR); parameter block <stem>00.. and
# <stem>Z; response area <stem>RLV <stem>RIP <stem>RST <stem>RDA <stem>RDZ <stem>RSZ; workspace <stem>W00.. <stem>WSL <stem>WSZ.

DWORDS = ('DWORD', 'unsigned long', 'NET_API_STATUS', 'LONG')
NSSZ_BYTES = 8                        # the stream control block (NDRLIB.INC NSSZ)
COLS = 78                             # a generated line is at most 80 columns (MACRO-11 programming rules)


def comment(f, text, lead='; '):
    """One comment line, wrapped to the column limit; the indentation of the text is kept."""
    if not text:
        f.write(lead.rstrip() + "\n")
        return
    ind = len(text) - len(text.lstrip())
    for ln in textwrap.wrap(text, width=COLS - len(lead), subsequent_indent=' ' * (ind + 2)) or ['']:
        f.write(lead + ln + "\n")


class InfoOp:
    """The plan and the emitters of one operation of the info shape."""

    def __init__(self, gen, operation, emit_line, write_mcall, version):
        self.g = gen
        self.op = operation
        self.itf = gen.interface
        self.emit_line = emit_line
        self.write_mcall = write_mcall
        self.version = version
        self.stem = gen.namer.stem(operation.name)      # allocated for the interface, see Namer
        self.pre = self.stem + 'S'          # <stem>S: the module's symbols (NSGSQ ...)
        self.plan = self._plan()

    # ------------------------------------------------------------------ plan
    def _is_dword(self, p):
        return p.type_info.name in DWORDS and not p.type_info.is_pointer

    def _plan(self):
        op, g = self.op, self.g
        if op.return_type not in ('NET_API_STATUS', 'DWORD'):
            raise ValueError(f"{op.name}: return type {op.return_type} is not a status")
        steps, union, switch = [], None, None
        for p in op.parameters:
            attrs = p.attributes
            ia, oa = 'in' in attrs, 'out' in attrs
            if ia and not oa and p.type_info.is_string:
                uniq = 'unique' in attrs and not getattr(p, 'pointer_default_applied', False)
                steps.append(('str', p, uniq))
            elif ia and not oa and self._is_dword(p):
                steps.append(('dw', p, False))
            elif oa and not ia and p.type_info.name.replace('*', '').strip() in self.itf.unions and union is None:
                union = self.itf.unions[p.type_info.name.replace('*', '').strip()]
                sw = next((re.search(r'switch_is\((\w+)\)', a) for a in attrs if a.startswith('switch_is')), None)
                switch = sw.group(1) if sw else None
            else:
                raise ValueError(f"{op.name}: parameter {p.name}: shape not supported by the info generator")
        if union is None or switch is None:
            raise ValueError(f"{op.name}: no [out,switch_is] union: not an info operation")
        sw_step = next((s for s in steps if s[1].name == switch and s[0] == 'dw'), None)
        if sw_step is None:
            raise ValueError(f"{op.name}: the switch {switch} is not an [in] DWORD")
        arms, skipped = [], []
        for case_val, case_field in union.cases.items():
            sname = g._resolve_struct_name(case_field.type_info.name)
            if not sname:
                skipped.append((case_val, f"{case_field.type_info.name}: not a structure"))
                continue
            struct = self.itf.structs[sname]
            pre = g._struct_prefix_for_offsets(struct.name)
            off, fields, bad = 0, [], None
            for fl in struct.fields:
                sz = g._calculate_field_size(fl)
                sym = f"{pre}{g._suffix_for_field(fl.name)}"
                if fl.type_info.is_pointer and fl.type_info.is_string and 'wchar_t' in fl.type_info.name:
                    fields.append(('str', sym, off))
                elif fl.type_info.name in DWORDS and not fl.type_info.is_pointer:
                    fields.append(('dw', sym, off))
                else:
                    bad = f"{fl.name} ({fl.type_info.name})"
                    break
                off += sz
            if bad:
                skipped.append((case_val, f"{struct.name}.{bad}"))
                continue
            names = [s for k, s, o in fields]
            if len(set(names)) != len(names):
                skipped.append((case_val, f"{struct.name}: field symbols are not unique"))
                continue
            arms.append({'case': int(case_val, 0), 'struct': struct, 'fields': fields, 'size': (off + 1) & ~1,
                         'size_sym': f"{pre}SZ"})
        if not arms:
            raise ValueError(f"{op.name}: no union arm of a supported structure")
        arms.sort(key=lambda a: a['case'])
        # native layouts
        blk, off = [], 0
        for i, (kind, p, uniq) in enumerate(steps):
            blk.append((f"{self.stem}{i:02d}", off, kind, p, uniq))
            off += 2 if kind == 'str' else 4
        wsl, wsoff, ws = 66, 0, []
        for sym, o, kind, p, uniq in blk:
            if kind == 'str':
                ws.append((f"{self.stem}W{sym[len(self.stem):]}", wsoff, sym))
                wsoff += wsl
        return {'steps': blk, 'switch': sw_step, 'union': union, 'arms': arms, 'skipped': skipped,
                'param_size': off, 'ws': ws, 'ws_size': wsoff, 'ws_cap': wsl,
                'info_size': max(a['size'] for a in arms)}

    # ----------------------------------------------------------------- files
    def file_names(self):
        s = self.stem.lower()
        n, o = self.g.namer, self.op.name
        for role in 'QRDEH':
            n.symbol(f"{self.pre}{role}", o)
        return {'inc': n.filename(f"{s}.inc", o), 'client': n.filename(f"{s}c.mac", o),
                'server': n.filename(f"{s}s.mac", o)}

    def generate(self, outdir: Path):
        names = self.file_names()
        out = []
        for key, writer in (('inc', self.write_inc), ('client', self.write_client), ('server', self.write_server)):
            path = outdir / names[key]
            with path.open('w') as f:
                writer(f)
            out.append(str(path))
        return out

    # ------------------------------------------------------------- reporting
    def header(self, f, what, roles):
        p = self.plan
        f.write(f";\n; Generated by idl2ndr.py version {self.version}\n")
        f.write(f"; IDL interface: {self.itf.name}\n")
        f.write(f"; IDL operation: {self.op.name} (opnum {self.op.opnum}), shape: info (idl2ndr.py)\n")
        f.write(f"; Generated role: {what}\n")
        f.write(f"; Allocated stem: {self.stem}\n")
        comment(f, "Union arms: " + ', '.join(str(a['case']) for a in p['arms'])
                + ("; not generated: " + ", ".join(f"{c} ({why})" for c, why in p['skipped']) if p['skipped'] else ""))
        f.write(f"; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n;\n")

    # ------------------------------------------------------------------- inc
    def write_inc(self, f):
        p, g, st = self.plan, self.g, self.stem
        f.write(f"; Native layouts of {self.op.name} (opnum {self.op.opnum})\n")
        self.header(f, "native ABI (include file)", None)
        f.write(f"; Include in the client (SQ, SR) and the server (SD, SE, the handler {self.pre}H)\n\n")
        f.write("; Parameter block (the client fills it for SQ, SD fills it for the handler):\n")
        for sym, off, kind, par, uniq in p['steps']:
            what = ('WORD -> ASCIZ string' + (' (0 = NULL)' if uniq else '')) if kind == 'str' else f"{par.type_info.name} (low, high word)"
            f.write(f"{sym}\t=\t{off}.\t; {par.name} {what}\n")
        f.write(f"{st}Z\t=\t{p['param_size']}.\t; Parameter block size (bytes)\n\n")
        sw_sym = p['switch'][1]
        comment(f, "Response area (the handler fills it for SE, SR fills it for the client).  SR needs RDA and RDZ set:")
        f.write(f"{st}RLV\t=\t0.\t; {p['switch'][1].name} the Level (DWORD)\n")
        f.write(f"{st}RIP\t=\t4.\t; WORD -> native info structure (0 = none)\n")
        f.write(f"{st}RST\t=\t6.\t; Return status (DWORD)\n")
        f.write(f"{st}RDA\t=\t10.\t; WORD -> data area (SR builds the info here)\n")
        f.write(f"{st}RDZ\t=\t12.\t; WORD: size of the data area (bytes)\n")
        f.write(f"{st}RSZ\t=\t14.\t; Response area size (bytes)\n")
        f.write(f"{st}ISZ\t=\t{p['info_size']}.\t; The largest native information structure (bytes)\n\n")
        f.write("; Server decode workspace (SD clears and fills it; word aligned):\n")
        for sym, off, psym in p['ws']:
            f.write(f"{sym}\t=\t{off}.\t; ASCIZ string for {psym}\n")
        f.write(f"{st}WSL\t=\t{p['ws_cap']}.\t; capacity of each string (characters + NUL)\n")
        f.write(f"{st}WSZ\t=\t{p['ws_size']}.\t; Workspace size (bytes)\n")
        for arm in p['arms']:
            g._write_struct_field_offsets(f, arm['struct'])

    # ----------------------------------------------------- common emit bits
    def _routine(self, f, name, title, lines):
        self.g._begin_routine(f)
        f.write(f"   .SBTTL\t{name} - {self.op.name} {title}\n\n")
        for ln in lines:
            comment(f, ln)

    def _emit(self, f, op, operands="", comment=""):
        self.emit_line(f, "", op, operands, comment)

    def _prologue_exit(self, f, frame):
        g = self.g
        g._lab(f, "90$")
        # a number is decimal ("12."), a symbol stays a symbol: "NSSZ." would be a different, undefined, symbol
        size = frame if isinstance(frame, str) else f"{frame}."
        self._emit(f, "ADD", f"#{size},SP")
        self._emit(f, "POP", "<R3,R4,R5>")
        self._emit(f, "SEC")
        self._emit(f, "RETURN")
        f.write("\n")

    def _dw_write(self, f, base, sym, ind="R4"):
        g = self.g
        self._emit(f, "MOV", f"{sym}({ind}),R0")
        self._emit(f, "MOV", f"{sym}+2({ind}),R1")
        g._call(f, "NSWLNG")

    # ------------------------------------------------------------ server SD
    def _sd(self, f):
        p, g = self.plan, self.g
        stub, body = f"{self.pre}D", f"{self.pre}DB"
        st = self.stem
        self._routine(f, stub, "Server Request Decoder", [
            f"Decodes the NDR request stub of {self.op.name} (opnum {self.op.opnum}) into the native",
            "parameter block.  Every read is bounds checked (NDRSTM).", "",
            "Entry:", "  R1 = stub address (even), R2 = stub length",
            f"  R3 = parameter block ({st}Z bytes, cleared here)",
            f"  R4 = workspace ({st}WSZ bytes, word aligned, cleared here)",
            "Exit:", "  C clear: parameter block filled, its pointers refer to the workspace",
            "  C set:   R0 = ERR.OV truncated, ERR.BD inconsistent, ERR.SL name too long", ""])
        g._lab(f, f"{stub}:")
        self._emit(f, "PUSH", "<R5,R4,R3>")
        self._emit(f, "SUB", "#NSSZ,SP", "stream control block")
        self._emit(f, "MOV", "SP,R5")
        self._emit(f, "MOV", "R1,R0", "stub address")
        self._emit(f, "MOV", "R2,R1", "stub length")
        self._emit(f, "CALL", "NSINI")
        self._emit(f, "BCS", "90$")
        self._emit(f, "CALL", body)
        self._emit(f, "BCS", "90$")
        self._emit(f, "ADD", "#NSSZ,SP")
        self._emit(f, "POP", "<R3,R4,R5>")
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        self._prologue_exit(f, "NSSZ")
        g._lab(f, body)
        f.write("; Clear the parameter block and the workspace: no stale byte is ever used\n")
        g._clear_words(f, "R3", f"{st}Z", "parameter block")
        if p['ws_size']:
            g._clear_words(f, "R4", f"{st}WSZ", "workspace")
        wsmap = {psym: (wsym, off) for wsym, off, psym in p['ws']}
        for sym, off, kind, par, uniq in p['steps']:
            f.write(f"\n; {par.name}\n")
            if kind == 'str':
                wsym, wo = wsmap[sym]
                skip = g._next_local_label()
                if uniq:
                    g._call(f, "NSRLNG", "referent")
                    self._emit(f, "BIS", "R1,R0")
                    self._emit(f, "BEQ", skip, "NULL: leave the pointer 0")
                self._emit(f, "MOV", "R4,R0")
                if wo:
                    self._emit(f, "ADD", f"#{wsym},R0")
                self._emit(f, "MOV", f"#{st}WSL,R1")
                g._call(f, "NSRSTR", "bounded UCS-2 -> ASCIZ")
                self._emit(f, "MOV", "R4,R0")
                if wo:
                    self._emit(f, "ADD", f"#{wsym},R0")
                self._emit(f, "MOV", f"R0,{sym}(R3)", f"{par.name} -> workspace")
                g._lab(f, skip)
            else:
                g._call(f, "NSRLNG")
                self._emit(f, "MOV", f"R0,{sym}(R3)")
                self._emit(f, "MOV", f"R1,{sym}+2(R3)")
        f.write("\n; Trailing bytes after the last parameter are padding: ignored\n")
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        f.write("\n")

    # ------------------------------------------------------------ server SE
    def _se(self, f):
        p, g = self.plan, self.g
        stub, body = f"{self.pre}E", f"{self.pre}EB"
        st = self.stem
        fr_pdu, fr_ctx, fr_dsc, frsz = 8, 10, 12, 14
        lv, ip, rs = f"{st}RLV", f"{st}RIP", f"{st}RST"
        self._routine(f, stub, "Server Response Encoder", [
            f"Encodes the native response area as the NDR response of {self.op.name}, RPC header included",
            "(RPCRSI/RPCRSF): the union (Level, the arm's referent, the information structure and its",
            "strings), then the status.  Every write is bounds checked (NDRSTM).  A response area without",
            "information (RIP = 0), or with a Level that has no arm, is sent as a NULL arm.", "",
            "Entry:", "  R0 = RPC context (call id and context id from the request)",
            f"  R1 = response area ({st}RSZ bytes)", "  R2 = response PDU buffer (word aligned), R3 = its capacity",
            "Exit:", "  C clear: R0 = PDU length (frag length)",
            "  C set:   R0 = ERR.OV does not fit, ERR.BD inconsistent response area", ""])
        g._lab(f, f"{stub}:")
        self._emit(f, "PUSH", "<R5,R4,R3>")
        self._emit(f, "SUB", f"#{frsz}.,SP", "stream block + frame")
        self._emit(f, "MOV", "SP,R5")
        self._emit(f, "MOV", "R1,R4", "R4 = response area")
        self._emit(f, "MOV", f"R2,{fr_pdu}.(R5)")
        self._emit(f, "MOV", f"R0,{fr_ctx}.(R5)")
        self._emit(f, "CALL", "RPCRSI", "header; R2 = stub area, R3 = room")
        self._emit(f, "BCS", "90$")
        self._emit(f, "MOV", "R2,R0")
        self._emit(f, "MOV", "R3,R1")
        self._emit(f, "CALL", "NSINI")
        self._emit(f, "BCS", "90$")
        self._emit(f, "MOV", f"{fr_ctx}.(R5),R0")
        self._emit(f, "MOV", "RPCRI(R0),NS.REF(R5)", "first referent id")
        self._emit(f, "CALL", body)
        self._emit(f, "BCS", "90$")
        self._emit(f, "MOV", "NS.PTR(R5),R1")
        self._emit(f, "SUB", "NS.BAS(R5),R1", "stub length")
        self._emit(f, "MOV", f"{fr_ctx}.(R5),R0")
        self._emit(f, "MOV", f"{fr_pdu}.(R5),R2")
        self._emit(f, "CALL", "RPCRSF", "frag length, alloc hint; R0 = PDU length")
        self._emit(f, "BCS", "90$")
        self._emit(f, "ADD", f"#{frsz}.,SP")
        self._emit(f, "POP", "<R3,R4,R5>")
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        self._prologue_exit(f, frsz)
        # one descriptor per arm and the generic NSWARR (NDRSTM) instead of an unrolled routine per arm
        desc_names = [f"{self.pre}T{chr(65 + i)}" for i in range(len(p['arms']))]
        g._lab(f, body)
        f.write("; the union: discriminant (the Level), then the arm\n")
        self._dw_write(f, None, lv)
        tail, null, do = g._next_local_label(), g._next_local_label(), g._next_local_label()
        self._emit(f, "TST", f"{ip}(R4)")
        self._emit(f, "BEQ", null, "no information: a NULL arm")
        self._emit(f, "TST", f"{lv}+2(R4)")
        self._emit(f, "BNE", null, "a wide level has no arm")
        for arm, name in zip(p['arms'], desc_names):
            nxt = g._next_local_label()
            if arm['case'] == 0:
                self._emit(f, "TST", f"{lv}(R4)")
            else:
                self._emit(f, "CMP", f"{lv}(R4),#{arm['case']}.")
            self._emit(f, "BNE", nxt)
            self._emit(f, "MOV", f"#{name},R2", f"arm {arm['case']}: its descriptor")
            self._emit(f, "BR", do)
            g._lab(f, nxt)
        g._lab(f, null)
        self._emit(f, "CLR", "R0")
        g._call(f, "NSWREF", "arm pointer: NULL")
        self._emit(f, "BR", tail)
        g._lab(f, do)
        self._emit(f, "MOV", f"R2,{fr_dsc}.(R5)", "the descriptor")
        self._emit(f, "MOV", "#1,R0")
        g._call(f, "NSWREF", "arm pointer: present")
        self._emit(f, "MOV", f"{ip}(R4),R0", "the information structure")
        self._emit(f, "MOV", "#1,R1", "one")
        self._emit(f, "MOV", f"{fr_dsc}.(R5),R2")
        g._call(f, "NSWARR", "the structure, then its strings")
        g._lab(f, tail)
        f.write("\n; the return value\n")
        self._dw_write(f, None, rs)
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        f.write("\n")
        f.write("; descriptors of the information structures: size, then kind (S string, D DWORD) and offset per field\n")
        f.write(f"\t.PSECT\t{st}DT,D,RO\n")
        for arm, name in zip(p['arms'], desc_names):
            f.write(f"{name}:\t.WORD\t{arm['size_sym']}\t; arm {arm['case']}: {arm['struct'].name}\n")
            for kind, sym, off in arm['fields']:
                f.write(f"\t.BYTE\t{ord('S' if kind == 'str' else 'D'):o},{sym}\n")
            f.write("\t.BYTE\t0\n\t.EVEN\n")
        f.write("\t.PSECT\tCODE,I,RO\n\n")

    def write_server(self, f):
        ver = (self.itf.version or '0.0').split('.')
        f.write(f"\t.TITLE\t{self.pre} - {self.op.name} Server Stubs\n")
        f.write(f"\t.IDENT\t/V{ver[0]}.{ver[1] if len(ver) > 1 else '0'}/\n")
        self.header(f, "server request decoder (SD), server response encoder (SE)", None)
        f.write("\t.INCLUDE\t/NDRLIB.INC/\n\t.INCLUDE\t/RPCLIB.INC/\n\t.LIBRARY\t/LB:[1,1]BQTMAC/\n")
        self.write_mcall(f, ["PUSH", "POP", "RETURN", "CALL"])
        f.write(f"\t.INCLUDE /{self.stem.lower()}.inc/\n\n\t.PSECT\tCODE,I,RO\n\n")
        self._sd(f)
        self._se(f)
        f.write(".END\n")

    # ------------------------------------------------------------ client SQ
    def _sq(self, f):
        p, g = self.plan, self.g
        stub, body = f"{self.pre}Q", f"{self.pre}QB"
        st = self.stem
        fr_pdu, fr_ctx, frsz = 8, 10, 12
        self._routine(f, stub, "Client Request Encoder", [
            f"Builds the RPC REQUEST of {self.op.name} (opnum {self.op.opnum}): the header (RPCRQI/RPCRQF)",
            "and the NDR stub from the native parameter block.  Every write is bounds checked (NDRSTM).", "",
            "Entry:", "  R0 = RPC context (call id, context id)", f"  R1 = parameter block ({st}Z bytes)",
            "  R2 = request buffer (word aligned), R3 = its capacity",
            "Exit:", "  C clear: R0 = PDU length", "  C set:   R0 = ERR.OV does not fit, ERR.BD a string pointer is NULL", ""])
        g._lab(f, f"{stub}:")
        self._emit(f, "PUSH", "<R5,R4,R3>")
        self._emit(f, "SUB", f"#{frsz}.,SP", "stream block + frame")
        self._emit(f, "MOV", "SP,R5")
        self._emit(f, "MOV", "R1,R4", "R4 = parameter block")
        self._emit(f, "MOV", f"R2,{fr_pdu}.(R5)")
        self._emit(f, "MOV", f"R0,{fr_ctx}.(R5)")
        self._emit(f, "MOV", f"#{self.op.opnum}.,R1", "opnum")
        self._emit(f, "CALL", "RPCRQI", "header; R2 = stub area, R3 = room")
        self._emit(f, "BCS", "90$")
        self._emit(f, "MOV", "R2,R0")
        self._emit(f, "MOV", "R3,R1")
        self._emit(f, "CALL", "NSINI")
        self._emit(f, "BCS", "90$")
        self._emit(f, "CLR", "NS.REF(R5)", "a client numbers its ids from 20000, a server from 2000C")
        self._emit(f, "CALL", body)
        self._emit(f, "BCS", "90$")
        self._emit(f, "MOV", "NS.PTR(R5),R1")
        self._emit(f, "SUB", "NS.BAS(R5),R1", "stub length")
        self._emit(f, "MOV", f"{fr_ctx}.(R5),R0")
        self._emit(f, "MOV", f"{fr_pdu}.(R5),R2")
        self._emit(f, "CALL", "RPCRQF", "frag length, alloc hint; R0 = PDU length")
        self._emit(f, "BCS", "90$")
        self._emit(f, "ADD", f"#{frsz}.,SP")
        self._emit(f, "POP", "<R3,R4,R5>")
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        self._prologue_exit(f, frsz)
        g._lab(f, body)
        for sym, off, kind, par, uniq in p['steps']:
            f.write(f"\n; {par.name}\n")
            if kind == 'str':
                skip = g._next_local_label()
                bad = g._next_local_label()
                self._emit(f, "MOV", f"{sym}(R4),R0")
                if uniq:
                    g._call(f, "NSWREF", "referent (0 = NULL)")
                    self._emit(f, "MOV", f"{sym}(R4),R0")
                    self._emit(f, "BEQ", skip)
                else:
                    self._emit(f, "BEQ", bad, "a [ref] string must be there")
                g._call(f, "NSWSTR", "UCS-2 string")
                self._emit(f, "BR", skip)
                if not uniq:
                    g._lab(f, bad)
                    g._fail(f, "ERR.BD")
                g._lab(f, skip)
            else:
                self._dw_write(f, None, sym)
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        f.write("\n")

    # ------------------------------------------------------------ client SR
    def _sr(self, f):
        p, g = self.plan, self.g
        stub, body = f"{self.pre}R", f"{self.pre}RB"
        st = self.stem
        fr_dp, fr_de, frsz = 8, 10, 12
        lv, ip, rs = f"{st}RLV", f"{st}RIP", f"{st}RST"
        da, dz = f"{st}RDA", f"{st}RDZ"
        self._routine(f, stub, "Client Response Decoder", [
            f"Validates the RPC RESPONSE of {self.op.name} (RPCCRV) and decodes the NDR stub into the native",
            "response area.  The information structure and its strings are built in the data area the caller",
            f"names ({da} -> {dz} bytes); every read and every store is bounds checked.", "",
            "Entry:", "  R0 = RPC context (the call id of the response is stored in it)",
            "  R1 = response PDU, R2 = its length", f"  R3 = response area ({st}RSZ bytes; {da} and {dz} set by the caller)",
            "Exit:", f"  C clear: the area holds the Level, the status and, when the server sent one, {ip} -> the",
            "           information structure; R0 = the status (low word)",
            "  C set:   R0 = ERR.RV/PK/DR/FA/FG from the RPC header (R1 = the data), ERR.OV truncated or no room,",
            "           ERR.BD inconsistent, ERR.SL string too long, ERR.UT a Level without an arm", ""])
        g._lab(f, f"{stub}:")
        self._emit(f, "PUSH", "<R5,R4,R3>")
        self._emit(f, "SUB", f"#{frsz}.,SP", "stream block + frame")
        self._emit(f, "MOV", "SP,R5")
        self._emit(f, "MOV", "R3,R4", "R4 = response area")
        self._emit(f, "CALL", "RPCCRV", "R1 = the stub, R2 = its length")
        self._emit(f, "BCS", "90$")
        self._emit(f, "MOV", "R1,R0")
        self._emit(f, "MOV", "R2,R1")
        self._emit(f, "CALL", "NSINI")
        self._emit(f, "BCS", "90$")
        self._emit(f, "CALL", body)
        self._emit(f, "BCS", "90$")
        self._emit(f, "MOV", f"{rs}(R4),R0")
        self._emit(f, "ADD", f"#{frsz}.,SP")
        self._emit(f, "POP", "<R3,R4,R5>")
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        self._prologue_exit(f, frsz)
        arm_names = [f"{self.pre}B{chr(65 + i)}" for i in range(len(p['arms']))]
        g._lab(f, body)
        bad, ut, ok = g._next_local_label(), g._next_local_label(), g._next_local_label()
        f.write("; the data area: where the information structure and its strings go\n")
        self._emit(f, "MOV", f"{da}(R4),R0")
        self._emit(f, "MOV", f"R0,{fr_dp}.(R5)")
        self._emit(f, "ADD", f"{dz}(R4),R0")
        self._emit(f, "BCS", bad)
        self._emit(f, "MOV", f"R0,{fr_de}.(R5)")
        self._emit(f, "MOV", f"#{st}RDA/2,R1", "the fields before RDA are cleared")
        self._emit(f, "MOV", "R4,R0")
        lp = g._next_local_label()
        g._lab(f, lp)
        self._emit(f, "CLR", "(R0)+")
        self._emit(f, "SOB", f"R1,{lp}")
        self._emit(f, "BR", ok)
        g._lab(f, bad)
        g._fail(f, "ERR.BD")
        g._lab(f, ut)
        g._fail(f, "ERR.UT")
        g._lab(f, ok)
        g._call(f, "NSRLNG", "union discriminant (the Level)")
        self._emit(f, "MOV", f"R0,{lv}(R4)")
        self._emit(f, "MOV", f"R1,{lv}+2(R4)")
        g._call(f, "NSRLNG", "arm referent")
        tail = g._next_local_label()
        self._emit(f, "BIS", "R1,R0")
        self._emit(f, "BEQ", tail, "NULL arm: no information")
        self._emit(f, "TST", f"{lv}+2(R4)")
        self._emit(f, "BNE", ut)
        for arm, name in zip(p['arms'], arm_names):
            nxt = g._next_local_label()
            if arm['case'] == 0:
                self._emit(f, "TST", f"{lv}(R4)")
            else:
                self._emit(f, "CMP", f"{lv}(R4),#{arm['case']}.")
            self._emit(f, "BNE", nxt)
            g._call(f, name, f"arm {arm['case']}")
            self._emit(f, "BR", tail)
            g._lab(f, nxt)
        self._emit(f, "BR", ut, "a Level without an arm")
        g._lab(f, tail)
        f.write("\n; the return value\n")
        g._call(f, "NSRLNG", "status")
        self._emit(f, "MOV", f"R0,{rs}(R4)")
        self._emit(f, "MOV", f"R1,{rs}+2(R4)")
        self._emit(f, "CLC")
        self._emit(f, "RETURN")
        f.write("\n")
        for arm, name in zip(p['arms'], arm_names):
            g._begin_routine(f)
            f.write(f"; arm {arm['case']}: {arm['struct'].name}: the structure, then its strings\n")
            g._lab(f, name)
            nomem = g._next_local_label()
            begin = g._next_local_label()
            self._emit(f, "BR", begin)
            g._lab(f, nomem)
            g._fail(f, "ERR.OV")
            g._lab(f, begin)
            self._emit(f, "MOV", f"{fr_dp}.(R5),R0", "allocate the structure (even address)")
            self._emit(f, "MOV", "R0,R1")
            self._emit(f, "ADD", f"#{arm['size_sym']},R1")
            self._emit(f, "BCS", nomem)
            self._emit(f, "CMP", f"R1,{fr_de}.(R5)")
            self._emit(f, "BHI", nomem)
            self._emit(f, "MOV", f"R0,{ip}(R4)")
            self._emit(f, "MOV", f"R1,{fr_dp}.(R5)")
            self._emit(f, "MOV", f"#{arm['size_sym']}/2,R1")
            lp = g._next_local_label()
            g._lab(f, lp)
            self._emit(f, "CLR", "(R0)+")
            self._emit(f, "SOB", f"R1,{lp}")
            for kind, sym, off in arm['fields']:
                g._call(f, "NSRLNG", sym)
                self._emit(f, "MOV", f"{ip}(R4),R2")
                if kind == 'str':
                    skip = g._next_local_label()
                    self._emit(f, "BIS", "R1,R0")
                    self._emit(f, "BEQ", skip)
                    self._emit(f, "MOV", f"#1,{sym}(R2)", "referent present: the string follows")
                    g._lab(f, skip)
                else:
                    self._emit(f, "MOV", f"R0,{sym}(R2)")
                    self._emit(f, "MOV", f"R1,{sym}+2(R2)")
            blocks = 0
            for kind, sym, off in arm['fields']:
                if kind != 'str':
                    continue
                if blocks % 2 == 0:
                    # a short branch reaches 127 words: an exit island for the next two string blocks
                    nomem, begin = g._next_local_label(), g._next_local_label()
                    self._emit(f, "BR", begin)
                    g._lab(f, nomem)
                    g._fail(f, "ERR.OV")
                    g._lab(f, begin)
                blocks += 1
                skip = g._next_local_label()
                self._emit(f, "MOV", f"{ip}(R4),R2")
                self._emit(f, "TST", f"{sym}(R2)")
                self._emit(f, "BEQ", skip)
                self._emit(f, "MOV", f"{fr_dp}.(R5),R0", "destination")
                self._emit(f, "MOV", f"{fr_de}.(R5),R1")
                self._emit(f, "SUB", "R0,R1", "room")
                self._emit(f, "BLOS", nomem)
                g._call(f, "NSRSTR", f"{sym} string")
                self._emit(f, "MOV", f"{ip}(R4),R2")
                self._emit(f, "MOV", f"{fr_dp}.(R5),{sym}(R2)")
                self._emit(f, "ADD", "#2,R0", "characters + NUL, rounded up to even")
                self._emit(f, "BIC", "#1,R0")
                self._emit(f, "ADD", f"R0,{fr_dp}.(R5)")
                g._lab(f, skip)
            self._emit(f, "CLC")
            self._emit(f, "RETURN")
            f.write("\n")

    def write_client(self, f):
        ver = (self.itf.version or '0.0').split('.')
        f.write(f"\t.TITLE\t{self.stem}C - {self.op.name} Client Stubs\n")
        f.write(f"\t.IDENT\t/V{ver[0]}.{ver[1] if len(ver) > 1 else '0'}/\n")
        self.header(f, "client request encoder (SQ), client response decoder (SR)", None)
        f.write("\t.INCLUDE\t/NDRLIB.INC/\n\t.INCLUDE\t/RPCLIB.INC/\n\t.LIBRARY\t/LB:[1,1]BQTMAC/\n")
        self.write_mcall(f, ["PUSH", "POP", "RETURN", "CALL"])
        f.write(f"\t.INCLUDE /{self.stem.lower()}.inc/\n\n\t.PSECT\tCODE,I,RO\n\n")
        self._sq(f)
        self._sr(f)
        f.write(".END\n")

# ============================================================================
# Main Program
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description='Generate the client and server stubs of an MS-RPC interface from its IDL: every role '
                    '(SQ, SR, SD, SE) of every operation, and the interface metadata'
    )
    parser.add_argument('idl_file', help='Input IDL file')
    parser.add_argument('-r', '--rpc', action='append',
                        help='generate only this operation (repeatable); without it every operation of the interface')
    parser.add_argument('-o', '--output', default='generated',
                        help='Output directory (default: generated)')
    parser.add_argument('-a', '--acf', help='attribute configuration file (default: <idl file>.acf when it exists): '
                                            'pinned names, which operations get stubs and handlers, overlay segments')
    parser.add_argument('-v', '--verbose', action='store_true', help='Verbose output')

    args = parser.parse_args()

    if args.verbose:
        print(f"Parsing IDL file: {args.idl_file}")

    idl_parser = IDLParser()
    try:
        interface = idl_parser.parse_file(args.idl_file)
    except FileNotFoundError:
        print(f"Error: File not found: {args.idl_file}")
        return 1
    except Exception as e:
        print(f"Error parsing IDL: {e}")
        return 1

    if args.verbose:
        print(f"Interface: {interface.name}")
        print(f"UUID: {interface.uuid}")
        print(f"Version: {interface.version}")
        print(f"Operations: {len(interface.operations)}")
        print(f"Structures: {len(interface.structs)}")

    acf_file = args.acf
    if acf_file is None:
        guess = os.path.splitext(args.idl_file)[0] + '.acf'
        acf_file = guess if os.path.exists(guess) else None
    acf = None
    try:
        if acf_file:
            acf = ACF.read(acf_file)
            acf.check(interface)
        namer = Namer(interface, acf)
    except (ValueError, OSError) as e:                # ACFError is a ValueError
        print(f"Error in the ACF or the names: {e}")
        return 1
    generator = NDRTableGenerator(interface, namer)

    # the operations of the interface by opnum; the placeholders (Opnum<n>NotUsedOnWire) have no stubs
    named = sorted((o for n, o in interface.operations.items() if not n.startswith('Opnum')),
                   key=lambda o: o.opnum)
    explicit = bool(args.rpc)
    todo = args.rpc if explicit else [o.name for o in named if namer.has_code(o.name)]
    generated, failures = [], 0
    for name in todo:
        try:
            files = generator.generate_operation(name, args.output)
        except ValueError as e:
            if explicit:
                print(f"Error generating stub: {e}")
                failures += 1
            else:
                print(f"Skipped: {e}")
            continue
        except Exception as e:
            print(f"Error generating stub: {name}: {type(e).__name__}: {e}")
            failures += 1
            continue
        generated.append(interface.operations[name])
        if args.verbose:
            print(f"{name}: stem {namer.stem(name)}")
        for f in files:
            print(f"Generated: {f}")
    if generated:
        try:
            print(f"Generated: {generator.write_interface(args.output, generated)}")
        except ValueError as e:
            print(f"Error generating stub: {e}")
            failures += 1
    if not explicit:
        print(f"{len(generated)} of {len(named)} operations generated"
              + (f"; {len(named) - len(generated)} skipped" if len(named) > len(generated) else ""))
    return 1 if failures else 0

if __name__ == '__main__':
    sys.exit(main())
