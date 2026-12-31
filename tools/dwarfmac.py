"""DWARF assembler text carried through MACRO-11 as comments.

GCC (with the DWARF patch) writes its debug sections as ordinary assembler directives in `.psect .debug_*`
sections.  MACRO-11 cannot take those, and they must not change the object, so each debug line becomes a comment
record that macro11 copies into the listing and the native MAC ignores:

    ;@DW1 S <section>      start of a debug section
    ;@DW1 L <line>         one line of that section, verbatim
    ;@DW1 + <more>         continues the previous L record

A record is at most 132 columns (the MACRO-11 limit).  `decode` reads source or listing text and gives back
[(section, [lines])] exactly as GCC wrote them.
"""
import re

LIMIT = 132
TAG = ";@DW1 "
_REC = re.compile(r";@DW1 ([SL+]) ?(.*)$")


def _chunks(text, room):
    if not text:
        return [""]
    return [text[i:i + room] for i in range(0, len(text), room)]


def encode_section(name, lines):
    out = [TAG + "S " + name]
    for ln in lines:
        room = LIMIT - len(TAG) - 2
        first = True
        for part in _chunks(ln, room):
            out.append(TAG + ("L " if first else "+ ") + part)
            first = False
    return out


def decode(text):
    sections = []
    for ln in text.splitlines():
        m = _REC.search(ln)
        if not m:
            continue
        kind, body = m.groups()
        if kind == "S":
            sections.append((body.strip(), []))
        elif kind == "L" and sections:
            sections[-1][1].append(body)
        elif kind == "+" and sections and sections[-1][1]:
            sections[-1][1][-1] += body
    return sections
