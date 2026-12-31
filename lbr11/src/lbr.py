#!/usr/bin/env python3
"""Read and write RSX-11M LBR libraries -- .MLB macro and .OLB object libraries.

Where the format comes from
---------------------------

RSX-11M Utilities Manual, chapter 10, "Librarian Utility Program (LBR)":

  10.1.1   Object Library Files (OLB)
  10.1.2   Macro Library Files (MLB)
  10.1.4   Format of Library Files
  10.1.4.1 Library Header                     figure 10-3
  10.1.4.2 Entry Point Table (EPT)            figure 10-4
  10.1.4.3 Module Name Table (MNT)            figure 10-5
  10.1.4.4 Module Header                     figure 10-6

The OCR of that manual is in utilities.txt (the RSX-11M-PLUS Utilities manual).  Its
figures came through badly -- figure 10-3's offsets are unreadable and
figure 10-6 lost its column breaks -- so nothing here is taken from the
OCR alone.  Every offset below was checked against the libraries in
the macro11 test libraries (mlb) and against MACRO-11's own reader, src/mlb.c and
src/rad50.c, which is the other implementation of this format in the
tree and the one that has to keep working.

The manual describes the shared structure: a fixed-length header block,
an EPT (only for object libraries), an MNT, then the modules
(10.1.4.1, figure 10-1). The OLB header and directory pointers were
checked against the extracted RSX-11M-PLUS LBR.OLB library.

RAD50
-----

Six characters per module name, packed three to a word:

    word = c1 * 1600 + c2 * 40 + c3

which is src/rad50.c's `acc = (rp - radtbl) * 03100; acc += ... * 050;`
in octal.  The alphabet is src/rad50.c's radtbl, 40 characters:

    ' ' A-Z $ . ' ' 0-9

An unused MNT entry is 0177777 0177777, which is not legal RAD50 -- that
is how src/mlb.c's mlb_open tells a used entry from a free one, and
create() below writes the same sentinel.

Commands
--------

  list      LIBRARY...          one line per module: name, size, block
  extract   [-o DIR] LIB [NAME...]
                                write module source out; all of it if
                                no name is given
  create    [-m NAME=FILE]... FILE...
                                build a macro library
  create-olb LIBRARY OBJECT...  build an object library from .OBJ files
  check     LIBRARY...          decode every module, report failures

Exit status is 0 unless something failed to read or write.
"""

import argparse
import os
import struct
import sys
import tempfile

RAD50 = " ABCDEFGHIJKLMNOPQRSTUVWXYZ$. 0123456789"

BLOCK = 512

# The MNT entry is 8 bytes: two RAD50 words for the name, then the
# relative block number of the module header and the byte position
# within it (figure 10-5).
ENT = 8

# An unused entry.  Not legal RAD50, which is what makes it a sentinel
# rather than a name.
EMPTY = (0o177777, 0o177777)

# A macro module's header is the 16-byte buffer LBRIN.MAC writes, carried
# as one variable-length RMS record, so two bytes of record count come
# first and 18 is what a reader steps over.  src/mlb.c calls this
# MLB_HDR and works it out the same way.
HDR = 18

# Relative block numbers start at one and block one is the header, so
# the MNT of every library examined starts at two.
MNT_BLOCK = 2

# Header offsets, in bytes.  Names are LBRDF's, from
# extracted.rsxv32/042010/LBRDF.MAC of the RSX11M system files; LBRCR.MAC
# initialises L$ES and L$MS separately, and LBRDF declares them as
# separate bytes, so they are separate constants here too.  This file
# used to have one O_ES at 26 and read both tables through it.
O_TYP = 0          # L$TYP; 1 = macro library, 0 = object library
O_ID = 1           # L$ID; 2
O_VER = 2          # L$VER; LBR version, 0xc13c in every sample but bqtmac
O_IDENT = 4        # .IDENT format; 0xc030 in every sample
O_EPT_ENTRY_SIZE = 18   # L$ES, the stride of an EPT entry
O_ET = 20          # L$ET, first relative block of the EPT
O_EC = 22          # L$EI, number of EPT slots
O_EF = 24          # L$EA, number of free EPT slots
O_MNT_ENTRY_SIZE = 26   # L$MS, the stride of an MNT entry
O_MT = 28          # L$MT, first relative block of the MNT
O_MI = 30          # L$MI, number of MNT slots, a multiple of BLOCK/ENT
O_MF = 32          # L$MA, number of free MNT slots
O_LA_HI = 38       # L$LA, free bytes -- HIGH word first, see la_of()
O_LA_LO = 40
O_NX_VBN = 42      # L$NX, the block the next module is written at
O_NX_BYTE = 44     # L$NX, the byte within that block

# What L$ES should be.  It is the library type that decides, not whether
# an EPT was allocated: every one of the eight macro libraries in
# the macro11 test libraries (mlb) and rsx11m-tools/mlb carries 0, and so does every
# object library -- all 26 in rsx11m-tools/olb plus tkb.olb;3, which
# allocates no EPT slots at all (L$EI 0) and still declares the stride.
EPT_ENTRY_SIZE_OBJECT = ENT
EPT_ENTRY_SIZE_MACRO = 0

# L$NX is where the next inserted module goes, and for a packed image
# that is the end of the data.  LBRRLH.MAC initialises the FCS logical
# EOF from it when a library is opened, so zero is not a position, it is
# a library that thinks it is empty.
#
# Checked against every library on this host: 32 of 34 have L$NX exactly
# at the file length, expressed as (len // BLOCK + 1, len % BLOCK).
# exemc.mlb and netlib.mlb are each 18 bytes short of it -- one macro
# module header -- and both are libraries LBR assembled by insertion
# rather than by a single create, so the rule is for a freshly packed
# image and not a claim about a library that has been edited.
def nx_of(length):
    """L$NX for an image of `length` bytes."""
    return length // BLOCK + 1, length % BLOCK

# L$LA is how much space is still free.  $FIXLA in LBRFLA.MAC computes it
# as (allocated_blocks - L$NX_vbn + 1) * BLOCK - L$NX_byte, and then
# stores the 32-bit result HIGH word at L$LA and LOW word at L$LA+2 --
# the reverse of L$NX, which puts the VBN first.  Getting that order
# wrong is the same value in the wrong half, which is easy to miss.
#
# A writer that allocates exactly what it writes has no allocation to
# report beyond the last partial block, so allocated_blocks is the image
# rounded up and L$LA is just the unused tail of that block.  Four of the
# five native libraries checked agree; bp2ots.olb reports 2150 against an
# allocation of 264 blocks where its 259.98 blocks of content need 260,
# and it is an insertion-grown library like the two L$NX exceptions.
def la_of(length):
    """L$LA for an image of `length` bytes, as (high word, low word).

    The value is the unused tail of its last block, so it always fits in
    the low word and the high word is zero -- but the pair is returned
    because the field is 32 bits and the order is not guessable.
    """
    free = -length % BLOCK
    return free // BLOCK, free % BLOCK

# O_MI is the MNT slot count.  Its location is confirmed by where the
# modules start: the MNT occupies O_MI * ENT bytes from file offset
# (MNT_BLOCK - 1) * BLOCK, and the modules begin at the next block
# boundary, so the first module's relative block number has to be
# MNT_BLOCK + O_MI * ENT / BLOCK:
#
#   deuna    O_MI  64 -> MNT ends at 1024 -> VBN  3   first module is DLXDF$ at 3
#   bqtmac  O_MI 256 -> MNT ends at 2560 -> VBN  6   first module is at 6
#   ipmac   O_MI 256 -> MNT ends at 2560 -> VBN  6   first module is at 6
#   rsxmac  O_MI 512 -> MNT ends at 4608 -> VBN 10   first module is at 10
#
# All four agree at offset 30.  Offset 32 is the free-slot count.
# src/mlb.c reads the MNT slot count at buff + 036 octal, byte 30.


def _w(data, off):
    return struct.unpack_from('<H', data, off)[0]


def rad50(name):
    """Pack up to six RAD50 characters into two words.

    Characters outside the alphabet stop the name there, as they do in
    src/rad50.c: a character with no entry in radtbl ends the word.
    """
    acc = [0, 0]
    for i, ch in enumerate(name.upper()):
        try:
            v = RAD50.index(ch)
        except ValueError:
            break
        if i < 3:
            acc[0] += v * (1600 if i == 0 else (40 if i == 1 else 1))
        elif i < 6:
            j = i - 3
            acc[1] += v * (1600 if j == 0 else (40 if j == 1 else 1))
    return tuple(acc)


def unrad50(word):
    """The inverse of rad50, for one word."""
    return (RAD50[(word // 1600) % 40] + RAD50[(word // 40) % 40]
            + RAD50[word % 40])


def rad50_name(data):
    return (unrad50(_w(data, 0)) + unrad50(_w(data, 2))).rstrip()


def library_type(data):
    if len(data) < BLOCK:
        return None
    if data[O_TYP] == 1 and data[O_ID] == 2:
        return 'macro'
    if data[O_TYP] == 0 and data[O_ID] == 2:
        return 'object'
    if data[O_TYP] == 2 and data[O_ID] == 2:
        return 'universal'
    return None


def is_library(data):
    return library_type(data) is not None


def open_library(path):
    with open(path, 'rb') as fp:
        data = fp.read()
    if not is_library(data):
        raise ValueError('%s is not an LBR macro or object library' % path)
    return data


def _table(data, first_field, count_field, stride_field, kind):
    """(name, vbn, byte) for every used entry of one directory table.

    kind is 'EPT' or 'MNT', and it decides which stride byte is read.
    A stride this reader does not implement is an error rather than a
    fallback: substituting ENT is what let a zero L$ES go unnoticed,
    because the substituted value was the right one for every library
    examined.
    """
    first = _w(data, first_field)
    if first < MNT_BLOCK:
        raise ValueError('invalid %s block number' % kind)
    stride = data[stride_field]
    if stride != ENT:
        raise ValueError('unsupported %s entry size %d, expected %d'
                         % (kind, stride, ENT))
    count = _w(data, count_field)
    base = (first - 1) * BLOCK
    if base + count * stride > len(data):
        raise ValueError('truncated or invalid %s table' % kind)
    out = []
    seen = set()
    for i in range(count):
        o = base + i * stride
        w0, w1 = _w(data, o), _w(data, o + 2)
        if (w0, w1) == EMPTY:
            continue
        if w0 >= 64000 or w1 >= 64000:
            raise ValueError('invalid RAD50 %s name' % kind)
        name = (unrad50(w0) + unrad50(w1)).rstrip()
        if not name:
            continue
        if kind == 'MNT' and name in seen:
            raise ValueError('duplicate module name %s' % name)
        seen.add(name)
        out.append((name, _w(data, o + 4), _w(data, o + 6)))
    return out


def entries(data):
    """(name, size, vbn, byte) for every used MNT entry, in file order.

    File order rather than name order: figure 10-5 says LBR keeps the
    MNT in ascending name order, but a library that has been modified
    need not, and a reader that assumed it would misreport the rest.
    """
    return [(name, None, vbn, byte)
            for name, vbn, byte in _table(data, O_MT, O_MI,
                                          O_MNT_ENTRY_SIZE, 'MNT')]


def ept_entries(data):
    """(name, vbn, byte) for every used EPT entry.

    An object library with no EPT is legal -- tkb.olb;3 allocates no
    slots -- and reads as an empty table.  A macro library is expected
    to have none at all, and L$ES 0 there means that, not a stride this
    reader cannot follow.
    """
    if library_type(data) == 'macro' or _w(data, O_EC) == 0:
        return []
    return _table(data, O_ET, O_EC, O_EPT_ENTRY_SIZE, 'EPT')


def _slot_count(data, first_field, count_field, stride_field):
    """(allocated, used) for one table, counting sentinels as free."""
    allocated = _w(data, count_field)
    if allocated == 0:
        return 0, 0
    stride = data[stride_field]
    base = (_w(data, first_field) - 1) * BLOCK
    used = 0
    for i in range(allocated):
        o = base + i * stride
        if (_w(data, o), _w(data, o + 2)) != EMPTY:
            used += 1
    return allocated, used


def validate(data):
    """Problems with the library as a whole.  Empty means sound.

    entries() and module_at() already refuse a library whose directory
    will not walk.  What they do not look at is everything around the
    directory: the header's own accounting, whether the two tables and
    the modules agree about where things are, and whether the modules
    cover the file without overlapping.  The old `check` decoded every
    module and reported 0 bad for a library whose L$ES and L$NX were
    both zero, because none of that is visible from inside a module.

    Every rule here was checked against the native libraries first.
    105 OLBs and 8 macro libraries: the slot accounting below holds for
    all of them, and so does "every EPT entry points at a module that
    exists" -- 29636 entries, none off.  A rule that does not hold on
    DEC's own output is a diagnostic, not a failure; see nx_report.
    """
    problems = []
    kind = library_type(data)
    if kind is None:
        return ['not an LBR library']

    # The stride byte is per table and per library type.
    if data[O_MNT_ENTRY_SIZE] != ENT:
        problems.append('L$MS is %d, expected %d'
                        % (data[O_MNT_ENTRY_SIZE], ENT))
    want_es = (EPT_ENTRY_SIZE_OBJECT if kind == 'object'
               else EPT_ENTRY_SIZE_MACRO)
    if data[O_EPT_ENTRY_SIZE] != want_es:
        problems.append('L$ES is %d, expected %d for a %s library'
                        % (data[O_EPT_ENTRY_SIZE], want_es, kind))

    if kind == 'macro' and _w(data, O_EC) != 0:
        problems.append('a macro library allocates %d EPT slots'
                        % _w(data, O_EC))

    # L$EA and L$MA are the free counts, so allocated minus free has to
    # be the number of entries that are not the sentinel.
    for label, first, count, stride, free in (
            ('EPT', O_ET, O_EC, O_EPT_ENTRY_SIZE, O_EF),
            ('MNT', O_MT, O_MI, O_MNT_ENTRY_SIZE, O_MF)):
        allocated, used = _slot_count(data, first, count, stride)
        if allocated and _w(data, free) != allocated - used:
            problems.append('L$%sA says %d free, the table holds %d of %d'
                            % (label, _w(data, free), used, allocated))

    # Both tables have to sit inside the file and clear of each other.
    spans = []
    for label, first, count, stride in (
            ('EPT', O_ET, O_EC, O_EPT_ENTRY_SIZE),
            ('MNT', O_MT, O_MI, O_MNT_ENTRY_SIZE)):
        allocated = _w(data, count)
        if not allocated:
            continue
        base = (_w(data, first) - 1) * BLOCK
        end = base + allocated * data[stride]
        if end > len(data):
            problems.append('the %s runs past the end of the file' % label)
        elif base < BLOCK:
            problems.append('the %s starts inside the header block' % label)
        spans.append((base, end, label))
    spans.sort()
    for i in range(1, len(spans)):
        if spans[i][0] < spans[i - 1][1]:
            problems.append('the %s overlaps the %s'
                            % (spans[i][2], spans[i - 1][2]))

    # L$LA is deliberately not checked here.  It is free space within
    # the *allocation*, and a library LBR grew by insertion allocates
    # more than its content needs (bp2ots.olb reports 2150 against 260
    # blocks for 259.98 blocks of content), so there is no bound
    # derivable from the file alone.  What can be pinned exactly is what
    # a freshly packed image must say; that is in test_write.py.

    # L$NX is where the next module goes.  Zero is not a position.
    nx = _w(data, O_NX_VBN)
    if nx == 0:
        problems.append('L$NX is zero')
    else:
        pos = nx_position(data)
        if pos is None or pos > len(data):
            problems.append('L$NX at block %d offset %d is past the end '
                            'of the file' % (_w(data, O_NX_VBN),
                                             _w(data, O_NX_BYTE)))
        elif spans and pos < spans[-1][0]:
            problems.append('L$NX at %d is inside the %s'
                            % (pos, spans[-1][2]))

    # Modules: each pointer has to land on a header that decodes, and
    # no two modules may claim the same bytes.
    try:
        mods = entries(data)
    except ValueError as exc:
        problems.append(str(exc))
        return problems

    module_spans = []
    for name, _s, vbn, byte in mods:
        off = (vbn - 1) * BLOCK + byte
        if off < BLOCK or off + HDR > len(data):
            problems.append('%s does not point inside the file' % name)
            continue
        if _w(data, off) != 16:
            problems.append('%s does not start with a module header' % name)
            continue
        total = _w(data, off + 6)
        if total < HDR or off + total > len(data):
            problems.append('%s claims %d bytes it does not have'
                            % (name, total))
            continue
        module_spans.append((off, off + total, name))

    module_spans.sort()
    for i in range(1, len(module_spans)):
        if module_spans[i][0] < module_spans[i - 1][1]:
            problems.append('%s overlaps %s'
                            % (module_spans[i][2], module_spans[i - 1][2]))

    # Every EPT entry points at a module.  Whether it points at the one
    # that *defines* the symbol is a weaker question -- 492 of 11586
    # entries in rsx11m-tools/olb do not, and those are DEC's own
    # libraries, so it is reported rather than failed.
    starts = {(off, None) for off, _e, _n in module_spans}
    for name, vbn, byte in _safe_ept(data):
        off = (vbn - 1) * BLOCK + byte
        if (off, None) not in starts:
            problems.append('EPT entry %s points at %d+%d, which is not '
                            'a module' % (name, vbn, byte))
    return problems


def _safe_ept(data):
    """ept_entries without raising: validate reports, it does not crash."""
    try:
        return ept_entries(data)
    except ValueError:
        return []


def nx_position(data):
    """The byte offset L$NX names, or None if it is not set."""
    vbn, byte = _w(data, O_NX_VBN), _w(data, O_NX_BYTE)
    if vbn == 0:
        return None
    return (vbn - 1) * BLOCK + byte


def nx_report(data):
    """How L$NX compares with the end of the data, as a line of text.

    For a freshly packed image L$NX is exactly the file length -- 32 of
    the 34 libraries on this host.  The other two, exemc.mlb and
    netlib.mlb, are 18 bytes short of it: one macro module header.
    Both were built by inserting into an existing library rather than
    by one create, so a library that has been edited is allowed to
    differ and this stays a report.
    """
    pos = nx_position(data)
    if pos is None:
        return 'L$NX is not set'
    if pos == len(data):
        return 'L$NX is at the end of the data'
    return ('L$NX is at %d, %d bytes %s the end of the data'
            % (pos, abs(len(data) - pos),
               'before' if pos < len(data) else 'after'))


def module_at(data, vbn, byte):
    """(size, [lines]) for the module whose header sits at that position."""
    off = (vbn - 1) * BLOCK + byte
    if off < 0 or off + HDR > len(data) or _w(data, off) != 16:
        return None, None
    # The size is a longword at +4 and the significant half is at +6,
    # because PDP-11 is middle-endian: src/mlb.c says as much, and every
    # module in the macro11 test libraries (mlb) agrees -- deuna's DLXDF$ carries
    # 00 00 0e 06 across +4..+7 and is 1550 bytes.
    total = _w(data, off + 6)
    if total < HDR or off + total > len(data):
        return None, None
    body, n, p, lines = off + HDR, total - HDR, 0, []
    while p + 2 <= n:
        ln = _w(data, body + p)
        if ln == 0 or p + 2 + ln > n:
            return None, None
        lines.append(data[body + p + 2:body + p + 2 + ln])
        p += 2 + ln
        if ln & 1:
            p += 1               # an odd line is padded to a word boundary
    return total, (lines if p == n else None)


def object_module_at(data, vbn, byte):
    off = (vbn - 1) * BLOCK + byte
    if off < 0 or off + HDR > len(data) or _w(data, off) != 16:
        raise ValueError('invalid object module header')
    total = _w(data, off + 6)
    if total < HDR or off + total > len(data):
        raise ValueError('truncated object module')
    return data[off + HDR:off + total]


def parse_object_modules(raw):
    modules = []
    current_name = None
    current_ident = b'\x00\x00\x00\x00'
    current_globals = []
    current_records = []
    current_start = None
    end_gsd = False
    pos = 0

    while pos < len(raw):
        while pos < len(raw) and raw[pos] == 0:
            pos += 1
        if pos == len(raw):
            break
        if pos + 5 > len(raw) or raw[pos:pos + 2] != b'\x01\x00':
            raise ValueError('invalid formatted-binary object record')
        length = _w(raw, pos + 2)
        end = pos + length
        if length < 6 or end >= len(raw):
            raise ValueError('truncated formatted-binary object record')
        record = raw[pos:end + 1]
        if sum(record) & 0xff:
            raise ValueError('object record checksum failed')
        payload = record[4:-1]
        if not payload:
            raise ValueError('empty object record')
        kind = payload[0]
        if current_start is None:
            current_start = pos
        current_records.append(payload)

        if kind == 1:
            if end_gsd or len(payload) < 2 or (len(payload) - 2) % 8:
                raise ValueError('invalid GSD record')
            for offset in range(2, len(payload), 8):
                entry = payload[offset:offset + 8]
                entry_type = entry[5]
                name = rad50_name(entry)
                if entry_type == 0:
                    if current_name and current_name != name:
                        raise ValueError('object module has conflicting names')
                    current_name = name
                elif entry_type == 4 and entry[4] & 0o10 and name:
                    current_globals.append(name)
                elif entry_type == 6:
                    current_ident = entry[:4]
        elif kind == 2:
            end_gsd = True
        elif kind == 6:
            if not current_name or not end_gsd:
                raise ValueError('object module is missing its name or ENDGSD record')
            modules.append({
                'name': current_name,
                'ident': current_ident,
                'globals': current_globals,
                'data': b''.join(
                    struct.pack('<H', len(item)) + item
                    + (b'\x00' if len(item) & 1 else b'')
                    for item in current_records)
            })
            current_name = None
            current_ident = b'\x00\x00\x00\x00'
            current_globals = []
            current_records = []
            current_start = None
            end_gsd = False
        elif kind not in (3, 4, 5):
            raise ValueError('unsupported object record type %d' % kind)
        pos = end + 1

    if current_start is not None or current_name is not None:
        raise ValueError('object module is missing ENDMOD')
    if not modules:
        raise ValueError('object file contains no modules')
    return modules


def library_module_to_object(raw):
    obj = bytearray()
    pos = 0
    while pos < len(raw):
        if pos + 2 > len(raw):
            raise ValueError('truncated object-library record size')
        size = _w(raw, pos)
        end = pos + 2 + size
        if size < 2 or end + (size & 1) > len(raw):
            raise ValueError('truncated object-library record')
        # LBR aligns each following record to a word; the pad byte is unspecified.
        payload = raw[pos + 2:end]
        length = len(payload) + 4
        framed = bytearray(b'\x01\x00' + struct.pack('<H', length) + payload)
        framed.append((-sum(framed)) & 0xff)
        obj.extend(framed)
        pos = end + (size & 1)
    return bytes(obj)


def pack_object_module(module):
    body = module['data']
    total = HDR + len(body)
    if total > 0xffff:
        raise ValueError('%s exceeds the object library module size limit' % module['name'])
    hdr = bytearray(HDR)
    struct.pack_into('<H', hdr, 0, 16)
    struct.pack_into('<H', hdr, 6, total)
    hdr[14:18] = module['ident']
    return bytes(hdr) + body


def create_object_library(object_paths):
    modules = []
    names = set()
    globals_seen = {}
    for path in object_paths:
        with open(path, 'rb') as fp:
            parsed = parse_object_modules(fp.read())
        for module in parsed:
            key = module['name'].upper()
            if key in names:
                raise ValueError('duplicate object module name %s' % module['name'])
            names.add(key)
            for symbol in module['globals']:
                symbol_key = symbol.upper()
                if symbol_key in globals_seen:
                    raise ValueError('duplicate object library entry point %s' % symbol)
                globals_seen[symbol_key] = module
            modules.append(module)

    modules.sort(key=lambda module: module['name'].upper())
    entry_points = sorted(
        ((symbol, module) for module in modules for symbol in module['globals']),
        key=lambda item: item[0].upper())
    mnt_slots = max(64, ((len(modules) + 63) // 64) * 64)
    ept_slots = max(64, ((len(entry_points) + 63) // 64) * 64)
    ept_block = 2
    mnt_block = ept_block + ept_slots * ENT // BLOCK
    first_module = mnt_block + mnt_slots * ENT // BLOCK

    area = 0
    locations = {}
    blobs = []
    for module in modules:
        blob = pack_object_module(module)
        if area % BLOCK and area % BLOCK + len(blob) > BLOCK:
            area += BLOCK - area % BLOCK
        locations[id(module)] = (first_module + area // BLOCK, area % BLOCK)
        blobs.append(blob)
        area += len(blob)

    end = (first_module - 1) * BLOCK + area
    out = bytearray(end)
    header = bytearray(BLOCK)
    header[O_TYP] = 0
    header[O_ID] = 2
    struct.pack_into('<H', header, O_VER, 0xc13c)
    struct.pack_into('<H', header, O_IDENT, 0xc030)
    struct.pack_into('<H', header, O_ET, ept_block)
    struct.pack_into('<H', header, O_EC, ept_slots)
    struct.pack_into('<H', header, O_EF, ept_slots - len(entry_points))
    header[O_EPT_ENTRY_SIZE] = EPT_ENTRY_SIZE_OBJECT
    header[O_MNT_ENTRY_SIZE] = ENT
    struct.pack_into('<H', header, O_MT, mnt_block)
    struct.pack_into('<H', header, O_MI, mnt_slots)
    struct.pack_into('<H', header, O_MF, mnt_slots - len(modules))
    struct.pack_into('<HH', header, O_LA_HI, *la_of(end))
    struct.pack_into('<H', header, O_NX_VBN, nx_of(end)[0])
    struct.pack_into('<H', header, O_NX_BYTE, nx_of(end)[1])
    out[:BLOCK] = header

    free_entry = struct.pack('<HHHH', EMPTY[0], EMPTY[1], 0, 0)
    ept = []
    for symbol, module in entry_points:
        vbn, byte = locations[id(module)]
        words = rad50(symbol)
        ept.append(struct.pack('<HHHH', words[0], words[1], vbn, byte))
    ept.extend([free_entry] * (ept_slots - len(ept)))
    ept_offset = (ept_block - 1) * BLOCK
    out[ept_offset:ept_offset + ept_slots * ENT] = b''.join(ept)

    mnt = []
    for module in modules:
        vbn, byte = locations[id(module)]
        words = rad50(module['name'])
        mnt.append(struct.pack('<HHHH', words[0], words[1], vbn, byte))
    mnt.extend([free_entry] * (mnt_slots - len(mnt)))
    mnt_offset = (mnt_block - 1) * BLOCK
    out[mnt_offset:mnt_offset + mnt_slots * ENT] = b''.join(mnt)

    for module, blob in zip(modules, blobs):
        vbn, byte = locations[id(module)]
        offset = (vbn - 1) * BLOCK + byte
        out[offset:offset + len(blob)] = blob
    return bytes(out)


def read_module(data, name):
    """The source lines of one module, or None."""
    for modname, _size, vbn, byte in entries(data):
        if modname == name:
            return module_at(data, vbn, byte)[1]
    return None


def module_sizes(data):
    """(name, size, vbn, byte) for every module, size read from its header.

    Figure 10-5 gives an MNT element no length, so src/mlb.c recovers it
    by sorting the entries by file position and differencing neighbours
    -- its own comment says the size "isn't actually stored in the
    directory".  That works on a library LBR laid out in order and is
    wrong on any library where it is not: the neighbour is simply
    wherever the next module happens to start, so padding between them
    is counted as part of this one.

    The module header does store it, as a longword at +4 whose
    significant half is at +6, so read that instead.  It is exact, it
    does not care about the order modules were inserted in, and it is
    what a module that runs across a block boundary needs -- deuna's
    CHRDF$ is 3158 bytes and does.
    """
    out = []
    for name, _s, vbn, byte in entries(data):
        off = (vbn - 1) * BLOCK + byte
        total = _w(data, off + 6) if off + HDR <= len(data) else 0
        out.append((name, total if total else -1, vbn, byte))
    return out


# --- writing -----------------------------------------------------------


def write_atomic(path, data):
    """Write `path` so that a failure never leaves a partial file there.

    create and extract both write over a library the caller may still be
    using.  Writing straight to the name means an error partway through
    leaves a truncated library and no way back; writing a temporary in
    the same directory and renaming over the top means the old file
    survives a failure intact.  Same directory because rename is only
    atomic within one filesystem.
    """
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix='.lbr-', suffix='.tmp')
    moved = False
    try:
        with os.fdopen(fd, 'wb') as fp:
            fp.write(data)
        os.replace(tmp, path)
        moved = True
    finally:
        if not moved:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def pack_module(lines):
    """One module: the 18-byte header followed by the source records.

    Each source line is a two-byte length and that many bytes, and an
    odd-length line is followed by a single zero so the next record
    starts on a word boundary.  That padding is what src/mlb.c's
    mlb_entry strips back out, so a library written here has to write
    it back.

    A blank line is written as one space, not as a zero-length record.
    Both readers in the tree stop at a length of zero and call the rest
    of the module corrupt -- mlb_entry has "reclen == 0 ... Truncated
    or corrupt" -- so an empty line in the middle of a source would
    silently truncate the module at that point rather than fail.  The
    eight libraries in the macro11 test libraries (mlb) confirm the format never uses
    it: across 9145 records there is not one zero-length line, but 75
    that are a space or a tab.  A space keeps the line count and the
    listing numbering intact, and assembles to nothing either way.
    """
    body = bytearray()
    for line in lines:
        if isinstance(line, str):
            line = line.encode('latin-1')
        if not line:
            line = b' '
        body += struct.pack('<H', len(line)) + line
        if len(line) & 1:
            body.append(0)
    total = HDR + len(body)

    hdr = bytearray(HDR)
    struct.pack_into('<H', hdr, 0, 16)        # RMS record count
    struct.pack_into('<H', hdr, 6, total)     # module size, significant half
    # +2 status, +3 attributes, +8 date and +14 type-dependent are left
    # zero.  Zero status is a normal module; the date encoder is not
    # recovered (see doc/lbr.md) and neither reader consults it.
    return bytes(hdr) + bytes(body)


def create(modules):
    """Build a library from [(name, lines), ...] and return the bytes.

    The layout follows figure 10-1: header block, MNT, modules.

    The MNT is padded out to whole blocks because that is what every
    sample does -- deuna holds 4 modules in 64 slots, bqtmac 47 in 256,
    rsxmac 510 in 512 -- and LBR's own available-space counters in the
    header (figure 10-3) work in blocks.  Free slots get the 0177777
    sentinel rather than zeros, so that src/mlb.c's mlb_open skips them
    the same way it skips them in a library LBR wrote.

    Modules are packed back to back within a block and roll over to the
    next one when a module does not fit.  That is what the samples do:
    deuna's DLXDF$ is at block 3 byte 0 and CHRDF$ at block 6 byte 182.
    Figure 10-2's note about starting on a block boundary applies to
    universal modules only.

    A module may be larger than a block, and is not split: deuna's
    CHRDF$ is 3158 bytes and an MNT element holds one block number and
    one byte offset, with nowhere to put a chain.  So a module runs on
    across whatever blocks it needs and the next one starts after it
    ends.  What has to be per-block is only the *start*: a module that
    would not fit in the rest of its block moves to the next one, which
    is what leaves deuna's DLXBUF at block 6 byte 14 rather than at a
    block boundary.
    """
    mods = sorted(modules, key=lambda m: m[0].upper())

    slots = max(1, (len(mods) + 63) // 64) * 64
    first = MNT_BLOCK + slots * ENT // BLOCK

    area = 0                       # bytes into the module area
    ent, blobs = [], []
    for name, lines in mods:
        blob = pack_module(lines)
        if area % BLOCK and area % BLOCK + len(blob) > BLOCK:
            area += BLOCK - area % BLOCK
        w = rad50(name)
        ent.append(struct.pack('<HHHH', w[0], w[1],
                               first + area // BLOCK, area % BLOCK))
        blobs.append(blob)
        area += len(blob)

    # Where the last module ends, and so how long the file has to be.
    if blobs:
        end = (first - 1) * BLOCK + area
    else:
        end = (MNT_BLOCK - 1) * BLOCK + slots * ENT

    out = bytearray(end)

    hdr = bytearray(BLOCK)
    hdr[O_TYP] = 1                       # macro library
    hdr[O_ID] = 2
    struct.pack_into('<H', hdr, O_VER, 0xc13c)
    struct.pack_into('<H', hdr, O_IDENT, 0xc030)
    struct.pack_into('<H', hdr, O_ET, MNT_BLOCK)
    struct.pack_into('<H', hdr, O_EC, 0)
    struct.pack_into('<H', hdr, O_EF, 0)
    hdr[O_EPT_ENTRY_SIZE] = EPT_ENTRY_SIZE_MACRO
    hdr[O_MNT_ENTRY_SIZE] = ENT
    struct.pack_into('<H', hdr, O_MT, MNT_BLOCK)
    struct.pack_into('<H', hdr, O_MI, slots)
    struct.pack_into('<H', hdr, O_MF, slots - len(mods))
    struct.pack_into('<HH', hdr, O_LA_HI, *la_of(end))
    struct.pack_into('<H', hdr, O_NX_VBN, nx_of(end)[0])
    struct.pack_into('<H', hdr, O_NX_BYTE, nx_of(end)[1])
    out[0:BLOCK] = hdr

    # The MNT goes in as one assignment of exactly its own length.
    # Assigning a short value to a full-length slice would shrink the
    # bytearray instead of padding it, which takes the rest of the file
    # with it.
    mnt = (MNT_BLOCK - 1) * BLOCK
    # An MNT slot is eight bytes: two RAD50 words, then the block and
    # the byte offset.  The sentinel has to fill all eight.  Writing
    # four left the table half-written -- every slot past the halfway
    # point read as zero, which is not the sentinel, so `check` counted
    # them as used and a 1-module library claimed 32.
    free_ent = struct.pack('<HHHH', EMPTY[0], EMPTY[1], 0, 0)
    mntbytes = b''.join(ent) + free_ent * (slots - len(ent))
    out[mnt:mnt + len(mntbytes)] = mntbytes

    for i, blob in enumerate(blobs):
        vbn = struct.unpack_from('<H', ent[i], 4)[0]
        byte = struct.unpack_from('<H', ent[i], 6)[0]
        o = (vbn - 1) * BLOCK + byte
        out[o:o + len(blob)] = blob

    return bytes(out)


# --- universal libraries ------------------------------------------------
#
# A universal library (ULB, figure 10-2) holds whole files.  RPM's .PKG
# files are the example here: MKRPM runs `LBR pkg/CR::::UNI:CMD` and then
# inserts every payload file and every generated script as a module.
# What follows was read back out of a package built on the target -- the
# manual's figure 10-7 gives the header but not which words RMS fills.
#
# The library header is the macro one with L$TYP 2, the creation time in
# words 3-8 (years since 1900, month, day, hour, minute, second) and the
# default input extension, RAD50, at byte 46.  Every module starts on a
# block boundary: one block of module header (a 64-byte record), then the
# file's blocks exactly as RMS holds them.  The header carries
#
#   +2  status          +3  attributes (bit 1: the file was contiguous)
#   +4  size, two words -- header block included, in bytes
#   +8  year-1900, month, day inserted
#   +14 file type, RAD50           +16 file version
#   +34 the file's FDB attributes: record type | record attribute << 8,
#   +36 record size, +38 highest block (2 words), +42 EOF block (2
#   words), +46 first free byte
#
# EOF block is the block holding the end; a file that ends exactly on a
# block boundary has EOF block = blocks + 1 and first free byte 0.

U_HDR = 64
U_MNT_SLOTS = 256
U_LBR_VERSION = 0xc18c

FIXED, VARIABLE = 1, 2
CR_IMPLIED = 2
BINARY_EXTS = {'TSK', 'OLB', 'MLB', 'SML', 'OBJ', 'STB', 'SYS', 'CLB', 'ULB',
               'PKG', 'LDA', 'DSK', 'TAP', 'EXE', 'BIN', 'DAT'}
VARIABLE_EXTS = {'OBJ', 'STB'}


def rad50_key(name):
    """Sort key of a module name: the order the MNT keeps (RAD50 values,
    so '.MAIN.' follows the letters)."""
    return rad50(name)


def text_image(lines):
    """A text file as RMS variable-length records, and the longest one."""
    body = bytearray()
    longest = 0
    for line in lines:
        if isinstance(line, str):
            line = line.encode('latin-1')
        longest = max(longest, len(line))
        body += struct.pack('<H', len(line)) + line
        if len(line) & 1:
            body.append(0)
    return bytes(body), longest


def host_lines(data):
    """The lines of a host text file, without line endings."""
    lines = data.split(b'\n')
    if lines and lines[-1] == b'':
        lines.pop()
    return [ln[:-1] if ln.endswith(b'\r') else ln for ln in lines]


def walk_records(data):
    """Longest record of a variable-length image, or None if it does not
    parse as count-prefixed records ending exactly at the end."""
    pos, longest = 0, 0
    while pos < len(data):
        if pos + 2 > len(data):
            return None
        n = struct.unpack_from('<H', data, pos)[0]
        pos += 2 + n + (n & 1)
        longest = max(longest, n)
    return longest if pos == len(data) or pos == len(data) + 1 else None


def file_image(data, ext):
    """(image, record type, record attributes, record size) for a host
    file, deciding between text, variable-length binary and fixed 512."""
    ext = ext.upper()
    if ext in VARIABLE_EXTS:
        longest = walk_records(data)
        if longest is not None:
            return data, VARIABLE, 0, longest
    if ext in BINARY_EXTS or b'\0' in data:
        return data, FIXED, 0, BLOCK
    image, longest = text_image(host_lines(data))
    return image, VARIABLE, CR_IMPLIED, longest


def _stamp(when):
    return (when.year - 1900, when.month, when.day)


def universal_module(name, image, ext, version, rtype, ratt, rsize,
                     when, contiguous=False):
    """One module: a header block and the file's blocks.  Returns bytes."""
    n = len(image)
    blocks = -(-n // BLOCK)
    if n % BLOCK:
        efbk, ffby = blocks, n % BLOCK
    else:
        efbk, ffby = blocks + 1, 0
    total = BLOCK * (1 + blocks)
    hdr = bytearray(BLOCK)
    year, month, day = _stamp(when)
    struct.pack_into('<H', hdr, 0, U_HDR)
    hdr[3] = 2 if contiguous else 0
    struct.pack_into('<HH', hdr, 4, total >> 16, total & 0xffff)
    struct.pack_into('<HHH', hdr, 8, year, month, day)
    w = rad50(ext.ljust(3)[:3] + '   ')
    struct.pack_into('<HH', hdr, 14, w[0], version)
    struct.pack_into('<BBH', hdr, 34, rtype, ratt, rsize)
    struct.pack_into('<HHHHH', hdr, 38, 0, blocks, 0, efbk, ffby)
    return bytes(hdr) + image + bytes(-n % BLOCK)


def create_universal(modules, when, default_ext='CMD', slots=U_MNT_SLOTS):
    """Build a universal library.

    modules: [dict(name, data, ext, version=1, kind=None, contiguous=False,
                   image=None, rtype=, ratt=, rsize=)] in insertion order;
    the file's content is `data` (host bytes) unless `image` is given.
    """
    if len(modules) > slots:
        slots = -(-len(modules) // 64) * 64
    first = MNT_BLOCK + slots * ENT // BLOCK
    blobs, ent = [], []
    block = first
    seen = set()
    for m in modules:
        name = m['name'].upper()
        if name in seen:
            raise ValueError('duplicate module name %s' % name)
        seen.add(name)
        if 'image' in m and m['image'] is not None:
            image, rtype, ratt, rsize = m['image'], m['rtype'], m['ratt'], m['rsize']
        else:
            image, rtype, ratt, rsize = file_image(m['data'], m['ext'])
        blob = universal_module(name, image, m['ext'], m.get('version', 1),
                                rtype, ratt, rsize, when,
                                m.get('contiguous', False))
        w = rad50(name.ljust(6))
        ent.append(struct.pack('<HHHH', w[0], w[1], block, 0))
        blobs.append(blob)
        block += len(blob) // BLOCK
    # the MNT is sorted by RAD50 name; the modules stay in insertion order
    order = sorted(range(len(ent)), key=lambda i: struct.unpack_from('<HH', ent[i]))
    mnt = b''.join(ent[i] for i in order)
    mnt += struct.pack('<HHHH', EMPTY[0], EMPTY[1], 0xffff, 0xffff) * (slots - len(ent))

    end = (block - 1) * BLOCK
    hdr = bytearray(BLOCK)
    hdr[O_TYP] = 2
    hdr[O_ID] = 2
    struct.pack_into('<H', hdr, O_VER, U_LBR_VERSION)
    struct.pack_into('<H', hdr, O_IDENT, 0xc030)
    struct.pack_into('<HHHHHH', hdr, 6, when.year - 1900, when.month, when.day,
                     when.hour, when.minute, when.second)
    struct.pack_into('<H', hdr, O_ET, MNT_BLOCK)
    hdr[O_MNT_ENTRY_SIZE] = ENT
    struct.pack_into('<H', hdr, O_MT, MNT_BLOCK)
    struct.pack_into('<H', hdr, O_MI, slots)
    struct.pack_into('<H', hdr, O_MF, slots - len(ent))
    struct.pack_into('<HH', hdr, O_LA_HI, *la_of(end))
    struct.pack_into('<HH', hdr, O_NX_VBN, *nx_of(end))
    struct.pack_into('<H', hdr, 46, rad50(default_ext.ljust(3)[:3] + '   ')[0])
    return bytes(hdr) + mnt + b''.join(blobs)


def universal_modules(data):
    """[dict(name, vbn, size, ext, version, rtype, ratt, rsize, length)]
    for every module of a universal library, in file order."""
    out = []
    for name, _s, vbn, byte in entries(data):
        o = (vbn - 1) * BLOCK + byte
        if o + U_HDR > len(data):
            raise ValueError('module %s lies outside the file' % name)
        w = struct.unpack_from('<32H', data, o)
        rtype, ratt = data[o + 34], data[o + 35]
        efbk, ffby = w[22], w[23]
        length = (efbk - 1) * BLOCK + ffby if ffby else (efbk - 1) * BLOCK
        out.append(dict(name=name, vbn=vbn, size=(w[2] << 16) | w[3],
                        ext=unrad50(w[7]).strip() if w[7] < 64000 else '',
                        version=w[8], rtype=rtype, ratt=ratt, rsize=w[18],
                        length=length, year=w[4] + 1900, month=w[5], day=w[6],
                        contiguous=bool(data[o + 3] & 2),
                        start=o + BLOCK))
    return out


def universal_extract(data, name):
    """The file image of one module (records included), or None."""
    for m in universal_modules(data):
        if m['name'].upper() == name.upper():
            return data[m['start']:m['start'] + m['length']]
    return None


def read_lines(path):
    """The source lines of one file, without their line endings.

    A source file on the host has whatever endings the host uses; what
    goes into the library is what MACRO-11's line reader expects, which
    is bare text with the record boundary carried by the length.  The
    trailing CR that an RSX file carries is stripped rather than kept,
    since src/mlb.c's reader hands the line back with the boundary
    already removed.
    """
    with open(path, 'rb') as fp:
        raw = fp.read()
    lines = raw.split(b'\n')
    if lines and lines[-1] == b'':
        lines.pop()
    return [ln[:-1] if ln.endswith(b'\r') else ln for ln in lines]


def split_macros(path):
    """[(name, lines), ...] -- one entry per .MACRO in one source file.

    .MCALL looks a macro up by *module* name: assemble.c passes the name
    straight to mlb_entry, which compares it against the MNT and never
    reads the module body.  So a source holding fifteen .MACROs has to
    become fifteen modules for .MCALL ADD32 to resolve, and one module
    named MATH32 resolves nothing.

    That is the shape every RSX macro library already has.  rsxmac.sml
    holds ABRT$, ACHN$C, ALTP$S and the rest as separate 190-370 byte
    modules, and the eight libraries in the macro11 test libraries (mlb) are 47 to 510
    modules apiece -- none of them is a file with a .MACRO directive in
    it.

    Text outside a .MACRO is dropped rather than parked in a module of
    its own: a library module is a macro definition to be .MCALLed, and
    there is no name to give the rest.  What is left over is normally a
    header comment block and a trailing .END.
    """
    mods = []
    cur = None
    name = None
    depth = 0
    for line in read_lines(path):
        # read_lines hands back bytes, so the keywords are compared as
        # bytes throughout rather than decoded and back.
        text = line.strip().upper()
        if cur is None:
            if text.startswith(b'.MACRO'):
                fields = line.strip().split()
                if len(fields) < 2:
                    raise ValueError('%s: .MACRO with no name' % path)
                name = fields[1]
                cur = [line]
                depth = 1
            continue
        cur.append(line)
        if text.startswith(b'.MACRO'):
            depth += 1
        elif text.startswith(b'.ENDM'):
            depth -= 1
            if depth == 0:
                mods.append((name.decode('latin-1'), cur))
                cur, name, depth = None, None, 0
    if cur is not None:
        raise ValueError('%s: .MACRO %s is never .ENDM-ed' % (path, name))
    if not mods:
        raise ValueError('%s: no .MACRO definitions to split' % path)
    return mods


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('list', help='list the modules in a library')
    p.add_argument('libraries', nargs='+')

    p = sub.add_parser('extract', help='write module source out')
    p.add_argument('library')
    p.add_argument('names', nargs='*', help='modules to write; all if omitted')
    p.add_argument('-o', '--outdir', default='.', help='where to write them')

    p = sub.add_parser('check', help='decode every module and report')
    p.add_argument('libraries', nargs='+')

    p = sub.add_parser('create', help='build a macro library')
    p.add_argument('library')
    p.add_argument('-m', '--module', action='append', default=[],
                   metavar='NAME=FILE', help='a module by that name')
    p.add_argument('sources', nargs='*', help='one module per file, or one '
                                              'module per .MACRO with -P')
    p.add_argument('-P', '--per-macro', action='store_true',
                   help='split each source into one module per .MACRO '
                        'definition, rather than one module per file')

    p = sub.add_parser('create-uni', help='build a universal library of files')
    p.add_argument('library')
    p.add_argument('modules', nargs='+', metavar='NAME=FILE[:EXT]',
                   help='a module holding a host file; :EXT sets its type')
    p.add_argument('--ext', default='CMD', help='default input type (L$UEX)')

    p = sub.add_parser('create-olb', help='build an object library from .OBJ files')
    p.add_argument('library')
    p.add_argument('objects', nargs='+')

    args = ap.parse_args(argv[1:])

    if args.cmd == 'create-uni':
        import datetime
        mods = []
        for spec in args.modules:
            if '=' not in spec:
                print('create-uni: wants NAME=FILE, not %s' % spec)
                return 2
            name, path = spec.split('=', 1)
            ext = os.path.splitext(path)[1][1:] or 'DAT'
            if ':' in path and not os.path.exists(path):
                path, ext = path.rsplit(':', 1)
            with open(path, 'rb') as fp:
                mods.append(dict(name=name, data=fp.read(), ext=ext))
        if os.environ.get('SOURCE_DATE_EPOCH'):                         # UTC: the same library in every time zone
            when = datetime.datetime.fromtimestamp(int(os.environ['SOURCE_DATE_EPOCH']), datetime.timezone.utc).replace(tzinfo=None)
        else:
            when = datetime.datetime.fromtimestamp(int(datetime.datetime.now().timestamp()))
        write_atomic(args.library, create_universal(mods, when, args.ext))
        print('%s: %d modules' % (args.library, len(mods)))
        return 0

    if args.cmd == 'list':
        rc = 0
        for path in args.libraries:
            data = open_library(path)
            print('%s:' % path)
            if library_type(data) == 'universal':
                for m in universal_modules(data):
                    print('  %-8s %6d bytes  block %d  %s;%d' %
                          (m['name'], m['length'], m['vbn'], m['ext'], m['version']))
                continue
            for name, size, vbn, byte in module_sizes(data):
                print('  %-8s %6d bytes  block %d+%d' % (name, size, vbn, byte))
        return rc

    if args.cmd == 'check':
        rc = 0
        for path in args.libraries:
            data = open_library(path)
            kind = library_type(data)
            if kind == 'universal':
                mods = universal_modules(data)
                print('%s: universal, %d modules' % (path, len(mods)))
                continue
            bad = 0
            try:
                modlist = entries(data)
            except ValueError as exc:
                print('%s: %s' % (path, exc))
                rc = 1
                continue
            for name, _s, vbn, byte in modlist:
                try:
                    if kind == 'object':
                        modules = parse_object_modules(
                            library_module_to_object(object_module_at(data, vbn, byte)))
                        if len(modules) != 1 or modules[0]['name'].upper() != name.upper():
                            raise ValueError('module name mismatch')
                    elif module_at(data, vbn, byte)[1] is None:
                        raise ValueError('macro records do not decode')
                except ValueError as exc:
                    print('%s: %s does not decode: %s' % (path, name, exc))
                    bad += 1
            # The container, not just the modules.  A library can decode
            # every module and still be one LBR will not open.
            for problem in validate(data):
                print('%s: %s' % (path, problem))
                bad += 1
            print('%s: %s: %d modules, %d bad' %
                  (path, nx_report(data), len(modlist), bad))
            rc = rc or (1 if bad else 0)
        return rc

    if args.cmd == 'extract':
        data = open_library(args.library)
        names = args.names or [n for n, _s, _v, _b in entries(data)]
        if not os.path.isdir(args.outdir):
            os.makedirs(args.outdir)
        rc = 0
        for name in names:
            if library_type(data) == 'universal':
                image = universal_extract(data, name)
                if image is None:
                    print('%s: no module %s' % (args.library, name))
                    rc = 1
                    continue
                out = os.path.join(args.outdir, name)
                write_atomic(out, image)
                print('%s -> %s (%d bytes)' % (name, out, len(image)))
                continue
            if library_type(data) == 'object':
                module = next(((vbn, byte) for modname, _s, vbn, byte in entries(data)
                               if modname.upper() == name.upper()), None)
                if module is None:
                    print('%s: no module %s' % (args.library, name))
                    rc = 1
                    continue
                contents = library_module_to_object(object_module_at(data, *module))
                out = os.path.join(args.outdir, name + '.OBJ')
                write_atomic(out, contents)
                print('%s -> %s (%d bytes)' % (name, out, len(contents)))
            else:
                lines = read_module(data, name)
                if lines is None:
                    print('%s: no module %s' % (args.library, name))
                    rc = 1
                    continue
                out = os.path.join(args.outdir, name + '.MAC')
                write_atomic(out, b''.join(line + b'\r\n' for line in lines))
                print('%s -> %s (%d lines)' % (name, out, len(lines)))
        return rc

    if args.cmd == 'create-olb':
        try:
            data = create_object_library(args.objects)
        except (ValueError, OSError) as exc:
            print('create-olb: %s' % exc)
            return 1
        write_atomic(args.library, data)
        print('%s: %d object files, %d bytes' %
              (args.library, len(args.objects), len(data)))
        return 0

    # create
    mods = []
    try:
        for spec in args.module:
            if '=' not in spec:
                print('-m wants NAME=FILE, not %s' % spec)
                return 2
            name, path = spec.split('=', 1)
            mods.append((name, read_lines(path)))
        for path in args.sources:
            if args.per_macro:
                mods.extend(split_macros(path))
                continue
            base = os.path.splitext(os.path.basename(path))[0]
            mods.append((base, read_lines(path)))
    except (ValueError, OSError) as exc:
        # split_macros reports a source it cannot split and read_lines
        # reports one it cannot read; both are the user's mistake about
        # their inputs, not a crash, so they come back as a message.
        print('create: %s' % exc)
        return 2

    if not mods:
        print('create: nothing to put in it')
        return 2

    try:
        data = create(mods)
    except ValueError as exc:
        print('create: %s' % exc)
        return 1

    write_atomic(args.library, data)
    print('%s: %d modules, %d bytes' % (args.library, len(mods), len(data)))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv))
    except (OSError, ValueError, struct.error) as exc:
        print('lbr: %s' % exc, file=sys.stderr)
        sys.exit(1)