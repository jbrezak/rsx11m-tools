#!/usr/bin/env python3
"""Read and write RSX-11M LBR libraries -- the .MLB and .SML files that
hold macro definitions.

Where the format comes from
---------------------------

RSX-11M Utilities Manual, chapter 10, "Librarian Utility Program (LBR)":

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

The manual does say the things that matter structurally: a library is a
fixed-length header block, then an EPT (zero length for macro and
universal libraries, 10.1.4), then the MNT, then the modules
(10.1.4.1, figure 10-1).  A macro library therefore has no EPT at all,
and the MNT starts one block in.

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
                                build a new library
  check     LIBRARY...          decode every module, report failures

Exit status is 0 unless something failed to read or write.
"""

import argparse
import os
import struct
import sys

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

# Header offsets, in bytes.  These are the only ones both readers touch.
O_TYP = 0          # 1 = macro library
O_ID = 1           # 2
O_VER = 2          # LBR version; 0xc13c in every sample but bqtmac
O_IDENT = 4        # .IDENT format; 0xc030 in every sample
O_ES = 26          # entry size, in bytes -- 8
O_MT = 28          # first relative block of the MNT
O_MI = 30          # number of MNT slots, a multiple of BLOCK/ENT

# O_MI is 30 even though figure 10-3's OCR is not readable enough to
# confirm it, and offset 32 is tempting because it looks like a count
# too -- deuna 60, bqtmac 209, rsxmac 2.  What settles it is where the
# modules start.  The MNT occupies O_MI * ENT bytes from file offset
# (MNT_BLOCK - 1) * BLOCK, and the modules begin at the next block
# boundary, so the first module's relative block number has to be
# MNT_BLOCK + O_MI * ENT / BLOCK:
#
#   deuna    O_MI  64 -> MNT ends at 1024 -> VBN  3   first module is DLXDF$ at 3
#   bqtmac  O_MI 256 -> MNT ends at 2560 -> VBN  6   first module is at 6
#   ipmac   O_MI 256 -> MNT ends at 2560 -> VBN  6   first module is at 6
#   rsxmac  O_MI 512 -> MNT ends at 4608 -> VBN 10   first module is at 10
#
# All four agree at offset 30 and none does at 32.  src/mlb.c reads it
# at buff + 036 octal, which is the same byte 30.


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


def is_library(data):
    """Whether this is a macro library at all.

    The same test src/mlb.c's mlb_open makes, with its `!= 01001`
    inverted: the first word is type and id together, 1 for a macro
    library and 2 for the id.
    """
    return len(data) > O_MI + 1 and _w(data, 0) == 0o1001


def open_library(path):
    with open(path, 'rb') as fp:
        data = fp.read()
    if not is_library(data):
        raise ValueError('%s is not an LBR macro library' % path)
    return data


def entries(data):
    """(name, size, vbn, byte) for every used MNT entry, in file order.

    File order rather than name order: figure 10-5 says LBR keeps the
    MNT in ascending name order, but a library that has been modified
    need not, and a reader that assumed it would misreport the rest.
    """
    mnt = (MNT_BLOCK - 1) * BLOCK
    size = data[O_ES] or ENT
    count = _w(data, O_MI)
    out = []
    for i in range(count):
        o = mnt + i * size
        if o + size > len(data):
            break
        w0, w1 = _w(data, o), _w(data, o + 2)
        if (w0, w1) == EMPTY:
            continue
        name = (unrad50(w0) + unrad50(w1)).rstrip()
        if not name:
            continue
        out.append((name, None, _w(data, o + 4), _w(data, o + 6)))
    return out


def module_at(data, vbn, byte):
    """(size, [lines]) for the module whose header sits at that position."""
    off = (vbn - 1) * BLOCK + byte
    if off + HDR > len(data) or _w(data, off) != 16:
        return None, None
    # The size is a longword at +4 and the significant half is at +6,
    # because PDP-11 is middle-endian: src/mlb.c says as much, and every
    # module in the macro11 test libraries (mlb) agrees -- deuna's DLXDF$ carries
    # 00 00 0e 06 across +4..+7 and is 1550 bytes.
    total = _w(data, off + 6)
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
        total = module_at(data, vbn, byte)[0]
        out.append((name, total if total else -1, vbn, byte))
    return out


# --- writing -----------------------------------------------------------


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
    # recovered (see doc/lbr11-user-guide.md) and neither reader consults it.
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
    struct.pack_into('<H', hdr, O_ES, ENT)
    struct.pack_into('<H', hdr, O_MT, MNT_BLOCK)
    struct.pack_into('<H', hdr, O_MI, slots)
    out[0:BLOCK] = hdr

    # The MNT goes in as one assignment of exactly its own length.
    # Assigning a short value to a full-length slice would shrink the
    # bytearray instead of padding it, which takes the rest of the file
    # with it.
    mnt = (MNT_BLOCK - 1) * BLOCK
    free_ent = struct.pack('<HH', EMPTY[0], EMPTY[1])
    mntbytes = b''.join(ent) + free_ent * (slots - len(ent))
    out[mnt:mnt + len(mntbytes)] = mntbytes

    for i, blob in enumerate(blobs):
        vbn = struct.unpack_from('<H', ent[i], 4)[0]
        byte = struct.unpack_from('<H', ent[i], 6)[0]
        o = (vbn - 1) * BLOCK + byte
        out[o:o + len(blob)] = blob

    return bytes(out)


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

    p = sub.add_parser('create', help='build a new library')
    p.add_argument('library')
    p.add_argument('-m', '--module', action='append', default=[],
                   metavar='NAME=FILE', help='a module by that name')
    p.add_argument('sources', nargs='*', help='one module per file, or one '
                                              'module per .MACRO with -P')
    p.add_argument('-P', '--per-macro', action='store_true',
                   help='split each source into one module per .MACRO '
                        'definition, rather than one module per file')

    args = ap.parse_args(argv[1:])

    if args.cmd == 'list':
        rc = 0
        for path in args.libraries:
            data = open_library(path)
            print('%s:' % path)
            for name, size, vbn, byte in module_sizes(data):
                print('  %-8s %6d bytes  block %d+%d' % (name, size, vbn, byte))
        return rc

    if args.cmd == 'check':
        rc = 0
        for path in args.libraries:
            data = open_library(path)
            bad = 0
            for name, _s, vbn, byte in entries(data):
                lines = module_at(data, vbn, byte)[1]
                if lines is None:
                    print('%s: %s does not decode' % (path, name))
                    bad += 1
            print('%s: %d modules, %d bad' % (path, len(entries(data)), bad))
            rc = rc or (1 if bad else 0)
        return rc

    if args.cmd == 'extract':
        data = open_library(args.library)
        names = args.names or [n for n, _s, _v, _b in entries(data)]
        if not os.path.isdir(args.outdir):
            os.makedirs(args.outdir)
        rc = 0
        for name in names:
            lines = read_module(data, name)
            if lines is None:
                print('%s: no module %s' % (args.library, name))
                rc = 1
                continue
            out = os.path.join(args.outdir, name + '.MAC')
            with open(out, 'wb') as fp:
                for line in lines:
                    fp.write(line + b'\r\n')
            print('%s -> %s (%d lines)' % (name, out, len(lines)))
        return rc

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

    with open(args.library, 'wb') as fp:
        fp.write(data)
    print('%s: %d modules, %d bytes' % (args.library, len(mods), len(data)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))