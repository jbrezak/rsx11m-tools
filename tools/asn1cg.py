#!/usr/bin/env python3
"""asn1cg.py - ASN.1 -> Macro-11 DER encode/decode generator.

Version: 02.00
Date:    2026-03

Bug fixes from V01.21:
  1. emit_decode_field: BCS->BCC after DERGTL (carry-clear = success throughout)
  2. emit_decode_field: BNE->BEQ for tag check (branch on match, not mismatch)
  3. emit_decode_field: BCS->BCC after DERI32 (same CLC=ok convention)
  4. emit_field_size_fn / emit_field_emit_fn: F{n}_H/_W -> F{n}.H/.W
     (symbols defined with dot separator, not underscore)
  5. emit_module XxxEN pre-pass loop: BCS->BCC
  6. emit_intsz: -10(R5) without decimal dot is octal 10 = decimal 8 (wrong
     frame offset); all frame offsets now use explicit decimal dot via doff()
  7. emit_field_emit_fn: dynamic cur_off formatted with doff() to prevent
     octal misinterpretation when |offset| reaches -10., -12., etc.
  8. emit_module XxxEN outer-app label: was 21{idx}$ using stale loop var;
     now fixed label 21$ (unique within function, no collision)
  9. Encoder generation now groups expanded constructed fields under their
     parent TLV instead of emitting the parent context tag once per leaf.

PDP-11 branch range notes:
  Conditional branches (BCC/BEQ/BNE/etc.) have range +/-127 words (254 bytes).
  All error paths use JMP 90$ (absolute) so forward error jumps are safe.
  Each BCC/BEQ inside the field loops only reaches the immediately-following
  label (~3 words forward), so they are always in range regardless of field count.
  A warning is printed when a profile exceeds MAX_SAFE_FIELDS as a reminder
  to review the generated psect size; the code is still correct.

New type support:
  - UTF8String  tag ^X00C  -> kind "slice",  symbol UT.U8S
  - PrintableString tag ^X013 -> kind "slice", symbol UT.PS
  - IA5String   tag ^X016  -> kind "slice",  symbol UT.IA5
  - OBJECT IDENTIFIER / OID  tag ^X006 -> kind "slice", symbol UT.OID
  - BOOLEAN     tag ^X001  -> kind "int32", symbol UT.BOL
  - UTCTime     tag ^X017  -> kind "gentime_slice", symbol UT.UTC
  - SET { } and SET OF parsed alongside SEQUENCE
  All new tags emitted as constants in every generated .mac

Encode path:
  All eight bugs above prevented correct assembly; they are now fixed.
  Encode works for fields reachable via EXPLICIT context tags.
  Fields without context tags (bare SEQUENCE members) are silently skipped;
  use tlv_slice at the container level and handle those in a hand-coded wrapper.
  Set "encode": false in a profile to suppress SZ/EN generation entirely.

Profile enhancements:
  - "module" key is now validated against the parsed ASN.1 module name.
  - Multiple profiles in one JSON targeting different root types in the same
    ASN.1 file each generate a separate .mac/.inc pair.
  - -o / --outdir argument added for output directory control.

Constraints (unchanged):
  - DER only; 1-byte tags (no multi-byte tag support).
  - EXPLICIT context tags only for decoder navigation.
"""

import argparse
import hashlib, datetime, json, pathlib, re, sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Set

VER = "02.03"

# Warn (but do not fail) when a profile exceeds this field count.
MAX_SAFE_FIELDS = 64


class LabelAlloc:
    """Sequential MACRO-11 local label allocator.

    MACRO-11 local labels n$ store n as a 16-bit value (1..65535).
    Structured label numbers like 1204100$ overflow that range and
    cause truncation (T) / address (A) assembly errors.  This allocator
    issues monotonically increasing integers starting at `start` so
    every generated label stays within range.
    """
    def __init__(self, start: int = 1000):
        self._n = start

    def next(self) -> int:
        n = self._n
        if n > 65535:
            raise SystemExit(
                f"LabelAlloc exhausted (>{65535}); profile has too many fields")
        self._n += 1
        return n


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------

def b36_2(n: int) -> str:
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    n = int(n) % (36 * 36)
    return alphabet[n // 36] + alphabet[n % 36]


def prof_base83(name: str) -> str:
    """8.3-safe lowercase output base name derived from profile name."""
    base = re.sub(r"[^a-z0-9]", "", name.lower()) or "profile"
    base = base[:6]
    h = hashlib.md5(name.encode("utf-8")).digest()
    suf = b36_2(h[0] * 256 + h[1]).lower()
    return (base + suf)[:8]


def b36(n: int) -> str:
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if n < 0 or n >= 36 * 36:
        raise ValueError(f"b36 index {n} out of range 0..1295")
    return chars[n // 36] + chars[n % 36]


def b36_1(n: int) -> str:
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if n < 0 or n >= 36:
        raise ValueError(f"b36_1 index {n} out of range 0..35")
    return chars[int(n)]


def m3(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]", "", name).upper()
    if not s:
        return "XXX"
    s = (s + "XXX")[:3]
    if not s[0].isalpha():
        s = "X" + s[1:]
    return s


def inc_sym(m3s: str, usage: str, idx: int) -> str:
    return f"{m3s}{usage}{b36(idx)}"


def prof_sym(b4: str, usage: str, idx: int) -> str:
    """6-char view-offset equate: 4-char prefix + 1 usage char + 1 b36_1 index char."""
    return f"{b4}{usage}{b36_1(idx)}"


def sanitize6(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]", "", s).upper()
    if not s:
        s = "X"
    return (s + "XXXXXX")[:6]


def base4(name: str, used: set) -> str:
    s = re.sub(r"[^A-Za-z0-9]", "", name).upper()
    if not s:
        s = "X"
    s = (s + "XXXX")[:4]
    if s not in used:
        used.add(s)
        return s
    for ch in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        cand = s[:3] + ch
        if cand not in used:
            used.add(cand)
            return cand
    raise SystemExit("Too many base4 collisions")


def hx(b: int) -> str:
    """Format byte value as MACRO-11 hex literal ^X0nn."""
    return f"^X0{b:02X}"


def app_tag(n: int) -> int:
    return 0x60 + n


def ctx_tag(n: int) -> int:
    return 0xA0 + n


def doff(n: int) -> str:
    """Format a frame offset as a MACRO-11 decimal literal.

    MACRO-11 default numeric base is octal.  Without the decimal dot:
      -10(R5) = octal 10 = decimal 8  (WRONG for a -10-byte offset)
      -12(R5) = octal 12 = decimal 10 (WRONG)
    With the decimal dot:
      -10.(R5) = decimal 10           (correct)
    Always use this function for any programmatically generated offset.
    """
    return f"{n}."


# ---------------------------------------------------------------------------
# ASN.1 type system
# ---------------------------------------------------------------------------

# All primitive types recognised by the view model.
PRIMS = {
    "INTEGER", "ENUMERATED", "BOOLEAN",
    "OCTETSTRING", "BITSTRING",
    "OID",
    "UTF8STRING", "PRINTABLESTRING", "IA5STRING",
    "GENERALIZEDTIME", "UTCTIME", "GENERALSTRING",
}


def normalize_typ(t: str) -> str:
    """Normalise a raw ASN.1 type string to a canonical single-word form."""
    t = t.strip()
    # Multi-word / mixed-case forms first
    t = t.replace("OCTET STRING",       "OCTETSTRING")
    t = t.replace("BIT STRING",         "BITSTRING")
    t = t.replace("OBJECT IDENTIFIER",  "OID")
    t = t.replace("GeneralizedTime",    "GENERALIZEDTIME")
    t = t.replace("GeneralString",      "GENERALSTRING")
    t = t.replace("UTF8String",         "UTF8STRING")
    t = t.replace("PrintableString",    "PRINTABLESTRING")
    t = t.replace("IA5String",          "IA5STRING")
    t = t.replace("UTCTime",            "UTCTIME")
    t = re.sub(r"\s+", "", t)
    return t


def strip_field_mods(t: str) -> str:
    """Remove trailing ASN.1 field modifiers from a type fragment."""
    t = t.strip()
    t = re.sub(r"\bOPTIONAL\b.*$", "", t, flags=re.I).strip()
    t = re.sub(r"\bDEFAULT\b.*$",  "", t, flags=re.I).strip()
    return t


def head_typ(t: str) -> str:
    """Return the leading ASN.1 type token from a field fragment."""
    t = strip_field_mods(t)
    m = re.match(
        r"^(OBJECT\s+IDENTIFIER|OCTET\s+STRING|BIT\s+STRING"
        r"|GeneralizedTime|GeneralString|UTCTime"
        r"|UTF8String|PrintableString|IA5String"
        r"|INTEGER|ENUMERATED|BOOLEAN"
        r"|[A-Za-z][A-Za-z0-9_-]*)\b",
        t)
    if m:
        return normalize_typ(m.group(1))
    return normalize_typ((t.split() or [""])[0])


@dataclass
class FieldDef:
    name: str
    tag_num: Optional[int] = None
    explicit: bool = True
    optional: bool = False
    has_default: bool = False
    typ: str = ""


@dataclass
class TypeDef:
    name: str
    outer_app: Optional[int] = None
    fields: List[FieldDef] = None
    is_sequence_of: bool = False
    seqof_typ: str = ""
    is_choice: bool = False
    is_set: bool = False          # True for SET { } and SET OF


@dataclass
class EncNode:
    """Tree node used by the encoder for expanded constructed fields."""
    fld: Optional[FieldDef] = None
    typ: str = ""
    ord: int = -1
    children: List["EncNode"] = field(default_factory=list)
    leaf_idx: Optional[int] = None
    leaf_kind: str = ""
    leaf_leaf: str = ""
    gid: Optional[int] = None


def strip_comments(line: str) -> str:
    return line.split("--", 1)[0]


def parse_module_name(text: str, fallback: str) -> str:
    m = re.search(
        r"^\s*([A-Za-z][A-Za-z0-9_-]*)\s+DEFINITIONS"
        r"(?:\s+[A-Z]+\s+TAGS)?\s*::=\s*BEGIN\b",
        text, flags=re.MULTILINE)
    return m.group(1) if m else fallback


def parse_asn1(asn1_path: pathlib.Path) -> Tuple[str, Dict[str, TypeDef], Dict[str, str]]:
    text = asn1_path.read_text(errors="ignore")
    mod = parse_module_name(text, asn1_path.stem)

    lines = [strip_comments(l).rstrip() for l in text.splitlines()]
    typedefs: Dict[str, TypeDef] = {}
    aliases:  Dict[str, str]     = {}

    i = 0
    while i < len(lines):
        l = lines[i]
        m = re.match(r"^\s*([A-Za-z][A-Za-z0-9_-]*)\s*::=\s*(.*)$", l)
        if not m:
            i += 1
            continue
        tname = m.group(1)
        rest  = m.group(2).strip()

        # Simple alias (single type name, no braces or keywords)
        mal = re.match(
            r"^(OBJECT\s+IDENTIFIER|OCTET\s+STRING|BIT\s+STRING"
            r"|GeneralizedTime|GeneralString|UTCTime"
            r"|UTF8String|PrintableString|IA5String"
            r"|INTEGER|ENUMERATED|BOOLEAN"
            r"|[A-Za-z][A-Za-z0-9_-]*)\s*(?:{\s*[^}]*})?\s*$",
            rest)
        if mal and "SEQUENCE" not in rest and "SET" not in rest \
                and "[" not in rest and "CHOICE" not in rest:
            rhs = normalize_typ(mal.group(1))
            aliases[tname] = rhs
            i += 1
            continue

        outer_app = None
        mapp = re.match(r"^\[\s*APPLICATION\s+(\d+)\s*\]\s*(.*)$", rest)
        if mapp:
            outer_app = int(mapp.group(1))
            rest = mapp.group(2).strip()

        # SEQUENCE OF / SET OF
        mso = re.match(r"^(SEQUENCE|SET)\s+OF\s+(.+)$", rest)
        if mso:
            seqt = normalize_typ(mso.group(2).split()[0])
            typedefs[tname] = TypeDef(
                name=tname, outer_app=outer_app, fields=[],
                is_sequence_of=True, seqof_typ=seqt,
                is_set=(mso.group(1) == "SET"))
            i += 1
            continue

        is_choice = rest.startswith("CHOICE")
        is_seq    = rest.startswith("SEQUENCE")
        is_set    = rest.startswith("SET") and not rest.startswith("SET OF")

        if not (is_choice or is_seq or is_set):
            # APPLICATION-tagged reference to a named type:
            # e.g.  AS-REQ ::= [APPLICATION 10] KDC-REQ
            # Record as alias + placeholder TypeDef (fields resolved post-parse).
            if outer_app is not None:
                m_ref = re.match(r'^([A-Za-z][A-Za-z0-9_-]*)$', rest)
                if m_ref:
                    aliases[tname] = normalize_typ(m_ref.group(1))
                    typedefs[tname] = TypeDef(name=tname, outer_app=outer_app,
                                              fields=None)
            i += 1
            continue

        # Find opening brace (may be on next lines)
        if "{" not in rest:
            j = i + 1
            while j < len(lines) and "{" not in lines[j]:
                j += 1
            if j >= len(lines):
                i += 1
                continue
            i = j
            rest = lines[i]

        brace = rest.count("{") - rest.count("}")
        body  = []
        j = i + 1
        while j < len(lines) and brace > 0:
            body.append(lines[j])
            brace += lines[j].count("{") - lines[j].count("}")
            j += 1

        flds = []
        for bl in body:
            bl = bl.strip().rstrip(",")
            if not bl or bl.startswith("}"):
                continue
            opt = "OPTIONAL" in bl
            dflt = "DEFAULT" in bl

            # Context-tagged field:  name [n] [EXPLICIT|IMPLICIT] type ...
            mtag = re.match(
                r"^([A-Za-z][A-Za-z0-9_-]*)\s+\[(\d+)\]\s+(.*)$", bl)
            if mtag:
                fname = mtag.group(1)
                tnum  = int(mtag.group(2))
                tail  = mtag.group(3).strip()
                explicit = True
                if "IMPLICIT" in tail:
                    explicit = False
                    tail = tail.replace("IMPLICIT", "").strip()
                if "EXPLICIT" in tail:
                    explicit = True
                    tail = tail.replace("EXPLICIT", "").strip()
                flds.append(FieldDef(name=fname, tag_num=tnum,
                                     explicit=explicit,
                                     optional=opt, has_default=dflt,
                                     typ=head_typ(tail)))
                continue

            # Named primitive — extended regex includes new types
            mb = re.match(
                r"^([A-Za-z][A-Za-z0-9_-]*)\s+"
                r"(INTEGER|ENUMERATED|BOOLEAN"
                r"|OCTET\s+STRING|BIT\s+STRING|OBJECT\s+IDENTIFIER"
                r"|GeneralizedTime|GeneralString|UTCTime"
                r"|UTF8String|PrintableString|IA5String)\b",
                bl)
            if mb:
                flds.append(FieldDef(name=mb.group(1), tag_num=None,
                                     explicit=True,
                                     optional=opt, has_default=dflt,
                                     typ=normalize_typ(mb.group(2))))
                continue

            # Generic: name typename [modifiers...]
            mc = re.match(
                r"^([A-Za-z][A-Za-z0-9_-]*)\s+([A-Za-z][A-Za-z0-9_-]*)\b",
                bl)
            if mc:
                flds.append(FieldDef(name=mc.group(1), tag_num=None,
                                     explicit=True,
                                     optional=opt, has_default=dflt,
                                     typ=head_typ(mc.group(2))))
                continue

        typedefs[tname] = TypeDef(
            name=tname, outer_app=outer_app, fields=flds,
            is_sequence_of=False, seqof_typ="",
            is_choice=is_choice, is_set=is_set)
        i = j

    # Post-parse: fill fields for APPLICATION-tagged type references.
    # fields=None is the sentinel written above for e.g. AS-REQ ::= [APPLICATION 10] KDC-REQ.
    for td in typedefs.values():
        if td.fields is None and td.name in aliases:
            src_td = typedefs.get(aliases[td.name])
            if src_td is not None and src_td.fields is not None:
                td.fields        = list(src_td.fields)
                td.is_sequence_of = src_td.is_sequence_of
                td.seqof_typ     = src_td.seqof_typ
                td.is_choice     = src_td.is_choice
                td.is_set        = src_td.is_set

    return mod, typedefs, aliases


def resolve_alias(aliases: Dict[str, str], t: str) -> str:
    t = normalize_typ(t)
    seen: Set[str] = set()
    while t in aliases and t not in seen:
        seen.add(t)
        t = normalize_typ(aliases[t])
    return t


def resolve_leaf_base(typedefs: Dict[str, TypeDef],
                      aliases: Dict[str, str], t: str) -> str:
    """Resolve aliases and simple named primitive types down to a base leaf."""
    t = normalize_typ(strip_field_mods(t))
    seen: Set[str] = set()
    while t not in seen:
        seen.add(t)
        if t in aliases:
            t = normalize_typ(aliases[t])
            continue
        td = typedefs.get(t)
        if not td:
            break
        if td.is_sequence_of or td.is_choice or td.fields:
            break
    return t


# ---------------------------------------------------------------------------
# Profile selection and auto-build
# ---------------------------------------------------------------------------

def select_profiles(data: dict) -> Dict[str, dict]:
    """Return selected profiles dict from JSON.  select: '*'/'all'/name/[names]."""
    if "profiles" not in data:
        return {}
    select = data.get("select", "*")
    profs  = data["profiles"]
    if isinstance(select, list):
        if any(s in ("*", "all") for s in select):
            return profs
        sel_list = select
    else:
        if select in ("*", "all"):
            return profs
        sel_list = [select]
    out = {}
    for n in sel_list:
        if n not in profs:
            raise KeyError(f"Profile '{n}' not found in profiles JSON")
        out[n] = profs[n]
    return out


def leaf_kind_for(aliases: Dict[str, str], leaf: str) -> str:
    leaf = resolve_alias(aliases, strip_field_mods(leaf))
    if leaf in ("INTEGER", "ENUMERATED", "BOOLEAN"):  return "int32"
    if leaf == "OCTETSTRING":                          return "slice"
    if leaf in ("UTF8STRING", "PRINTABLESTRING", "IA5STRING"): return "slice"
    if leaf == "OID":                                  return "slice"
    if leaf == "GENERALIZEDTIME":                      return "gentime_slice"
    if leaf == "UTCTIME":                              return "gentime_slice"
    if leaf == "GENERALSTRING":                        return "kstr_slice"
    if leaf == "BITSTRING":                            return "bitstr_slice"
    return "tlv_slice"


def referenced_types_of_field(aliases, f: FieldDef) -> Optional[str]:
    t = resolve_alias(aliases, strip_field_mods(f.typ))
    if t in PRIMS:
        return None
    m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*)", t)
    return m.group(1) if m else None


def closure_from_roots(typedefs, aliases, roots: List[str]) -> List[str]:
    q = list(roots)
    seen: Set[str] = set()
    out = []
    while q:
        t = q.pop(0)
        if t in seen:
            continue
        seen.add(t)
        if t not in typedefs:
            continue
        out.append(t)
        td = typedefs[t]
        if td.is_sequence_of:
            rt = resolve_alias(aliases, td.seqof_typ)
            if rt not in PRIMS:
                q.append(rt)
            continue
        for f in td.fields or []:
            rt = referenced_types_of_field(aliases, f)
            if rt:
                q.append(rt)
    return out


def auto_fields_for_type(typedefs, aliases, tname, policy, expand, prefix=""):
    td = typedefs[tname]
    fields = []
    if td.is_sequence_of:
        return [{"path": prefix.rstrip("."), "kind": "tlv_slice"}] if prefix else []
    for f in td.fields or []:
        path = (prefix + f.name) if not prefix else (prefix + "." + f.name)
        t = resolve_alias(aliases, f.typ)
        if t in PRIMS:
            fields.append({"path": path, "kind": leaf_kind_for(aliases, t)})
        elif t in expand and t in typedefs:
            fields.extend(auto_fields_for_type(
                typedefs, aliases, t, policy, expand, prefix=path))
        else:
            fields.append({"path": path,
                            "kind": policy.get("constructed", "tlv_slice")})
    return fields


def build_auto_profiles(auto: dict, typedefs, aliases) -> Dict[str, dict]:
    roots = auto.get("roots", [])
    if not roots:
        raise SystemExit("auto.roots is required")
    emit = auto.get("emit",
                    {"per_type_module": True, "encode": True, "decode": True})
    fp   = auto.get("field_policy",
                    {"constructed": "tlv_slice", "leafs": "auto", "expand": []})
    expand = set(fp.get("expand", []))
    out = {}
    for t in closure_from_roots(typedefs, aliases, roots):
        fields = auto_fields_for_type(typedefs, aliases, t, fp, expand)
        out[t] = {
            "root":   t, "outer": "auto",
            "decode": bool(emit.get("decode", True)),
            "encode": bool(emit.get("encode", True)),
            "fields": fields,
        }
    return out


# ---------------------------------------------------------------------------
# Chain resolution
# ---------------------------------------------------------------------------

def segs(path: str) -> List[str]:
    return [s for s in path.split(".") if s]


def find_field(td: TypeDef, name: str) -> Tuple[int, FieldDef]:
    for i, f in enumerate(td.fields or []):
        if f.name == name:
            return i, f
    raise KeyError(f"Field '{name}' not found in type '{td.name}'")


def resolve_chain(typedefs, aliases, root: str, path: str):
    cur   = root
    chain: List[FieldDef] = []
    ords:  List[int]      = []
    for s in segs(path):
        td = typedefs.get(cur)
        if not td or td.is_sequence_of:
            raise KeyError(f"Type '{cur}' not found or is SEQUENCE OF")
        idx, f = find_field(td, s)
        ords.append(idx)
        chain.append(f)
        cur = resolve_alias(aliases, strip_field_mods(f.typ))
    return chain, ords, cur      # cur is the leaf type name


def leaf_utag_sym(typedefs: Dict[str, TypeDef],
                  aliases: Dict[str, str], leaf: str) -> str:
    leaf = resolve_leaf_base(typedefs, aliases, leaf)
    if leaf in ("INTEGER", "ENUMERATED"): return "UT.INT"
    if leaf == "BOOLEAN":                 return "UT.BOL"
    if leaf == "OID":                     return "UT.OID"
    if leaf == "OCTETSTRING":             return "UT.OCT"
    if leaf == "UTF8STRING":              return "UT.U8S"
    if leaf == "PRINTABLESTRING":         return "UT.PS"
    if leaf == "IA5STRING":               return "UT.IA5"
    if leaf == "BITSTRING":               return "UT.BIT"
    if leaf == "GENERALIZEDTIME":         return "UT.GTM"
    if leaf == "UTCTIME":                 return "UT.UTC"
    if leaf == "GENERALSTRING":           return "UT.GST"
    return "UT.OCT"


def ctx_tag_lit(tag_num: int, constructed: bool) -> str:
    base = 0xA0 if constructed else 0x80
    return hx(base + int(tag_num))


def field_tag_syms(typedefs: Dict[str, TypeDef],
                   aliases: Dict[str, str], f: FieldDef) -> List[str]:
    """Return the acceptable tag symbols/literals for a field head."""
    if f.tag_num is not None:
        base = resolve_leaf_base(typedefs, aliases, f.typ)
        constructed = f.explicit or base not in PRIMS
        return [ctx_tag_lit(f.tag_num, constructed)]

    base = resolve_leaf_base(typedefs, aliases, f.typ)
    if base in PRIMS:
        return [leaf_utag_sym(typedefs, aliases, base)]

    td = typedefs.get(base)
    if not td:
        return []   # ANY / unknown type: wildcard, accept any tag
    if td.is_choice:
        tags: List[str] = []
        for sf in td.fields or []:
            for tag in field_tag_syms(typedefs, aliases, sf):
                if tag not in tags:
                    tags.append(tag)
        return tags or ["UT.OCT"]
    if td.is_set:
        return ["UT.SET"]
    return ["UT.SEQ"]


# ---------------------------------------------------------------------------
# Code generation helpers
# ---------------------------------------------------------------------------

def emit_intsz(A):
    """I3SZ: compute TLV byte count for a 32-bit non-negative DER INTEGER.

    Stack frame (-2 through -12 relative to R5, all decimal offsets):
      -2.(R5)   leading zero byte count
      -4.(R5)   significant byte count (value bytes to encode)
      -6.(R5)   byte3 (MSB: bits 31-24, from hi word high byte)
      -8.(R5)   byte2 (bits 23-16)
     -10.(R5)   byte1 (bits 15-8)    <-- was -10(R5) octal = -8 decimal BUG
     -12.(R5)   byte0 (LSB: bits 7-0)
    """
    A("; ---- Local helper: I3SZ (size of INT32 DER INTEGER TLV, non-negative) ----")
    A("I3SZ:   MOV     R5, -(SP)")
    A("        MOV     SP, R5")
    A("        SUB     #12., SP")
    A("        MOV     R0, R2")
    A("        SWAB    R2")
    A(f"        MOVB    R2, {doff(-6)}(R5)")
    A(f"        MOVB    R0, {doff(-8)}(R5)")
    A("        MOV     R1, R2")
    A("        SWAB    R2")
    A(f"        MOVB    R2, {doff(-10)}(R5)")
    A(f"        MOVB    R1, {doff(-12)}(R5)")
    A(f"        CLR     {doff(-2)}(R5)")
    A(f"        MOVB    {doff(-6)}(R5), R2")
    A("        BNE     20$")
    A(f"        INC     {doff(-2)}(R5)")
    A(f"        MOVB    {doff(-8)}(R5), R2")
    A("        BNE     20$")
    A(f"        INC     {doff(-2)}(R5)")
    A(f"        MOVB    {doff(-10)}(R5), R2")   # FIX: -10. not -10 (octal -10 = decimal -8)
    A("        BNE     20$")
    A(f"        MOV     #3., {doff(-2)}(R5)")
    A("20$:    MOV     #4., R2")
    A(f"        SUB     {doff(-2)}(R5), R2")
    A(f"        MOV     R2, {doff(-4)}(R5)")
    A("        MOV     R5, R3")
    A(f"        ADD     #{doff(-6)}, R3")        # address of byte3 slot
    A(f"        ADD     {doff(-2)}(R5), R3")     # skip leading zeros
    A("        MOVB    (R3), R3")
    A("        BIT     #^X0080, R3")             # high bit set -> need 0x00 prefix
    A("        BEQ     30$")
    A(f"        INC     {doff(-4)}(R5)")
    A(f"30$:    MOV     {doff(-4)}(R5), R0")
    A("        JSR     PC, DERSZL")
    A("        BCS     90$")
    A("        ADD     #1., R0")                 # +1 for tag byte
    A(f"        ADD     {doff(-4)}(R5), R0")
    A("        CLC")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("90$:    SEC")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("")


def emit_decode_field(A, idx: int, root: str, ords: List[int],
                      chain: List[FieldDef], kind: str,
                      typedefs: Dict[str, TypeDef],
                      aliases: Dict[str, str], leaf: str,
                      la: LabelAlloc):
    """Emit decoder for one profiled field.

    MACRO-11 convention throughout: CLC = success, SEC = failure.
    Forward error paths all use JMP 90$ (absolute) to stay within branch range.

    Uses LabelAlloc for all local labels so every n$ number stays <= 65535.
    (Structured labels like 1204100$ overflow the 16-bit limit and cause T/A
    assembly errors in MACRO-11 V05.05.)
    """
    # Pre-allocate the field-level "done / optional-skip exit" label.
    # This is a forward reference used throughout the field's skip and locate
    # blocks, so it must be assigned before any code is emitted.
    L_done = la.next()

    A(f"        ; F{idx:02d} decode")
    A(f"        MOV     {doff(-6)}(R5), R0")
    A(f"        MOV     {doff(-4)}(R5), R1")
    cur = root
    for d, f in enumerate(chain):
        td = typedefs.get(cur)
        if not td or td.is_choice or td.is_sequence_of:
            A("        JMP     90$")
            break

        for pidx in range(ords[d]):
            pf = td.fields[pidx]
            ptags = field_tag_syms(typedefs, aliases, pf)
            L_top      = la.next()
            L_gok      = la.next()
            L_tmatch   = [la.next() for _ in ptags]
            L_skip_end = la.next()
            A(f"        ; skip prior field {pf.name}")
            A(f"{L_top}$: CMP     R0, R1")
            if pf.optional or pf.has_default:
                A(f"        BHIS    {L_skip_end}$")
            else:
                # BHIS 90$ may be out of conditional-branch range; use trampoline
                L_bhis_cont = la.next()
                A(f"        BLO     {L_bhis_cont}$")
                A("        JMP     90$")
                A(f"{L_bhis_cont}$:")
            A("        MOV     R0, -(SP)")
            A("        JSR     PC, DERGTL")
            A(f"        BCC     {L_gok}$")
            if pf.optional or pf.has_default:
                A("        TST     (SP)+")
                A(f"        BR      {L_skip_end}$")
            A("        JMP     90$")
            A(f"{L_gok}$:")
            if ptags:
                for n, tag in enumerate(ptags):
                    A(f"        CMPB    R2, #{tag}")
                    A(f"        BEQ     {L_tmatch[n]}$")
                A("        MOV     (SP)+, R0")
                if pf.optional or pf.has_default:
                    A(f"        BR      {L_skip_end}$")
                A("        JMP     90$")
                for n, _ in enumerate(ptags):
                    A(f"{L_tmatch[n]}$: TST     (SP)+")
            else:
                # ANY type: any tag accepted, DERGTL already advanced R0
                A("        TST     (SP)+")
            A(f"{L_skip_end}$:")

        ftags = field_tag_syms(typedefs, aliases, f)
        L_floc   = la.next()
        L_fgok   = la.next()
        L_fmatch = [la.next() for _ in ftags]
        A(f"        ; locate field {f.name}")
        A(f"{L_floc}$: CMP     R0, R1")
        if f.optional or f.has_default:
            A(f"        BHIS    {L_done}$")
        else:
            # BHIS 90$ may be out of conditional-branch range; use trampoline
            L_bhis_cont = la.next()
            A(f"        BLO     {L_bhis_cont}$")
            A("        JMP     90$")
            A(f"{L_bhis_cont}$:")
        A("        MOV     R0, -(SP)")
        A("        JSR     PC, DERGTL")
        A(f"        BCC     {L_fgok}$")
        if f.optional or f.has_default:
            A("        TST     (SP)+")
            A(f"        BR      {L_done}$")
        A("        JMP     90$")
        A(f"{L_fgok}$:")
        if ftags:
            for n, tag in enumerate(ftags):
                A(f"        CMPB    R2, #{tag}")
                A(f"        BEQ     {L_fmatch[n]}$")
            A("        MOV     (SP)+, R0")
            if f.optional or f.has_default:
                A(f"        BR      {L_done}$")
            A("        JMP     90$")

            if d < len(chain) - 1:
                for n, _ in enumerate(ftags):
                    A(f"{L_fmatch[n]}$: TST     (SP)+")
                L_entered = la.next()
                A("        JSR     PC, DERENT")
                A(f"        BCC     {L_entered}$")
                A("        JMP     90$")
                A(f"{L_entered}$:")
                cur = resolve_alias(aliases, strip_field_mods(f.typ))
                # If this field has an EXPLICIT context tag wrapping a plain
                # SEQUENCE, a second descent is required: after DERENT enters
                # the EXPLICIT wrapper, R0 points to the inner SEQUENCE TLV
                # header and must be entered before scanning for child fields.
                # Plain SEQUENCE fields (no EXPLICIT tag) do NOT need this;
                # their DERENT already lands inside the SEQUENCE content.
                inner_td = typedefs.get(cur)
                if (f.tag_num is not None and f.explicit and
                        inner_td and inner_td.fields and
                        not inner_td.is_choice and
                        not inner_td.is_sequence_of and
                        inner_td.outer_app is None):
                    sq_tag = "UT.SET" if inner_td.is_set else "UT.SEQ"
                    Lsq1 = la.next(); Lsq2 = la.next(); Lsq3 = la.next()
                    A("        MOV     R0, -(SP)")
                    A("        JSR     PC, DERGTL")
                    A(f"        BCC     {Lsq1}$")
                    A("        TST     (SP)+")
                    A("        JMP     90$")
                    A(f"{Lsq1}$:")
                    A(f"        CMPB    R2, #{sq_tag}")
                    A(f"        BEQ     {Lsq2}$")
                    A("        MOV     (SP)+, R0")
                    A("        JMP     90$")
                    A(f"{Lsq2}$: TST     (SP)+")
                    A("        JSR     PC, DERENT")
                    A(f"        BCC     {Lsq3}$")
                    A("        JMP     90$")
                    A(f"{Lsq3}$:")
                continue
            for n, _ in enumerate(ftags):
                A(f"{L_fmatch[n]}$:")
        else:
            # ANY type: any tag accepted - DERGTL already advanced R0.
            # Saved pre-DERGTL R0 stays on stack for tlv_slice/other capture.
            if d < len(chain) - 1:
                L_entered = la.next()
                A("        TST     (SP)+")
                A("        JSR     PC, DERENT")
                A(f"        BCC     {L_entered}$")
                A("        JMP     90$")
                A(f"{L_entered}$:")
                cur = resolve_alias(aliases, strip_field_mods(f.typ))
                continue
            # Leaf ANY: saved R0 stays on stack; fall through to field capture
        break

    finalf = chain[-1]
    final_exp = finalf.tag_num is not None and finalf.explicit

    if kind == "tlv_slice":
        L_tlvok = la.next()
        A("        MOV     (SP)+, R0")
        A("        JSR     PC, DERTLV")
        A(f"        BCC     {L_tlvok}$")
        A("        JMP     90$")
        A(f"{L_tlvok}$:")
        A(f"        MOV     {doff(-2)}(R5), R2")
        A(f"        MOV     R4, F{idx:02d}.P(R2)")
        A(f"        MOV     R3, F{idx:02d}.L(R2)")
        A(f"{L_done}$:")
        A("")
        return

    leaf_base = resolve_leaf_base(typedefs, aliases, leaf)
    if final_exp:
        L_expok = la.next()
        A("        TST     (SP)+")
        A("        JSR     PC, DERENT")
        A(f"        BCC     {L_expok}$")
        A("        JMP     90$")
        A(f"{L_expok}$:")
    if kind == "bitstr_slice":
        L_store = la.next()
        if not final_exp:
            A("        MOV     (SP)+, R0")
        A("        JSR     PC, DERGBS")
        A(f"        BCC     {L_store}$")
        A("        JMP     90$")
        A(f"{L_store}$:")
        A(f"        MOV     {doff(-2)}(R5), R2")
        A(f"        MOV     R4, F{idx:02d}.P(R2)")
        A(f"        MOV     R3, F{idx:02d}.L(R2)")
    elif kind == "gentime_slice":
        L_store = la.next()
        if not final_exp:
            A("        MOV     (SP)+, R0")
        A("        JSR     PC, DERGTM")
        A(f"        BCC     {L_store}$")
        A("        JMP     90$")
        A(f"{L_store}$:")
        A(f"        MOV     {doff(-2)}(R5), R2")
        A(f"        MOV     R4, F{idx:02d}.P(R2)")
        A(f"        MOV     R3, F{idx:02d}.L(R2)")
    elif kind == "slice" and leaf_base == "OID":
        L_store = la.next()
        if not final_exp:
            A("        MOV     (SP)+, R0")
        A("        JSR     PC, DERGOI")
        A(f"        BCC     {L_store}$")
        A("        JMP     90$")
        A(f"{L_store}$:")
        A(f"        MOV     {doff(-2)}(R5), R2")
        A(f"        MOV     R4, F{idx:02d}.P(R2)")
        A(f"        MOV     R3, F{idx:02d}.L(R2)")
    elif kind == "slice" and leaf_base in ("INTEGER", "ENUMERATED"):
        L_store = la.next()
        if not final_exp:
            A("        MOV     (SP)+, R0")
        A("        JSR     PC, DERGIN")
        A(f"        BCC     {L_store}$")
        A("        JMP     90$")
        A(f"{L_store}$:")
        A(f"        MOV     {doff(-2)}(R5), R2")
        A(f"        MOV     R4, F{idx:02d}.P(R2)")
        A(f"        MOV     R3, F{idx:02d}.L(R2)")
    else:
        ut = leaf_utag_sym(typedefs, aliases, leaf)
        if final_exp:
            # Inside EXPLICIT container (entered by DERENT above):
            # parse inner value with DERGTL and verify its tag.
            L_gtlok = la.next()
            L_tagok = la.next()
            A("        JSR     PC, DERGTL")
            A(f"        BCC     {L_gtlok}$")
            A("        JMP     90$")
            A(f"{L_gtlok}$:")
            A(f"        CMPB    R2, #{ut}")
            A(f"        BEQ     {L_tagok}$")
            A("        JMP     90$")
            A(f"{L_tagok}$:")
        else:
            # Locate DERGTL already advanced R0 and left R4/R3 pointing at the
            # value bytes — no second DERGTL needed; just discard saved R0.
            A("        TST     (SP)+")
        if kind == "int32":
            L_store = la.next()
            A("        JSR     PC, DERI32")
            A(f"        BCC     {L_store}$")
            A("        JMP     90$")
            A(f"{L_store}$:")
            A(f"        MOV     {doff(-2)}(R5), R2")
            A(f"        MOV     R0, F{idx:02d}.H(R2)")
            A(f"        MOV     R1, F{idx:02d}.W(R2)")
        else:
            A(f"        MOV     {doff(-2)}(R5), R2")
            A(f"        MOV     R4, F{idx:02d}.P(R2)")
            A(f"        MOV     R3, F{idx:02d}.L(R2)")
    A(f"{L_done}$:")
    A("")


def emit_field_size_fn(A, idx: int, kind: str, chain: List[FieldDef]):
    """Emit F{idx:02d}SZ: compute DER TLV byte count for one profiled field.

    Optimized (frameless) for the common single-explicit-wrapper case:
      - tlv_slice / kstr_slice: F.L already = full inner TLV length;
        one JMP DERSZT tail-call computes CTX wrapper total size.
      - gentime_slice / slice: F.L = raw content length; two DERSZTs
        (inner primitive TLV, then CTX wrapper).
      - int32: frameless; I3SZ then JMP DERSZT.
    Falls back to frame-based code for multi-wrapper or non-explicit chains.

    NOTE: kstr_slice uses the same view convention as tlv_slice: F.P/F.L
    point to the complete inner TLV (including primitive tag+len bytes), NOT
    to raw content bytes.  One DERSZT wraps it in the CTX tag.
    NOTE: slice (OCTET STRING, IA5String, OID, …) stores raw content bytes,
    NOT a pre-encoded TLV — the encoder adds the primitive tag+len via DEROCT,
    so two DERSZT calls are required in FxxSZ (same as gentime_slice).
    """
    wrappers  = [f for f in chain if f.tag_num is not None]
    is_simple = len(wrappers) == 1 and wrappers[0].explicit

    A(f"; ---- Field size: F{idx:02d}SZ ----")
    A(f"F{idx:02d}SZ:")

    if is_simple:
        # ------------------------------------------------------------------
        # Frameless optimized path -- R2 = viewptr throughout
        # ------------------------------------------------------------------
        if kind == "int32":
            A(f"        MOV     F{idx:02d}.H(R2), R0")
            A(f"        MOV     F{idx:02d}.W(R2), R1")
            A("        JSR     PC, I3SZ")
            A("        BCS     90$")
            A("        MOV     R0, R1")
            A("        JMP     DERSZT")
            A("90$:    SEC")
            A("        RTS     PC")
        elif kind in ("gentime_slice", "slice"):
            # F.L = raw content length; two DERSZT levels:
            #   content_len -> primitive TLV size -> CTX wrapper size
            A(f"        MOV     F{idx:02d}.L(R2), R1")
            A("        BEQ     80$")
            A("        JSR     PC, DERSZT          ; nested: primitive TLV size")
            A("        BCS     90$")
            A("        MOV     R0, R1")
            A("        JMP     DERSZT              ; then CTX wrapper size")
            A("80$:    CLR     R0")
            A("        CLC")
            A("        RTS     PC")
            A("90$:    SEC")
            A("        RTS     PC")
        else:  # tlv_slice, kstr_slice: F.L = full inner TLV length
            A(f"        MOV     F{idx:02d}.L(R2), R1")
            A("        BEQ     80$")
            A("        JMP     DERSZT")
            A("80$:    CLR     R0")
            A("        CLC")
            A("        RTS     PC")
    else:
        # ------------------------------------------------------------------
        # Legacy frame-based path for multi-wrapper or non-explicit chains
        # ------------------------------------------------------------------
        A("        MOV     R5, -(SP)")
        A("        MOV     SP, R5")
        A("        SUB     #4., SP")
        A(f"        MOV     R2, {doff(-2)}(R5)")
        if kind == "int32":
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.H(R3), R0")
            A(f"        MOV     F{idx:02d}.W(R3), R1")
            A("        JSR     PC, I3SZ")
            A("        BCS     90$")
        elif kind in ("tlv_slice", "kstr_slice"):
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.L(R3), R0")
            A("        BEQ     80$")
        else:  # gentime_slice, plain slice
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.L(R3), R1")
            A("        BEQ     80$")
            A("        JSR     PC, DERSZT")
            A("        BCS     90$")
        # Add EXPLICIT context tag wrapper sizes (outermost last = outermost first in DER)
        for f in reversed([x for x in chain if x.tag_num is not None]):
            if not f.explicit:
                A("        BR      90$")
                break
            A("        MOV     R0, R1")
            A("        JSR     PC, DERSZT")
            A("        BCS     90$")
        A("        MOV     R5, SP")
        A("        MOV     (SP)+, R5")
        A("        RTS     PC")
        A("80$:    CLR     R0")
        A("        CLC")
        A("        MOV     R5, SP")
        A("        MOV     (SP)+, R5")
        A("        RTS     PC")
        A("90$:    SEC")
        A("        MOV     R5, SP")
        A("        MOV     (SP)+, R5")
        A("        RTS     PC")
    A("")


def emit_field_emit_fn(A, idx: int, kind: str, chain: List[FieldDef],
                       typedefs: Dict[str, TypeDef],
                       aliases: Dict[str, str], leaf: str):
    """Emit F{idx:02d}EN: write DER encoding of one profiled field to output buffer.

    Optimized (frameless) for tlv_slice / kstr_slice with a single explicit
    CTX wrapper:
      - R2 (viewptr) saved/restored with push/pop rather than a full frame.
      - The pre-compute DERSZT for the CTX wrapper size is eliminated; DERHDR
        takes F.L directly as vlen (F.L already = inner TLV length, so the
        CTX value-length equals F.L -- no intermediate size computation needed).
      - Tail-call JMP DERCPY replaces JSR/RTS.
      - On error the saved R2 is discarded with TST (SP)+.

    Legacy frame-based path used for: int32, gentime_slice, plain slice,
    multi-wrapper chains, and non-explicit wrappers.

    Stack frame layout (legacy path, all offsets decimal via doff()):
      -2.(R5)  view struct pointer (R2 on entry)
      -4.(R5)  innermost content TLV size
      -6.(R5)  size for wrapper[wcount-1] (next outer)
      ...      one word per EXPLICIT tag wrapper
    """
    wrappers   = [f for f in chain if f.tag_num is not None]
    wcount     = len(wrappers)
    is_simple  = wcount == 1 and wrappers[0].explicit

    A(f"; ---- Field emit: F{idx:02d}EN ----")
    A(f"F{idx:02d}EN:")

    if is_simple and kind in ("tlv_slice", "kstr_slice"):
        # ------------------------------------------------------------------
        # Optimized frameless path for one-wrapper tlv_slice / kstr_slice.
        # R2 = viewptr on entry; R0 = outptr; R1 = outend.
        # DERHDR: IN R0=outptr R1=outend R2=tag R3=vlen; R1 unchanged on out.
        # DERCPY: IN R0=outptr R1=outend R3=src R4=len; tail-called.
        # ------------------------------------------------------------------
        tag_num = wrappers[0].tag_num
        A(f"        MOV     F{idx:02d}.L(R2), R3")   # R3 = vlen = inner TLV len; sets Z
        A("        BEQ     80$")
        A("        MOV     R2, -(SP)")                # save viewptr (R2 needed for DERHDR tag)
        A(f"        MOV     #CTX{tag_num:02d}, R2")
        A("        JSR     PC, DERHDR")               # write CTX tag+len; R1 unchanged
        A("        BCS     90$")
        A("        MOV     (SP)+, R2")                # restore viewptr
        A(f"        MOV     F{idx:02d}.P(R2), R3")
        A(f"        MOV     F{idx:02d}.L(R2), R4")
        A("        JMP     DERCPY")                   # tail call; R1 (outend) unchanged
        A("80$:    CLC")
        A("        RTS     PC")
        A("90$:    TST     (SP)+")                    # discard saved viewptr on error
        A("        SEC")
        A("        RTS     PC")
    else:
        # ------------------------------------------------------------------
        # Legacy frame-based path.
        # ------------------------------------------------------------------
        outptr_off = -(6 + 2 * wcount)   # R0 (outptr) save slot
        outend_off = -(8 + 2 * wcount)   # R1 (outend) save slot
        loc_bytes  = 2 * (2 + 1 + wcount) + 4   # +4 for outptr/outend slots
        A("        MOV     R5, -(SP)")
        A("        MOV     SP, R5")
        A(f"        SUB     #{loc_bytes}., SP")
        A(f"        MOV     R2, {doff(-2)}(R5)")
        A(f"        MOV     R0, {doff(outptr_off)}(R5)")   # save outptr
        A(f"        MOV     R1, {doff(outend_off)}(R5)")   # save outend
        if kind == "int32":
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.H(R3), R0")
            A(f"        MOV     F{idx:02d}.W(R3), R1")
            A("        JSR     PC, I3SZ")
            A("        BCS     90$")
            A(f"        MOV     R0, {doff(-4)}(R5)")
        elif kind in ("tlv_slice", "kstr_slice"):
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.L(R3), R0")
            A("        BEQ     80$")
            A(f"        MOV     R0, {doff(-4)}(R5)")
        else:  # gentime_slice, plain slice
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.L(R3), R1")
            A("        BEQ     80$")
            A("        JSR     PC, DERSZT")
            A("        BCS     90$")
            A(f"        MOV     R0, {doff(-4)}(R5)")
        # Pre-compute wrapper sizes innermost -> outermost
        cur_off = -4
        for _ in range(wcount):
            nxt = cur_off - 2
            A(f"        MOV     {doff(cur_off)}(R5), R1")
            A("        JSR     PC, DERSZT")
            A("        BCS     90$")
            A(f"        MOV     R0, {doff(nxt)}(R5)")
            cur_off = nxt
        # Restore outptr/outend before emitting (pre-compute clobbered R0/R1)
        A(f"        MOV     {doff(outptr_off)}(R5), R0")
        A(f"        MOV     {doff(outend_off)}(R5), R1")
        # Emit EXPLICIT tag headers outermost first
        for level, f in enumerate(wrappers):
            inner_off = -(4 + 2 * (wcount - level - 1)) if level < wcount - 1 else -4
            A(f"        MOV     #CTX{f.tag_num:02d}, R2")
            A(f"        MOV     {doff(inner_off)}(R5), R3")
            A("        JSR     PC, DERHDR")
            A("        BCS     90$")
        # Emit field value
        if kind == "int32":
            A("        MOV     #UT.INT, R2")
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.H(R3), R3")
            A(f"        MOV     {doff(-2)}(R5), R4")
            A(f"        MOV     F{idx:02d}.W(R4), R4")
            A("        JSR     PC, DERI3E")
            A("        BCS     90$")
        elif kind in ("tlv_slice", "kstr_slice"):
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.P(R3), R3")
            A(f"        MOV     {doff(-2)}(R5), R4")
            A(f"        MOV     F{idx:02d}.L(R4), R4")
            A("        JSR     PC, DERCPY")
            A("        BCS     90$")
        else:  # gentime_slice, plain slice
            ut = leaf_utag_sym(typedefs, aliases, leaf)
            A(f"        MOV     #{ut}, R2")
            A(f"        MOV     {doff(-2)}(R5), R3")
            A(f"        MOV     F{idx:02d}.P(R3), R3")
            A(f"        MOV     {doff(-2)}(R5), R4")
            A(f"        MOV     F{idx:02d}.L(R4), R4")
            A("        JSR     PC, DEROCT")
            A("        BCS     90$")
        A(f"        MOV     {doff(outend_off)}(R5), R1")
        A("        MOV     R5, SP")
        A("        MOV     (SP)+, R5")
        A("        RTS     PC")
        A("80$:")
        A(f"        MOV     {doff(outptr_off)}(R5), R0")
        A(f"        MOV     {doff(outend_off)}(R5), R1")
        A("        CLC")
        A("        MOV     R5, SP")
        A("        MOV     (SP)+, R5")
        A("        RTS     PC")
        A("90$:    SEC")
        A("        MOV     R5, SP")
        A("        MOV     (SP)+, R5")
        A("        RTS     PC")
    A("")


def collect_profile_mac_body_lines(profile_name: str, b4: str,
                                   sym_de: str, sym_sz: str, sym_en: str,
                                   do_dec: bool, do_enc: bool,
                                   vw_siz: int, sorted_fields, offs) -> List[str]:
    """Return .mac macro-body lines for one profile using unique 6-char symbols.

    Uses ='B' (MACRO-11 parameter-substituted assignment) so the generated
    symbols are block-local when the wrapping macro is called with no args,
    or global when called with B=<=> (i.e. XXXDF$ ,<=>).
    """
    L: List[str] = []
    A = L.append
    A(f"; ---- Profile: {profile_name} ----")
    if do_dec:
        A(f";     Decode entry: {sym_de}")
    if do_enc:
        A(f";     Size entry  : {sym_sz}")
        A(f";     Encode entry: {sym_en}")
    A(f"{b4}V0 ='B' {vw_siz}.    ; VW.SIZ")
    for spos, (idx, path, kind, chain, ords, leaf) in enumerate(sorted_fields):
        k, o = offs[idx]
        if k == "slice":
            A(f"{prof_sym(b4, 'P', spos)} ='B' {o}.    ; {path} ptr")
            A(f"{prof_sym(b4, 'L', spos)} ='B' {o + 2}.    ; {path} len")
        else:
            A(f"{prof_sym(b4, 'H', spos)} ='B' {o}.    ; {path} hi")
            A(f"{prof_sym(b4, 'W', spos)} ='B' {o + 2}.    ; {path} lo")
    A("")
    return L


def build_encode_tree(root: str, compiled_sorted,
                      aliases: Dict[str, str]) -> EncNode:
    """Build an ASN.1 field tree for correct grouped encoder emission."""
    top = EncNode(typ=root)
    for idx, _path, kind, chain, ords, leaf in compiled_sorted:
        cur = top
        for d, f in enumerate(chain):
            typ = resolve_alias(aliases, strip_field_mods(f.typ))
            nxt = None
            for c in cur.children:
                if c.ord == ords[d] and c.fld and c.fld.name == f.name:
                    nxt = c
                    break
            if nxt is None:
                nxt = EncNode(fld=f, typ=typ, ord=ords[d])
                cur.children.append(nxt)
                cur.children.sort(key=lambda n: n.ord)
            cur = nxt
        cur.leaf_idx = idx
        cur.leaf_kind = kind
        cur.leaf_leaf = leaf
    return top


def assign_group_ids(node: EncNode, start: int = 0) -> int:
    """Assign stable ids to non-root constructed encoder group nodes."""
    for child in node.children:
        if child.children:
            child.gid = start
            start += 1
            start = assign_group_ids(child, start)
    return start


def encode_leaf_chains(enc_tree: EncNode) -> Dict[int, List[FieldDef]]:
    """Return the per-leaf field chain to use for encoder field functions.

    Decoder paths retain the full chain.  Encoder leaves under an expanded
    constructed parent must only emit their own field tag; the parent wrapper
    is emitted once by a generated group function.
    """
    out: Dict[int, List[FieldDef]] = {}

    def walk(n: EncNode):
        if n.leaf_idx is not None:
            out[n.leaf_idx] = [n.fld] if n.fld else []
        for c in n.children:
            walk(c)

    walk(enc_tree)
    return out


def node_tag_and_content(typedefs: Dict[str, TypeDef], node: EncNode) -> str:
    td = typedefs.get(node.typ)
    if td and td.is_set:
        return "UT.SET"
    return "UT.SEQ"


def node_app_tag(typedefs: Dict[str, TypeDef], node: EncNode) -> Optional[int]:
    td = typedefs.get(node.typ)
    if td and td.outer_app is not None:
        return app_tag(td.outer_app)
    return None


def emit_group_size_fn(A, node: EncNode, typedefs: Dict[str, TypeDef]):
    """Emit GnnSZ for an expanded constructed field."""
    gid = node.gid
    A(f"; ---- Group size: G{gid:02d}SZ ----")
    A(f"G{gid:02d}SZ:")
    A("        MOV     R5, -(SP)")
    A("        MOV     SP, R5")
    A("        SUB     #4., SP")
    A(f"        MOV     R2, {doff(-2)}(R5)")
    A(f"        CLR     {doff(-4)}(R5)")
    for n, child in enumerate(node.children):
        A(f"        MOV     {doff(-2)}(R5), R2")
        if child.children:
            A(f"        JSR     PC, G{child.gid:02d}SZ")
        else:
            A(f"        JSR     PC, F{child.leaf_idx:02d}SZ")
        A(f"        BCC     {1000 + n}$")
        A("        JMP     90$")
        A(f"{1000 + n}$:")
        A(f"        ADD     R0, {doff(-4)}(R5)")
    A(f"        TST     {doff(-4)}(R5)")
    A("        BEQ     80$")
    A(f"        MOV     {doff(-4)}(R5), R1")
    A("        JSR     PC, DERSZT")
    A("        BCS     90$")
    app = node_app_tag(typedefs, node)
    if app is not None:
        A("        MOV     R0, R1")
        A("        JSR     PC, DERSZT")
        A("        BCS     90$")
    if node.fld and node.fld.tag_num is not None:
        if not node.fld.explicit:
            A("        BR      90$")
        else:
            A("        MOV     R0, R1")
            A("        JSR     PC, DERSZT")
            A("        BCS     90$")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("80$:    CLR     R0")
    A("        CLC")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("90$:    SEC")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("")


def emit_group_emit_fn(A, node: EncNode, typedefs: Dict[str, TypeDef]):
    """Emit GnnEN for an expanded constructed field."""
    gid = node.gid
    A(f"; ---- Group emit: G{gid:02d}EN ----")
    A(f"G{gid:02d}EN:")
    A("        MOV     R5, -(SP)")
    A("        MOV     SP, R5")
    A("        SUB     #12., SP")
    A(f"        MOV     R2, {doff(-2)}(R5)")
    A(f"        CLR     {doff(-4)}(R5)")
    A(f"        MOV     R0, {doff(-10)}(R5)")
    A(f"        MOV     R1, {doff(-12)}(R5)")
    for n, child in enumerate(node.children):
        A(f"        MOV     {doff(-2)}(R5), R2")
        if child.children:
            A(f"        JSR     PC, G{child.gid:02d}SZ")
        else:
            A(f"        JSR     PC, F{child.leaf_idx:02d}SZ")
        A(f"        BCC     {1000 + n}$")
        A("        JMP     90$")
        A(f"{1000 + n}$:")
        A(f"        ADD     R0, {doff(-4)}(R5)")
    A(f"        TST     {doff(-4)}(R5)")
    A("        BEQ     80$")
    A(f"        MOV     {doff(-4)}(R5), R1")
    A("        JSR     PC, DERSZT")
    A("        BCS     90$")
    A(f"        MOV     R0, {doff(-6)}(R5)")  # inner SEQUENCE/SET TLV size
    app = node_app_tag(typedefs, node)
    if app is not None:
        A("        MOV     R0, R1")
        A("        JSR     PC, DERSZT")
        A("        BCS     90$")
        A(f"        MOV     R0, {doff(-8)}(R5)")  # app TLV size
    else:
        A(f"        MOV     {doff(-6)}(R5), R0")
        A(f"        MOV     R0, {doff(-8)}(R5)")
    A(f"        MOV     {doff(-10)}(R5), R0")
    A(f"        MOV     {doff(-12)}(R5), R1")
    if node.fld and node.fld.tag_num is not None:
        if not node.fld.explicit:
            A("        JMP     90$")
        else:
            A(f"        MOV     #CTX{node.fld.tag_num:02d}, R2")
            A(f"        MOV     {doff(-8)}(R5), R3")
            A("        JSR     PC, DERHDR")
            A("        BCS     90$")
    if app is not None:
        A(f"        MOV     #{hx(app)}, R2")
        A(f"        MOV     {doff(-6)}(R5), R3")
        A("        JSR     PC, DERHDR")
        A("        BCS     90$")
    A(f"        MOV     #{node_tag_and_content(typedefs, node)}, R2")
    A(f"        MOV     {doff(-4)}(R5), R3")
    A("        JSR     PC, DERHDR")
    A("        BCS     90$")
    for n, child in enumerate(node.children):
        A(f"        MOV     {doff(-2)}(R5), R2")
        if child.children:
            A(f"        JSR     PC, G{child.gid:02d}EN")
        else:
            A(f"        JSR     PC, F{child.leaf_idx:02d}EN")
        A(f"        BCC     {2000 + n}$")
        A("        JMP     90$")
        A(f"{2000 + n}$:")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("80$:")
    A(f"        MOV     {doff(-10)}(R5), R0")
    A(f"        MOV     {doff(-12)}(R5), R1")
    A("        CLC")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("90$:    SEC")
    A("        MOV     R5, SP")
    A("        MOV     (SP)+, R5")
    A("        RTS     PC")
    A("")


def walk_group_nodes(node: EncNode) -> List[EncNode]:
    out: List[EncNode] = []
    for child in node.children:
        if child.children:
            out.append(child)
            out.extend(walk_group_nodes(child))
    return out


# ---------------------------------------------------------------------------
# Main module emitter
# ---------------------------------------------------------------------------

def emit_module(profile_name: str, prof: dict,
                module_name: str,
                typedefs: Dict[str, TypeDef], aliases: Dict[str, str],
                asn1_path: pathlib.Path, profile_path,
                out_dir: pathlib.Path, used: set):

    root = prof.get("root")
    if not root or root not in typedefs:
        raise SystemExit(
            f"Profile '{profile_name}': root '{root}' missing or not in ASN.1")

    # Optional module name validation
    prof_module = prof.get("module")
    if prof_module and prof_module != module_name:
        print(f"WARNING: profile '{profile_name}': module='{prof_module}' "
              f"does not match ASN.1 module '{module_name}'", file=sys.stderr)

    root_td = typedefs[root]
    outer   = prof.get("outer", "auto")
    do_dec  = bool(prof.get("decode", True))
    do_enc  = bool(prof.get("encode", True))

    b4     = base4(profile_name, used)
    sym_de = f"{b4}DE"
    sym_sz = f"{b4}SZ"
    sym_en = f"{b4}EN"

    fields = prof.get("fields", [])
    if len(fields) > MAX_SAFE_FIELDS:
        print(f"WARNING: profile '{profile_name}' has {len(fields)} fields "
              f"(>{MAX_SAFE_FIELDS}); review branch distances in generated psect.",
              file=sys.stderr)

    compiled = []
    for idx, f in enumerate(fields):
        chain, ords, leaf = resolve_chain(typedefs, aliases, root, f["path"])
        compiled.append((idx, f["path"], f["kind"], chain, ords, leaf))
    compiled_sorted = sorted(compiled, key=lambda x: tuple(x[4]))
    enc_tree = build_encode_tree(root, compiled_sorted, aliases)
    assign_group_ids(enc_tree)
    enc_leaf_chains = encode_leaf_chains(enc_tree)

    off  = 0
    offs = {}
    for idx, _, kind, _, _, _ in compiled_sorted:
        if kind in ("slice", "gentime_slice", "kstr_slice",
                    "tlv_slice", "bitstr_slice"):
            offs[idx] = ("slice", off);  off += 4
        elif kind == "int32":
            offs[idx] = ("int32", off);  off += 4
        else:
            raise SystemExit(f"Unsupported kind '{kind}' in "
                             f"profile '{profile_name}'")

    today  = datetime.date.today().strftime("%Y-%m-%d")
    title6 = sym_de
    m3s    = m3(profile_name)

    mac_base = prof_base83(profile_name)

    inc_lines = collect_profile_mac_body_lines(
        profile_name, b4, sym_de, sym_sz, sym_en,
        do_dec, do_enc, off, compiled_sorted, offs)

    L = []
    A = L.append
    A(f"        .TITLE  {title6}  {module_name}::{profile_name}")
    A(f"        .IDENT  /V{VER}/")
    A(";")
    A("; GENERATED FILE - DO NOT EDIT")
    A(f"; Generated by asn1cg.py V{VER} on {today}")
    A(f"; ASN.1 source : {asn1_path.name} (module {module_name})")
    A(f"; Profiles file: {profile_path}")
    A(f"; Root type    : {root}")
    A(f"; Encode       : {'yes' if do_enc else 'no'}")
    A(f"; Decode       : {'yes' if do_dec else 'no'}")
    A(";")
    A("        .PSECT  $$ASN,RO,I")
    A("")


    # Internal field slot symbols
    A("; ---- Field slot offsets (internal) ----")
    for idx, _, kind, _, _, _ in compiled_sorted:
        k, o = offs[idx]
        if k == "slice":
            A(f"F{idx:02d}.P = {o}.")
            A(f"F{idx:02d}.L = {o + 2}.")
        else:
            A(f"F{idx:02d}.H = {o}.")
            A(f"F{idx:02d}.W = {o + 2}.")
    A(f"VW.SIZ = {off}.")
    A("")

    # Tag constants — emit all universal tags + context tags used in this profile
    A("; ---- Tag constants ----")
    if root_td.outer_app is not None and outer != "none":
        A(f"OT.TAG = {hx(app_tag(root_td.outer_app))}")
    A("UT.BOL = " + hx(0x01))   # BOOLEAN
    A("UT.INT = " + hx(0x02))   # INTEGER / ENUMERATED
    A("UT.BIT = " + hx(0x03))   # BIT STRING
    A("UT.OCT = " + hx(0x04))   # OCTET STRING
    A("UT.OID = " + hx(0x06))   # OBJECT IDENTIFIER
    A("UT.U8S = " + hx(0x0C))   # UTF8String
    A("UT.SEQ = " + hx(0x30))   # SEQUENCE / SEQUENCE OF
    A("UT.SET = " + hx(0x31))   # SET / SET OF
    A("UT.PS  = " + hx(0x13))   # PrintableString
    A("UT.IA5 = " + hx(0x16))   # IA5String
    A("UT.UTC = " + hx(0x17))   # UTCTime
    A("UT.GTM = " + hx(0x18))   # GeneralizedTime
    A("UT.GST = " + hx(0x1B))   # GeneralString
    ctxs: Set[int] = set()
    for _, _, _, chain, _, _ in compiled_sorted:
        for f in chain:
            if f.tag_num is not None:
                ctxs.add(f.tag_num)
    for n in sorted(ctxs):
        A(f"CTX{n:02d} = {hx(ctx_tag(n))}")
    A("")
    _hdr_end = len(L)          # end of common header (field offsets + tag constants)

    paths = []

    # ---- Encoder file ({mac_base}e.mac) ----
    if do_enc:
        Le = list(L)   # copy common header
        Le[0] = f"        .TITLE  {sym_en}  {module_name}::{profile_name}"
        Ae = Le.append
        # Field helper functions (FnnSZ / GnnSZ / FnnEN / GnnEN)
        emit_intsz(Ae)
        for idx, _, kind, chain, _, _ in compiled_sorted:
            echain = enc_leaf_chains.get(idx, chain)
            emit_field_size_fn(
                Ae, idx, kind if kind != "bitstr_slice" else "slice", echain)
        for g in walk_group_nodes(enc_tree):
            emit_group_size_fn(Ae, g, typedefs)
        for idx, _, kind, chain, _, leaf in compiled_sorted:
            echain = enc_leaf_chains.get(idx, chain)
            emit_field_emit_fn(
                Ae, idx, kind if kind != "bitstr_slice" else "slice",
                echain, typedefs, aliases, leaf)
        for g in walk_group_nodes(enc_tree):
            emit_group_emit_fn(Ae, g, typedefs)
        # Encoder size
        Ae(f"; ---- Encoder size {sym_sz} ----")
        Ae(f"{sym_sz}::")
        Ae("        MOV     R5, -(SP)")
        Ae("        MOV     SP, R5")
        Ae("        SUB     #4., SP")
        Ae(f"        MOV     R2, {doff(-2)}(R5)")
        Ae(f"        CLR     {doff(-4)}(R5)")
        for n, child in enumerate(enc_tree.children):
            Ae(f"        MOV     {doff(-2)}(R5), R2")
            if child.children:
                Ae(f"        JSR     PC, G{child.gid:02d}SZ")
            else:
                Ae(f"        JSR     PC, F{child.leaf_idx:02d}SZ")
            Ae(f"        BCC     {1000 + n}$")
            Ae("        JMP     90$")
            Ae(f"{1000 + n}$:")
            Ae(f"        ADD     R0, {doff(-4)}(R5)")
        Ae(f"        MOV     {doff(-4)}(R5), R1")
        Ae("        JSR     PC, DERSZT")
        Ae("        BCC     20$")
        Ae("        JMP     90$")
        Ae("20$:")
        if root_td.outer_app is not None and outer != "none":
            Ae("        MOV     R0, R1")
            Ae("        JSR     PC, DERSZT")
            Ae("        BCS     90$")
        Ae("        MOV     R5, SP")
        Ae("        MOV     (SP)+, R5")
        Ae("        RTS     PC")
        Ae("90$:    SEC")
        Ae("        MOV     R5, SP")
        Ae("        MOV     (SP)+, R5")
        Ae("")
        # Encoder emit
        Ae(f"; ---- Encoder emit {sym_en} ----")
        Ae(f"{sym_en}::")
        Ae("        MOV     R5, -(SP)")
        Ae("        MOV     SP, R5")
        Ae("        SUB     #10., SP")            # -2:view -4:content -6:TLV_sz -8:outptr -10:outend
        Ae(f"        MOV     R2, {doff(-2)}(R5)")
        Ae(f"        CLR     {doff(-4)}(R5)")
        Ae(f"        MOV     R0, {doff(-8)}(R5)")  # save outptr
        Ae(f"        MOV     R1, {doff(-10)}(R5)") # save outend
        # Size pre-pass
        for n, child in enumerate(enc_tree.children):
            Ae(f"        MOV     {doff(-2)}(R5), R2")
            if child.children:
                Ae(f"        JSR     PC, G{child.gid:02d}SZ")
            else:
                Ae(f"        JSR     PC, F{child.leaf_idx:02d}SZ")
            Ae(f"        BCC     {1000 + n}$")        # FIX: was BCS (inverted)
            Ae("        JMP     90$")
            Ae(f"{1000 + n}$:")
            Ae(f"        ADD     R0, {doff(-4)}(R5)")
        Ae(f"        MOV     {doff(-4)}(R5), R1")
        Ae("        JSR     PC, DERSZT")
        Ae("        BCC     20$")
        Ae("        JMP     90$")
        Ae("20$:")
        Ae(f"        MOV     R0, {doff(-6)}(R5)")
        Ae(f"        MOV     {doff(-8)}(R5), R0")   # restore outptr
        Ae(f"        MOV     {doff(-10)}(R5), R1")  # restore outend
        if root_td.outer_app is not None and outer != "none":
            Ae("        MOV     #OT.TAG, R2")
            Ae(f"        MOV     {doff(-6)}(R5), R3")
            Ae("        JSR     PC, DERHDR")
            Ae("        BCC     21$")                  # FIX: fixed label (was 21{idx}$ using stale idx)
            Ae("        JMP     90$")
            Ae("21$:")
        # Outer SEQUENCE/SET header
        outer_tag = "UT.SET" if root_td.is_set else "UT.SEQ"
        Ae(f"        MOV     #{outer_tag}, R2")
        Ae(f"        MOV     {doff(-4)}(R5), R3")
        Ae("        JSR     PC, DERHDR")
        Ae("        BCC     30$")
        Ae("        JMP     90$")
        Ae("30$:")
        # Emit each field
        for n, child in enumerate(enc_tree.children):
            Ae(f"        MOV     {doff(-2)}(R5), R2")
            if child.children:
                Ae(f"        JSR     PC, G{child.gid:02d}EN")
            else:
                Ae(f"        JSR     PC, F{child.leaf_idx:02d}EN")
            Ae(f"        BCC     {2000 + n}$")
            Ae("        JMP     90$")
            Ae(f"{2000 + n}$:")
        Ae("        MOV     R5, SP")
        Ae("        MOV     (SP)+, R5")
        Ae("        RTS     PC")
        Ae("90$:    SEC")
        Ae("        MOV     R5, SP")
        Ae("        MOV     (SP)+, R5")
        Ae("        RTS     PC")
        Ae("")
        Ae("        .END")
        mac_path_e = out_dir / f"{mac_base}e.mac"
        mac_path_e.write_text("\n".join(Le) + "\n")
        paths.append(mac_path_e)

    # ---- Decoder file ({mac_base}d.mac) ----
    if do_dec:
        Ld = list(L)   # copy common header
        Ad = Ld.append
        la = LabelAlloc(start=1000)   # sequential labels; all fixed preamble labels < 100
        Ad(f"; ---- Decoder {sym_de} ----")
        Ad(f"{sym_de}::")
        Ad("        MOV     R5, -(SP)")
        Ad("        MOV     SP, R5")
        Ad("        SUB     #8., SP")
        Ad(f"        MOV     R2, {doff(-2)}(R5)")   # view ptr
        Ad("        MOV     R0, R3")
        Ad("        ADD     R1, R3")
        Ad(f"        MOV     R3, {doff(-4)}(R5)")   # end = buf+len
        Ad(f"        MOV     R0, {doff(-6)}(R5)")   # cur = buf
        if root_td.outer_app is not None and outer != "none":
            Ad(f"        MOV     {doff(-6)}(R5), R0")
            Ad(f"        MOV     {doff(-4)}(R5), R1")
            Ad("        JSR     PC, DERGTL")
            Ad("        BCC     10$")
            Ad("        JMP     90$")
            Ad("10$:")
            Ad("        CMPB    R2, #OT.TAG")
            Ad("        BEQ     20$")
            Ad("        JMP     90$")
            Ad("20$:")
            Ad("        JSR     PC, DERENT")
            Ad("        BCC     30$")
            Ad("        JMP     90$")
            Ad("30$:")
            Ad(f"        MOV     R0, {doff(-6)}(R5)")
            Ad(f"        MOV     R1, {doff(-4)}(R5)")
            # After entering the APPLICATION wrapper the content is a SEQUENCE/SET TLV;
            # enter it too (labels 40$-60$ avoid collision with APPLICATION labels above).
            if not root_td.is_choice:
                root_tag = "UT.SET" if root_td.is_set else "UT.SEQ"
                Ad(f"        MOV     {doff(-6)}(R5), R0")
                Ad(f"        MOV     {doff(-4)}(R5), R1")
                Ad("        JSR     PC, DERGTL")
                Ad("        BCC     40$")
                Ad("        JMP     90$")
                Ad("40$:")
                Ad(f"        CMPB    R2, #{root_tag}")
                Ad("        BEQ     50$")
                Ad("        JMP     90$")
                Ad("50$:")
                Ad("        JSR     PC, DERENT")
                Ad("        BCC     60$")
                Ad("        JMP     90$")
                Ad("60$:")
                Ad(f"        MOV     R0, {doff(-6)}(R5)")
                Ad(f"        MOV     R1, {doff(-4)}(R5)")
        elif not root_td.is_choice:
            root_tag = "UT.SET" if root_td.is_set else "UT.SEQ"
            Ad(f"        MOV     {doff(-6)}(R5), R0")
            Ad(f"        MOV     {doff(-4)}(R5), R1")
            Ad("        JSR     PC, DERGTL")
            Ad("        BCC     10$")
            Ad("        JMP     90$")
            Ad("10$:")
            Ad(f"        CMPB    R2, #{root_tag}")
            Ad("        BEQ     20$")
            Ad("        JMP     90$")
            Ad("20$:")
            Ad("        JSR     PC, DERENT")
            Ad("        BCC     30$")
            Ad("        JMP     90$")
            Ad("30$:")
            Ad(f"        MOV     R0, {doff(-6)}(R5)")
            Ad(f"        MOV     R1, {doff(-4)}(R5)")
        Ad("")
        for idx, _, kind, chain, ords, leaf in compiled_sorted:
            emit_decode_field(
                Ad, idx, root, ords, chain,
                kind, typedefs, aliases, leaf, la)
        Ad("        CLC")
        Ad("        MOV     R5, SP")
        Ad("        MOV     (SP)+, R5")
        Ad("        RTS     PC")
        Ad("90$:    SEC")
        Ad("        MOV     R5, SP")
        Ad("        MOV     (SP)+, R5")
        Ad("        RTS     PC")
        Ad("")
        Ad("        .END")
        mac_path_d = out_dir / f"{mac_base}d.mac"
        mac_path_d.write_text("\n".join(Ld) + "\n")
        paths.append(mac_path_d)

    return paths, inc_lines


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(
        prog="asn1cg.py",
        description=(
            "Generate Macro-11 DER encode/decode stubs + sidecar .MAC\n"
            "from an ASN.1 source file and a profile JSON.\n\n"
            "Multiple profiles in one JSON may target different root types\n"
            "in the same ASN.1 file; each produces a separate .mac file.\n"
            "All profiles share one XXXDF$ macro sidecar (*def.mac)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 asn1cg.py x509.asn1   -p profiles_x509_mvp.json\n"
            "  python3 asn1cg.py pkcs10.asn1 -p profiles_pkcs10.json\n"
            "  python3 asn1cg.py krb5.asn1   -p profiles_krb5.json\n"
        )
    )
    ap.add_argument("asn1",           help="ASN.1 source file")
    ap.add_argument("-p", "--profile", required=True, help="profile JSON")
    ap.add_argument("-o", "--outdir",  default=".",
                    help="output directory (default: current dir)")
    args = ap.parse_args()

    asn1_path = pathlib.Path(args.asn1)
    prof_path = pathlib.Path(args.profile)
    out_dir   = pathlib.Path(args.outdir)

    for p, label in [(asn1_path, "ASN.1"), (prof_path, "Profile")]:
        if not p.exists():
            sys.exit(f"{label} not found: {p}")
    out_dir.mkdir(parents=True, exist_ok=True)

    module_name, typedefs, aliases = parse_asn1(asn1_path)
    pdata = json.loads(prof_path.read_text())

    profs = select_profiles(pdata)
    if "auto" in pdata:
        auto_profs = build_auto_profiles(pdata["auto"], typedefs, aliases)
        auto_profs.update(profs)
        profs = auto_profs

    used:          set       = set()
    mac_paths:     list      = []
    all_def_lines: List[str] = []

    today      = datetime.date.today().strftime("%Y-%m-%d")
    macro_name = m3(asn1_path.stem) + "DF$"
    def_path   = out_dir / f"{asn1_path.stem}def.mac"
    all_def_lines += [
        f"; {def_path.name} - view buffer offsets for all profiles",
        "; GENERATED FILE - DO NOT EDIT",
        f"; Generated by asn1cg.py V{VER} on {today}",
        f"; ASN.1 source: {asn1_path.name}",
        f"; Profiles    : {prof_path.name}",
        ";",
        f"; Usage: {macro_name} <:>,<=>   ; for globals",
        f";        {macro_name}           ; for locals",
        ";",
        f"\t.MACRO\t{macro_name},L,B",
        "\t.ASECT",
        ".=0",
        "",
    ]

    for pname, prof in profs.items():
        paths, def_lines = emit_module(pname, prof, module_name,
                                       typedefs, aliases,
                                       asn1_path, prof_path,
                                       out_dir, used)
        mac_paths.extend(paths)
        all_def_lines.extend(def_lines)

    all_def_lines += [
        "\t.PSECT",
        f"\t.MACRO\t{macro_name},X,Y,Z,A",
        "\t.ENDM",
        "\t.ENDM",
    ]
    def_path.write_text("\n".join(all_def_lines) + "\n")

    for mac in mac_paths:
        print("generated:", mac.name)
    print("generated:", def_path.name)


if __name__ == "__main__":
    main()
