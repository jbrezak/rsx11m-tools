#!/usr/bin/env python3
"""
bnf2tpars.py - BNF grammar to RSX-11M TPARS state-table generator.

Reads a BNF grammar file and emits MACRO-11 source using the ISTAT$,
STATE$, and TRAN$ macros documented in the RSX-11M+ I/O Operations
manual, Chapter 7 (Table-Driven Parser / TPARS).

Usage:
    python3 bnf2tpars.py grammar.bnf [options]

Options:
    --start RULE      Start rule name (default: first rule in file)
    --prefix S.       State label prefix (default: S.)
    --statetab STAB   Symbol for the state table  (default: STAB)
    --keytab KTAB     Symbol for the keyword table (default: KTAB)
    --output FILE     Output file (default: stdout)

Grammar file format
-------------------
Lines beginning with ';' are comments.  Rules use standard BNF notation:

    <rule_name> ::= <other_rule> | "KEYWORD" | "X" | <empty>

Terminal strings containing non-alphanumeric characters (e.g. "/OPT")
are automatically split into character + keyword transitions.

Built-in (primitive) rule names map directly to TPARS syntax types:
    <empty>                -> $LAMDA  (always matches, consumes nothing)
    <eos>                  -> $EOS    (matches only at end of input string)
    <whitespace>           -> $BLANK  (one or more spaces/tabs)
    <digit>                -> $DIGIT  (one digit 0-9)
    <letter>               -> $ALPHA  (one letter A-Z)
    <any_char>             -> $ANY    (any single character)
    <identifier>           -> $STRNG  (alphanumeric string, non-nullable)
    <alphanumeric_sequence>-> $STRNG  (long form alias)
    <alphanumeric_seq>     -> $STRNG  (short alias)
    <digit_sequence>       -> $DNUMB  (decimal number string)
    <digit_seq>            -> $DNUMB  (short alias)
    <rad50>                -> $RAD50  (RAD50 string: A-Z 0-9 . $)
    <rad50_seq>            -> $RAD50  (sequence alias)
    <rad50_string>         -> $RAD50  (string alias)

Use <eos> (rather than <empty>) when a rule should only match at the
end of the input string; this makes the intent explicit and avoids
silently accepting trailing garbage.

Note: <alphanumeric> is NOT a primitive — it represents a single character
(letter OR digit) and generates a two-transition $ALPHA/$DIGIT state.
Use <rad50>, <identifier>, or <alphanumeric_seq> when a full string is wanted.

Left-factoring
--------------
Alternatives that share a common first symbol are automatically
left-factored so that TPARS (which commits on first match) always
sees distinct dispatch choices.  For example:

    <switch> ::= "/" "FORWARDABLE"
               | "/" "RENEWABLE"
               | "/" "RENEWABLE" "=" <duration>

is compiled as:

    STATE$  S.SWITCH
    TRAN$   '/, S.SWITCH.0      ; common '/' prefix factored out
    STATE$  S.SWITCH.0          ; dispatch after '/'
    TRAN$   "FORWARDABLE",$EXIT
    TRAN$   "RENEWABLE",S.SWITCH.1
    STATE$  S.SWITCH.1          ; after "RENEWABLE"
    TRAN$   '=,S.SWITCH.2       ; optional =<duration>
    TRAN$   $LAMDA,$EXIT        ; or just /RENEWABLE (empty rest)
    STATE$  S.SWITCH.2
    TRAN$   !S.DURATION,$EXIT

Loop style
----------
Right-recursive rules are automatically converted to an explicit loop
when it is safe to do so (i.e., the first tokens of recursive and
non-recursive alternatives are disjoint).  This matches the hand-written
style used in kerbcli.mac and the RSX-11M+ TPARS manual examples, and
avoids subexpression-call overhead for unbounded repeat lists.

For example:

    <opt_list> ::= "/" <opt_name> <opt_list> | <empty>

is compiled as a loop rather than a recursive subexpression call:

    STATE$  S.OPT.LIST
    TRAN$   '/,S.OPT.LIST.0        ; match '/', continue to option name
    TRAN$   $LAMDA,$EXIT           ; empty base case — done with options
    STATE$  S.OPT.LIST.0
    TRAN$   !S.OPT.NAME,S.OPT.LIST ; match option name, then loop back

When the first tokens could be ambiguous (e.g. a recursive alt also
starts with $LAMDA), the generator falls back to the safe recursive
subexpression style.
"""

import re
import sys
import argparse
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Symbol:
    kind: str   # 'nonterminal' | 'terminal_kw' | 'terminal_char'
    value: str  # rule name (no angle brackets) | literal content

    def __repr__(self):
        return f"Symbol({self.kind!r}, {self.value!r})"


@dataclass
class Rule:
    name: str
    alternatives: list   # list[list[Symbol]]


# ---------------------------------------------------------------------------
# Primitive rule → TPARS built-in type mapping
# ---------------------------------------------------------------------------

PRIMITIVE_MAP: dict = {
    # Atomic types
    "empty":                  "$LAMDA",
    "eos":                    "$EOS",
    "whitespace":             "$BLANK",
    "digit":                  "$DIGIT",
    "letter":                 "$ALPHA",
    "any_char":               "$ANY",
    # String types  (non-nullable: require at least one character)
    "identifier":             "$STRNG",
    "alphanumeric_sequence":  "$STRNG",   # long form
    "alphanumeric_seq":       "$STRNG",   # short alias
    "digit_sequence":         "$DNUMB",  # long form
    "digit_seq":              "$DNUMB",  # short alias
    # RAD50: alphanumeric + '.' + '$' — idiomatic for RSX-11M names
    "rad50":                  "$RAD50",
    "rad50_seq":              "$RAD50",
    "rad50_string":           "$RAD50",
    # Lexical terminals (curl.bnf / general)
    "sp":                     "$BLANK",
    "dquote":                 "'\"'",     # " char literal in TPARS
    "eol":                    "$EOS",
    "cr":                     "$EOS",
    "lf":                     "$EOS",
    # URL / filespec character-class primitives
    "url_char":               "$ANY",
    "qstring_char":           "$ANY",
    "filespec":               "$STRNG",   # RSX filespec; actual parsing by CSI$
    "filespec_char":          "$ANY",
    "octal_digit":            "$DIGIT",
    "hexdig":                 "$STRNG",
    "octal_num":              "$NUMBR",
}
# NOTE: <alphanumeric> is intentionally NOT listed here.  It represents
# a single character (letter OR digit) and must generate its own two-
# transition state ($ALPHA / $DIGIT) rather than mapping to $STRNG which
# matches a multi-character string.

# Recommended TPARS transition ordering (char first, LAMDA last)
_TTYPE_PRIORITY: dict = {
    "$EOS":   30,
    "$ALPHA": 40,
    "$DIGIT": 50,
    "$BLANK": 60,
    "$NUMBR": 70,
    "$DNUMB": 80,
    "$STRNG": 90,
    "$RAD50": 100,
    "$ANY":   110,
    "$LAMDA": 130,
}

def _ttype_sort_key(ttype: str) -> tuple:
    if ttype.startswith("'") or ttype.startswith("<'"):
        return (10, ttype)   # char literals first
    if ttype.startswith('"'):
        return (20, ttype)   # keyword
    if ttype.startswith("!"):
        return (120, ttype)  # subexpression (before LAMDA)
    return (_TTYPE_PRIORITY.get(ttype, 110), ttype)

# ---------------------------------------------------------------------------
# BNF tokeniser / parser
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r'(?P<comment>;[^\n]*)'
    r'|(?P<nonterminal><[A-Za-z][A-Za-z0-9_ \-]*>)'
    r'|(?P<terminal>"[^"]*")'
    r"|(?P<sqterm>'[^']*')"
    r'|(?P<define>::=)'
    r'|(?P<pipe>\|)'
    r'|(?P<lopt>\[)'
    r'|(?P<ropt>\])'
    r'|(?P<lrep>\{)'
    r'|(?P<rrep>\})'
    r'|(?P<range>-)'
    r'|(?P<ws>[ \t\n\r]+)'
    r"|(?P<unknown>[^\s<>\"':\[\]{};|\-]+)"
)


def _rule_name(raw: str) -> str:
    return raw.strip("<>").strip().replace(" ", "_").replace("-", "_").lower()


def _split_mixed_terminal(s: str) -> list:
    """
    Split a terminal string at non-alphanumeric boundaries.
    'LIST/VERBOSE' -> [kw('LIST'), char('/'), kw('VERBOSE')]
    '' -> []  (empty terminal handled as LAMDA upstream)
    """
    parts = []
    i = 0
    while i < len(s):
        j = i
        while j < len(s) and s[j].isalnum():
            j += 1
        if j > i:
            parts.append(Symbol("terminal_kw", s[i:j]))
            i = j
        if i < len(s):
            parts.append(Symbol("terminal_char", s[i]))
            i += 1
    return parts


def _make_symbols(tok_kind: str, tok_val: str) -> list:
    """Return list of Symbol for one BNF token (may expand to multiple)."""
    if tok_kind == "nonterminal":
        return [Symbol("nonterminal", _rule_name(tok_val))]
    if tok_kind == "terminal":
        inner = tok_val[1:-1]
        if inner == "":
            return []           # "" represents empty/LAMDA; caller handles
        if len(inner) == 1:
            return [Symbol("terminal_char", inner)]
        if not inner.isalnum():
            return _split_mixed_terminal(inner)
        return [Symbol("terminal_kw", inner)]
    if tok_kind == "sqterm":
        # Single-quoted char literal: 'x' -> terminal_char
        inner = tok_val[1:-1]
        if not inner:
            return []
        if len(inner) == 1:
            return [Symbol("terminal_char", inner)]
        return _split_mixed_terminal(inner)
    raise ValueError(f"Unexpected token {tok_kind!r}={tok_val!r}")


def parse_bnf(text: str) -> dict:
    """Parse BNF source → ordered dict {name: Rule}.

    Supports extended BNF notation beyond the basic <name> ::= … form:
      [ X ]   optional group  (zero or one occurrence)
      { X }   repetition group (zero or more occurrences)
      'x'     single-quoted char literal
      "A"-"Z" character-range (consumed as a single symbol; only meaningful
              in primitive-rule bodies that are never expanded)
    """
    rules: dict = {}
    tokens = []
    for m in _TOKEN_RE.finditer(text):
        k = m.lastgroup
        if k not in ("ws", "comment"):
            tokens.append((k, m.group()))

    n = len(tokens)
    _anon_ctr = [0]

    def _anon(prefix: str) -> str:
        k = _anon_ctr[0]; _anon_ctr[0] += 1
        return f"_{prefix}_{k}"

    def _is_rule_start(pos: int) -> bool:
        return (pos < n and tokens[pos][0] == "nonterminal"
                and pos + 1 < n and tokens[pos + 1][0] == "define")

    def _parse_alts(pos: int, stop_on: set) -> tuple:
        """Parse pipe-separated alternatives.  Returns (list[list[Symbol]], next_pos).
        stop_on: set of token types that end the parse; '' means "stop at rule start"."""
        alts: list = []
        cur: list = []
        i = pos
        while i < n:
            tk, tv = tokens[i]
            if tk in stop_on:
                break
            if "" in stop_on and _is_rule_start(i):
                break
            if tk == "pipe":
                alts.append(cur); cur = []; i += 1; continue
            if tk in ("nonterminal", "terminal", "sqterm"):
                # Check for character range: terminal '-' terminal
                if (tk in ("terminal", "sqterm")
                        and i + 2 < n
                        and tokens[i + 1][0] == "range"
                        and tokens[i + 2][0] in ("terminal", "sqterm")):
                    # Consume T1 '-' T2; emit only T1 as an approximation.
                    # Char-range rules (letter, digit …) are all in PRIMITIVE_MAP
                    # and are never expanded, so the approximation is harmless.
                    syms = _make_symbols(tk, tv)
                    cur.extend(syms)
                    i += 3
                    continue
                syms = _make_symbols(tk, tv)
                if syms:
                    cur.extend(syms)
                # else: "" terminal → LAMDA placeholder; no symbol added
                i += 1
            elif tk == "lopt":
                # [ … ] optional group → anonymous rule: body | empty
                group_alts, i = _parse_alts(i + 1, {"ropt"})
                if i < n and tokens[i][0] == "ropt":
                    i += 1
                anon = _anon("opt")
                rules[anon] = Rule(anon, group_alts + [[]])
                cur.append(Symbol("nonterminal", anon))
            elif tk == "lrep":
                # { … } repetition group → anonymous loop rule
                group_alts, i = _parse_alts(i + 1, {"rrep"})
                if i < n and tokens[i][0] == "rrep":
                    i += 1
                anon = _anon("rep")
                rep = Symbol("nonterminal", anon)
                rules[anon] = Rule(anon,
                                   [alt + [rep] for alt in group_alts] + [[]])
                cur.append(Symbol("nonterminal", anon))
            elif tk == "range":
                i += 1  # stray '-' not between terminals — skip
            else:
                raise SyntaxError(f"Unexpected {tk!r}={tv!r} in rule body")
        alts.append(cur)
        return alts, i

    i = 0
    while i < n:
        if tokens[i][0] != "nonterminal":
            raise SyntaxError(
                f"Expected <rule>, got {tokens[i][0]}={tokens[i][1]!r}")
        lhs = _rule_name(tokens[i][1])
        i += 1
        if i >= n or tokens[i][0] != "define":
            raise SyntaxError(f"Expected '::=' after <{lhs}>")
        i += 1

        alts, i = _parse_alts(i, {""})

        if lhs in rules:
            rules[lhs].alternatives.extend(alts)
        else:
            rules[lhs] = Rule(lhs, alts)
    return rules


# ---------------------------------------------------------------------------
# State machine IR
# ---------------------------------------------------------------------------

@dataclass
class Transition:
    ttype:   str
    target:  Optional[str]
    action:  str = ""
    mask:    str = ""
    maskaddr: str = ""
    comment: str = ""


@dataclass
class State:
    label:       Optional[str]
    transitions: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# Code generator
# ---------------------------------------------------------------------------

class TparsGenerator:
    def __init__(self, rules: dict, start: str,
                 prefix: str = "S.",
                 statetab: str = "STAB",
                 keytab: str  = "KTAB",
                 reachable_only: bool = False,
                 frag: bool = False):
        self.rules          = rules
        self.start          = start
        self.pfx            = prefix.upper()
        self.statetab       = statetab
        self.keytab         = keytab
        self.reachable_only = reachable_only
        self.frag           = frag
        self._out: list = []
        self._seen: set = set()
        self._ctr: dict = {}             # rule_name -> int, for unique sub-state labels
        self._label_registry: dict = {}  # full_label -> short_label (≤6 chars)
        self._short_used: set = set()    # all short labels allocated so far

    # ---------------------------------------------------------------
    # Label helpers
    # ---------------------------------------------------------------

    def _shorten_label(self, full: str) -> str:
        """Return a ≤6-char RAD-50 label for *full*.  The mapping is cached."""
        if full in self._label_registry:
            return self._label_registry[full]
        # Use as-is when it already fits and isn't claimed by another mapping.
        if len(full) <= 6 and full not in self._short_used:
            self._label_registry[full] = full
            self._short_used.add(full)
            return full

        pfx   = self.pfx            # e.g. "S."
        avail = 6 - len(pfx)        # chars available after prefix
        # Strip prefix; remove leading dots introduced by leading '_' in names.
        raw = full[len(pfx):].lstrip('.')
        parts = [p for p in raw.split('.') if p]
        alpha = [p for p in parts if not p.isdigit()]
        nums  = [p for p in parts if p.isdigit()]

        initials = ''.join(p[0] for p in alpha)
        num_sfx  = ''.join(nums)

        # Preference-ordered candidate bodies (each truncated to avail chars).
        candidates: list = [initials + num_sfx]
        if alpha:
            first = alpha[0]
            rest  = ''.join(p[0] for p in alpha[1:])
            for xlen in range(2, len(first) + 1):
                candidates.append(first[:xlen] + rest + num_sfx)
        candidates.append(raw.replace('.', ''))

        for cand in candidates:
            short = pfx + cand[:avail]
            if short not in self._short_used:
                self._label_registry[full] = short
                self._short_used.add(short)
                return short

        # Fallback: stem + sequential counter.
        stem = (initials or raw.replace('.', ''))[:max(1, avail - 2)]
        for i in range(10 ** max(1, avail - len(stem))):
            short = pfx + (stem + str(i))[:avail]
            if short not in self._short_used:
                self._label_registry[full] = short
                self._short_used.add(short)
                return short
        raise RuntimeError(f"6-char label namespace exhausted for {full!r}")

    def _slabel(self, rule: str) -> str:
        full = f"{self.pfx}{rule.upper().replace('_', '.')}"
        return self._shorten_label(full)

    def _alloc(self, rule: str) -> str:
        n = self._ctr.get(rule, 0)
        self._ctr[rule] = n + 1
        base = rule.upper().replace("_", ".")
        full = f"{self.pfx}{base}.{n}"
        return self._shorten_label(full)

    # ---------------------------------------------------------------
    # Symbol → TRAN$ type string
    # ---------------------------------------------------------------

    def _ttype(self, sym: Symbol) -> str:
        if sym.kind == "nonterminal":
            p = PRIMITIVE_MAP.get(sym.value)
            return p if p else f"!{self._slabel(sym.value)}"
        if sym.kind == "terminal_char":
            ch = sym.value
            if ch == ",":  return "<',>"
            if ch == "<":  return "LA"
            if ch == ">":  return "RA"
            return f"'{ch}"
        if sym.kind == "terminal_kw":
            return f'"{sym.value}"'
        raise ValueError(f"Unknown symbol kind {sym.kind!r}")

    # ---------------------------------------------------------------
    # Chain: linear sequence of states for a list of symbols.
    # state[0].label is None → caller assigns it.
    # ---------------------------------------------------------------

    def _chain(self, rule: str, syms: list, final: str) -> list:
        if not syms:
            return []
        n = len(syms)
        # pre-allocate labels for states 1..n-1
        inner = [self._alloc(rule) for _ in range(n - 1)]
        labels = [None] + inner
        nexts  = inner + [final]
        return [State(labels[i],
                      [Transition(self._ttype(syms[i]), nexts[i],
                                  comment=syms[i].value)])
                for i in range(n)]

    # ---------------------------------------------------------------
    # Loop safety check: can right-recursion be converted to a loop?
    # ---------------------------------------------------------------

    def _is_loop_safe(self, alts: list, rule_name: str) -> bool:
        """Return True when right-recursive alts can be loop-optimized.

        Safe when:
          1. At least one alternative is right-recursive (last sym == rule_name).
          2. At least one alternative is NOT recursive (provides a base case).
          3. The first-token sets of recursive and non-recursive alts are disjoint,
             so TPARS can always tell which path to take without ambiguity.
        """
        rec_indices = {i for i, a in enumerate(alts)
                       if a and a[-1].kind == "nonterminal"
                       and a[-1].value == rule_name}
        if not rec_indices:
            return False
        rec_first: set = set()
        for i in rec_indices:
            stripped = alts[i][:-1]
            rec_first.add(self._ttype(stripped[0]) if stripped else "$LAMDA")
        nonrec_first: set = set()
        for i, a in enumerate(alts):
            if i not in rec_indices:
                nonrec_first.add(self._ttype(a[0]) if a else "$LAMDA")
        return bool(nonrec_first) and not bool(rec_first & nonrec_first)

    # ---------------------------------------------------------------
    # Dispatch: generate states for a list of alternatives.
    #
    # alts:       list of list[Symbol]  (each is one alternative)
    # label:      state label for the dispatch state (None = anonymous)
    # final:      target when an alternative fully matches
    # loop_label: when set, right-recursive alts have their tail stripped
    #             and target loop_label (loop back) instead of a call
    # ---------------------------------------------------------------

    def _dispatch(self, rule: str, alts: list, label, final: str,
                  loop_label: Optional[str] = None) -> list:
        if loop_label is not None:
            af_pairs = []
            for a in alts:
                if (a and a[-1].kind == "nonterminal"
                        and a[-1].value == rule):
                    af_pairs.append((a[:-1], loop_label))
                else:
                    af_pairs.append((a, final))
        else:
            af_pairs = [(a, final) for a in alts]
        return self._dispatch_pairs(rule, af_pairs, label)

    def _dispatch_pairs(self, rule: str, af_pairs: list, label) -> list:
        """Core dispatch logic on (alt_symbols, target) pairs.

        Automatically left-factors shared first-symbol prefixes and sorts
        transitions in TPARS-recommended priority order.
        """
        dispatch = State(label, [])
        extra: list = []

        empty_pairs    = [(a, f) for a, f in af_pairs if not a]
        nonempty_pairs = [(a, f) for a, f in af_pairs if a]

        # Group by first-symbol ttype, preserving BNF insertion order
        groups: dict = {}
        group_order: list = []
        for alt, fin in nonempty_pairs:
            key = self._ttype(alt[0])
            if key not in groups:
                groups[key] = []
                group_order.append(key)
            groups[key].append((alt, fin))

        def _sort_key_stable(ttype: str) -> tuple:
            pri = _ttype_sort_key(ttype)[0]
            return (pri, group_order.index(ttype))

        for ttype in sorted(group_order, key=_sort_key_stable):
            group = groups[ttype]
            if len(group) == 1:
                alt, gfinal = group[0]
                if len(alt) == 1:
                    dispatch.transitions.append(
                        Transition(ttype, gfinal, comment=alt[0].value))
                else:
                    cont = self._alloc(rule)
                    chain = self._chain(rule, alt[1:], gfinal)
                    chain[0].label = cont
                    dispatch.transitions.append(
                        Transition(ttype, cont, comment=alt[0].value))
                    extra.extend(chain)
            else:
                # Multiple alternatives share first symbol → left-factor
                inner_lbl = self._alloc(rule)
                first_val = group[0][0][0].value
                inner_pairs = [(alt[1:], fin) for alt, fin in group]
                inner_states = self._dispatch_pairs(rule, inner_pairs, inner_lbl)
                dispatch.transitions.append(
                    Transition(ttype, inner_lbl,
                               comment=f"{first_val}... (factored)"))
                extra.extend(inner_states)

        # Empty alternatives → $LAMDA at end (deduplicated, lowest priority)
        seen_efinals: set = set()
        for _, efinal in empty_pairs:
            if efinal not in seen_efinals:
                seen_efinals.add(efinal)
                dispatch.transitions.append(
                    Transition("$LAMDA", efinal, comment="empty"))

        return [dispatch] + extra

    # ---------------------------------------------------------------
    # Generate all states for one rule
    # ---------------------------------------------------------------

    def _gen(self, name: str) -> None:
        if name in self._seen:
            return
        self._seen.add(name)

        if name in PRIMITIVE_MAP:
            return

        rule = self.rules.get(name)
        if rule is None:
            return

        # Depth-first: generate dependencies before callers
        for alt in rule.alternatives:
            for sym in alt:
                if sym.kind == "nonterminal" and sym.value not in PRIMITIVE_MAP:
                    self._gen(sym.value)

        final = "$EXIT"
        alts  = rule.alternatives
        label = self._slabel(name)

        # Shortcut: single-alternative, single-symbol → one-liner
        if len(alts) == 1 and len(alts[0]) == 1:
            sym = alts[0][0]
            self._out.append(
                State(label, [Transition(self._ttype(sym), final,
                                         comment=name)]))
            return

        loop_label = self._slabel(name) if self._is_loop_safe(alts, name) else None
        states = self._dispatch(name, alts, label, final, loop_label=loop_label)
        self._out.extend(states)

    # ---------------------------------------------------------------
    # Emit MACRO-11 source
    # ---------------------------------------------------------------

    def _fmt_tran(self, tr: Transition) -> str:
        parts = [tr.ttype, tr.target or ""]
        if tr.action:
            parts.append(tr.action)
            if tr.mask:
                parts.append(tr.mask)
                if tr.maskaddr:
                    parts.append(tr.maskaddr)
        while parts and parts[-1] == "":
            parts.pop()
        line = f"\tTRAN$\t{','.join(parts)}"
        if tr.comment:
            line = line.ljust(40) + f"; {tr.comment}"
        return line

    def generate(self) -> str:
        if self.start not in self.rules:
            raise ValueError(f"Start rule <{self.start}> not found in grammar")

        self._gen(self.start)
        if not self.reachable_only:
            for name in self.rules:   # pick up any unreferenced rules too
                self._gen(name)

        has_angles = any(
            s.kind == "terminal_char" and s.value in ("<", ">")
            for r in self.rules.values()
            for alt in r.alternatives
            for s in alt
        )

        lines = [
            "; Auto-generated by bnf2tpars.py",
            f"; Start rule: <{self.start}>",
            ";",
            "; To invoke TPARS:",
            f";   MOV  #<3*400>,R1    ; options word (bit 0 = 1: blanks are syntax)",
            f";   MOV  #{self.keytab},R2",
            f";   MOV  #{self._slabel(self.start)},R5",
            f";   CALL .TPARS",
            "",
            "\t.MCALL\tISTAT$,STATE$,TRAN$",
            "",
        ]
        if not self.frag:
            lines[0:0] = [f"\t.TITLE\t{self.statetab}\tTPARS state table", ""]
            lines += [f"\t.GLOBL\t{self._slabel(self.start)}", ""]
        if has_angles:
            lines += ["\tLA\t= '<\t\t\t; angle-bracket char equates",
                      "\tRA\t= '>", ""]
        lines += [
            "$RONLY=1",
            f"\tISTAT$\t{self.statetab},{self.keytab},$DEBUG",
            "",
        ]

        for state in self._out:
            lbl = state.label or ""
            lines.append(f"\tSTATE$\t{lbl}".rstrip())
            for tr in state.transitions:
                lines.append(self._fmt_tran(tr))
            lines.append("")

        # An unlabeled STATE$ terminates the state table. A fragment leaves
        # .END to the module that includes it.
        lines += ["\tSTATE$", ""]
        if not self.frag:
            lines += ["\t.END", ""]
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("grammar")
    ap.add_argument("--start",          default=None)
    ap.add_argument("--prefix",         default="S.")
    ap.add_argument("--statetab",       default="STAB")
    ap.add_argument("--keytab",         default="KTAB")
    ap.add_argument("--output",         default="-")
    ap.add_argument("--frag", action="store_true",
                    help="Emit a MACRO-11 fragment to .INCLUDE, without the "
                         ".TITLE, .GLOBL and .END of a module")
    ap.add_argument("--reachable-only", action="store_true",
                    help="Only generate states reachable from the start rule")
    args = ap.parse_args()

    with open(args.grammar) as f:
        text = f.read()

    rules = parse_bnf(text)
    if not rules:
        sys.exit("ERROR: no rules parsed")

    start = (args.start or next(iter(rules))).strip("<>").replace(" ", "_").replace("-", "_").lower()

    gen = TparsGenerator(rules, start,
                         prefix=args.prefix,
                         statetab=args.statetab,
                         keytab=args.keytab,
                         reachable_only=args.reachable_only,
                         frag=args.frag)
    output = gen.generate()

    if args.output == "-":
        print(output)
    else:
        with open(args.output, "w") as f:
            f.write(output)
        print(f"Written to {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
