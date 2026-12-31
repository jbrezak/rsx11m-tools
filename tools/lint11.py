#!/usr/bin/env python3
"""lint11 — PDP-11 / Macro-11 peephole lint and optimizer.

Phases 1-7:
  - Phase 1: LST/MAC parser with address tracking; Instruction/Operand IR
  - Phase 2: Sliding-window rule engine with label-guard safety
  - Phase 3: 41 peephole rules (P01-PM1); P52/P51 range-verified from addresses
  - Phase 3.5: Liveness look-ahead, routine-scoped stack balance
  - Phase 4: Register allocation analysis (SA02-SA04): over-save/missing-save
  - Phase 5 lite: CFG construction + dead basic block detection (DB01)
  - Phase 6: Unreferenced data (UD01) and code (UC01) detection;
             --map for cross-module confirmation/suppression;
             parse_map handles #/*/@ markers and \x0c form-feed page breaks
  - Phase 7: Memory handle lifetime analysis (ML01-ML03);
             --alloc / --free configure known allocator/deallocator names;
             ; lint11: allocator / ; lint11: deallocator inline annotations
  - Phase 8: Buffer size inference from .BLKB/.BLKW, .EQU, and SYM=N constants;
             inferred sizes shown in UD01 findings;
             ; lint11: buf capacity=N annotation override
  - Phase 9: ISA compliance flags (--no-eis, --no-fpu): EI01/FP01 warnings for
             EIS/FPU instructions on machines lacking those options;
             new peephole rules P46 (MOV+TST fold), P70 (COM+INC→NEG),
             P71 (NEG+NEG→identity), P75 (repeated ASR→ASH, EIS), P76 (immediate
             fold); P42 generalised to all CC-setting one-operand ops; P43 extended
             to cover EIS two-operand ops and TST-after-ALU pattern
"""

from __future__ import annotations
import re, json, argparse, sys, glob, os
from dataclasses import dataclass, field
from typing import Optional, List, Sequence, Dict, NamedTuple, Iterable, Tuple, FrozenSet
from collections import defaultdict
from enum import Enum, auto

# ─── IR ───────────────────────────────────────────────────────────────────────

@dataclass
class Operand:
    mode:     int
    reg:      str
    index:    Optional[int]  = None
    sym:      Optional[str]  = None
    indirect: bool           = False
    imm:      Optional[int]  = None
    raw:      str            = ""

    @property
    def is_reg(self):     return self.mode == 0
    @property
    def is_imm(self):     return self.mode == 2 and self.reg == "PC"
    @property
    def is_sp_pop(self):  return self.mode == 2 and self.reg == "SP"
    @property
    def is_sp_push(self): return self.mode == 4 and self.reg == "SP"
    @property
    def is_autoinc(self): return self.mode == 2 and self.reg != "PC"
    @property
    def is_autodec(self): return self.mode == 4
    @property
    def has_side_effect(self): return self.mode in (2, 3, 4, 5) and self.reg != "PC"

    def __str__(self):   return self.raw

    def __eq__(self, other):
        if not isinstance(other, Operand): return NotImplemented
        return (self.mode == other.mode and self.reg == other.reg and
                self.index == other.index and self.sym == other.sym and
                self.imm == other.imm and self.indirect == other.indirect)


@dataclass
class Instruction:
    opcode:       str
    src:          Optional[Operand] = None
    dst:          Optional[Operand] = None
    label:        Optional[str]     = None
    label_global: bool              = False  # True when label was defined with ::
    line:         int               = 0
    addr:         Optional[int]     = None   # byte address from LST (octal)
    raw:          str               = ""
    comment:      str               = ""
    is_directive: bool              = False
    is_macro:     bool              = False

    @property
    def op(self): return self.opcode.upper()

    def uses_reg(self, r: str) -> bool:
        r = r.upper()
        for op in (self.src, self.dst):
            if op and op.reg.upper() == r:
                return True
        return False

    def writes_reg(self, r: str) -> bool:
        r = r.upper()
        if self.dst and self.dst.reg.upper() == r and self.dst.mode == 0:
            return True
        for op in (self.src, self.dst):
            if op and op.reg.upper() == r and op.mode in (2, 4):
                return True
        return False


@dataclass
class Suggestion:
    rule_id:     str
    line:        int
    original:    str
    suggested:   str
    reason:      str
    saves_words: int          = 0
    saves_insns: int          = 0
    confirmed:   bool          = True   # False = advisory (verify manually)
    severity:    str           = ""     # "error", "warning" or "" (a peephole/analysis finding)


class MatchCtx(NamedTuple):
    real:      List[Instruction]
    start:     int               # index of window[0] in real
    label_map: Dict[str, int]    # label → byte address


_ALL_FLAGS = frozenset({'N', 'Z', 'V', 'C'})
_FLAG_READS = {
    'BEQ': frozenset({'Z'}), 'BNE': frozenset({'Z'}),
    'BMI': frozenset({'N'}), 'BPL': frozenset({'N'}),
    'BCS': frozenset({'C'}), 'BCC': frozenset({'C'}),
    'BLO': frozenset({'C'}), 'BHIS': frozenset({'C'}),
    'BVS': frozenset({'V'}), 'BVC': frozenset({'V'}),
    'BGE': frozenset({'N', 'V'}), 'BLT': frozenset({'N', 'V'}),
    'BGT': frozenset({'N', 'V', 'Z'}), 'BLE': frozenset({'N', 'V', 'Z'}),
    'BHI': frozenset({'C', 'Z'}), 'BLOS': frozenset({'C', 'Z'}),
    'ADC': frozenset({'C'}), 'ADCB': frozenset({'C'}),
    'SBC': frozenset({'C'}), 'SBCB': frozenset({'C'}),
    'ROL': frozenset({'C'}), 'ROLB': frozenset({'C'}),
    'ROR': frozenset({'C'}), 'RORB': frozenset({'C'}),
}
_FLAG_WRITES = {
    # C is deliberately absent from operations that preserve it.
    'MOV': frozenset({'N', 'Z', 'V'}), 'MOVB': frozenset({'N', 'Z', 'V'}),
    'BIT': frozenset({'N', 'Z', 'V'}), 'BITB': frozenset({'N', 'Z', 'V'}),
    'BIC': frozenset({'N', 'Z', 'V'}), 'BICB': frozenset({'N', 'Z', 'V'}),
    'BIS': frozenset({'N', 'Z', 'V'}), 'BISB': frozenset({'N', 'Z', 'V'}),
    'INC': frozenset({'N', 'Z', 'V'}), 'INCB': frozenset({'N', 'Z', 'V'}),
    'DEC': frozenset({'N', 'Z', 'V'}), 'DECB': frozenset({'N', 'Z', 'V'}),
    'SWAB': frozenset({'N', 'Z', 'V'}),
    'CLR': _ALL_FLAGS, 'CLRB': _ALL_FLAGS,
    'TST': _ALL_FLAGS, 'TSTB': _ALL_FLAGS,
    'CMP': _ALL_FLAGS, 'CMPB': _ALL_FLAGS,
    'ADD': _ALL_FLAGS, 'SUB': _ALL_FLAGS,
    'ADC': _ALL_FLAGS, 'ADCB': _ALL_FLAGS,
    'SBC': _ALL_FLAGS, 'SBCB': _ALL_FLAGS,
    'NEG': _ALL_FLAGS, 'NEGB': _ALL_FLAGS,
    'COM': _ALL_FLAGS, 'COMB': _ALL_FLAGS,
    'ASL': _ALL_FLAGS, 'ASLB': _ALL_FLAGS,
    'ASR': _ALL_FLAGS, 'ASRB': _ALL_FLAGS,
    'ROL': _ALL_FLAGS, 'ROLB': _ALL_FLAGS,
    'ROR': _ALL_FLAGS, 'RORB': _ALL_FLAGS,
    'SXT': frozenset({'N', 'Z', 'V'}),
    'MUL': frozenset({'N', 'Z', 'V', 'C'}),
    'DIV': frozenset({'N', 'Z', 'V', 'C'}),
    'ASH': _ALL_FLAGS, 'ASHC': _ALL_FLAGS, 'XOR': frozenset({'N', 'Z', 'V'}),
}
_FLAG_FLOW_BOUNDARIES = frozenset({
    'BEQ', 'BNE', 'BMI', 'BPL', 'BCS', 'BCC', 'BLO', 'BHIS', 'BVS', 'BVC',
    'BGE', 'BLT', 'BGT', 'BLE', 'BHI', 'BLOS',
    'BR', 'JMP', 'JSR', 'CALL', 'RTS', 'RTI', 'RETURN', 'HALT', 'SOB'
})


def _changed_flags_dead(ctx: Optional[MatchCtx], matched_size: int,
                        changed: Iterable[str], max_lookahead: int = 12) -> bool:
    """Prove changed PSW flags are overwritten before use in this basic block.

    This is intentionally a small, conservative query rather than global
    dataflow.  Calls, macros, labels, branches, exits, unknown instructions,
    and exhaustion of the bounded lookahead all mean "not proven".
    """
    if ctx is None:
        return False
    pending = set(changed)
    if not pending:
        return True
    end = min(len(ctx.real), ctx.start + matched_size + max_lookahead)
    for index in range(ctx.start + matched_size, end):
        ins = ctx.real[index]
        if ins.label or ins.is_macro:
            return False
        if pending & _FLAG_READS.get(ins.op, frozenset()):
            return False
        pending -= _FLAG_WRITES.get(ins.op, frozenset())
        if not pending:
            return True
        if ins.op in _FLAG_FLOW_BOUNDARIES:
            return False
        if ins.op not in _FLAG_WRITES:
            # Unknown real opcodes may read or write the PSW.
            return False
    return False


# ─── PARSER ───────────────────────────────────────────────────────────────────

_DECIMAL_LIT = re.compile(r'^[-+]?\d+\.$')
_OCTAL_LIT   = re.compile(r'^[-+]?[0-7]+$')
_HEX_LIT     = re.compile(r'^0[xX][0-9a-fA-F]+$')
_REG         = re.compile(r'^(R[0-5]|SP|PC)$', re.I)


def parse_number(s: str) -> Optional[int]:
    s = s.strip()
    if not s:           return None
    if _DECIMAL_LIT.match(s): return int(s.rstrip('.'))
    if _HEX_LIT.match(s):    return int(s, 16)
    if _OCTAL_LIT.match(s):  return int(s, 8)
    if s.startswith('"') and len(s) >= 2: return ord(s[1])
    return None


def parse_operand(text: str) -> Operand:
    t   = text.strip()
    raw = t
    indirect = t.startswith('@')
    if indirect:
        t = t[1:]

    if t.startswith('#'):
        inner = t[1:]
        val   = parse_number(inner)
        if indirect:
            return Operand(mode=3, reg='PC', sym=inner, imm=val,
                           indirect=True, raw=raw)
        return Operand(mode=2, reg='PC', imm=val,
                       sym=inner if val is None else None, raw=raw)

    m = re.match(r'^\((\w+)\)\+$', t, re.I)
    if m:
        return Operand(mode=3 if indirect else 2, reg=m.group(1).upper(),
                       indirect=indirect, raw=raw)

    m = re.match(r'^-\((\w+)\)$', t, re.I)
    if m:
        return Operand(mode=5 if indirect else 4, reg=m.group(1).upper(),
                       indirect=indirect, raw=raw)

    m = re.match(r'^\((\w+)\)$', t, re.I)
    if m:
        return Operand(mode=1, reg=m.group(1).upper(),
                       indirect=indirect, raw=raw)

    m = re.match(r'^(.+)\((\w+)\)$', t, re.I)
    if m:
        disp_s = m.group(1).strip()
        reg    = m.group(2).upper()
        disp   = parse_number(disp_s)
        return Operand(mode=7 if indirect else 6, reg=reg,
                       index=disp, sym=disp_s if disp is None else None,
                       indirect=indirect, raw=raw)

    if _REG.match(t):
        return Operand(mode=1 if indirect else 0, reg=t.upper(),
                       indirect=indirect, raw=raw)

    val = parse_number(t)
    return Operand(mode=7 if indirect else 6, reg='PC',
                   index=val, sym=t if val is None else None,
                   indirect=indirect, raw=raw)


def _split_operands(text: str) -> List[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == '(':  depth += 1
        elif ch == ')': depth -= 1
        if ch == ',' and depth == 0:
            parts.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append(''.join(cur).strip())
    return [p for p in parts if p]


_TWO_OP = frozenset({
    'MOV','MOVB','ADD','SUB','CMP','CMPB','BIS','BISB',
    'BIC','BICB','BIT','BITB','XOR','ASH','ASHC','MUL','DIV',
})
_ONE_OP = frozenset({
    'CLR','CLRB','INC','INCB','DEC','DECB','NEG','NEGB',
    'COM','COMB','TST','TSTB','ASL','ASLB','ASR','ASRB',
    'ROL','ROLB','ROR','RORB','SWAB','SXT','ADC','ADCB',
    'SBC','SBCB','MFPS','MTPS','JMP',
})
_BRANCH = frozenset({
    'BR','BNE','BEQ','BMI','BPL','BCS','BCC','BVS','BVC',
    'BGT','BGE','BLT','BLE','BHI','BLOS','BHIS','BLO',
})
_BRANCH_INV = {
    'BNE':'BEQ', 'BEQ':'BNE', 'BMI':'BPL', 'BPL':'BMI',
    'BCS':'BCC', 'BCC':'BCS', 'BVS':'BVC', 'BVC':'BVS',
    'BGT':'BLE', 'BLE':'BGT', 'BGE':'BLT', 'BLT':'BGE',
    'BHI':'BLOS','BLOS':'BHI','BHIS':'BLO','BLO':'BHIS',
}
_EIS_OPS = frozenset({'MUL', 'DIV', 'ASH', 'ASHC', 'XOR', 'SOB'})
_FIS_OPS = frozenset({'FADD', 'FSUB', 'FMUL', 'FDIV'})
_FPP_OPS = frozenset({
    'CLRF','CLRD','TSTF','TSTD','ABSF','ABSD','NEGF','NEGD',
    'ADDF','ADDD','SUBF','SUBD','MULF','MULD','DIVF','DIVD','MODF','MODD',
    'MOVF','MOVD','MOVIF','MOVID','MOVFI','MOVDI','MOVOF','MOVOD',
    'LDCIF','LDCID','LDCFD','LDCDF','STCFI','STCDI','STCFD','STCDF',
    'LDEXP','STEXP','LDEXD','STEXD','LDFPS','STFPS','STST',
})
_FPU_OPS = _FIS_OPS | _FPP_OPS
_CC_ONE_OPS = frozenset({
    'INC','INCB','DEC','DECB','NEG','NEGB','COM','COMB',
    'ASL','ASLB','ASR','ASRB','ROL','ROLB','ROR','RORB',
    'SWAB','SXT','ADC','ADCB','SBC','SBCB',
})
_CC_TWO_OPS = frozenset({'ADD','SUB','MUL','DIV','ASH','ASHC','XOR'})

_COMMENT_RE      = re.compile(r';.*$')
_LABEL_RE        = re.compile(r'^([\w$.]+)(:{1,2})\s*', re.I)
_ADDR_RE         = re.compile(r'^[0-7]{1,6}$')
_LABEL_STRIP_RE  = re.compile(r'^[\w$.]+:{1,2}\s*', re.I)


def parse_line(text: str, lineno: int) -> Optional[Instruction]:
    comment_m = _COMMENT_RE.search(text)
    comment   = comment_m.group(0) if comment_m else ''
    clean     = _COMMENT_RE.sub('', text).strip()
    if not clean:
        return None

    label        = None
    label_global = False
    lm = _LABEL_RE.match(clean)
    if lm:
        label        = lm.group(1).upper()
        label_global = lm.group(2) == '::'
        clean        = clean[lm.end():].strip()

    if re.match(r'^[\w$.]+\s*==?', clean, re.I) and not label:
        sym_m = re.match(r'^([\w$.]+)\s*==?\s*(.*)$', clean, re.I)
        if sym_m:
            return Instruction(opcode='=', label=sym_m.group(1).upper(),
                               label_global=False, line=lineno,
                               raw=text.rstrip(), comment=comment,
                               is_directive=True)
        return None

    if not clean:
        return Instruction(opcode='', label=label, label_global=label_global,
                           line=lineno, raw=text.rstrip(), comment=comment)

    if clean.startswith('.') or clean.startswith('%'):
        op = clean.split()[0].upper()
        return Instruction(opcode=op, label=label, label_global=label_global,
                           line=lineno, raw=text.rstrip(), comment=comment,
                           is_directive=True)

    parts  = clean.split(None, 1)
    opcode = parts[0].upper()
    rest   = parts[1].strip() if len(parts) > 1 else ''
    src = dst = None

    if opcode in _TWO_OP:
        ops = _split_operands(rest)
        if len(ops) >= 2:
            src = parse_operand(ops[0])
            dst = parse_operand(ops[1])
        elif len(ops) == 1:
            src = parse_operand(ops[0])
    elif opcode in _ONE_OP:
        if rest:
            dst = parse_operand(_split_operands(rest)[0])
    elif opcode in ('JSR', 'CALL'):
        ops = _split_operands(rest)
        if opcode == 'JSR' and len(ops) >= 2:
            src = parse_operand(ops[0])
            dst = parse_operand(ops[1])
        elif ops:
            dst = parse_operand(ops[0])
            src = parse_operand('PC')
    elif opcode == 'SOB':
        ops = _split_operands(rest)
        if ops:
            src = parse_operand(ops[0])
    elif opcode in _BRANCH or opcode == 'JMP':
        if rest:
            dst = parse_operand(rest.strip())
    elif opcode == 'RTS':
        if rest:
            src = parse_operand(rest.strip())
    elif opcode in ('HALT', 'NOP', 'RTI', 'WAIT', 'RESET', 'RETURN'):
        pass
    else:
        return Instruction(opcode=opcode, label=label, label_global=label_global,
                           line=lineno, raw=text.rstrip(), comment=comment,
                           is_macro='$' in opcode)

    return Instruction(opcode=opcode, src=src, dst=dst, label=label,
                       label_global=label_global, line=lineno,
                       raw=text.rstrip(), comment=comment)


def _attach_labels(insns: List[Instruction]) -> List[Instruction]:
    result:           List[Instruction] = []
    pending_label:    Optional[str]     = None
    pending_global:   bool              = False
    pending_addr:     Optional[int]     = None
    pending_comment:  str               = ''
    for ins in insns:
        if ins.opcode == '' and ins.label:
            pending_label   = ins.label
            pending_global  = ins.label_global
            pending_addr    = ins.addr
            pending_comment = ins.comment   # carry ; lint11: annotations forward
            continue
        if pending_label:
            if not ins.label or (_is_local_label(ins.label) and not _is_local_label(pending_label)):
                ins.label        = pending_label
                ins.label_global = pending_global
                if ins.addr is None:
                    ins.addr = pending_addr
                if pending_comment and not ins.comment:
                    ins.comment = pending_comment
        pending_label   = None
        pending_global  = False
        pending_addr    = None
        pending_comment = ''
        result.append(ins)
    return result


def parse_mac(path: str) -> List[Instruction]:
    with open(path, errors='replace') as f:
        lines = f.readlines()
    result = []
    for i, line in enumerate(lines, 1):
        ins = parse_line(line, i)
        if ins is not None:
            result.append(ins)
    return _scope_lsb_labels(_attach_labels(result))


_IDENT_RAW_RE = re.compile(r'[A-Za-z_$.][A-Za-z0-9_$.]*')

# Identifiers found inside .MACRO ... .ENDM definition bodies.  Symbols used
# only there (e.g. shared buffers referenced by the macro body but not passed
# as arguments) must be treated as referenced so UD01 doesn't flag them.
_macro_body_refs: set = set()

_WS_RE = re.compile(r'\s+')


def _normalize_src(text: str) -> str:
    """Collapse whitespace runs so .LST tab-joined text and raw .mac
    indentation compare equal; case is left alone (labels/mnemonics in
    this tree are written consistently, and normalizing case would risk
    conflating distinct identifiers that only differ by case)."""
    return _WS_RE.sub(' ', text.strip())


def remap_lines_to_source(insns: List[Instruction], source_path: str) -> Dict[int, int]:
    """Map each Instruction's .LST-derived `.line` (a physical position
    within the .LST text -- see parse_lst's docstring for why that's not
    usable directly) to the real, navigable line number in `source_path`
    (the actual .mac file), by walking both sequences in order and
    content-matching.

    Why this approach instead of parsing field[0]: MACRO-11 listings do
    not reset/resume field[0] in a way that maps simply to "this file's
    own line N" across .INCLUDE boundaries (confirmed by inspection on
    real output -- e.g. a directive immediately following an include's
    expansion can show field[0]=1, not the includer's true next line).
    Content-matching sidesteps that entirely: every instruction that came
    from the root .mac file (as opposed to an expanded .INCLUDE, which
    won't appear in the raw .mac text at all) gets matched in order
    against a forward-only cursor, so repeated identical lines (e.g.
    multiple bare `SEC` instructions) are disambiguated correctly by
    sequence rather than content alone. Instructions that came from an
    expanded include simply find no match and are left unmapped (they
    don't move the cursor), which keeps subsequent root-file matches
    correct rather than drifting.

    Returns: {original_lst_line: real_source_line}. Lines with no match
    (almost always include-expanded content) are absent from the map;
    callers should leave those Suggestions' `.line` unchanged.
    """
    with open(source_path, errors='replace') as f:
        src_lines = [l.rstrip('\n') for l in f.readlines()]
    norm_src = [_normalize_src(l) for l in src_lines]

    mapping: Dict[int, int] = {}
    cursor = 0
    for ins in insns:
        target = _normalize_src(ins.raw)
        if not target:
            continue
        found = None
        for p in range(cursor, len(norm_src)):
            if norm_src[p] == target:
                found = p
                break
        if found is not None:
            mapping[ins.line] = found + 1   # 1-based
            cursor = found + 1
    return mapping


_MAC11_LST_RE = re.compile(r'^( *\d+) (?:([0-7]{6})| {6})(?: [0-7]{6}| {7}){0,3}.{0,12}')


def parse_lst(path: str) -> List[Instruction]:
    """
    Parse MACRO-11 .LST file (tab-delimited):
      [0] line number  [1] address (octal)  [2-4] object words
      [5] label field  [6+] opcode / operands

    NOTE (lint11_fixed.py): field[0] is *not* a simple per-file line
    counter -- MACRO-11 listings reset/resume it across .INCLUDE
    boundaries in ways that don't correspond to a navigable source line
    (confirmed by inspection: it does not even consistently restart at 1
    for the includer's own resumed content). Don't try to use field[0]
    for line attribution. Instead this still reports the raw physical
    position within the .LST text (`i`, as upstream did) and relies on
    `remap_lines_to_source()` (see below) to translate that into a real
    source line by content-matching against the actual .mac file, which
    is the only reliable approach given the listing format's quirks.
    """
    global _macro_body_refs
    _macro_body_refs = set()
    with open(path, errors='replace') as f:
        lines = f.readlines()
    result = []
    macro_depth = 0    # track .MACRO / .ENDM nesting to skip definition bodies
    for i, raw_line in enumerate(lines, 1):
        fields = raw_line.rstrip('\n').split('\t')
        mac11 = _MAC11_LST_RE.match(raw_line)
        if mac11:
            # macro11's own listing: fixed columns -- line number, address,
            # up to three words, source from column 40.  Conditional blocks
            # that were not assembled are listed too, without an address.
            addr   = int(mac11.group(2), 8) if mac11.group(2) else None
            source = raw_line.rstrip('\n')[39:].strip()
            if not source:
                continue
            if addr is None and not source.startswith(('.', ';')) and ':' not in source.split(None, 1)[0]:
                continue        # an instruction with no address was not assembled
        else:
            if not fields or not re.match(r'^\s*\d+\s*$', fields[0]):
                continue
            if len(fields) < 6:
                continue
            addr_s = fields[1].strip() if len(fields) > 1 else ''
            addr   = int(addr_s, 8) if _ADDR_RE.match(addr_s) else None
            source = ' '.join(f.strip() for f in fields[5:] if f.strip())
            if not source:
                continue
        # Track macro definition nesting; skip body lines (they're templates,
        # not executable code, and they share source text with real calls).
        src_upper = source.lstrip().upper()
        if src_upper.startswith('.MACRO'):
            macro_depth += 1
            # Still emit the .MACRO directive itself for context
            ins = parse_line(source, i)
            if ins is not None:
                ins.addr = addr
                result.append(ins)
            continue
        if src_upper.startswith('.ENDM') or src_upper.startswith('.MEXIT'):
            if macro_depth > 0:
                macro_depth -= 1
            ins = parse_line(source, i)
            if ins is not None:
                ins.addr = addr
                result.append(ins)
            continue
        if macro_depth > 0:
            # Collect identifiers from macro body lines so UnrefDataPass
            # can treat them as referenced (body may use shared buffers).
            for m in _IDENT_RAW_RE.finditer(source):
                _macro_body_refs.add(m.group(0).upper())
            continue   # inside macro definition — skip instruction emit
        ins = parse_line(source, i)
        if ins is not None:
            ins.addr = addr
            result.append(ins)
    return _scope_lsb_labels(_attach_labels(result))


_NUMERIC_LOCAL_RE = re.compile(r'^\d+\$$')


def _scope_lsb_labels(insns: List[Instruction]) -> List[Instruction]:
    """Qualify numeric local symbols by their current ``.ENABL LSB`` block.

    MACRO-11 permits labels such as 10$ to be reused after each .ENABL LSB.
    A plain string label map otherwise aliases every occurrence to the last
    definition, corrupting CFG reachability and branch-range analysis.
    Raw operand text is retained for diagnostics and suggested source.
    """
    block = 0
    for ins in insns:
        if ins.op == '.ENABL' and re.search(r'\bLSB\b', ins.raw, re.I):
            block += 1
            continue
        if not block:
            continue
        if ins.label and _NUMERIC_LOCAL_RE.match(ins.label):
            ins.label = f'__LSB{block}_{ins.label}'
        for operand in (ins.src, ins.dst):
            if operand and operand.sym and _NUMERIC_LOCAL_RE.match(operand.sym):
                operand.sym = f'__LSB{block}_{operand.sym}'
    return insns


def build_label_map(insns: List[Instruction]) -> Dict[str, int]:
    return {ins.label.upper(): ins.addr
            for ins in insns
            if ins.label and ins.addr is not None}


# ─── CONSTANT TABLE AND BUFFER SIZE INFERENCE ────────────────────────────────

_BLKX_ARG_RE  = re.compile(r'\.(?:BLKB|BLKW)\s+([^\s;,]+)', re.I)
_WORD_ARGS_RE = re.compile(r'\.WORD\s+([^;]+)',               re.I)
_BYTE_ARGS_RE = re.compile(r'\.BYTE\s+([^;]+)',               re.I)
_FLT2_ARGS_RE = re.compile(r'\.FLT2\s+([^;]+)',               re.I)
_FLT4_ARGS_RE = re.compile(r'\.FLT4\s+([^;]+)',               re.I)


def _eval_const(ins: Instruction) -> Optional[int]:
    """Extract the integer constant from a SYM=N or SYM: .EQU N instruction."""
    raw = _COMMENT_RE.sub('', ins.raw).strip()
    if ins.opcode == '.EQU':
        m = re.search(r'\.EQU\s+([^\s,]+)', raw, re.I)
        if m:
            return parse_number(m.group(1).strip())
    elif ins.opcode == '=':
        m = re.search(r'==?\s*([^\s,]+)', raw, re.I)
        if m:
            return parse_number(m.group(1).strip())
    return None


def build_const_table(insns: List[Instruction]) -> Dict[str, int]:
    """Build a symbol→integer table from EQU directives and SYM=N assignments."""
    table: Dict[str, int] = {}
    for ins in insns:
        if ins.label and ins.opcode in ('.EQU', '='):
            val = _eval_const(ins)
            if val is not None:
                table[ins.label.upper()] = val
    return table


def _infer_buf_size(ins: Instruction, consts: Dict[str, int]) -> Optional[int]:
    """Return the byte size of a data storage directive, or None if unknowable.

    Sources (in priority order):
      1. ; lint11: buf capacity=N comment annotation (explicit override)
      2. Literal numeric argument (.BLKB 80., .BLKW 40.)
      3. Symbolic argument resolved via consts (.BLKB BUFSZ where BUFSZ=80.)
      4. Element count for .WORD / .BYTE / .FLT2 / .FLT4
      5. String length for .ASCII / .ASCIZ / .ASCIC
    """
    op  = ins.opcode.upper()
    raw = _COMMENT_RE.sub('', ins.raw)
    if ins.label:
        raw = _LABEL_STRIP_RE.sub('', raw, count=1)

    # Priority 1: explicit annotation override
    if ins.comment:
        m = re.search(r'lint11:\s*buf\s+capacity\s*=\s*(\d+)', ins.comment, re.I)
        if m:
            return int(m.group(1))

    if op in ('.BLKB', '.BLKW'):
        m = _BLKX_ARG_RE.search(raw)
        if m:
            arg   = m.group(1).strip()
            count = parse_number(arg)
            if count is None:
                count = consts.get(arg.upper())
            if count is not None:
                return count * (2 if op == '.BLKW' else 1)

    elif op == '.WORD':
        m = _WORD_ARGS_RE.search(raw)
        if m:
            items = [x for x in (t.strip() for t in m.group(1).split(',')) if x]
            return len(items) * 2

    elif op == '.BYTE':
        m = _BYTE_ARGS_RE.search(raw)
        if m:
            items = [x for x in (t.strip() for t in m.group(1).split(',')) if x]
            return len(items)

    elif op in ('.ASCII', '.ASCIZ'):
        m = re.search(r'[/"]([^/"]*)[/"]', raw, re.I)
        if m:
            return len(m.group(1)) + (1 if op == '.ASCIZ' else 0)

    elif op == '.ASCIC':
        m = re.search(r'[/"]([^/"]*)[/"]', raw, re.I)
        if m:
            return len(m.group(1)) + 1   # +1 for count byte

    elif op == '.FLT2':
        m = _FLT2_ARGS_RE.search(raw)
        if m:
            items = [x for x in (t.strip() for t in m.group(1).split(',')) if x]
            return len(items) * 4   # 2 words (4 bytes) per FLT2

    elif op == '.FLT4':
        m = _FLT4_ARGS_RE.search(raw)
        if m:
            items = [x for x in (t.strip() for t in m.group(1).split(',')) if x]
            return len(items) * 8   # 4 words (8 bytes) per FLT4

    return None


# ─── RULE ENGINE ──────────────────────────────────────────────────────────────

class PeepholeRule:
    rule_id:     str = ""
    window_size: int = 1
    description: str = ""

    def match(self, window: Sequence[Instruction],
              ctx: Optional[MatchCtx] = None) -> Optional[Suggestion]:
        return None

    @staticmethod
    def _fmt(*insns: Instruction) -> str:
        return ' / '.join(i.raw.strip() for i in insns if i.raw.strip())

    @staticmethod
    def _reg_likely_dead(reg: str, real: List[Instruction], after: int,
                         returns_live: bool = False) -> bool:
        """
        Scan forward from real[after]; return True if reg is overwritten
        before it is read (suggesting it is dead at the call site).
        Conservative: returns False when uncertain.
        """
        reg = reg.upper()
        # Pure-write opcodes: the destination register is fully overwritten
        _pure_write = frozenset({'MOV', 'MOVB', 'CLR', 'CLRB', 'SXT', 'MFPS'})
        for ins in real[after: after + 8]:
            if ins.is_macro or ins.label:
                return False   # unknown / branch target — conservative
            if ins.op in ('RTS', 'RTI', 'RETURN'):
                # R0/R1 carry results out of a routine: only a caller knows if they are read
                return not (returns_live and reg in ('R0', 'R1'))
            if ins.op == 'HALT':
                return True
            if (ins.op in ('JSR', 'CALL', 'CALLR', 'JMP', 'EMT', 'TRAP', 'IOT', 'BPT', 'SOB')
                    or ins.op in _BRANCH_OPS):
                return False   # a callee or branch target may read it (register arguments)
            # Register-destination write by a pure-write op kills the register
            if (ins.dst and ins.dst.mode == 0 and
                    ins.dst.reg.upper() == reg and
                    ins.op in _pure_write):
                return True
            # Any other reference to reg means it is read
            if ins.uses_reg(reg):
                return False
        return False           # unknown — conservative


class RuleEngine:
    def __init__(self, rules: List[PeepholeRule]):
        self._by_size: dict[int, list] = defaultdict(list)
        for r in rules:
            self._by_size[r.window_size].append(r)

    def run(self, insns: List[Instruction]) -> List[Suggestion]:
        real      = [i for i in insns if i.opcode and not i.is_directive]
        label_map = build_label_map(insns)
        suggestions: List[Suggestion] = []

        for i in range(len(real)):
            for size, rules in self._by_size.items():
                if i + size > len(real):
                    continue
                window = real[i: i + size]
                # Skip if first instruction is a branch target
                if size > 1 and real[i].label:
                    continue
                # Skip if second instruction is a branch target.
                # Exception: size-3 rules (P50) may inspect real[i+2].label.
                if size >= 2 and real[i + 1].label:
                    continue
                ctx = MatchCtx(real=real, start=i, label_map=label_map)
                for rule in rules:
                    s = rule.match(window, ctx)
                    if s is not None:
                        suggestions.append(s)
                        break
        return suggestions

# ─── RULES — Group 1: Constant folding ────────────────────────────────────────

class P01_MovZeroClr(PeepholeRule):
    rule_id = "P01"; window_size = 1
    description = "MOV #0, dst → CLR dst"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op == 'MOV' and i.src and i.src.is_imm and
                i.src.imm == 0 and i.dst):
            safe = _changed_flags_dead(ctx, 1, {'C'})
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"CLR {i.dst}",
                              "Saves 1 word; carry is proven dead." if safe else
                              "Saves 1 word, but CLR clears C while MOV preserves C; "
                              "carry is not proven dead.",
                              saves_words=1, confirmed=safe)

class P02_AddOneInc(PeepholeRule):
    rule_id = "P02"; window_size = 1
    description = "ADD #1, dst → INC dst"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op == 'ADD' and i.src and i.src.is_imm and
                i.src.imm == 1 and i.dst):
            safe = _changed_flags_dead(ctx, 1, {'C'})
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"INC {i.dst}",
                              "Saves 1 word; carry is proven dead." if safe else
                              "Saves 1 word, but INC preserves C while ADD sets C; "
                              "carry is not proven dead.",
                              saves_words=1, confirmed=safe)

class P03_SubOneDec(PeepholeRule):
    rule_id = "P03"; window_size = 1
    description = "SUB #1, dst → DEC dst"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op == 'SUB' and i.src and i.src.is_imm and
                i.src.imm == 1 and i.dst):
            safe = _changed_flags_dead(ctx, 1, {'C'})
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"DEC {i.dst}",
                              "Saves 1 word; carry is proven dead." if safe else
                              "Saves 1 word, but DEC preserves C while SUB sets C; "
                              "carry is not proven dead.",
                              saves_words=1, confirmed=safe)

class P04_AddNeg1Dec(PeepholeRule):
    rule_id = "P04"; window_size = 1
    description = "ADD #177777 (−1), dst → DEC dst"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op == 'ADD' and i.src and i.src.is_imm and i.dst and
                i.src.imm is not None and
                i.src.imm in (-1, 0o177777, 65535)):
            safe = _changed_flags_dead(ctx, 1, {'C'})
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"DEC {i.dst}",
                              "Saves 1 word; carry is proven dead." if safe else
                              "Saves 1 word, but DEC preserves C while ADD sets C; "
                              "carry is not proven dead.",
                              saves_words=1, confirmed=safe)

class P05_CmpZeroTst(PeepholeRule):
    rule_id = "P05"; window_size = 1
    description = "CMP Rn, #0 → TST Rn"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op == 'CMP' and i.dst and i.dst.is_imm and
                i.dst.imm == 0 and i.src and i.src.is_reg):
            safe = _changed_flags_dead(ctx, 1, {'C'})
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"TST {i.src}",
                              "Saves 1 word; carry is proven dead." if safe else
                              "Saves 1 word, but CMP and TST differ in C; carry "
                              "is not proven dead.",
                              saves_words=1, confirmed=safe)

class P06_CmpZeroRevTst(PeepholeRule):
    rule_id = "P06"; window_size = 1
    description = "CMP #0, Rn → TST Rn  (CC sense reversed — verify branch polarity)"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op == 'CMP' and i.src and i.src.is_imm and
                i.src.imm == 0 and i.dst and i.dst.is_reg):
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"TST {i.dst}  ; verify branch polarity",
                              "Saves 1 word; CC sense of CMP #0,Rn differs from TST Rn.",
                              saves_words=1, confirmed=False)

class P07_AddSubZero(PeepholeRule):
    rule_id = "P07"; window_size = 1
    description = "ADD #0, dst / SUB #0, dst → remove (no-op)"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op in ('ADD', 'SUB') and i.src and i.src.is_imm and
                i.src.imm == 0 and i.dst):
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"; remove — {i.op} #0 is a no-op",
                              f"{i.op} #0 has no effect; remove.", saves_insns=1)

class P09_ComCom(PeepholeRule):
    rule_id = "P09"; window_size = 2
    description = "COM Rn / COM Rn → remove both (double complement = no-op)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('COM', 'COMB') and b.op in ('COM', 'COMB') and
                a.op == b.op and a.dst and b.dst and
                str(a.dst) == str(b.dst)):
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              "; remove both COM — double complement cancels",
                              "Double COM is a no-op.", saves_insns=2)

class P08_FoldAddSp(PeepholeRule):
    rule_id = "P08"; window_size = 2
    description = "Consecutive ADD #n, SP → single ADD"

    def match(self, w, ctx=None):
        a, b = w
        def _add_sp(i):
            return (i.op == 'ADD' and i.src and i.src.is_imm and
                    i.dst and i.dst.is_reg and i.dst.reg == 'SP')
        if (_add_sp(a) and _add_sp(b) and
                a.src.imm is not None and b.src.imm is not None):
            total = a.src.imm + b.src.imm
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"ADD #{total}., SP",
                              "Fold consecutive stack adjustments.", saves_insns=1)

# ─── RULES — Group 2: Redundant move elimination ──────────────────────────────

class P10_MiddlemanMov(PeepholeRule):
    rule_id = "P10"; window_size = 2
    description = "MOV A, Rn / MOV Rn, B → MOV A, B  (PDP-11 supports mem→mem)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('MOV', 'MOVB') and b.op in ('MOV', 'MOVB') and
                a.op == b.op and
                a.dst and a.dst.is_reg and
                b.src and b.src.is_reg and
                a.dst.reg == b.src.reg and a.src and b.dst and
                b.dst.reg != a.dst.reg):
            # a.op == b.op is required: when they differ (e.g. MOV mem,Rn /
            # MOVB Rn,dst), Rn's width mismatch is load-bearing -- the
            # register holds a full word but only its low byte is written
            # out, and collapsing to either MOV or MOVB on its own changes
            # how many bytes land at `dst` (confirmed against src/gss/
            # gsstkn.mac's GTWL: a literal "MOVB Rn,(R0)+" writing exactly
            # one byte would become a 2-byte MOV, corrupting a byte-stream
            # length encoding one byte at a time).
            reg   = a.dst.reg
            op    = a.op
            after = ctx.start + 2 if ctx else None
            dead  = (self._reg_likely_dead(reg, ctx.real, after)
                     if after is not None else False)
            if not dead:
                return None    # liveness not proven: a guess is not a finding
            sure = self._reg_likely_dead(reg, ctx.real, after, returns_live=True)
            reason = (f"Eliminate intermediate register {reg}." if sure else
                      f"Eliminate intermediate register {reg}: it is not read again before the return, "
                      f"unless the caller takes {reg} as a result.")
            dead = sure
            new_body = f"{op}\t{a.src}, {b.dst}"
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{op} {a.src}, {b.dst}",
                              reason, saves_words=1, saves_insns=1, confirmed=dead)

class P11_MovSelfTst(PeepholeRule):
    rule_id = "P11"; window_size = 1
    description = "MOV Rn, Rn → TST Rn"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op == 'MOV' and i.src and i.dst and
                i.src.is_reg and i.dst.is_reg and i.src.reg == i.dst.reg):
            return Suggestion(self.rule_id, i.line, i.raw.strip(),
                              f"TST {i.src}", "Self-move; use TST.")

class P12_MovRoundTrip(PeepholeRule):
    rule_id = "P12"; window_size = 2
    description = "MOV Rn, Rm / MOV Rm, Rn → MOV Rn, Rm"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'MOV' and b.op == 'MOV' and
                a.src and a.dst and b.src and b.dst and
                a.src.is_reg and a.dst.is_reg and
                b.src.is_reg and b.dst.is_reg and
                a.src.reg == b.dst.reg and a.dst.reg == b.src.reg):
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"MOV {a.src}, {a.dst}",
                              "Second MOV undoes first; drop it.", saves_insns=1)

class P13_ClrMovMem(PeepholeRule):
    rule_id = "P13"; window_size = 2
    description = "CLR Rn / MOV Rn, dst → CLR dst"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('CLR', 'CLRB') and a.dst and a.dst.is_reg and
                b.op in ('MOV', 'MOVB') and b.src and b.src.is_reg and
                b.src.reg == a.dst.reg and b.dst):
            # Width must follow b.op, not a.op: CLR/CLRB on a register
            # zeroes it either way (the value is 0 regardless), but the
            # merged instruction's write to `dst` must match b's width --
            # using a.op's width here would, e.g., turn a `CLR Rn / MOVB
            # Rn,(R0)+` byte-stream write (1 byte, advance by 1) into a
            # 2-byte `CLR dst` (advance by 2), corrupting layout. Confirmed
            # against src/gss/gssmic.mac and gsswrp.mac's SND_SEQ encoders.
            op = 'CLR' if b.op == 'MOV' else 'CLRB'
            rn = a.dst.reg
            # Must also confirm rn is dead after: this codebase's encoders
            # commonly CLR Rn once and reuse it as "the zero value" for
            # several subsequent MOVB Rn,(R3)+ writes (e.g. gssmic.mac/
            # gsswrp.mac zeroing multiple SND_SEQ bytes from one CLR) --
            # collapsing only the first pair would leave Rn never actually
            # zeroed for the rest.
            after = ctx.start + 2 if ctx else None
            dead  = (self._reg_likely_dead(rn, ctx.real, after)
                     if after is not None else False)
            reason = ("CLR directly to destination." if dead else
                      f"CLR directly to destination — verify {rn} dead after "
                      f"(not reused as a zero source for later writes).")
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{op} {b.dst}",
                              reason, saves_insns=1, confirmed=dead)

class P14_MovClrElim(PeepholeRule):
    rule_id = "P14"; window_size = 2
    description = "MOV src, Rn / CLR Rn (Rn overwritten) → MOV src, Rn then CLR alone"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('MOV', 'MOVB') and a.dst and a.dst.is_reg and
                b.op in ('CLR', 'CLRB') and b.dst and b.dst.is_reg and
                a.dst.reg == b.dst.reg):
            rn    = a.dst.reg
            after = ctx.start + 2 if ctx else None
            dead  = (self._reg_likely_dead(rn, ctx.real, after)
                     if after is not None else False)
            if not dead:
                return None
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{b.op} {rn}",
                              f"MOV result in {rn} immediately overwritten by CLR; drop MOV.",
                              saves_insns=1, confirmed=True)

# ─── RULES — Group 3: Stack cleanup ───────────────────────────────────────────

class P20_TstSpConsolidate(PeepholeRule):
    rule_id = "P20"; window_size = 2
    description = "N × TST (SP)+ → ADD #2N, SP"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'TST' and a.dst and a.dst.is_sp_pop and
                b.op == 'TST' and b.dst and b.dst.is_sp_pop):
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              "ADD #4., SP  ; extend if more TST (SP)+ follow",
                              "Two one-word TST pops and two-word ADD occupy the "
                              "same space; condition codes differ.",
                              saves_words=0, saves_insns=1, confirmed=False)

class P21_PushPopSame(PeepholeRule):
    rule_id = "P21"; window_size = 2
    description = "MOV Rn, -(SP) / MOV (SP)+, Rn (same reg) → remove both"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'MOV' and a.dst and a.dst.is_sp_push and
                a.src and a.src.is_reg and
                b.op == 'MOV' and b.src and b.src.is_sp_pop and
                b.dst and b.dst.is_reg and a.src.reg == b.dst.reg):
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              "; remove both (redundant push/pop of same register)",
                              "Register pushed then immediately popped unchanged.",
                              saves_insns=2)

class P22_PushPopDiff(PeepholeRule):
    rule_id = "P22"; window_size = 2
    description = "MOV Rn, -(SP) / MOV (SP)+, Rm → MOV Rn, Rm"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'MOV' and a.dst and a.dst.is_sp_push and
                a.src and a.src.is_reg and
                b.op == 'MOV' and b.src and b.src.is_sp_pop and
                b.dst and b.dst.is_reg and a.src.reg != b.dst.reg):
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"MOV {a.src}, {b.dst}",
                              "Eliminate stack round-trip.", saves_insns=1)

# ─── RULES — Group 4: PDP-11 addressing mode exploitation ─────────────────────

class P30_LoadIncAutoInc(PeepholeRule):
    rule_id = "P30"; window_size = 2
    description = "MOV (Rn), Rm / ADD #2, Rn → MOV (Rn)+, Rm"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('MOV', 'MOVB') and a.src and a.src.mode == 1 and
                b.op == 'ADD' and b.src and b.src.is_imm and
                b.src.imm == 2 and b.dst and b.dst.is_reg and
                b.dst.reg == a.src.reg):
            reg = a.src.reg
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{a.op} ({reg})+, {a.dst}",
                              f"Use autoincrement; {reg} incremented implicitly.",
                              saves_insns=1)

class P31_DecStoreAutoDec(PeepholeRule):
    rule_id = "P31"; window_size = 2
    description = "SUB #2, Rn / MOV Rm, (Rn) → MOV Rm, -(Rn)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'SUB' and a.src and a.src.is_imm and a.src.imm == 2 and
                a.dst and a.dst.is_reg and
                b.op in ('MOV', 'MOVB') and b.dst and b.dst.mode == 1 and
                b.dst.reg == a.dst.reg):
            reg = a.dst.reg
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{b.op} {b.src}, -({reg})",
                              "Use autodecrement.", saves_insns=1)

class P32_MovDerefElim(PeepholeRule):
    rule_id = "P32"; window_size = 2
    description = "MOV Rp, Rn / MOV (Rn), Rm → MOV (Rp), Rm"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'MOV' and a.src and a.src.is_reg and
                a.dst and a.dst.is_reg and
                b.op in ('MOV', 'MOVB') and b.src and b.src.mode == 1 and
                b.src.reg == a.dst.reg and b.dst and
                b.dst.reg != a.dst.reg):
            rp, rn = a.src.reg, a.dst.reg
            after  = ctx.start + 2 if ctx else None
            dead   = (self._reg_likely_dead(rn, ctx.real, after)
                      if after is not None else False)
            reason = (f"Eliminate intermediate register {rn}."
                      if dead else
                      f"Eliminate intermediate register {rn} — verify {rn} dead after.")
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{b.op} ({rp}), {b.dst}",
                              reason, saves_insns=1, confirmed=dead)

class P34_AbsIndirect(PeepholeRule):
    rule_id = "P34"; window_size = 2
    description = "MOV sym, Rn / MOV (Rn), Rm → MOV @sym, Rm"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'MOV' and a.src and a.src.reg == 'PC' and
                a.src.mode == 6 and not a.src.indirect and
                a.dst and a.dst.is_reg and
                b.op in ('MOV', 'MOVB') and b.src and b.src.mode == 1 and
                b.src.reg == a.dst.reg and b.dst and b.dst.reg != a.dst.reg):
            sym   = a.src.sym or str(a.src.index)
            rn    = a.dst.reg
            after = ctx.start + 2 if ctx else None
            dead  = (self._reg_likely_dead(rn, ctx.real, after)
                     if after is not None else False)
            reason = (f"Use relative-deferred; eliminate {rn}."
                      if dead else
                      f"Use relative-deferred; eliminate {rn} — verify {rn} dead after.")
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{b.op} @{sym}, {b.dst}",
                              reason, saves_insns=1, confirmed=dead)

class P36_AddIndexMov(PeepholeRule):
    rule_id = "P36"; window_size = 2
    description = "ADD #2, Rn / MOV (Rn), Rm → MOV 2(Rn_orig), Rm"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'ADD' and a.src and a.src.is_imm and
                a.src.imm is not None and a.src.imm > 0 and
                a.dst and a.dst.is_reg and
                b.op in ('MOV', 'MOVB') and b.src and b.src.mode == 1 and
                b.src.reg == a.dst.reg and b.dst):
            rn  = a.dst.reg
            off = a.src.imm
            after = ctx.start + 2 if ctx else None
            dead  = (self._reg_likely_dead(rn, ctx.real, after)
                     if after is not None else False)
            reason = (f"Use index mode; eliminate ADD."
                      if dead else
                      f"Use index mode; eliminate ADD — verify {rn} dead after.")
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{b.op} {off}.({rn}), {b.dst}",
                              reason, saves_insns=1, confirmed=dead)

class P37_DoubleDeref(PeepholeRule):
    rule_id = "P37"; window_size = 2
    description = "MOV (Rp), Rn / MOV (Rn), Rm → MOV @(Rp), Rm"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'MOV' and a.src and a.src.mode == 1 and
                a.dst and a.dst.is_reg and
                b.op in ('MOV', 'MOVB') and b.src and b.src.mode == 1 and
                b.src.reg == a.dst.reg and b.dst and b.dst.reg != a.dst.reg):
            rp    = a.src.reg
            rn    = a.dst.reg
            after = ctx.start + 2 if ctx else None
            dead  = (self._reg_likely_dead(rn, ctx.real, after)
                     if after is not None else False)
            reason = (f"Use double-indirect @({rp}); eliminate {rn}."
                      if dead else
                      f"Use double-indirect @({rp}); eliminate {rn} — verify {rn} dead after.")
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{b.op} @({rp}), {b.dst}",
                              reason, saves_insns=1, confirmed=dead)

# ─── RULES — Group 5: Condition-code awareness ────────────────────────────────

class P40_MovThenTst(PeepholeRule):
    rule_id = "P40"; window_size = 2
    description = "MOV src, dst / TST dst → MOV src, dst  (MOV sets CC)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('MOV', 'MOVB') and a.dst and
                b.op in ('TST', 'TSTB') and b.dst and
                str(a.dst) == str(b.dst)):
            safe = _changed_flags_dead(ctx, 2, {'C'})
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              "; remove TST — MOV already sets N and Z",
                              "MOV/MOVB sets N/Z and changed carry is proven dead."
                              if safe else
                              "MOV/MOVB sets N/Z, but removing TST changes carry; "
                              "carry is not proven dead.",
                              saves_words=1, saves_insns=1,
                              confirmed=safe)

class P41_ClrThenTst(PeepholeRule):
    rule_id = "P41"; window_size = 2
    description = "CLR dst / TST dst → CLR dst"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('CLR', 'CLRB') and a.dst and
                b.op in ('TST', 'TSTB') and b.dst and
                str(a.dst) == str(b.dst)):
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              "; remove TST — CLR always sets Z",
                              "CLR produces zero; TST is redundant.", saves_insns=1)

class P43_AluThenTest(PeepholeRule):
    rule_id = "P43"; window_size = 2
    description = "ALU op dst / CMP dst,#0 or TST dst → remove redundant CC test"

    _OPS = frozenset({'ADD','SUB','ADC','ADCB','SBC','SBCB',
                      'MUL','DIV','ASH','ASHC','XOR'})

    def match(self, w, ctx=None):
        a, b = w
        if not (a.op in self._OPS and a.dst):
            return None
        if (b.op == 'CMP' and b.src and b.dst and
                b.dst.is_imm and b.dst.imm == 0 and
                str(b.src) == str(a.dst)):
            safe = _changed_flags_dead(ctx, 2, {'C', 'V'})
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              f"; remove CMP — {a.op} sets N/Z",
                              f"{a.op} sets N/Z; changed C/V are proven dead."
                              if safe else
                              f"{a.op} sets N/Z, but changed C/V are not proven dead.",
                              saves_insns=1, confirmed=safe)
        if (b.op in ('TST', 'TSTB') and b.dst and
                str(b.dst) == str(a.dst)):
            safe = _changed_flags_dead(ctx, 2, {'C', 'V'})
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              f"; remove TST — {a.op} sets N/Z",
                              f"{a.op} sets N/Z; changed C/V are proven dead."
                              if safe else
                              f"{a.op} sets N/Z, but changed C/V are not proven dead.",
                              saves_insns=1, confirmed=safe)

class P44_IncDecThenCmp(PeepholeRule):
    rule_id = "P44"; window_size = 2
    description = "INC/DEC dst / CMP dst, #0 → INC/DEC dst"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('INC', 'INCB', 'DEC', 'DECB') and a.dst and
                b.op == 'CMP' and b.src and b.dst and
                b.dst.is_imm and b.dst.imm == 0 and
                str(b.src) == str(a.dst)):
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              f"; remove CMP — {a.op} sets N/Z",
                              f"{a.op} sets CC; CMP #0 is redundant.", saves_insns=1)

class P42_CcOpThenTst(PeepholeRule):
    rule_id = "P42"; window_size = 2
    description = "CC-setting op dst / TST dst → remove TST  (op already sets N/Z)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in _CC_ONE_OPS and a.dst and
                b.op in ('TST', 'TSTB') and b.dst and
                str(a.dst) == str(b.dst)):
            safe = _changed_flags_dead(ctx, 2, {'C', 'V'})
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              f"; remove TST — {a.op} sets N/Z",
                              f"{a.op} sets N/Z; changed C/V are proven dead."
                              if safe else
                              f"{a.op} sets N/Z, but changed C/V are not proven dead.",
                              saves_insns=1, confirmed=safe)

class P45_BitThenTstCmp(PeepholeRule):
    rule_id = "P45"; window_size = 2
    description = "BIT mask, Rn / TST Rn or CMP Rn, #0 → BIT sets CC; TST/CMP redundant"

    def match(self, w, ctx=None):
        a, b = w
        if not (a.op == 'BIT' and a.dst and a.dst.is_reg):
            return None
        rn = a.dst.reg
        if (b.op in ('TST', 'TSTB') and b.dst and b.dst.is_reg and
                b.dst.reg == rn):
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              f"; remove TST — BIT already sets N/Z",
                              "BIT is non-destructive and sets N/Z; TST is redundant.",
                              saves_insns=1)
        if (b.op == 'CMP' and b.src and b.src.is_reg and b.src.reg == rn and
                b.dst and b.dst.is_imm and b.dst.imm == 0):
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              f"; remove CMP — BIT already sets N/Z",
                              "BIT is non-destructive and sets N/Z; CMP #0 is redundant.",
                              saves_insns=1)

class P46_MovThenTstSrc(PeepholeRule):
    rule_id = "P46"; window_size = 2
    description = "MOV src, dst / TST src → remove TST  (MOV sets N/Z from src)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('MOV', 'MOVB') and a.src and a.dst and
                b.op in ('TST', 'TSTB') and b.dst and
                str(a.src) == str(b.dst) and not b.dst.has_side_effect):
            safe = _changed_flags_dead(ctx, 2, {'C'})
            return Suggestion(self.rule_id, b.line, b.raw.strip(),
                              f"; remove TST — MOV already set N/Z from src",
                              "MOV sets N/Z and changed carry is proven dead."
                              if safe else
                              "MOV sets N/Z, but removing TST changes carry; carry "
                              "is not proven dead.",
                              saves_insns=1, confirmed=safe)

# ─── RULES — Group 6: Branch optimization ─────────────────────────────────────

class P50_BranchOverBranch(PeepholeRule):
    rule_id = "P50"; window_size = 3
    description = "Bcc L1 / BR L2 / L1: → B!cc L2"

    def match(self, w, ctx=None):
        a, b, c = w
        target = (a.dst.sym if a.dst else None) or ''
        if (a.op in _BRANCH and a.dst and
                b.op == 'BR' and b.dst and
                c.label and c.label.upper() == target.upper()):
            inv = _BRANCH_INV.get(a.op)
            if not inv:
                return None

            # c's label may have been *forwarded* onto it (CfgPass's CFG
            # pre-pass carries a local label across intervening directive-
            # only lines) rather than sitting on c directly. That forwarding
            # is safe for CFG reachability, but NOT for this rewrite: a
            # directive that is actually a code-generating macro call (e.g.
            # `55$: .MSG <...>`) assembles to real, executable instructions
            # this parser never sees inside of, so "the next real
            # instruction after skipping directives" can be many words away
            # from where the label's address actually is. Confirmed on
            # src/wwsdmp.mac: forwarding L1 across four `.MSG` calls made
            # this rule fold `BNE L1 / BR L2 / L1: .MSG "enabled"` into
            # `BEQ L2`, which drops the BR's job of skipping that `.MSG`
            # block entirely -- one of the two messages ends up printing on
            # every run instead of exactly one of them, ever.
            #
            # Address data proves real adjacency directly: BR is always one
            # word (2 bytes), so c can only truly be "right after b" if
            # c.addr == b.addr + 2. Require that whenever addresses are
            # available; without them (a bare .mac parse) there's no way to
            # rule out an intervening code-generating macro, so stay
            # advisory rather than risk the same silent corruption.
            have_addrs = b.addr is not None and c.addr is not None
            verified   = have_addrs and c.addr == b.addr + 2
            if have_addrs and not verified:
                unverified_reason = (
                    f"confirmed NOT adjacent (gap={c.addr - b.addr - 2} bytes) "
                    "-- c's label is forwarded across real generated code "
                    "this parser can't see inside of (e.g. a .MSG call); "
                    "do not apply.")
            else:
                unverified_reason = (
                    "no address data to verify b and c are truly adjacent "
                    "-- c's label may be forwarded across a code-generating "
                    "directive; confirm manually before applying.")
            new_body = f"{inv}\t{b.dst}"
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"{inv} {b.dst}",
                              "Invert branch; skip redundant BR."
                              if verified else
                              f"Invert branch; skip redundant BR. Unverified: {unverified_reason}",
                              saves_words=1, saves_insns=1,
                              confirmed=verified)

class P51_DecBneSob(PeepholeRule):
    rule_id = "P51"; window_size = 2
    description = "DEC Rn / BNE label → SOB Rn, label  (within 63 words back)"

    def match(self, w, ctx=None):
        a, b = w
        if not (a.op == 'DEC' and a.dst and a.dst.is_reg and b.op == 'BNE' and b.dst):
            return None
        rn  = a.dst.reg
        sym = b.dst.sym or str(b.dst)
        display_sym = b.dst.raw or sym
        # Range verify: SOB displacement = (sob_addr + 2 - target_addr) / 2
        # must be 1..63 (backward only, ≤63 words).
        if ctx and a.addr is not None and ctx.label_map:
            target_addr = ctx.label_map.get(sym.upper())
            if target_addr is not None:
                sob_addr = a.addr   # SOB replaces DEC; its address is DEC's address
                disp = (sob_addr + 2 - target_addr)
                if disp % 2 != 0 or disp < 2 or disp > 126:
                    return None  # out of range or forward target — skip
                disp //= 2
                safe = _changed_flags_dead(ctx, 2, {'N', 'Z', 'V'})
                return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                                  f"SOB {rn}, {display_sym}",
                                  f"In range (disp=−{disp} words); saves 1 word + 1 insn; "
                                  + ("changed DEC flags are proven dead." if safe else
                                     "SOB does not reproduce DEC flags and they are not "
                                     "proven dead."),
                                  saves_words=1, saves_insns=1,
                                  confirmed=safe)
        # No address data — advisory
        return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                          f"SOB {rn}, {display_sym}",
                          "SOB saves 1 word; verify target ≤63 words back.",
                          saves_words=1, saves_insns=1, confirmed=False)

class P52_JmpToBr(PeepholeRule):
    rule_id = "P52"; window_size = 1
    description = "JMP sym → BR sym  (saves 1 word if within ±128 words)"

    def match(self, w, ctx=None):
        i = w[0]
        if (i.op != 'JMP' or not i.dst or
                i.dst.reg != 'PC' or not i.dst.sym or i.dst.indirect):
            return None

        sym = i.dst.sym
        display_sym = i.dst.raw or sym

        # Verify range when we have both addresses
        if (ctx and i.addr is not None and ctx.label_map):
            target_addr = ctx.label_map.get(sym.upper())
            if target_addr is not None:
                # BR displacement: (target − (jmp_addr + 2)) / 2
                # must fit in signed 8-bit integer (−128..127)
                disp = (target_addr - (i.addr + 2))
                if disp % 2 != 0:
                    return None          # odd displacement — not a valid BR target
                disp //= 2
                if disp < -128 or disp > 127:
                    return None          # confirmed out of BR range — JMP is correct
                return Suggestion(self.rule_id, i.line, i.raw.strip(),
                                  f"BR {display_sym}",
                                  f"In range (disp={disp:+d} words); saves 1 word.",
                                  saves_words=1,confirmed=True)

        # No address data — advisory
        return Suggestion(self.rule_id, i.line, i.raw.strip(),
                          f"BR {display_sym}",
                          "Use BR if target within ±128 words; saves 1 word.",
                          saves_words=1, confirmed=False)

class P53_TailCall(PeepholeRule):
    rule_id = "P53"; window_size = 2
    description = "JSR PC, foo / RTS PC → JMP foo  (tail call)"

    def match(self, w, ctx=None):
        a, b = w
        is_call = ((a.op == 'JSR' and a.src and a.src.reg == 'PC') or
                   a.op == 'CALL')
        is_rts  = (b.op == 'RETURN' or
                   (b.op == 'RTS' and b.src and b.src.reg == 'PC'))
        if is_call and is_rts and a.dst:
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"JMP {a.dst}",
                              "Tail call: replace JSR/RTS with JMP; saves one word "
                              "and one stack frame.",
                              saves_words=1, saves_insns=1)


def _extract_epilogue(real: List[Instruction], start_idx: int) -> Optional[tuple[List[str], List[Instruction]]]:
    """
    Given an instruction stream and starting index (the instruction following CLC or SEC),
    extract the register pop sequence and return instruction.
    Returns (popped_registers, epilogue_instructions) or None.
    Handles:
      - POP <R5,R4,R3,R2>, POP R5, .POP, POPR, $POPR
      - Discrete MOV (SP)+, Rn
      - Ends with RETURN or RTS PC (or bare RTS)
    """
    popped: List[str] = []
    insns: List[Instruction] = []
    idx = start_idx
    while idx < len(real):
        ins = real[idx]
        op = ins.op
        if op in ('POP', '.POP', 'POPR', '$POPR'):
            clean_raw = _COMMENT_RE.sub('', ins.raw)
            regs = [r.upper() for r in re.findall(r'\b(R[0-5]|SP|PC)\b', clean_raw, re.I)]
            if not regs:
                break
            popped.extend(regs)
            insns.append(ins)
            idx += 1
        elif (op == 'MOV' and ins.src and ins.src.is_sp_pop and
              ins.dst and ins.dst.is_reg):
            popped.append(ins.dst.reg.upper())
            insns.append(ins)
            idx += 1
        elif op == 'RETURN' or (op == 'RTS' and (not ins.src or ins.src.reg.upper() == 'PC')):
            insns.append(ins)
            if popped:
                return (popped, insns)
            return None
        else:
            break
    return None


class P54_CommonEpilogue(PeepholeRule):
    rule_id = "P54"; window_size = 1
    description = "CLC/SEC duplicate pop epilogues → branch to common exit (99$:)"

    def match(self, w, ctx=None):
        if not ctx or not ctx.real:
            return None
        a = w[0]
        if a.op not in ('CLC', 'SEC'):
            return None

        # Extract epilogue for instruction 'a'
        e1 = _extract_epilogue(ctx.real, ctx.start + 1)
        if not e1:
            return None
        regs1, e1_insns = e1
        # Success epilogue instructions should not have jump labels
        if any(ins.label for ins in e1_insns):
            return None

        partner_op = 'SEC' if a.op == 'CLC' else 'CLC'
        next_idx = ctx.start + 1 + len(e1_insns)

        # 1. Find start of current routine
        routine_start = ctx.start
        while routine_start > 0:
            if ctx.real[routine_start].label and not _is_local_label(ctx.real[routine_start].label):
                break
            prev_ins = ctx.real[routine_start - 1]
            if prev_ins.label and not _is_local_label(prev_ins.label):
                break
            routine_start -= 1

        # 2. Collect all labels within the routine and find routine end
        routine_labels = set()
        routine_end = len(ctx.real)
        for idx in range(routine_start, len(ctx.real)):
            ins = ctx.real[idx]
            if ins.label and not _is_local_label(ins.label) and idx > ctx.start:
                routine_end = idx
                break
            if ins.label:
                base_label = re.sub(r'^__LSB\d+_', '', ins.label.upper()).rstrip(':')
                routine_labels.add(base_label)

        # 3. Look forward in the same routine for matching partner epilogue
        matched_partner: Optional[tuple[Instruction, int, List[Instruction]]] = None
        for idx in range(next_idx, routine_end):
            ins = ctx.real[idx]
            if ins.op == partner_op:
                e2 = _extract_epilogue(ctx.real, idx + 1)
                if e2:
                    regs2, e2_insns = e2
                    if regs1 == regs2:
                        matched_partner = (ins, idx, e2_insns)
                        break

        if matched_partner is None:
            return None

        p_ins, p_idx, e2_insns = matched_partner

        # Choose common exit label (canonical RSX-11M exit label is 99$)
        exit_label = "99$"
        if exit_label in routine_labels or exit_label.rstrip('$') in routine_labels:
            for num in range(98, 90, -1):
                candidate = f"{num}$"
                if candidate not in routine_labels and candidate.rstrip('$') not in routine_labels:
                    exit_label = candidate
                    break

        saves = len(regs1)
        branch_op = "BR"
        if ctx.label_map and a.addr is not None and p_ins.addr is not None:
            disp = (p_ins.addr - a.addr) // 2
            if disp < -128 or disp > 127:
                branch_op = "JMP"
                saves = max(0, saves - 1)

        return Suggestion(
            self.rule_id, a.line, self._fmt(a, *e1_insns),
            f"{a.op} / {branch_op} {exit_label}  ; common exit at {exit_label}: after {p_ins.op}",
            f"Identical {len(regs1)}-register restore epilogue on {a.op} and {p_ins.op} paths; "
            f"consolidate at {exit_label}: to save {saves} word{'s' if saves != 1 else ''}.",
            saves_words=saves, saves_insns=saves, confirmed=True)


# ─── RULES — Group 7: Byte / word operations ──────────────────────────────────

class P61_MovbBicZeroExt(PeepholeRule):
    rule_id = "P61"; window_size = 2
    description = "MOVB src, Rn / BIC #177400, Rn → CLR Rn / BISB src, Rn"

    _MASK = frozenset({0o177400, 0xFF00, 65280})

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'MOVB' and a.dst and a.dst.is_reg and
                b.op == 'BIC' and b.src and b.src.is_imm and
                b.dst and b.dst.is_reg and b.dst.reg == a.dst.reg and
                b.src.imm in self._MASK and
                a.src and a.src.reg != a.dst.reg):
            rn = a.dst.reg
            safe = _changed_flags_dead(ctx, 2, {'N'})
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"CLR {rn} / BISB {a.src}, {rn}",
                              "Zero-extend without sign-extension residue; the "
                              "immediate mask extension word is eliminated; "
                              + ("changed N is proven dead." if safe else
                                 "changed N is not proven dead."),
                              saves_words=1, confirmed=safe)

class P62_SwabSwab(PeepholeRule):
    rule_id = "P62"; window_size = 2
    description = "SWAB Rn / SWAB Rn → remove both (net no-op)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op == 'SWAB' and b.op == 'SWAB' and
                a.dst and b.dst and str(a.dst) == str(b.dst)):
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              "; remove both SWAB — net no-op",
                              "Double SWAB cancels out.", saves_insns=2)

# ─── RULES — Multi-instruction ────────────────────────────────────────────────

class PM1_LoadOpStore(PeepholeRule):
    rule_id = "PM1"; window_size = 3
    description = "MOV X, Rn / op Rn / MOV Rn, X → op X"

    _ONE_OP_MEM = frozenset({
        'INC','INCB','DEC','DECB','NEG','NEGB','CLR','CLRB',
        'COM','COMB','ASL','ASLB','ASR','ASRB','ROL','ROLB','ROR','RORB',
    })

    def match(self, w, ctx=None):
        a, b, c = w
        if (a.op == 'MOV' and a.dst and a.dst.is_reg and
                c.op == 'MOV' and c.src and c.src.is_reg and
                a.dst.reg == c.src.reg and
                b.dst and b.dst.is_reg and b.dst.reg == a.dst.reg and
                b.op in self._ONE_OP_MEM and
                a.src and c.dst and str(a.src) == str(c.dst)):
            rn    = a.dst.reg
            # Must confirm rn is dead after the round-trip: callers commonly
            # keep reusing it (e.g. an ASL'd value carried into further
            # shift/add steps, as in src/appl/gssclient.mac's decimal port
            # parser at PORTNO). Without this check the suggestion can drop
            # a value the very next instruction depends on.
            after = ctx.start + 3 if ctx else None
            dead  = (self._reg_likely_dead(rn, ctx.real, after)
                     if after is not None else False)
            reason = (f"Operate on memory directly; eliminate register {rn}."
                      if dead else
                      f"Operate on memory directly; eliminate register {rn} "
                      f"— verify {rn} dead after.")
            return Suggestion(self.rule_id, a.line, self._fmt(a, b, c),
                              f"{b.op} {a.src}",
                              reason, saves_insns=2, confirmed=dead)

# ─── SHARED HELPERS ──────────────────────────────────────────────────────────

def _is_local_label(label: str) -> bool:
    """True for MACRO-11 local labels like 10$, 30$, 90$ (digit-prefixed)."""
    return bool(label) and (bool(_NUMERIC_LOCAL_RE.match(label)) or
                            bool(re.match(r'^__LSB\d+_\d+\$$', label)))


def _routine_cuts(insns: List[Instruction]):
    """Return (real, cuts) for routine-slice iteration.

    real  = instructions that have opcodes and are not directives.
    cuts  = list of slice-start indices into real, terminated by len(real).

    Each non-local named label starts a new routine entry point.  The helper
    is shared by CfgPass, MemLifetimePass, and any future interprocedural pass.
    """
    real = [i for i in insns if i.opcode and not i.is_directive]
    if not real:
        return real, [0, 0]
    boundary_lines: set = {i.line for i in insns
                           if i.label and not _is_local_label(i.label)}
    cuts = [0]
    for idx in range(1, len(real)):
        if any(real[idx - 1].line < bl <= real[idx].line
               for bl in boundary_lines):
            cuts.append(idx)
    cuts.append(len(real))
    return real, cuts


def _boundary_labels(insns: List[Instruction]) -> List[Tuple[int, str]]:
    """Sorted (line, label) pairs for every non-local label in `insns`.

    Lets a caller resolve a routine's display name even when its entry
    label lands on a directive-only line and so never survives into
    `_routine_cuts()`'s `real` list. Concretely: `START::` on its own line
    immediately followed by `.MSG <"...">` (a directive) before the first
    real instruction (confirmed in `src/tlsini.mac`) forwards the label
    (via `_attach_labels`) onto the `.MSG` line, which `_routine_cuts`
    then filters out -- so `real[0].label` for that slice is blank and a
    naive `routine_insns[0].label or '<top>'` misreports the routine as
    an unnamed '<top>' block.
    """
    return sorted((i.line, i.label) for i in insns
                  if i.label and not _is_local_label(i.label))


def _routine_name_at(boundaries: List[Tuple[int, str]], start_line: int) -> str:
    """Most recent boundary label at or before `start_line`, else '<top>'."""
    name = '<top>'
    for line, label in boundaries:
        if line <= start_line:
            name = label
        else:
            break
    return name


# ─── PHASE 4: REGISTER ALLOCATION ANALYSIS ────────────────────────────────────

_SAVAL_REGS = frozenset({'R0', 'R1', 'R2', 'R3', 'R4', 'R5'})
_SAVRG_REGS = frozenset({'R3', 'R4', 'R5'})


def _save_macro(ins: Instruction) -> Optional[Tuple[str, FrozenSet[str]]]:
    """Return (label, saved-register-set) if ins protects callee-saved
    registers: a CALL/JSR to $SAVAL/$SAVRG (RSX-11M's supervisor-mode save
    macros), or this codebase's own explicit PUSH <regs> convention. A PUSH
    is presumed matched by a later POP of the same set; SA0x only cares
    what's protected across the routine body, not the push/pop pairing
    itself (that's ST01's job)."""
    if ins.op in ('CALL', 'JSR', '$SAVAL', '$SAVRG'):
        if ins.op == '$SAVAL':
            return ('$SAVAL', _SAVAL_REGS)
        if ins.op == '$SAVRG':
            return ('$SAVRG', _SAVRG_REGS)
        if ins.dst and ins.dst.sym:
            sym = ins.dst.sym.upper()
            if sym == '$SAVAL':
                return ('$SAVAL', _SAVAL_REGS)
            if sym == '$SAVRG':
                return ('$SAVRG', _SAVRG_REGS)
    if ins.op == 'PUSH':
        clean = _COMMENT_RE.sub('', ins.raw)
        regs = frozenset(r.upper() for r in re.findall(r'\bR[0-5]\b', clean, re.I))
        if regs:
            return ('PUSH', regs)
    return None


class RegisterAllocPass:
    """
    Phase 4: Routine-scoped register use analysis.
    Detects over-saving ($SAVAL when $SAVRG or nothing suffices) and
    missing saves (R3-R5 written without any save macro).

    RSX-11M convention:
      R0-R2  scratch / return values (caller does NOT expect preservation)
      R3-R5  callee-saved ($SAVRG range; caller expects preservation)

    Scoped per routine via `_routine_cuts()` (one non-local label to the
    next) rather than reset at every RETURN/RTS. A routine with an early-
    exit fast path (POP + RETURN) that then continues via a local label
    into its main body -- the same multi-exit shape that caused ST01's
    false positives -- would otherwise lose its save-macro context after
    the first RETURN and have its remaining, still-in-scope register
    writes misattributed to a phantom '<top>' routine (confirmed on
    TKTENC in tls/tlstkt.mac: the writes belong to TKTENC's own body, not
    to some unnamed code after it).
    """

    _WORK_REGS     = ('R0', 'R1', 'R2', 'R3', 'R4', 'R5')
    _CALLEE_SAVED  = frozenset({'R3', 'R4', 'R5'})

    def __init__(self):
        self.issues: List[Suggestion] = []

    def run(self, insns: List[Instruction]):
        real, cuts = _routine_cuts(insns)
        if not real:
            return
        boundaries = _boundary_labels(insns)
        for ci in range(len(cuts) - 1):
            routine_insns = real[cuts[ci]:cuts[ci + 1]]
            if routine_insns:
                self._analyze_routine(routine_insns, boundaries)

    @staticmethod
    def _is_public(first: Instruction) -> bool:
        """A routine whose entry label is local to the module (one colon) is a
        private helper: its callers are in the same file and may rely on what it
        clobbers.  Only an exported entry (NAME::) promises the convention."""
        m = re.match(r'\s*([A-Za-z0-9_.$]+)(::?)', first.raw or '')
        return bool(m is None or m.group(2) == '::')

    def _analyze_routine(self, routine_insns: List[Instruction],
                          boundaries: List[Tuple[int, str]]):
        routine      = routine_insns[0].label or \
                       _routine_name_at(boundaries, routine_insns[0].line)
        routine_line = routine_insns[0].line

        save_op:   Optional[str]       = None
        save_regs: FrozenSet[str]      = frozenset()
        save_line = routine_line
        modified: set = set()

        manual: set = set()       # R3-R5 saved by hand: MOV Rn,-(SP)
        for ins in routine_insns:
            if (ins.op == 'MOV' and ins.src and ins.src.is_reg and ins.dst and ins.dst.mode == 4
                    and ins.dst.reg.upper() == 'SP' and ins.src.reg.upper() in self._CALLEE_SAVED):
                manual.add(ins.src.reg.upper())
            if save_op is None:
                sm = _save_macro(ins)
                if sm:
                    save_op, save_regs = sm
                    save_line = ins.line
            # Track direct register writes; skip cross-routine calls (callee saves its own)
            if ins.op not in ('JSR', 'CALL'):
                for r in self._WORK_REGS:
                    if ins.writes_reg(r):
                        modified.add(r)

        mod        = modified
        callee_mod = mod & self._CALLEE_SAVED     # R3-R5 actually written

        if save_op == '$SAVAL':
            if not callee_mod:
                # $SAVAL used but none of R3-R5 written — no callee-save needed at all
                scratch_used = ', '.join(sorted(mod)) or 'none'
                self.issues.append(Suggestion(
                    'SA02', save_line, 'CALL $SAVAL', 'remove (or use $SAVRG)',
                    f"Routine '{routine}': $SAVAL but R3-R5 never written "
                    f"(only modified: {scratch_used}); R0-R2 are scratch — no save needed.",
                    confirmed=True))
            else:
                # $SAVAL used and R3-R5 modified — $SAVRG is sufficient (saves 6 bytes)
                callee_str = ', '.join(sorted(callee_mod))
                self.issues.append(Suggestion(
                    'SA03', save_line, 'CALL $SAVAL', 'CALL $SAVRG',
                    f"Routine '{routine}': $SAVAL saves R0-R5 but only {callee_str} "
                    f"of R3-R5 need callee-save; $SAVRG saves 6 bytes.",
                    confirmed=True))

        elif save_op == '$SAVRG':
            if not callee_mod:
                # $SAVRG but no R3-R5 written — no save needed
                scratch_used = ', '.join(sorted(mod)) or 'none'
                self.issues.append(Suggestion(
                    'SA02', save_line, 'CALL $SAVRG', 'remove save',
                    f"Routine '{routine}': $SAVRG but R3-R5 never written "
                    f"(only modified: {scratch_used}); no callee-save needed.",
                    confirmed=True))

        elif save_op == 'PUSH':
            # PUSH <regs>: only the listed registers are protected. Missing
            # exactly the unprotected subset (if any) is real signal; full
            # coverage (the common case) is not a finding at all.
            unprotected = callee_mod - save_regs
            if unprotected:
                unprotected_str = ', '.join(sorted(unprotected))
                pushed_str      = ', '.join(sorted(save_regs)) or 'none'
                self.issues.append(Suggestion(
                    'SA04', routine_line, '',
                    f'PUSH <{unprotected_str}>',
                    f"Routine '{routine}': writes {unprotected_str} (callee-saved) "
                    f"but PUSH at line {save_line} only saves <{pushed_str}>; "
                    f"caller's register values may be lost.",
                    confirmed=False))

        elif save_op is None and (callee_mod - manual) and self._is_public(routine_insns[0]):
            # R3-R5 written without any save — caller's values lost (advisory)
            callee_str = ', '.join(sorted(callee_mod - manual))
            self.issues.append(Suggestion(
                'SA04', routine_line, '', 'CALL $SAVRG',
                f"Routine '{routine}': writes {callee_str} (callee-saved) "
                f"without $SAVAL/$SAVRG/PUSH; caller's register values may be lost.",
                confirmed=False))


# ─── ROUTINE-SCOPED STACK TRACKER ─────────────────────────────────────────────

class RoutineTracker:
    """
    Phase 5: CFG-based stack-balance check (ST01).

    Propagates SP depth along CFG edges per routine instead of scanning
    linearly and resetting the running depth only at RTS/RTI/RETURN. The
    old linear model double-counted independent, each-individually-balanced
    multi-exit routines: e.g. TKTDEC in tls/tlstkt.mac has two RETURN paths
    that each do their own matching SUB #N,SP / ADD #N,SP, but a SUB shared
    before the branch point, once "consumed" by resetting depth to 0 at the
    first exit's RETURN, looked unmatched to the second exit's own ADD even
    though each path is independently correct. A finding now fires only
    when a RETURN/RTS/RTI block's net depth (propagated from the routine's
    entry along real CFG edges) is nonzero, or when two different paths
    reach the same block with two different depths (a genuine structural
    imbalance).

    `.depth` retains the old end-of-file bookkeeping (nonzero only if the
    file has trailing SP-touching code after its last RTS/RTI/RETURN, e.g.
    malformed/truncated input) via a simple linear scan fed by `track()` --
    this diagnostic was never part of the false-positive-prone per-routine
    ST01 check, which now lives in `run()`.
    """

    def __init__(self):
        self.issues:     List[Suggestion] = []
        self._eof_depth: int              = 0

    @staticmethod
    def _delta(ins: Instruction) -> int:
        d = 0
        for operand in (ins.src, ins.dst):
            if operand and operand.is_sp_push:  d += 2
            elif operand and operand.is_sp_pop: d -= 2
        if ins.op in ('ADD', 'SUB') and ins.src and ins.src.is_imm and ins.dst:
            if ins.dst.is_reg and ins.dst.reg == 'SP' and ins.src.imm is not None:
                d += ins.src.imm if ins.op == 'SUB' else -ins.src.imm
        if ins.op in ('PUSH', 'POP'):
            clean = _COMMENT_RE.sub('', ins.raw)
            regs  = re.findall(r'\bR[0-5]\b', clean, re.I)
            d += (2 * len(regs)) if ins.op == 'PUSH' else (-2 * len(regs))
        return d

    def track(self, ins: Instruction):
        """Linear end-of-file depth bookkeeping only (see `.depth`); ST01
        findings come from `run()`, called separately with the full list."""
        self._eof_depth += self._delta(ins)
        if ins.op in ('RTS', 'RTI', 'RETURN'):
            self._eof_depth = 0

    def run(self, insns: List[Instruction]):
        real, cuts = _routine_cuts(insns)
        if not real:
            return
        boundaries = _boundary_labels(insns)
        for ci in range(len(cuts) - 1):
            routine_insns = real[cuts[ci]:cuts[ci + 1]]
            if routine_insns:
                self._run_routine(routine_insns, boundaries)

    def _run_routine(self, routine_insns: List[Instruction],
                      boundaries: List[Tuple[int, str]]):
        blocks = build_cfg(routine_insns)
        if not blocks:
            return
        routine_name = routine_insns[0].label or \
                       _routine_name_at(boundaries, routine_insns[0].line)
        routine_line = routine_insns[0].line
        # An SP adjustment by a register or memory operand (ADD R2,SP / MOV R5,SP)
        # is a runtime amount; the balance cannot be proven either way, so say nothing.
        for i in routine_insns:
            if (i.dst and i.dst.is_reg and i.dst.reg == 'SP' and i.dst.mode == 0
                    and not (i.op in ('ADD', 'SUB') and i.src and i.src.is_imm)):
                return
        block_delta  = [sum(self._delta(i) for i in b.insns) for b in blocks]

        depth_in: List[Optional[int]] = [None] * len(blocks)
        depth_in[0] = 0
        queue = [0]
        flagged_conflict: set = set()
        while queue:
            idx = queue.pop()
            din = depth_in[idx]
            if din is None:
                continue
            dout = din + block_delta[idx]
            for s in blocks[idx].succs:
                if depth_in[s] is None:
                    depth_in[s] = dout
                    queue.append(s)
                elif depth_in[s] != dout and s not in flagged_conflict:
                    flagged_conflict.add(s)
                    first = blocks[s].insns[0] if blocks[s].insns else routine_insns[0]
                    self.issues.append(Suggestion(
                        'ST01', first.line, first.raw.strip(), '',
                        f"Stack depth conflict reaching this point "
                        f"({depth_in[s]:+d} vs {dout:+d} bytes) "
                        f"(routine '{routine_name}' from line {routine_line}).",
                        confirmed=False))

        for idx, blk in enumerate(blocks):
            if not blk.insns or depth_in[idx] is None:
                continue   # unreachable block — DB01's territory, not ST01's
            last = blk.insns[-1]
            if last.op in ('RTS', 'RTI', 'RETURN'):
                dout = depth_in[idx] + block_delta[idx]
                if dout != 0:
                    self.issues.append(Suggestion(
                        'ST01', last.line, last.raw.strip(), '',
                        f"Stack imbalance {dout:+d} bytes at {last.op} "
                        f"(routine '{routine_name}' from line {routine_line}).",
                        confirmed=False))

    @property
    def depth(self) -> int:
        return self._eof_depth   # non-zero if file ends without RTS

# ─── PHASE 5 LITE: CFG + DEAD BLOCK DETECTION ────────────────────────────────

_UNCONDITIONAL = frozenset({'BR', 'JMP', 'RTS', 'RTI', 'RETURN', 'HALT'})
_BRANCH_OPS    = _UNCONDITIONAL | frozenset({
    'BNE','BEQ','BMI','BPL','BCS','BCC','BVS','BVC',
    'BGT','BGE','BLT','BLE','BHI','BLOS','BHIS','BLO','SOB',
})


@dataclass
class BasicBlock:
    index:  int
    insns:  List[Instruction]
    succs:  List[int]   = field(default_factory=list)
    preds:  List[int]   = field(default_factory=list)
    reachable:       bool = False
    maybe_reachable: bool = False  # reachable from a labeled-but-unproven block


def build_cfg(insns: List[Instruction]) -> List[BasicBlock]:
    """Split instruction list into basic blocks and link successor edges.

    `insns` must already be filtered to real (non-directive) instructions.
    Labels should have been propagated onto those instructions by the caller.
    """
    real = insns  # caller already filtered
    if not real:
        return []

    # Step 1: find block leaders
    leaders: set = {0}
    for idx, i in enumerate(real):
        if i.op in _BRANCH_OPS:
            if idx + 1 < len(real):
                leaders.add(idx + 1)          # fall-through is a leader
            # branch target (sym label) will be matched below
        if i.label:
            leaders.add(idx)

    # Step 2: build label → block-index map
    sorted_leaders = sorted(leaders)
    leader_idx     = {pos: n for n, pos in enumerate(sorted_leaders)}

    label_to_block: Dict[str, int] = {}
    for n, pos in enumerate(sorted_leaders):
        lbl = real[pos].label
        if lbl:
            label_to_block[lbl.upper()] = n

    # Step 3: cut instruction list into blocks
    blocks: List[BasicBlock] = []
    for n, start in enumerate(sorted_leaders):
        end = sorted_leaders[n + 1] if n + 1 < len(sorted_leaders) else len(real)
        blocks.append(BasicBlock(index=n, insns=real[start:end]))

    addr_to_block: Dict[int, int] = {}
    for block in blocks:
        for ins in block.insns:
            if ins.addr is not None:
                addr_to_block[ins.addr] = block.index

    def target_block(ins: Instruction) -> Optional[int]:
        """Resolve a named or location-counter-relative branch target."""
        if not ins.dst or not ins.dst.sym:
            return None
        sym = ins.dst.sym.upper()
        named = label_to_block.get(sym)
        if named is not None:
            return named
        if ins.addr is None:
            return None
        relative = re.match(r'^\.\s*([+-])\s*([0-7]+)$', ins.dst.raw.strip())
        if not relative:
            return None
        delta = int(relative.group(2), 8)
        if relative.group(1) == '-':
            delta = -delta
        return addr_to_block.get(ins.addr + delta)

    # Step 4: wire successor edges
    for n, blk in enumerate(blocks):
        if not blk.insns:
            continue
        last = blk.insns[-1]
        fall = n + 1
        if last.op in _UNCONDITIONAL:
            # Unconditional: no fall-through
            tgt = target_block(last)
            if tgt is not None:
                blk.succs.append(tgt)
                blocks[tgt].preds.append(n)
        else:
            # Conditional or non-branch: fall-through always live
            if fall < len(blocks):
                blk.succs.append(fall)
                blocks[fall].preds.append(n)
            # Taken edge for conditional branches
            tgt = target_block(last)
            if tgt is not None and tgt not in blk.succs:
                blk.succs.append(tgt)
                blocks[tgt].preds.append(n)

    # Step 5: mark reachable blocks (BFS).  Seed with block 0 plus any block
    # that is a target of a CALL/JSR within this routine (local subroutines).
    if blocks:
        call_targets = set()
        for i in real:
            if i.op in ('CALL', 'JSR') and i.dst and i.dst.sym:
                tgt = label_to_block.get(i.dst.sym.upper())
                if tgt is not None:
                    call_targets.add(tgt)

        queue = [0] + list(call_targets)
        for idx in queue:
            blocks[idx].reachable = True
        while queue:
            cur = queue.pop()
            for s in blocks[cur].succs:
                if not blocks[s].reachable:
                    blocks[s].reachable = True
                    queue.append(s)

        # Step 6: propagate maybe_reachable from labeled unreachable blocks
        # (they may be reachable through hidden macro-expansion paths).
        maybe_queue = [b.index for b in blocks
                       if not b.reachable and b.insns and b.insns[0].label]
        for idx in maybe_queue:
            blocks[idx].maybe_reachable = True
        while maybe_queue:
            cur = maybe_queue.pop()
            for s in blocks[cur].succs:
                if not blocks[s].reachable and not blocks[s].maybe_reachable:
                    blocks[s].maybe_reachable = True
                    maybe_queue.append(s)

    return blocks


class CfgPass:
    """
    Phase 5 lite: CFG-based analysis.
    DB01 — dead basic block (unreachable code after unconditional branch).

    Builds per-routine CFGs to avoid false positives: each named (non-local)
    label starts a new routine entry point, which is always reachable.
    """

    def __init__(self):
        self.issues: List[Suggestion] = []

    def run(self, insns: List[Instruction],
            map_xref: Optional[Dict[str, frozenset]] = None):
        # Pre-pass: propagate labels from directive/label-only lines onto the
        # next real instruction so that branch targets inside macros resolve.
        # We iterate the FULL insns (including directives) so that labels on
        # macro invocation lines (e.g. "10$: .MSG ...") are forwarded.
        #
        # This mutates the shared Instruction objects deliberately: other
        # passes that run after CfgPass in the same pipeline (e.g. P50,
        # which needs a branch target's label to appear on the instruction
        # immediately after an intervening directive to recognize a valid
        # fold) rely on seeing this forwarding too. `ins.label` therefore
        # does not always name a label literally written on that source
        # line.
        pending_label: Optional[str] = None
        for i in insns:
            if i.label:
                if _is_local_label(i.label):
                    pending_label = i.label   # carry forward local label
                # Non-local labels stay on their own instruction (kept as-is)
            if i.opcode and not i.is_directive:
                if pending_label and not i.label:
                    i.label = pending_label
                pending_label = None

        # Build `real` after label propagation so forwarded labels are visible.
        real = [i for i in insns if i.opcode and not i.is_directive]
        if not real:
            return

        # Collect boundary lines (non-local named labels) from full insns.
        boundary_lines: set = set()
        for i in insns:
            if i.label and not _is_local_label(i.label):
                boundary_lines.add(i.line)

        # Map boundaries to indices in `real`: a cut is needed before index idx
        # when a boundary line falls in the half-open range
        # (real[idx-1].line, real[idx].line].
        cuts = [0]
        for idx in range(1, len(real)):
            prev_line = real[idx - 1].line
            cur_line  = real[idx].line
            if any(prev_line < bl <= cur_line for bl in boundary_lines):
                cuts.append(idx)
        cuts.append(len(real))

        for ci in range(len(cuts) - 1):
            routine_insns = real[cuts[ci]:cuts[ci + 1]]
            blocks = build_cfg(routine_insns)
            for blk in blocks:
                if blk.reachable or not blk.insns:
                    continue
                first = blk.insns[0]

                if blk.maybe_reachable:
                    # Local-label blocks within a routine slice: unreachable
                    # within the file but could be a dispatch target or a
                    # macro-generated branch.  Local labels do not appear in
                    # the linker MAP, so no MAP-based upgrade is possible here.
                    # Suppress entirely.  Global-label dead entry points are
                    # handled by the routine-slice pass below.
                    continue

                # Confirmed only when the block has no label AND starts with a
                # known PDP-11 instruction (not a macro or unrecognized opcode).
                # Labeled blocks may be reachable through hidden macro-expansion
                # branches; macro-started blocks may be data tables or system
                # call sequences — both get advisory status.
                #
                # Additionally: if the preceding block ended with an indirect/
                # computed jump (JMP @#addr, JMP @Rn), the unreachable block
                # may be a dispatch table entry — make it advisory.
                preceding_indirect = False
                if blk.index > 0:
                    prev = blocks[blk.index - 1]
                    if prev.insns:
                        last_prev = prev.insns[-1]
                        if (last_prev.op in _UNCONDITIONAL and last_prev.dst
                                and last_prev.dst.indirect):
                            preceding_indirect = True
                confirmed = (first.label is None and not first.is_macro
                             and not preceding_indirect)
                self.issues.append(Suggestion(
                    'DB01', first.line, first.raw.strip(), '; unreachable',
                    f"Dead code: block starting at line {first.line} is unreachable "
                    f"({len(blk.insns)} instruction(s)).",
                    confirmed=confirmed))

        # ── DB01 + MAP: routine-slice dead entry-point detection ──────────────
        # When a linker map is available, check each routine slice whose entry
        # label is a global ('::') symbol that is (a) never called within this
        # file and (b) has zero cross-module references in the MAP.  Emit an
        # advisory DB01 for the entire slice, including its instruction count.
        #
        # This is complementary to UC01: UC01 reports the label as "never
        # called"; DB01 here adds the concrete instruction count, helping
        # prioritise dead-code removal.  Global '::' labels always start new
        # routine slices (reachable entry points), so they cannot be caught by
        # the within-slice maybe_reachable mechanism above.
        if map_xref is None:
            return

        _ident_re    = UnrefCodePass._IDENT_RE
        _label_strip = UnrefCodePass._LABEL_STRIP_RE
        _data_dirs   = UnrefCodePass._DATA_DIRECTIVES

        referenced: set = set()
        for i in insns:
            for op in (i.src, i.dst):
                if op and op.sym:
                    referenced.add(op.sym.upper())
            if i.is_directive and i.opcode in _data_dirs:
                raw = i.raw or ''
                if i.label:
                    raw = _label_strip.sub('', raw)
                for m in _ident_re.finditer(raw):
                    referenced.add(m.group(0).upper())
        referenced |= _macro_body_refs

        for ci in range(len(cuts) - 1):
            slice_insns = real[cuts[ci]:cuts[ci + 1]]
            if not slice_insns:
                continue
            entry_ins    = None
            entry_lbl    = None
            entry_global = False
            for ins in slice_insns:
                if ins.label:
                    entry_ins    = ins
                    entry_lbl    = ins.label.upper()
                    entry_global = ins.label_global
                    break
            if entry_ins is None or not entry_global:
                continue
            if entry_lbl in referenced:
                continue
            if entry_lbl not in map_xref:
                continue
            if map_xref[entry_lbl]:
                continue   # has cross-module references — not dead
            n = len(slice_insns)
            self.issues.append(Suggestion(
                'DB01', entry_ins.line, entry_ins.raw.strip(), '; unreachable',
                f"Dead code: '{entry_lbl}' is a global entry point never called "
                f"in this file or any linked module ({n} instruction(s)); "
                f"may be a resident library entry — verify before removing.",
                confirmed=False))

# ─── MAP FILE PARSER ──────────────────────────────────────────────────────────

def parse_map(path: str) -> Dict[str, frozenset]:
    """Parse a TKB linker .MAP file and return global cross-reference data.

    Returns {SYMBOL_UPPER: frozenset(referencing_module_names)} where
    an empty frozenset means the symbol is defined in exactly one module
    and referenced by no others (globally unreferenced).
    Symbols that appear only in non-GLOBAL-CROSS-REFERENCE sections are
    not included in the result.
    """
    xref: Dict[str, set] = {}
    in_section  = False
    want_header = False
    current_sym: Optional[str] = None

    with open(path, errors='replace') as f:
        for raw in f:
            # Strip the form-feed character (0x0C) that RSX-11M TKB uses as a
            # page-break prefix on footer/header lines.  Without stripping it,
            # Python's str.isspace() returns True for \x0c, which makes footer
            # lines look like continuation lines and corrupts the previous symbol.
            line = raw.rstrip('\n').lstrip('\x0c')

            if 'GLOBAL CROSS REFERENCE' in line:
                want_header = True
                in_section  = False
                current_sym = None
                continue

            if want_header:
                if line.lstrip().startswith('SYMBOL'):
                    in_section  = True
                    want_header = False
                continue

            if not in_section:
                continue

            stripped = line.strip()
            if not stripped:
                continue

            # Page-break / footer lines (e.g. "FTP  CREATED BY TKB  ON …  PAGE n")
            # are non-empty but contain no tab — they end the current section.
            if '\t' not in line and not line[0].isspace():
                in_section  = False
                current_sym = None
                continue

            if not line[0].isspace():
                # New symbol line: SYMBOL<TAB>VALUE<SPACES>modules...
                # Only ONE tab separates symbol from the value+module column;
                # the module list follows with spaces only (no second tab).
                tab_idx = line.find('\t')
                if tab_idx < 0:
                    continue
                current_sym = line[:tab_idx].strip().upper()
                if not current_sym:
                    continue
                if current_sym not in xref:
                    xref[current_sym] = set()
                # Skip the VALUE token; everything after it is the module list.
                after_tab = line[tab_idx + 1:]
                tokens_after = after_tab.split()
                # First token is the value (octal address + flag), rest are modules.
                rest_tokens = tokens_after[1:]
                _collect_map_refs(' '.join(rest_tokens), current_sym, xref)
            else:
                # Continuation line (long reference list wraps to next line)
                if current_sym is not None:
                    _collect_map_refs(line, current_sym, xref)

    return {sym: frozenset(refs) for sym, refs in xref.items()}


def _collect_map_refs(text: str, sym: str, xref: Dict[str, set]) -> None:
    """Extract referencing module names from a MAP CREF reference column.

    Markers:
      #  / #MODULE  — link-time defining module         → skip (not a reference)
      *  / *MODULE  — resident-library defining module  → skip (not a reference)
      @  / @MODULE  — runtime (absolute) reference      → include as reference
      MODULE        — link-time reference               → include as reference
    """
    tokens = text.split()
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ('#', '*'):
            i += 2              # standalone defining-module marker; skip next token
        elif tok == '@':
            if i + 1 < len(tokens):
                xref[sym].add(tokens[i + 1].upper())
            i += 2              # standalone runtime-ref marker; consume module name
        elif tok.startswith('#') or tok.startswith('*'):
            i += 1              # attached defining-module marker
        elif tok.startswith('@'):
            xref[sym].add(tok[1:].upper())   # attached runtime-ref marker
            i += 1
        else:
            xref[sym].add(tok.upper())       # plain link-time reference
            i += 1


# ─── REPORTERS ────────────────────────────────────────────────────────────────

class UnrefDataPass:
    """
    Phase 6 lite: unreferenced data detection.
    UD01 — data label defined but never referenced as an operand in this file.
    Always advisory: symbols may be referenced from other linked modules.
    """
    _DATA_DIRECTIVES = frozenset({
        '.WORD', '.BYTE', '.BLKW', '.BLKB', '.ASCII', '.ASCIZ', '.ASCIC',
        '.RAD50', '.FLT2', '.FLT4', '.PACKED',
    })

    def __init__(self):
        self.issues:     List[Suggestion]    = []
        self.buf_sizes:  Dict[str, int]      = {}   # label → inferred byte size

    _IDENT_RE = re.compile(r'[A-Za-z_$.][A-Za-z0-9_$.]*')
    _LABEL_STRIP_RE = re.compile(r'^[\w$.]+:{1,2}\s*', re.I)

    def run(self, insns: List[Instruction],
            map_xref: Optional[Dict[str, frozenset]] = None):
        # Collect labels that appear on data-storage directive lines.
        data_defs: Dict[str, Instruction] = {}
        for i in insns:
            if i.label and i.opcode and i.opcode in self._DATA_DIRECTIVES:
                data_defs[i.label.upper()] = i

        if not data_defs:
            return

        # Infer buffer sizes for all data definitions (exposed for other passes).
        consts = build_const_table(insns)
        self.buf_sizes = {}
        for lbl, ins in data_defs.items():
            sz = _infer_buf_size(ins, consts)
            if sz is not None:
                self.buf_sizes[lbl] = sz

        # Collect every symbol referenced in any instruction operand.
        referenced: set = set()
        for i in insns:
            for op in (i.src, i.dst):
                if op and op.sym:
                    referenced.add(op.sym.upper())
            # Also scan the raw text of every instruction.  Macro calls
            # (user-defined and $-prefixed) and directive arguments are not
            # parsed into structured operands, so a raw scan is the only way
            # to catch those references.  Strip the leading label first so the
            # data-definition line doesn't self-reference its own label, and
            # strip any trailing comment -- a symbol merely mentioned in a
            # comment (common in a heavily-commented codebase) must not count
            # as a real reference and mask a genuine UD01 finding.
            raw = i.raw or ''
            if i.label:
                raw = self._LABEL_STRIP_RE.sub('', raw)
            raw = _COMMENT_RE.sub('', raw)
            for m in self._IDENT_RE.finditer(raw):
                tok = m.group(0).upper()
                if tok in data_defs:
                    referenced.add(tok)

        # Include identifiers used inside macro definition bodies.
        referenced |= _macro_body_refs

        # Report labels that never appear as an operand.
        for lbl_upper, ins in sorted(data_defs.items(), key=lambda x: x[1].line):
            if lbl_upper not in referenced:
                sz       = self.buf_sizes.get(lbl_upper)
                size_str = f" ({sz} bytes)" if sz is not None else ""
                if map_xref is not None:
                    if lbl_upper in map_xref:
                        if map_xref[lbl_upper]:
                            # Referenced by other modules — suppress entirely.
                            continue
                        # In the map but zero cross-module refs → confirmed dead.
                        confirmed = True
                        reason    = (f"Data label '{ins.label}' is defined but "
                                     f"never referenced in this file or any other "
                                     f"linked module{size_str}.")
                    else:
                        # Not in map (likely a local ':' label) — advisory.
                        confirmed = False
                        reason    = (f"Data label '{ins.label}' is defined but "
                                     f"never referenced in this file (not a global "
                                     f"symbol; may be unused{size_str}).")
                else:
                    confirmed = False
                    reason    = (f"Data label '{ins.label}' is defined but never "
                                 f"referenced in this file{size_str} (may be used "
                                 f"by other modules).")
                self.issues.append(Suggestion(
                    'UD01', ins.line, ins.raw.strip(), '; never referenced',
                    reason, confirmed=confirmed))


class UnrefCodePass:
    """
    Phase 6: unreferenced global code label detection.
    UC01 — a global ('::') code label never called within this file.
    Always advisory: the label may be a resident library entry point called
    at runtime by other tasks, which are invisible to the TKB linker MAP.
    The MAP can only SUPPRESS a UC01 finding (when another module is known
    to reference the symbol at link time or runtime); it can never confirm one.
    """
    _DATA_DIRECTIVES = UnrefDataPass._DATA_DIRECTIVES

    _IDENT_RE      = re.compile(r'[A-Za-z_$.][A-Za-z0-9_$.]*')
    _LABEL_STRIP_RE = re.compile(r'^[\w$.]+:{1,2}\s*', re.I)

    def __init__(self):
        self.issues: List[Suggestion] = []

    def run(self, insns: List[Instruction],
            map_xref: Optional[Dict[str, frozenset]] = None):
        # Collect global ('::') labels on non-data-directive lines.
        code_defs: Dict[str, Instruction] = {}
        for i in insns:
            if i.label and i.label_global:
                if not i.opcode or i.opcode not in self._DATA_DIRECTIVES:
                    code_defs[i.label.upper()] = i

        if not code_defs:
            return

        # Collect every reference to these labels throughout the file.
        referenced: set = set()
        for i in insns:
            # Structured operands cover JSR/CALL/JMP/branch targets and
            # any immediate/PC-relative address operands.
            for op in (i.src, i.dst):
                if op and op.sym:
                    referenced.add(op.sym.upper())
            # Raw scan only on data-storage directives: these are dispatch
            # tables (.WORD HANDLER1, HANDLER2) that reference code labels
            # without going through structured operands.  Scanning free-form
            # directives like .SBTTL, .TITLE, and comments would produce
            # false negatives when a label name appears as a word in prose.
            if i.is_directive and i.opcode in self._DATA_DIRECTIVES:
                raw = i.raw or ''
                if i.label:
                    raw = self._LABEL_STRIP_RE.sub('', raw)
                for m in self._IDENT_RE.finditer(raw):
                    tok = m.group(0).upper()
                    if tok in code_defs:
                        referenced.add(tok)

        # Include identifiers used inside macro definition bodies.
        referenced |= _macro_body_refs

        for lbl_upper, ins in sorted(code_defs.items(), key=lambda x: x[1].line):
            if lbl_upper in referenced:
                continue

            if map_xref is not None and lbl_upper in map_xref:
                if map_xref[lbl_upper]:
                    # Referenced by another module at link or runtime — suppress.
                    continue
                # In map with zero refs: still advisory (resident library concern).
                reason = (f"Code label '{ins.label}' is defined but never called "
                          "in this file or any linked module (may be a resident "
                          "library entry called at runtime by other tasks).")
            else:
                reason = (f"Code label '{ins.label}' is defined but never called "
                          "in this file (may be called from other modules or at "
                          "runtime).")

            self.issues.append(Suggestion(
                'UC01', ins.line, ins.raw.strip(), '; never called',
                reason, confirmed=False))


# ─── PHASE 7: MEMORY HANDLE LIFETIME ─────────────────────────────────────────

class _HS(Enum):
    """Handle state for a single register."""
    CLEAN   = auto()  # not a tracked resource handle
    ALLOC   = auto()  # returned by an allocator; not yet freed
    FREED   = auto()  # freed; a second free would be a double-free
    ESCAPED = auto()  # stored to memory or clobbered; tracking lost


class MemLifetimePass:
    """
    Phase 7: Memory handle lifetime analysis within routine slices.

    ML01 — handle allocated but never freed in this routine (potential leak)
    ML02 — handle freed twice in this routine (double free)
    ML03 — handle freed with no allocation visible in this routine (advisory;
            may legitimately be a parameter or allocated by the caller)

    RSX-11M calling convention:
      R0      return value / first argument (the "handle register")
      R0-R2   scratch — clobbered by any CALL
      R3-R5   callee-saved — preserved across CALL

    Handle aliasing: MOV Rx,Ry propagates the handle state so that a routine
    can save the handle to a callee-saved register across an intervening call,
    then pass it to the deallocator via R0.

    Configure via:
      --alloc NAME  (repeatable) — routine that returns a new handle in R0
      --free  NAME  (repeatable) — routine that frees the handle passed in R0
    Or inline annotation on the label line:
      GETBUF::  ; lint11: allocator
      RELBUF::  ; lint11: deallocator
    """

    _SCRATCH_REGS = frozenset({'R0', 'R1', 'R2'})
    _RET_REG      = 'R0'

    def __init__(self,
                 allocators: Iterable[str] = (),
                 deallocators: Iterable[str] = ()):
        self.allocators   = {n.upper() for n in allocators}
        self.deallocators = {n.upper() for n in deallocators}
        self.issues: List[Suggestion] = []

    @staticmethod
    def _call_target(ins: Instruction) -> Optional[str]:
        """Return the uppercase symbol target of a CALL/JSR, or None."""
        if ins.op in ('CALL', 'JSR') and ins.dst and ins.dst.sym:
            return ins.dst.sym.upper()
        return None

    def _scan_annotations(self, insns: List[Instruction]) -> None:
        """Pick up ; lint11: allocator / deallocator from inline comments."""
        for ins in insns:
            if not ins.comment or not ins.label:
                continue
            c = ins.comment.lower()
            if 'lint11:' not in c:
                continue
            lbl = ins.label.upper()
            if 'allocator' in c:
                self.allocators.add(lbl)
            elif 'deallocator' in c:
                self.deallocators.add(lbl)

    def run(self, insns: List[Instruction]) -> None:
        self._scan_annotations(insns)
        if not self.allocators and not self.deallocators:
            return
        real, cuts = _routine_cuts(insns)
        for ci in range(len(cuts) - 1):
            self._check_slice(real[cuts[ci]:cuts[ci + 1]])

    def _check_slice(self, insns: List[Instruction]) -> None:
        if not insns:
            return

        # If this slice IS an allocator, R0=ALLOC at exit is the return value.
        entry_lbl = next((i.label.upper() for i in insns if i.label), None)
        slice_is_alloc = entry_lbl in self.allocators

        # state[reg] = _HS; alloc_ins[reg] = Instruction that set ALLOC
        state:     Dict[str, _HS]         = {}
        alloc_ins: Dict[str, Instruction] = {}

        def gs(reg: str) -> _HS:
            return state.get(reg.upper(), _HS.CLEAN)

        def ss(reg: str, s: _HS, src_ins: Optional[Instruction] = None) -> None:
            r = reg.upper()
            state[r] = s
            if s == _HS.ALLOC and src_ins is not None:
                alloc_ins[r] = src_ins
            elif s != _HS.ALLOC:
                alloc_ins.pop(r, None)

        for ins in insns:
            target = self._call_target(ins)

            # ── allocation call ───────────────────────────────────────────────
            if target and target in self.allocators:
                r = self._RET_REG
                if gs(r) == _HS.ALLOC:
                    prev = alloc_ins[r]
                    self.issues.append(Suggestion(
                        'ML01', prev.line, prev.raw.strip(), '; leaked',
                        f"Memory leak: handle in {r} from line {prev.line} "
                        f"overwritten by new allocation without being freed.",
                        confirmed=False))
                ss(r, _HS.ALLOC, ins)
                for sr in ('R1', 'R2'):
                    ss(sr, _HS.ESCAPED if gs(sr) == _HS.ALLOC else _HS.CLEAN)

            # ── deallocation call ─────────────────────────────────────────────
            elif target and target in self.deallocators:
                r = self._RET_REG
                s = gs(r)
                if s == _HS.ALLOC:
                    # Free R0 and any aliased register that holds the same
                    # handle (same alloc_ins identity — e.g., saved to R5 via
                    # MOV R0,R5 before an intervening CALL).
                    freed_i = alloc_ins.get(r)
                    ss(r, _HS.FREED)
                    if freed_i is not None:
                        for other in list(state.keys()):
                            if other != r and alloc_ins.get(other) is freed_i:
                                ss(other, _HS.FREED)
                elif s == _HS.FREED:
                    self.issues.append(Suggestion(
                        'ML02', ins.line, ins.raw.strip(), '; double free?',
                        f"Possible double free: handle in {r} was already freed "
                        f"earlier in this routine.",
                        confirmed=False))
                elif s == _HS.CLEAN:
                    self.issues.append(Suggestion(
                        'ML03', ins.line, ins.raw.strip(), '; free of unknown',
                        f"Free of potentially-unallocated handle in {r}: no "
                        f"allocation visible in this routine — may be a parameter.",
                        confirmed=False))
                # _HS.ESCAPED: handle already lost; suppress
                for sr in ('R1', 'R2'):
                    ss(sr, _HS.ESCAPED if gs(sr) == _HS.ALLOC else _HS.CLEAN)

            # ── other CALL/JSR: clobbers R0-R2 (scratch registers) ───────────
            elif target is not None:
                for sr in self._SCRATCH_REGS:
                    ss(sr, _HS.ESCAPED if gs(sr) == _HS.ALLOC else _HS.CLEAN)

            # ── non-call instruction ──────────────────────────────────────────
            else:
                src_mode = ins.src.mode if ins.src else -1
                dst_mode = ins.dst.mode if ins.dst else -1

                if ins.op in ('MOV', 'MOVB') and src_mode == 0 and ins.src:
                    src_reg = ins.src.reg.upper()
                    src_s   = gs(src_reg)
                    if dst_mode == 0 and ins.dst:
                        # reg → reg: propagate handle state (alias)
                        dst_reg = ins.dst.reg.upper()
                        ss(dst_reg, src_s,
                           alloc_ins.get(src_reg) if src_s == _HS.ALLOC else None)
                    elif src_s == _HS.ALLOC and ins.dst:
                        # reg → memory: handle escaped to memory storage
                        ss(src_reg, _HS.ESCAPED)

                elif dst_mode == 0 and ins.dst:
                    # Any other write to a register destination
                    dst_reg = ins.dst.reg.upper()
                    ss(dst_reg, _HS.ESCAPED if gs(dst_reg) == _HS.ALLOC
                       else _HS.CLEAN)

        # ── end of slice: unreleased handles ─────────────────────────────────
        for reg, s in state.items():
            if s == _HS.ALLOC:
                if reg == self._RET_REG and slice_is_alloc:
                    continue  # this routine returns the handle — not a leak
                ref = alloc_ins.get(reg)
                if ref is None:
                    continue
                self.issues.append(Suggestion(
                    'ML01', ref.line, ref.raw.strip(), '; leaked',
                    f"Memory leak: handle in {reg} allocated here is never freed "
                    f"in this routine.",
                    confirmed=False))


# ─── RULES — Group 8: Algebraic identities ────────────────────────────────────

class P70_ComIncToNeg(PeepholeRule):
    rule_id = "P70"; window_size = 2
    description = "COM Rn / INC Rn → NEG Rn  (~x + 1 = -x; saves 1 instruction)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('COM', 'COMB') and a.dst and
                b.op in ('INC', 'INCB') and b.dst and
                a.op.endswith('B') == b.op.endswith('B') and   # both byte or both word
                str(a.dst) == str(b.dst)):
            byte = 'B' if a.op == 'COMB' else ''
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              f"NEG{byte} {a.dst}",
                              f"COM then INC is equivalent to NEG{byte}; saves 1 instruction.",
                              saves_insns=1)

class P71_NegNegElim(PeepholeRule):
    rule_id = "P71"; window_size = 2
    description = "NEG Rn / NEG Rn → remove both  (double negation is identity)"

    def match(self, w, ctx=None):
        a, b = w
        if (a.op in ('NEG', 'NEGB') and a.dst and
                b.op == a.op and b.dst and
                str(a.dst) == str(b.dst)):
            return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                              "; remove both — double negation is identity",
                              "NEG applied twice returns to original value; both are no-ops.",
                              saves_insns=2)

# ─── RULES — Group 9: EIS / immediate folding ─────────────────────────────────

class P75_RepeatedAsrToAsh(PeepholeRule):
    rule_id = "P75"; window_size = 3
    description = "ASR Rn × 3 → ASH #-3, Rn  (EIS required; saves 1 word)"

    def match(self, w, ctx=None):
        a, b, c = w
        if not (a.op == 'ASR' and a.dst and a.dst.is_reg and
                b.op == 'ASR' and b.dst and str(a.dst) == str(b.dst) and
                c.op == 'ASR' and c.dst and str(a.dst) == str(c.dst)):
            return None
        rn = str(a.dst)
        return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                          f"ASH #-3, {rn}",
                          "3 consecutive ASR is equivalent to ASH #-3 (EIS required); "
                          "saves 1 word.",
                          saves_words=1, saves_insns=2)

class P76_FoldImmAdd(PeepholeRule):
    rule_id = "P76"; window_size = 2
    description = "MOV #k, Rn / ADD/SUB #m, Rn → MOV #(k±m), Rn  (fold immediates)"

    def match(self, w, ctx=None):
        a, b = w
        if not (a.op == 'MOV' and a.src and a.src.is_imm and
                a.dst and a.dst.is_reg and
                b.op in ('ADD', 'SUB') and b.src and b.src.is_imm and
                b.dst and b.dst.is_reg and
                a.dst.reg == b.dst.reg):
            return None
        k, m = a.src.imm, b.src.imm
        if k is None or m is None:
            return None
        total = ((k + m) if b.op == 'ADD' else (k - m)) & 0xFFFF
        return Suggestion(self.rule_id, a.line, self._fmt(a, b),
                          f"MOV #{total}, {a.dst}",
                          f"Fold MOV #{k} + {b.op} #{m} into MOV #{total}; saves 1 instruction.",
                          saves_insns=1)

# ─── ISA compliance pass ───────────────────────────────────────────────────────

class ISACheckPass:
    """EI01/FP01: flag EIS or FPU instructions on restricted target architectures."""

    def __init__(self, no_eis: bool = False, no_fpu: bool = False):
        self.no_eis = no_eis
        self.no_fpu = no_fpu
        self.issues: List[Suggestion] = []

    def run(self, insns: List[Instruction]) -> None:
        for ins in insns:
            if ins.is_directive or ins.is_macro:
                continue
            if self.no_eis and ins.op in _EIS_OPS:
                self.issues.append(Suggestion(
                    'EI01', ins.line, ins.raw.strip(),
                    f"; {ins.op} — EIS not available on this target",
                    f"'{ins.op}' requires the Extended Instruction Set "
                    f"(PDP-11/35, /40+). Target lacks EIS.",
                    confirmed=False))
            if self.no_fpu and ins.op in _FPU_OPS:
                self.issues.append(Suggestion(
                    'FP01', ins.line, ins.raw.strip(),
                    f"; {ins.op} — FPU not available on this target",
                    f"'{ins.op}' requires a floating-point unit (FIS or FP-11). "
                    f"Target lacks FPU.",
                    confirmed=False))


# ─── REPORTERS ────────────────────────────────────────────────────────────────

def _tag(s: Suggestion) -> str:
    return "" if s.confirmed else " [advisory]"


def report_text(suggestions: List[Suggestion], tracker: RoutineTracker,
                stats: bool, show_advisory: bool):
    visible = [s for s in suggestions if s.confirmed or show_advisory]
    if not visible:
        print("No issues found.")
    else:
        w = (6, 6, 40, 34)
        print(f"{'ID':<{w[0]}} {'LINE':<{w[1]}} {'ORIGINAL':<{w[2]}} "
              f"{'SUGGESTED':<{w[3]}} REASON")
        print('─' * (sum(w) + 20))
        for s in visible:
            tag  = _tag(s)
            orig = s.original[:w[2] - 1]
            sugg = (s.suggested + tag)[:w[3] - 1]
            print(f"{s.rule_id:<{w[0]}} {s.line:<{w[1]}} "
                  f"{orig:<{w[2]}} {sugg:<{w[3]}} {s.reason}")

    if stats and visible:
        confirmed = [s for s in visible if s.confirmed]
        ws  = sum(s.saves_words for s in confirmed)
        ins = sum(s.saves_insns for s in confirmed)
        print(f"\nConfirmed savings: {ws} word(s), {ins} instruction(s)")
        adv = [s for s in visible if not s.confirmed]
        if adv:
            ws2  = sum(s.saves_words for s in adv)
            ins2 = sum(s.saves_insns for s in adv)
            print(f"Advisory savings:  {ws2} word(s), {ins2} instruction(s) "
                  f"(verify manually)")

    if tracker and tracker.depth != 0:
        print(f"Unmatched stack at end-of-file: {tracker.depth:+d} bytes")


def report_json(suggestions: List[Suggestion], tracker: Optional[RoutineTracker],
                file: str = "", source: Optional[str] = None):
    out = {
        "file":           file,
        "source":         source or file,
        "count":          len(suggestions),
        "confirmed":      sum(1 for s in suggestions if s.confirmed),
        "advisory":       sum(1 for s in suggestions if not s.confirmed),
        "depth_at_eof":   tracker.depth if tracker else 0,
        "suggestions": [
            {"rule": s.rule_id, "line": s.line, "confirmed": s.confirmed,
             "severity": s.severity or ("note" if not s.confirmed else "finding"),
             "original": s.original, "suggested": s.suggested,
             "reason": s.reason,
             "saves_words": s.saves_words, "saves_insns": s.saves_insns}
            for s in suggestions
        ],
    }
    print(json.dumps(out, indent=2))




# ─── MK: pre-assembly checks (formerly macck.py) ──────────────────────────────
#
# Estimates the location counter of every instruction from the source and
# reports what would cost a full target build to find out: branches that are
# out of range or close to it (MK01/MK02), lines over 132 characters (MK03),
# invalid or duplicate local labels (MK04), references to an undefined local
# label (MK05) and command file names over 9 characters (MK06).
#
# Sizes: an instruction is one word plus one word for each operand that is
# immediate, absolute, indexed, relative or relative deferred.  A macro call
# has no size the source can tell, so it is looked up in a table measured from
# the listings of the last build (the largest distance seen between the macro's
# line and the next line with an address); a macro with no entry counts as
# _mk_UNKNOWN_WORDS and makes later estimates approximate.

_mk_UNKNOWN_WORDS = 12
_MK_BRANCHES = {'BR', 'BNE', 'BEQ', 'BGE', 'BLT', 'BGT', 'BLE', 'BPL', 'BMI', 'BHI', 'BLOS', 'BVC', 'BVS', 'BCC', 'BCS',
            'BHIS', 'BLO', 'BEC', 'BES'}
_mk_TWO_OP = {'MOV', 'MOVB', 'CMP', 'CMPB', 'ADD', 'SUB', 'BIT', 'BITB', 'BIC', 'BICB', 'BIS', 'BISB'}
_mk_ONE_OP = {'CLR', 'CLRB', 'COM', 'COMB', 'INC', 'INCB', 'DEC', 'DECB', 'NEG', 'NEGB', 'ADC', 'ADCB', 'SBC', 'SBCB', 'TST',
          'TSTB', 'ROR', 'RORB', 'ROL', 'ROLB', 'ASR', 'ASRB', 'ASL', 'ASLB', 'JMP', 'SWAB', 'SXT', 'MFPI', 'MTPI',
          'MFPD', 'MTPD', 'CALL', 'CALLR'}
_mk_REG_SRC = {'ASH', 'ASHC', 'MUL', 'DIV', 'XOR'}      # src general, dst register
_mk_ONE_WORD = {'RETURN', 'RTS', 'RTI', 'RTT', 'HALT', 'WAIT', 'RESET', 'NOP', 'CLC', 'SEC', 'CLV', 'SEV', 'CLN', 'SEN',
            'CLZ', 'SEZ', 'CCC', 'SCC', 'EMT', 'TRAP', 'IOT', 'BPT', 'SOB'}
_mk_DIRECTIVES_NOSIZE = {'.TITLE', '.IDENT', '.ENABL', '.DSABL', '.MCALL', '.INCLUDE', '.LIBRARY', '.GLOBL', '.PSECT',
                     '.ASECT', '.CSECT', '.LIST', '.NLIST', '.IF', '.IFF', '.IFT', '.IFTF', '.ENDC', '.IIF', '.ERROR',
                     '.END', '.MACRO', '.ENDM', '.MEXIT', '.REPT', '.ENDR', '.SBTTL', '.PAGE', '.NCHR', '.WEAK'}
_mk_REG = re.compile(r'^(R[0-7]|SP|PC)$', re.I)


def _mk_split_operands(text):
    out, depth, cur, quote = [], 0, '', ''
    for ch in text:
        if quote:
            cur += ch
            if ch == quote:
                quote = ''
            continue
        if ch in '\'"' and not cur.strip():
            quote = ch
            cur += ch
            continue
        if ch in '(<':
            depth += 1
        elif ch in ')>':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur.strip())
            cur = ''
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _mk_extra_words(op):
    """Words an operand adds to the instruction."""
    o = op.strip()
    if not o or _mk_REG.match(o):
        return 0
    if o.startswith('@'):
        o = o[1:].strip()
        if _mk_REG.match(o) or re.match(r'^\((R[0-7]|SP|PC)\)\+$', o, re.I) or re.match(r'^-\((R[0-7]|SP|PC)\)$', o, re.I):
            return 0
        return 1
    if re.match(r'^\((R[0-7]|SP|PC)\)\+?$', o, re.I) or re.match(r'^-\((R[0-7]|SP|PC)\)$', o, re.I):
        return 0
    return 1            # #x, x(Rn), a label or symbol


def _mk_strip_comment(line):
    out, quote = '', ''
    for ch in line:
        if quote:
            out += ch
            if ch == quote:
                quote = ''
            continue
        if ch == ';':
            break
        if ch in '\'"' and out.rstrip().endswith(('.ASCII', '.ASCIZ', '#', ',', '<', '/')) is False and False:
            pass
        out += ch
    return out


_mk_LABEL = re.compile(r'^\s*([A-Za-z0-9_.$]+)::?')


def _mk_parse(path):
    """Yield dicts for each source line: line, labels, op, operands, text."""
    items = []
    for no, raw in enumerate(open(path, errors='replace').read().split('\n'), 1):
        line = raw.rstrip('\r')
        code = line.split(';', 1)[0] if '"' not in line and "'" not in line.split(';', 1)[0] else _mk_strip_comment(line)
        labels = []
        rest = code
        while True:
            m = _mk_LABEL.match(rest)
            if not m:
                break
            labels.append(m.group(1))
            rest = rest[m.end():]
        rest = rest.strip()
        op, args = '', ''
        if rest and re.match(r'^[A-Za-z0-9_.$]+\s*==?[^=]', rest + ' '):
            rest = ''                       # a symbol assignment (X = 5, X == 5)
        if rest:
            parts = rest.split(None, 1)
            op = parts[0].upper()
            args = parts[1] if len(parts) > 1 else ''
        items.append({'no': no, 'raw': line, 'labels': labels, 'op': op, 'args': args})
    return items


def _mk_macro_args(text):
    """The arguments of a macro call, one level of <...> lists flattened (QIOW$S's parameter list counts per item)."""
    items = []
    for a in _mk_split_operands(text):
        if a.startswith('<') and a.endswith('>'):
            items += _mk_split_operands(a[1:-1])
        else:
            items.append(a)
    return items


def _mk_macro_key(args):
    return (len(args), sum(_mk_extra_words(x) for x in args))


_mk_MACRO_RX = re.compile(r'^\s*(?:[A-Za-z0-9_.$]+::?\s*)*(\.?[A-Za-z][A-Za-z0-9_.]*\$[A-Za-z0-9]?)\s+(.*?)\s*$')


def _mk_macro_table(lst_dirs):
    """Measure macro sizes (words) from the listings: name -> {(arguments, extra words): largest expansion seen}."""
    tab = {}
    rx = re.compile(r'^\s*(\d+)\t([0-7]{6})')
    for d in lst_dirs:
        for f in glob.glob(os.path.join(d, '*.LST')):
            rows = []
            for line in open(f, errors='replace'):
                m = rx.match(line)
                if m:
                    rows.append((int(m.group(2), 8), line))
            for i in range(len(rows) - 1):
                a, line = rows[i]
                b = rows[i + 1][0]
                if b < a or b - a > 400:
                    continue
                src = line.split('\t', 4)[-1].split(';', 1)[0] if '\t' in line else ''
                m = _mk_MACRO_RX.match(src)
                if not m:
                    m2 = re.match(r'^\s*(?:[A-Za-z0-9_.$]+::?\s*)*(\.?[A-Za-z][A-Za-z0-9_.]*\$[A-Za-z0-9]?)\s*$', src)
                    if not m2:
                        continue
                    name, args = m2.group(1).upper(), []
                else:
                    name, args = m.group(1).upper(), _mk_macro_args(m.group(2))
                if name in ('.MSG', 'PUSH', 'POP'):
                    continue
                key = _mk_macro_key(args)
                words = (b - a) // 2
                t = tab.setdefault(name, {})
                if words > t.get(key, -1):
                    t[key] = words              # (0 for the macros that only define symbols: PKTDF$, TCBDF$ ...)
    return tab


def _mk_macro_words(entry, args):
    """Size of a macro call: the measured size for the same arguments, else the nearest one adjusted by a word per argument."""
    key = _mk_macro_key(args)
    if key in entry:
        return entry[key]
    best = min(entry, key=lambda k: abs(k[0] - key[0]) * 4 + abs(k[1] - key[1]))
    return max(0, entry[best] + (key[0] - best[0]) + (key[1] - best[1]))


def _mk_size_of(it, macros, unknown):
    op, args = it['op'], it['args']
    if not op:
        return 0
    if op in _MK_BRANCHES or op in _mk_ONE_WORD:
        return 1
    ops = _mk_split_operands(args)
    if op in _mk_TWO_OP:
        return 1 + sum(_mk_extra_words(x) for x in ops[:2])
    if op in _mk_ONE_OP:
        return 1 + (_mk_extra_words(ops[0]) if ops else 0)
    if op in _mk_REG_SRC:
        return 1 + (_mk_extra_words(ops[0]) if ops else 0)
    if op == 'JSR':
        return 1 + (_mk_extra_words(ops[1]) if len(ops) > 1 else 0)
    if op == '.MSG':
        m = re.match(r'^\s*<(?:[^<>"]|"[^"]*")*>\s*(?:,\s*<(.*)>\s*)?$', args)
        lst = _mk_split_operands(m.group(1)) if m and m.group(1) else []
        return 20 + len(lst) + sum(_mk_extra_words(x) for x in lst)
    if op in ('PUSH', 'POP'):
        items = _mk_split_operands(args.strip()[1:-1]) if args.strip().startswith('<') else ops
        return sum(1 + _mk_extra_words(x) for x in items)
    if op.startswith('.') and op not in macros:
        if op == '.WORD':
            return len(ops)
        return 0
    if op in macros:
        return _mk_macro_words(macros[op], _mk_macro_args(args))
    unknown.setdefault(op, []).append(it['no'])
    return _mk_UNKNOWN_WORDS


def _mk_analyse(path, macros, margin):
    items = _mk_parse(path)
    problems = []
    unknown = {}
    psect = ''
    lsb = False
    lc = {}                       # psect -> location counter in words
    block = 0
    labels = {}                   # (block, name) -> (psect, words)  for local; (None, name) for others
    seq = []                      # (item, psect, address, block)
    local_defs = {}               # block -> {name: line}
    cond = 0                      # .IF nesting: the source cannot say which arm is assembled
    for it in items:
        it['cond'] = cond
        if it['op'] in ('.IF', '.IFDF', '.IFNDF', '.IFT', '.IFF', '.IFTF') and it['op'] in ('.IF', '.IFDF', '.IFNDF'):
            cond += 1
        elif it['op'] == '.ENDC' and cond:
            cond -= 1
            it['cond'] = cond
        if len(it['raw'].expandtabs(8)) > 132:
            problems.append(('E', it['no'], 'MK03', 'line is %d characters: over the 132 MAC accepts' % len(it['raw'].expandtabs(8))))
        elif len(it['raw'].expandtabs(8)) > 128:
            problems.append(('W', it['no'], 'MK03', 'line is %d characters (limit 132)' % len(it['raw'].expandtabs(8))))
        op = it['op']
        if op == '.PSECT' or op in ('.ASECT', '.CSECT'):
            psect = _mk_split_operands(it['args'])[0] if it['args'].strip() else ''
            block += 1
        elif op == '.ENABL' and 'LSB' in it['args'].upper():
            lsb = True
            block += 1
        elif op == '.DSABL' and 'LSB' in it['args'].upper():
            lsb = False
        addr = lc.get(psect, 0)
        for name in it['labels']:
            if re.match(r'^\d+[A-Za-z]*\$$', name):
                num = int(re.match(r'\d+', name).group(0))
                if num == 0 or num > 65535:
                    problems.append(('E', it['no'], 'MK04', 'local label %s is not valid (1$ to 65535$)' % name))
                d = local_defs.setdefault(block, {})
                if name in d and not it['cond']:
                    problems.append(('E', it['no'], 'MK04', 'local label %s is defined twice in one block (first at line %d)' % (name, d[name])))
                d[name] = it['no']
                labels[(block, name)] = (psect, addr)
            else:
                labels[(None, name)] = (psect, addr)
                if not lsb:
                    block += 1
        if op == '.EVEN':
            addr += addr & 1
        sz = _mk_size_of(it, macros, unknown)
        seq.append((it, psect, addr, block))
        lc[psect] = addr + sz
    # branches
    out = []
    for it, ps, addr, blk in seq:
        op = it['op']
        if op not in _MK_BRANCHES and op != 'SOB':
            continue
        ops = _mk_split_operands(it['args'])
        tgt = ops[-1] if ops else ''
        if not tgt:
            continue
        key = (blk, tgt) if re.match(r'^\d+[A-Za-z]*\$$', tgt) else (None, tgt)
        if key not in labels:
            if re.match(r'^\d+[A-Za-z]*\$$', tgt) and not it['cond']:
                problems.append(('E', it['no'], 'MK05', '%s %s: no such local label in this block' % (op, tgt)))
            continue
        tps, taddr = labels[key]
        if tps != ps or it['cond']:
            continue
        dist = taddr - (addr + 1)               # words from the next instruction
        if op == 'SOB':
            ok = -63 <= dist <= 0
            near = dist < -(63 - margin // 2)
            if not ok:
                problems.append(('E', it['no'], 'MK01', 'SOB %s is %d words back: SOB reaches 63' % (tgt, -dist)))
            elif near:
                problems.append(('W', it['no'], 'MK02', 'SOB %s is %d words back (limit 63)' % (tgt, -dist)))
            out.append((63 - abs(dist), it['no'], op, tgt, dist))
            continue
        lo, hi = -128, 127
        slack = min(dist - lo, hi - dist)
        out.append((slack, it['no'], op, tgt, dist))
        if dist < lo or dist > hi:
            problems.append(('E', it['no'], 'MK01', '%s %s is %d words %s: out of range (-128 to +127). Invert the branch and JMP' %
                             (op, tgt, abs(dist), 'back' if dist < 0 else 'forward')))
        elif slack < margin:
            problems.append(('W', it['no'], 'MK02', '%s %s is %d words %s: %d left before it is out of range' %
                             (op, tgt, abs(dist), 'back' if dist < 0 else 'forward', slack)))
    for op, lines in unknown.items():
        problems.append(('I', lines[0], 'MK07', 'macro %s has no measured size (counted %d words; %d uses): sizes after it are estimates'
                         % (op, _mk_UNKNOWN_WORDS, len(lines))))
    return problems, out, seq, labels



def mk_macro_table_from(dirs):
    """_mk_macro_table over the listings (any case of .lst) in DIRS."""
    import glob, os
    tmp = []
    for d in dirs:
        for f in os.listdir(d) if os.path.isdir(d) else []:
            if f.lower().endswith('.lst'):
                tmp.append(os.path.join(d, f))
    return _mk_macro_table(tmp)


def mk_check(path: str, macros: Dict, margin: int = 16, exact: bool = False) -> Tuple[List[Suggestion], int]:
    """Run the pre-assembly checks on a .MAC source; returns (findings, branches checked)."""
    problems, out, seq, labels = _mk_analyse(path, macros, margin)
    try:
        lines = open(path, errors='replace').read().split('\n')
    except OSError:
        lines = []
    res: List[Suggestion] = []
    # MK08: a branch or jump whose target is relative to the location counter
    # (BR .+6, BNE .-4, JMP .+6).  The distance is a hand count of the code that
    # follows; it breaks when anything between changes size (a macro, an operand
    # form, a BR rewritten as JMP) and then lands in the middle of an instruction.
    in_macro = 0                    # inside .MACRO ... .ENDM the size is under the macro's control
    for it in _mk_parse(path):
        if it['op'] == '.MACRO':
            in_macro += 1
            continue
        if it['op'] == '.ENDM':
            in_macro = max(0, in_macro - 1)
            continue
        if in_macro:
            continue
        if it['op'] in _MK_BRANCHES or it['op'] in ('SOB', 'JMP', 'CALL', 'CALLR', 'JSR'):
            ops = _mk_split_operands(it['args'])
            tgt = ops[-1].strip() if ops else ''
            if re.match(r'^@?#?\.\s*[+-]', tgt):
                res.append(Suggestion('MK08', it['no'], it['raw'].strip(), '',
                                      f"{it['op']} {tgt}: a branch relative to the location counter breaks when "
                                      f"the code in between changes size, and cannot be rewritten as JMP .{tgt[tgt.index('.')+1:]} "
                                      f"(the JMP is a word longer); use a label",
                                      confirmed=True, severity='error'))
    has_cond = any(re.match(r'\s*(?:[\w$.]+:+\s*)*\.IF(?:DF|NDF)?\b', ln, re.I) for ln in lines)
    for kind, no, rid, msg in problems:
        if kind == 'I':
            continue                       # unsized macros: not a finding
        text = lines[no - 1].strip() if 0 < no <= len(lines) else ''
        if rid in ('MK01', 'MK02'):
            if exact:
                continue                   # the listing gives exact distances (mk_branch_check_listing)
            if has_cond:
                kind, msg = 'W', msg + ' (estimate: the module has conditional assembly)'
        res.append(Suggestion(rid, no, text, '', msg, confirmed=(kind == 'E'),
                              severity='error' if kind == 'E' else 'warning'))
    return res, len(out)


def mk_branch_check_listing(insns: List[Instruction], margin: int = 16) -> List[Suggestion]:
    """Exact MK01/MK02 from the assembler's own addresses (a listing parsed by parse_lst)."""
    # Numeric local labels (10$) are scoped to the block between two global labels
    # (or two .ENABL LSB / .PSECT directives, which _scope_lsb_labels has qualified).
    def _is_local(name):
        return bool(re.match(r'^(?:__LSB\d+_)?\d+[A-Z]*\$$', name))
    blocks = {}
    block = 0
    defs = {}
    where = []
    for ins in insns:
        if ins.op in ('.PSECT', '.ASECT', '.CSECT'):
            block += 1
        if ins.label:
            nm = ins.label.upper()
            if not _is_local(nm):
                block += 1
            if ins.addr is not None:
                defs[(block if _is_local(nm) else 0, nm)] = ins.addr
        where.append(block)
    res: List[Suggestion] = []
    for ins, blk in zip(insns, where):
        op = ins.op
        if ins.addr is None or (op not in _MK_BRANCHES and op != 'SOB') or not ins.dst:
            continue
        sym = (ins.dst.sym or '').upper()
        tgt = defs.get((blk if _is_local(sym) else 0, sym))
        if tgt is None:
            continue
        dist = (tgt - (ins.addr + 2)) // 2          # words from the next instruction
        if op == 'SOB':
            lo, hi, name = -63, 0, 'SOB reaches 63 words back'
        else:
            lo, hi, name = -128, 127, 'range is -128 to +127 words'
        slack = min(dist - lo, hi - dist)
        if slack < 0:
            res.append(Suggestion('MK01', ins.line, ins.raw.strip(), '',
                                  f"{op} {ins.dst.raw or sym} is {abs(dist)} words {'back' if dist < 0 else 'forward'}: "
                                  f"out of range ({name})", confirmed=True, severity='error'))
        elif slack < margin:
            res.append(Suggestion('MK02', ins.line, ins.raw.strip(), '',
                                  f"{op} {ins.dst.raw or sym} is {abs(dist)} words {'back' if dist < 0 else 'forward'}: "
                                  f"{slack} left before it is out of range", confirmed=False, severity='warning'))
    return res


def mk_check_cmd(path: str) -> List[Suggestion]:
    import os
    name = os.path.splitext(os.path.basename(path))[0]
    if len(name) > 9:
        return [Suggestion('MK06', 1, os.path.basename(path), '',
                           f"command file name {name} is {len(name)} characters: RSX allows 9",
                           severity='error')]
    return []


MK_RULES = {
    'MK01': 'branch out of range (-128..+127 words, SOB 63)',
    'MK02': 'branch close to the limit of its range',
    'MK03': 'source line over 132 characters (MAC error L); advisory over 125',
    'MK04': 'invalid or duplicate local label',
    'MK05': 'reference to a local label the block does not define',
    'MK06': 'command file name longer than 9 characters',
    'MK08': 'branch or jump relative to the location counter (BR .+6); allowed inside a macro definition',
}

# ─── RULE REGISTRY ────────────────────────────────────────────────────────────

ALL_RULES: List[PeepholeRule] = [
    P01_MovZeroClr(), P02_AddOneInc(), P03_SubOneDec(), P04_AddNeg1Dec(),
    P05_CmpZeroTst(), P06_CmpZeroRevTst(), P07_AddSubZero(), P09_ComCom(),
    P08_FoldAddSp(),
    P10_MiddlemanMov(), P11_MovSelfTst(), P12_MovRoundTrip(),
    P13_ClrMovMem(), P14_MovClrElim(),
    P20_TstSpConsolidate(), P21_PushPopSame(), P22_PushPopDiff(),
    P30_LoadIncAutoInc(), P31_DecStoreAutoDec(), P32_MovDerefElim(),
    P34_AbsIndirect(), P36_AddIndexMov(), P37_DoubleDeref(),
    P40_MovThenTst(), P41_ClrThenTst(), P42_CcOpThenTst(),
    P43_AluThenTest(), P44_IncDecThenCmp(), P45_BitThenTstCmp(),
    P46_MovThenTstSrc(),
    P50_BranchOverBranch(), P51_DecBneSob(), P52_JmpToBr(), P53_TailCall(),
    P54_CommonEpilogue(),
    P61_MovbBicZeroExt(), P62_SwabSwab(),
    P70_ComIncToNeg(), P71_NegNegElim(),
    P75_RepeatedAsrToAsh(), P76_FoldImmAdd(),
    PM1_LoadOpStore(),
]

# ─── CLI ──────────────────────────────────────────────────────────────────────

def _filter_rules(rules, enable=None, disable=None):
    if enable:
        ids = {r.strip().upper() for r in enable.split(',')}
        rules = [r for r in rules if r.rule_id.upper() in ids]
    if disable:
        ids = {r.strip().upper() for r in disable.split(',')}
        rules = [r for r in rules if r.rule_id.upper() not in ids]
    return rules


_IGNORE_RE = re.compile(r';\s*lint11:\s*ignore\b\s*([A-Za-z0-9_,\s]*)', re.I)


def _drop_ignored(suggestions, source_path):
    """Honour `; lint11: ignore [RULE[,RULE]]` on the finding's own source line
    (or the line above it, when that line is only the comment)."""
    if not source_path or source_path.upper().endswith('.LST'):
        return suggestions
    try:
        lines = open(source_path, errors='replace').read().split('\n')
    except OSError:
        return suggestions
    def ignored(s):
        for ln in (s.line, s.line - 1):
            if 0 < ln <= len(lines):
                text = lines[ln - 1]
                if ln == s.line - 1 and not text.strip().startswith(';'):
                    continue
                m = _IGNORE_RE.search(text)
                if m:
                    ids = {x.strip().upper() for x in re.split(r'[,\s]+', m.group(1)) if x.strip()}
                    if not ids or s.rule_id.upper() in ids:
                        return True
        return False
    return [s for s in suggestions if not ignored(s)]


def _quoted_name(reason: str) -> str:
    m = re.search(r"'([^']+)'", reason)
    return m.group(1).upper() if m else ''


def _global_names(path: str) -> set:
    """Symbols a source exports: NAME:: labels, NAME==value, and .GLOBL lists."""
    names = set()
    try:
        text = open(path, errors='replace').read()
    except OSError:
        return names
    for m in re.finditer(r'^\s*(?:[\w$.]+:\s*)*([\w$.]+)::', text, re.M):
        names.add(m.group(1).upper())
    for m in re.finditer(r'^\s*([\w$.]+)\s*==', text, re.M):
        names.add(m.group(1).upper())
    for m in re.finditer(r'\.GLOBL\s+([^;\n]+)', text, re.I):
        names.update(n.strip().upper() for n in m.group(1).split(','))
    return names


def _precheck(args) -> int:
    """macck's job: the cheap checks over a set of sources before the slow build."""
    root = os.getcwd()
    while not os.path.exists(os.path.join(root, 'rsx11m.build.json')):
        up = os.path.dirname(root)
        if up == root:
            root = os.getcwd()
            break
        root = up
    dirs = list(args.macro_lst)
    if not dirs:
        for pat in ('.vscode/rsx11m/targets/*/build/*', '.vscode/rsx11m/targets/*/debug', 'build/*'):
            dirs += [d for d in glob.glob(os.path.join(root, pat)) if os.path.isdir(d)]
    macros = mk_macro_table_from(dirs) if dirs else {}
    status = 0
    for f in args.file:
        if f.lower().endswith('.cmd'):
            found = mk_check_cmd(f)
        else:
            found, _ = mk_check(f, macros, args.margin)
        found = [s for s in found if _rule_selected(s.rule_id, args)]
        for s in sorted(found, key=lambda s: s.line):
            kind = 'error' if s.severity == 'error' else 'warning'
            print(f"{f}:{s.line}: {kind}: {s.rule_id} {s.reason}")
            if kind == 'error':
                status = 1
    return status


def _rule_selected(rule_id, args):
    if args.rules and rule_id.upper() not in {r.strip().upper() for r in args.rules.split(',')}:
        return False
    if args.no_rules and rule_id.upper() in {r.strip().upper() for r in args.no_rules.split(',')}:
        return False
    return True


def _emit(suggestions, tracker, args):
    if args.json:
        report_json(suggestions, tracker, args.file, args.source)
    else:
        report_text(suggestions, tracker, args.stats,
                    show_advisory=args.advisory or args.stats)


def main():
    ap = argparse.ArgumentParser(
        description="PDP-11 / Macro-11 peephole lint and optimizer")
    ap.add_argument("file",        nargs='*',
                                   help=".MAC or .LST source file (with --precheck: any number of "
                                        ".MAC and .CMD files)")
    ap.add_argument("--precheck",  action="store_true",
                                   help="before a build: run only the MK checks on the sources (branch "
                                        "range from an estimate, line length, local labels, BR .+n, "
                                        "command file names); exit 1 on an error. Listings of the last "
                                        "build, found under the project, size the macro calls")
    ap.add_argument("--macros",    help="macro-libs.json for RSX macro awareness")
    ap.add_argument("--json",      action="store_true", help="JSON output")
    ap.add_argument("--stats",     action="store_true", help="show savings summary")
    ap.add_argument("--advisory",  action="store_true",
                                   help="also show advisory (unconfirmed) findings")
    ap.add_argument("--rules",     help="enable only these rule IDs (comma-separated)")
    ap.add_argument("--no-rules",  dest="no_rules",
                                   help="disable these rule IDs (comma-separated)")
    ap.add_argument("--list-rules",action="store_true",
                                   help="list all rules and exit")
    ap.add_argument("--map",        metavar="FILE",
                                   help="TKB linker .MAP file for cross-module UD01 confirmation")
    ap.add_argument("--source",     metavar="FILE",
                                   help="actual .MAC source file (when linting a .LST listing) -- "
                                        "remaps reported line numbers to real, navigable source "
                                        "lines via content matching, since .LST line numbers do "
                                        "not correspond to source lines across .INCLUDE boundaries")
    ap.add_argument("--alloc",      action="append", metavar="NAME", default=[],
                                   help="routine that allocates a handle (returned in R0); "
                                        "repeatable")
    ap.add_argument("--free",       action="append", metavar="NAME", default=[],
                                   help="routine that frees a handle (passed in R0); "
                                        "repeatable")
    ap.add_argument("--macro-lst", dest="macro_lst", action="append", default=[], metavar="DIR",
                                   help="directory of listings (.lst/.LST) from the last build, "
                                        "used to size macro calls for the MK branch-range checks; "
                                        "repeatable")
    ap.add_argument("--margin",    type=int, default=16,
                                   help="MK02: warn when fewer than N words remain before a "
                                        "branch is out of range (default 16)")
    ap.add_argument("--no-mk",     dest="no_mk", action="store_true",
                                   help="skip the MK pre-assembly checks")
    ap.add_argument("--no-eis",    dest="no_eis", action="store_true",
                                   help="target lacks EIS (PDP-11/05, /10, /20); "
                                        "flag MUL/DIV/ASH/ASHC/XOR/SOB as EI01 and "
                                        "suppress EIS-generating suggestions (P51, P75)")
    ap.add_argument("--no-fpu",    dest="no_fpu", action="store_true",
                                   help="target lacks FPU; flag FIS (FADD/FSUB/FMUL/FDIV) "
                                        "and FP-11 floating-point instructions as FP01")
    args = ap.parse_args()

    if args.list_rules:
        conf_label = {True: "", False: " [advisory-only]"}
        for r in ALL_RULES:
            print(f"{r.rule_id:<6} (window={r.window_size})  {r.description}")
        for rid, text in MK_RULES.items():
            print(f"{rid:<6} (source)       {text}")
        sys.exit(0)

    if args.precheck:
        sys.exit(_precheck(args))
    if len(args.file) != 1:
        ap.error("exactly one file argument is required (several only with --precheck)")
    args.file = args.file[0]

    rules = _filter_rules(list(ALL_RULES), args.rules, args.no_rules)
    if args.file.lower().endswith('.cmd'):
        found = [s for s in mk_check_cmd(args.file) if _rule_selected(s.rule_id, args)]
        _emit(found, None, args)
        sys.exit(1 if found else 0)
    if args.no_eis:
        rules = [r for r in rules if r.rule_id not in ('P51', 'P75')]
    path  = args.file

    try:
        insns = parse_lst(path) if path.upper().endswith('.LST') else parse_mac(path)
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)

    line_remap: Optional[Dict[int, int]] = None
    if args.source:
        try:
            line_remap = remap_lines_to_source(insns, args.source)
        except OSError as e:
            print(f"error reading source file: {e}", file=sys.stderr)
            sys.exit(1)

    map_xref: Optional[Dict[str, frozenset]] = None
    if args.map:
        try:
            map_xref = parse_map(args.map)
        except OSError as e:
            print(f"error reading map file: {e}", file=sys.stderr)
            sys.exit(1)

    tracker   = RoutineTracker()
    regalloc  = RegisterAllocPass()
    cfg       = CfgPass()
    unrefdata = UnrefDataPass()
    unrefcode = UnrefCodePass()
    memlf     = MemLifetimePass(args.alloc, args.free)
    isa_check = ISACheckPass(no_eis=args.no_eis, no_fpu=args.no_fpu)
    for ins in insns:
        tracker.track(ins)
    tracker.run(insns)
    regalloc.run(insns)
    cfg.run(insns, map_xref=map_xref)
    unrefdata.run(insns, map_xref=map_xref)
    unrefcode.run(insns, map_xref=map_xref)
    memlf.run(insns)
    isa_check.run(insns)

    engine      = RuleEngine(rules)
    suggestions = (engine.run(insns) + tracker.issues + regalloc.issues
                   + cfg.issues + unrefdata.issues + unrefcode.issues
                   + memlf.issues + isa_check.issues)
    if line_remap is not None:
        # Findings whose listing line cannot be mapped back to the supplied
        # primary source originated in expanded includes.  In particular,
        # structure-definition includes contain thousands of field labels
        # that are not storage owned by this module, so UD01 is meaningless.
        suggestions = [s for s in suggestions
                       if s.rule_id != 'UD01' or s.line in line_remap]
        suggestions = [s for s in suggestions if s.line in line_remap]
        for s in suggestions:
            s.line = line_remap[s.line]
    if not args.map:
        # An exported symbol (NAME:: or .GLOBL) can be used by any other module; without
        # the link map there is no way to say it is unreferenced, so say nothing.
        gl = _global_names(args.source or path)
        suggestions = [s for s in suggestions
                       if not (s.rule_id in ('UD01', 'UC01') and _quoted_name(s.reason) in gl)]
    if not args.no_mk:
        mk_src = args.source or (None if path.upper().endswith('.LST') else path)
        if mk_src:
            try:
                macros = mk_macro_table_from(args.macro_lst) if args.macro_lst else {}
                is_lst = path.upper().endswith('.LST')
                mk = mk_check(mk_src, macros, args.margin, exact=is_lst)[0]
                if is_lst:
                    exact = mk_branch_check_listing(insns, args.margin)
                    if line_remap is not None:
                        exact = [s for s in exact if s.line in line_remap]
                        for s in exact:
                            s.line = line_remap[s.line]
                    mk += exact
                suggestions += mk
            except OSError as e:
                print(f"error reading source for MK checks: {e}", file=sys.stderr)
    suggestions = [s for s in suggestions if _rule_selected(s.rule_id, args)]
    suggestions = _drop_ignored(suggestions, args.source or path)
    suggestions.sort(key=lambda s: s.line)

    _emit(suggestions, tracker, args)


if __name__ == "__main__":
    main()
