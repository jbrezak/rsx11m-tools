"""Canonical LBR decoder, written against the DEC source, not against src/lbr.py.

The point of this module is that it shares no code with the writer it
checks.  A decoder that imported the writer's constants would agree with
the writer about everything the writer got wrong -- which is how the two
missing header fields in src/lbr.py survived a roundtrip test.

Layout is LBRDF from extracted.rsxv32/042010/ in the RSX11M system files.
Offsets below are decimal byte offsets into the 512-byte header block,
and every field name is LBRDF's own.
"""

import struct

BLOCK = 512

# LBRDF entry sizes.  L$ES and L$MS are separate bytes: an EPT entry and
# an MNT entry are both 8 bytes in every library examined, but nothing
# says they have to agree, and LBRCR initialises them separately.
EPT_ENTRY = 8
MNT_ENTRY = 8

RAD50 = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$. 0123456789"
EMPTY = (0o177777, 0o177777)

# (name, offset, size) for every LBRDF field in scope.  A size of 4 is
# two PDP-11 words, low first, not a 32-bit integer: L$NX in particular
# is a VBN and a byte offset that happen to sit next to each other.
FIELDS = (
    ("L_TYP", 0, 1),
    ("L_ID", 1, 1),
    ("L_VER", 2, 4),
    ("L_DAT", 6, 12),
    ("L_ES", 18, 1),
    ("L_ET", 20, 2),
    ("L_EI", 22, 2),
    ("L_EA", 24, 2),
    ("L_MS", 26, 1),
    ("L_MT", 28, 2),
    ("L_MI", 30, 2),
    ("L_MA", 32, 2),
    ("L_LD", 34, 4),
    ("L_LA", 38, 4),
    ("L_NX", 42, 4),
    ("L_UEX", 46, 2),
)

TYPE_OBJECT = 0
TYPE_MACRO = 1
HEADER_ID = 2


class LbrError(Exception):
    pass


def _word(data, off):
    return struct.unpack_from("<H", data, off)[0]


def unrad50(word):
    return (RAD50[(word // 1600) % 40] + RAD50[(word // 40) % 40]
            + RAD50[word % 40])


def header(data):
    """Every LBRDF field as a dict.  Raises if the block is too short."""
    if len(data) < BLOCK:
        raise LbrError("file is shorter than one block")
    out = {}
    for name, off, size in FIELDS:
        if size == 1:
            out[name] = data[off]
        elif size == 2:
            out[name] = _word(data, off)
        else:
            out[name] = (_word(data, off), _word(data, off + 2))
    return out


def library_type(h):
    if h["L_ID"] != HEADER_ID:
        return None
    return {TYPE_OBJECT: "object", TYPE_MACRO: "macro"}.get(h["L_TYP"])


def nx_position(h):
    """L$NX as a byte offset from the start of the file, or None if unset."""
    vbn, byte = h["L_NX"]
    if vbn == 0:
        return None
    return (vbn - 1) * BLOCK + byte


def entries(data, kind):
    """(name, vbn, byte) for every used entry of one table.

    kind is "ept" or "mnt".  The stride comes from L$ES or L$MS, and a
    stride the caller does not recognise is an error rather than a
    silent substitution -- that substitution is what hid L$ES from the
    existing reader.
    """
    h = header(data)
    if kind == "ept":
        first, count, stride = h["L_ET"], h["L_EI"], h["L_ES"]
    elif kind == "mnt":
        first, count, stride = h["L_MT"], h["L_MI"], h["L_MS"]
    else:
        raise LbrError("no such table: %s" % kind)

    if stride not in (EPT_ENTRY, MNT_ENTRY):
        raise LbrError("unsupported %s entry size %d" % (kind, stride))
    if first < 2:
        raise LbrError("%s starts at VBN %d" % (kind.upper(), first))

    base = (first - 1) * BLOCK
    if base + count * stride > len(data):
        raise LbrError("%s runs past the end of the file" % kind.upper())

    out = []
    for i in range(count):
        off = base + i * stride
        w0, w1 = _word(data, off), _word(data, off + 2)
        if (w0, w1) == EMPTY:
            continue
        if w0 >= 64000 or w1 >= 64000:
            raise LbrError("%s slot %d has an invalid RAD50 name" % (kind, i))
        name = (unrad50(w0) + unrad50(w1)).rstrip()
        if name:
            out.append((name, _word(data, off + 4), _word(data, off + 6)))
    return out


def mnt_entries(data):
    return entries(data, "mnt")


def ept_entries(data):
    if header(data)["L_ES"] == 0:
        # Native TKB.OLB allocates no EPT at all.  That is legal, and
        # distinct from an EPT whose stride is missing.
        return []
    return entries(data, "ept")