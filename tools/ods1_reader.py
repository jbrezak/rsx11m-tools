#!/usr/bin/env python3
"""
ods1_reader.py  -  ODS-1 / ODS-2 / Files-11 disk image reader
==============================================================
Automatically detects ODS-1 (RSX-11, RT-11) and ODS-2 (RSX-11M+, VMS) volumes.
Supports raw .dsk images and gzip-compressed .dsk.gz images.

Key ODS-2 differences handled here
------------------------------------
Homeblock
  STRUCLEV   at byte 12 (RSX-11M+ convention, value 0x0102)
             or byte 16 (VMS convention, value 0x0201)
  VOLNAM     12-byte ASCII at byte 14 (not RAD50 at byte 56)
  VOLOWN     UIC word at byte 30
  VOLPRO     protection word at byte 36
  CLUSTER    storage cluster factor at byte 46

File header fixed area (every field shifts +2 bytes vs ODS-1)
  ODS-1: [4-5]FID [6-7]SEQ [8-9]STRUCLEV [10-11]UIC [12-13]PROT [14-15]CHARS
  ODS-2: [4-5]FID [6-7]SEQ [8-9]FID_RVN  [10-11]STRUCLEV [12-13]UIC [14-15]PROT [16-17]CHARS
  (struct_lvl = 0x0201 or 0x0102 in ODS-2 headers)

Commands
--------
  info                        Volume homeblock details
  catalog                     Print file listing with all attributes
  extract <destdir> [db]      Extract newest files (all versions with --versions); update DB
  get <FID>                   Dump one file to stdout by FID number
  grep <pattern>              Regex grep across all text files
  sqlcatalog <catalog.db>     Build / rebuild SQLite catalog (no extraction)
"""

import struct, sys, os, gzip, re, sqlite3, hashlib, argparse, json
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict
from collections import deque

BLOCK = 512

# For .gz images we read at most this many bytes upfront to avoid loading
# a sparse 1 GB image entirely into RAM.  File headers fit well within 200 MB
# (IBMAPSIZ=15 → max 61 440 headers = 31 MB starting at LBN 31).
# Increase with --max-mb if you need to extract data beyond this boundary.
DEFAULT_MAX_MB_GZ = 1200

# ─────────────────────────── RAD50 ───────────────────────────────────────────

# ─────────────────────────── PDP-11 endianness note ─────────────────────────
#
# PDP-11 is little-endian for 16-bit words: the low byte is at the lower
# address.  For 32-bit (doubleword) values the architecture uses "middle-
# endian" (also called PDP-endian): the HIGH 16-bit word is stored at the
# LOWER address and the LOW 16-bit word at the HIGHER address; each word is
# itself little-endian.  So a 32-bit value 0xAABBCCDD in memory is:
#
#   offset+0  BB   (low byte of high word)
#   offset+1  AA   (high byte of high word)
#   offset+2  DD   (low byte of low word)
#   offset+3  CC   (high byte of low word)
#
# To reconstruct: val = (unpack_u16(offset) << 16) | unpack_u16(offset+2)
#
# Files-11 DWORDs that use this layout:
#   H.IBLB  (homeblock offset 2)  — index bitmap LBN          §5.1.2.2
#   F.HIBK  (UFAT offset 4)       — highest VBN allocated      §6.1.4
#   F.EFBK  (UFAT offset 8)       — end-of-file VBN            §6.1.5
#
# Retrieval pointer Format 1 (M.CTSZ=1, M.LBSZ=3, 4 bytes) is NOT a plain
# DWORD; it is a packed structure.  The spec text (§3.4.3.9) says:
#   byte 0 (1-based "byte 1"): LBN bits 23:16
#   byte 1 (1-based "byte 2"): count-1
#   bytes 2-3: LBN bits 15:0 (little-endian word)
# The spec diagram appears reversed because it draws words with the high byte
# on the left (big-endian display convention), not in memory order.
#
# ─────────────────────────────────────────────────────────────────────────────

RAD50 = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.?0123456789'

def rad50_word(w: int) -> str:
    c3 = w % 40;  w //= 40
    c2 = w % 40;  w //= 40
    c1 = w % 40
    return RAD50[c1] + RAD50[c2] + RAD50[c3]

def rad50(data: bytes) -> str:
    return ''.join(rad50_word(struct.unpack_from('<H', data, i)[0])
                   for i in range(0, len(data), 2)).rstrip()

# ─────────────────────────── disk I/O ─────────────────────────────────────────

class DiskImage:
    """
    In-memory disk image.  For .gz files the decompressed content is limited
    to max_mb megabytes (default 200) so we do not pull a sparse 1 GB image
    into RAM.  Blocks beyond the read window raise IndexError gracefully.
    """
    def __init__(self, path: str, max_mb: Optional[int] = None):
        is_gz = path.endswith('.gz')
        opener = gzip.open if is_gz else open
        limit = (max_mb or DEFAULT_MAX_MB_GZ) * 1024 * 1024 if is_gz else None
        with opener(path, 'rb') as f:
            self._data = f.read(limit) if limit else f.read()
        self.path = path
        self.total_blocks = len(self._data) // BLOCK
        self.truncated = bool(limit and len(self._data) == limit)

    def block(self, lbn: int) -> bytes:
        if lbn < 0 or lbn >= self.total_blocks:
            raise IndexError(f"LBN {lbn} out of range (loaded {self.total_blocks} blocks)")
        return self._data[lbn * BLOCK : (lbn + 1) * BLOCK]

# ─────────────────────────── protection / UIC ────────────────────────────────

# Protection: bit SET = access DENIED; bit order R(0) W(1) E(2) D(3)
_PROT_LETTERS = ['R', 'W', 'E', 'D']

def _nibble_allowed(nibble: int) -> str:
    return ''.join(c for i, c in enumerate(_PROT_LETTERS)
                   if not (nibble >> i & 1))

def decode_protection(word: int) -> Dict:
    s = (word >> 12) & 0xF
    o = (word >>  8) & 0xF
    g = (word >>  4) & 0xF
    w =  word        & 0xF
    sa, oa, ga, wa = (_nibble_allowed(x) for x in (s, o, g, w))
    return dict(
        raw=word,
        str=f"(SYS:{sa},OWN:{oa},GRP:{ga},WLD:{wa})",
        system_allowed=sa, owner_allowed=oa,
        group_allowed=ga,  world_allowed=wa,
        system_deny=s, owner_deny=o, group_deny=g, world_deny=w,
    )

def decode_uic(word: int) -> Dict:
    group  = (word >> 8) & 0xFF
    member =  word       & 0xFF
    return dict(group=group, member=member,
                str=f"[{group:03o},{member:03o}]")

# ─────────────────────────── file characteristics ────────────────────────────

_CHAR_FLAGS = {
    15: 'directory', 14: 'backlink', 11: 'markdelete',
     9: 'nobackup',   8: 'contiguous', 7: 'locked',
     6: 'badblock',   5: 'notrunc',
}

def decode_chars(word: int) -> Dict:
    d = {name: bool(word >> bit & 1) for bit, name in _CHAR_FLAGS.items()}
    d['raw'] = word
    return d


def decode_f_rtyp(byte_val: int) -> str:
    return {
        1: 'R.FIX',
        2: 'R.VAR',
        3: 'R.SEQ',
    }.get(byte_val, 'UNKNOWN')


def decode_f_ratt(byte_val: int) -> Dict:
    return {
        'raw': byte_val,
        # ODS-1 section 6.1.2 / FCS table A-11
        'fd_ftn': bool(byte_val & 0x01),  # bit 0
        'fd_cr':  bool(byte_val & 0x02),  # bit 1
        'fd_prn': bool(byte_val & 0x04),  # bit 2 (sequenced print control)
        'fd_blk': bool(byte_val & 0x08),  # bit 3
    }


def f_ratt_mnemonics(f_ratt: Dict) -> str:
    flags = []
    if f_ratt.get('fd_ftn'):
        flags.append('FD.FTN')
    if f_ratt.get('fd_cr'):
        flags.append('FD.CR')
    if f_ratt.get('fd_prn'):
        flags.append('FD.PRN')
    if f_ratt.get('fd_blk'):
        flags.append('FD.BLK')
    return '|'.join(flags)

# ─────────────────────────── date / time ─────────────────────────────────────

def _date(data: bytes, off: int) -> str:
    """7 ASCII bytes DDMMMYY → string or ''."""
    if off + 7 > len(data):
        return ''
    raw = data[off:off + 7]
    if not any(raw):
        return ''
    return raw.decode('ascii', errors='replace').strip()

def _time(data: bytes, off: int) -> str:
    """1 byte × 2 seconds → HH:MM:SS or ''."""
    if off >= len(data) or data[off] == 0:
        return ''
    s = data[off] * 2
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"

# ─────────────────────────── data structures ─────────────────────────────────

@dataclass
class Homeblock:
    ods_version: int        # 1 or 2
    ibmaplbn:    int
    ibmapsiz:    int
    hdr_base:    int
    maxfil:      int
    cluster:     int
    volname:     str
    volowner:    Dict
    volprot:     Dict
    checksum:    int
    checksum_ok: bool
    total_blocks: int

@dataclass
class RetrievalPointer:
    lbn:   int
    count: int
    vbn:   int

@dataclass
class FileHeader:
    hdr_lbn:        int
    ods_version:    int     # 1 or 2

    fid:            int
    fid_seq:        int
    fid_rvn:        int     # ODS-2 only; 0 for ODS-1
    struct_lvl:     int

    fname:          str
    fext:           str
    version:        int
    full_name:      str

    revision_count: int
    created_date:   str
    created_time:   str
    revised_date:   str
    revised_time:   str
    expiry_date:    str

    uic:            Dict
    protection:     Dict
    chars:          Dict

    ctsz:           int
    lbsz:           int
    map_words_used: int
    map_words_max:  int

    # FCS attributes in H.UFAT (ODS-1 spec §6.1)
    f_rtyp:         int
    f_rtyp_name:    str
    f_ratt:         Dict
    f_rsiz:         int

    eof_vbn:        int
    eof_byte:       int
    file_size:      int

    alloc_blocks:   int
    esegn:          int
    efid:           int
    efid_seq:       int

    retrieval:      List[RetrievalPointer]
    num_ext_hdrs:   int

    raw:            bytes = field(repr=False)

# ─────────────────────────── homeblock parser ────────────────────────────────

def parse_homeblock(disk: DiskImage) -> Homeblock:
    hb = disk.block(1)

    # ── ODS homeblock field layout (Files-11 ODS-1 spec §5.1.2) ─────────────
    #
    # H.IBSZ  [0-1]   word   Index file bitmap SIZE (blocks)
    # H.IBLB  [2-5]   dword  Index file bitmap LBN  — stored HIGH WORD FIRST:
    #                          bytes[2-3] = high 16 bits, bytes[4-5] = low 16 bits
    #                          (spec: "LBN stored with high order in first 16 bits")
    # H.FMAX  [6-7]   word   Maximum number of files
    # H.SBCL  [8-9]   word   Storage bitmap cluster factor
    # H.DVTY  [10-11] word   Device type
    # ── RSX-11M+ ODS-2 continues:
    # STRUCLEV[12-13] word   0x0102 (ODS-2 RSX-11M+) or 0x0201 (VMS ODS-2)
    # VOLNAM  [14-25] 12B    Volume name (ASCII)
    # VOLOWN  [30-31] word   Volume owner UIC
    # VOLPRO  [36-37] word   Volume protection mask
    # CLUSTER [46-47] word   Storage cluster factor (RSX-11M+ position)

    ibsz    = struct.unpack_from('<H', hb, 0)[0]          # bitmap SIZE
    iblb_hi = struct.unpack_from('<H', hb, 2)[0]          # bitmap LBN high word
    iblb_lo = struct.unpack_from('<H', hb, 4)[0]          # bitmap LBN low word
    ibmaplbn = (iblb_hi << 16) | iblb_lo                  # full 32-bit bitmap LBN
    ibmapsiz = ibsz

    # ── ODS version detection ────────────────────────────────────────────────
    # H.VLEV is at byte 12 for ODS-1, ODS-2 RSX-11M+, and (often) ODS-2 VMS
    struclev_12 = struct.unpack_from('<H', hb, 12)[0]
    struclev_16 = struct.unpack_from('<H', hb, 16)[0]

    if struclev_12 in (0x0201, 0x0102) or struclev_16 in (0x0201, 0x0102):
        ods_version = 2
        volname  = hb[14:26].rstrip(b'\x00').decode('ascii', errors='replace').strip()
        volowner = decode_uic(struct.unpack_from('<H', hb, 30)[0])
        volprot  = decode_protection(struct.unpack_from('<H', hb, 36)[0])
        cluster  = struct.unpack_from('<H', hb, 46)[0]
        maxfil   = ibmapsiz * BLOCK * 8
    else:
        # ODS-1: §5.1.2 field positions
        ods_version = 1
        maxfil   = struct.unpack_from('<H', hb,  6)[0]    # H.FMAX @b6
        cluster  = struct.unpack_from('<H', hb,  8)[0]    # H.SBCL @b8
        volowner = decode_uic(struct.unpack_from('<H', hb, 30)[0])   # H.VOWN @b30
        volprot  = decode_protection(struct.unpack_from('<H', hb, 36)[0])  # H.VPRO @b36 (RSX-11M+ extended)
        volname  = hb[14:26].rstrip(b'\x00').decode('ascii', errors='replace').strip()  # H.VNAM @b14

    # ── Homeblock checksum ────────────────────────────────────────────────────
    # ODS-1: H.CHK1 at byte 58 (word 29) covers words 0-28 (bytes 0-57)
    # ODS-2: first checksum at byte 120 (word 60) covers words 0-59
    if ods_version == 1:
        csum   = sum(struct.unpack_from('<H', hb, i)[0] for i in range(0, 58, 2)) & 0xFFFF
        stored = struct.unpack_from('<H', hb, 58)[0]
    else:
        csum   = sum(struct.unpack_from('<H', hb, i)[0] for i in range(0, 120, 2)) & 0xFFFF
        stored = struct.unpack_from('<H', hb, 120)[0]
    # RSX-11M+ stores plain running sum (stored == computed sum), not one's complement.
    ok     = (csum == stored)

    hdr_base = ibmaplbn + ibmapsiz if ibmaplbn else 3

    return Homeblock(
        ods_version=ods_version,
        ibmaplbn=ibmaplbn, ibmapsiz=ibmapsiz, hdr_base=hdr_base,
        maxfil=maxfil, cluster=cluster,
        volname=volname, volowner=volowner, volprot=volprot,
        checksum=stored, checksum_ok=ok,
        total_blocks=disk.total_blocks,
    )

# ─────────────────────────── retrieval pointer parser ─────────────────────────

def _parse_retrieval(raw: bytes, start: int, map_used: int,
                     ctsz: int, lbsz: int,
                     vbn_start: int = 1) -> Tuple[List[RetrievalPointer], int]:
    """
    Parse retrieval pointers from a map area.
    Supported formats (ctsz/lbsz):
      1/3 : [count-1 B][LBN_lo 2B][LBN_hi B]  → 4 bytes  (most common)
      2/3 : [count-1 2B][LBN_lo 2B][LBN_hi B] → 5 bytes
      1/2 : [count-1 B][LBN 2B]               → 3 bytes
    """
    ptrs  = []
    alloc = 0
    vbn   = vbn_start
    rp    = start
    end   = min(start + map_used * 2, BLOCK - 2)

    while rp < end:
        if ctsz == 1 and lbsz == 3:
            # PDP-11 middle-endian 32-bit value:
            # Packed 4-byte structure per §3.4.3.9 Format 1:
            #   byte 0: LBN bits 23:16
            #   byte 1: count-1
            #   bytes 2-3: LBN bits 15:0 (LE word)
            if rp + 4 > end: break
            lbn_hi = raw[rp]
            cnt    = raw[rp + 1] + 1
            lbn_lo = struct.unpack_from('<H', raw, rp + 2)[0]
            lbn    = (lbn_hi << 16) | lbn_lo
            rp    += 4
        elif ctsz == 2 and lbsz == 2:
            # §3.4.3.9 Format 2: count(2B LE) + LBN(2B LE) = 4 bytes
            if rp + 4 > end: break
            cnt = struct.unpack_from('<H', raw, rp)[0] + 1
            lbn = struct.unpack_from('<H', raw, rp + 2)[0]
            rp += 4
        elif ctsz == 2 and lbsz == 4:
            # §3.4.3.9 Format 3: count(2B LE) + LBN-lo(2B LE) + LBN-hi(2B LE)
            # Note: this format stores LBN as low-word-first (standard LE),
            # NOT middle-endian.  Listed for completeness; "never supported".
            if rp + 6 > end: break
            cnt    = struct.unpack_from('<H', raw, rp)[0] + 1
            lbn_lo = struct.unpack_from('<H', raw, rp + 2)[0]
            lbn_hi = raw[rp]
            lbn    = (lbn_hi << 16) | lbn_lo
            rp    += 6
        else:
            break

        # Keep sparse (hole) extents (lbn==0) so virtual file layout and
        # extracted byte counts stay correct. alloc counts physical blocks only.
        ptrs.append(RetrievalPointer(lbn=lbn, count=cnt, vbn=vbn))
        vbn += cnt
        if lbn != 0:
            alloc += cnt

    return ptrs, alloc


def _compute_file_size(eof_vbn: int, eof_byte: int,
                       retrieval: List[RetrievalPointer]) -> int:
    """
    Compute file size in bytes from EOF metadata with a retrieval-based fallback.

    F.FFBY is "first free byte" in the EOF block and may legally be 0..512.
    Some system files on this image have EOF metadata cleared (0/0) while
    retrieval pointers are valid; in that case fallback to full virtual length.
    """
    virtual_blocks = sum(rp.count for rp in retrieval)

    size = 0
    if eof_vbn > 0:
        ffby = min(max(eof_byte, 0), BLOCK)
        size = max(0, (eof_vbn - 1) * BLOCK + ffby)

    if size == 0 and virtual_blocks > 0:
        size = virtual_blocks * BLOCK

    return size

# ─────────────────────────── single header parser ─────────────────────────────

def _parse_one_header(raw: bytes, lbn: int) -> Optional[FileHeader]:
    """
    Parse one 512-byte Files-11 file header.

    Confirmed RSX-11M+ fixed-area layout (verified byte-by-byte from hex dump):
      byte 0:      H.IDOF  - ident area offset in words
      byte 1:      H.MPOF  - map area offset in words
      bytes 2-3:   H.FNUM  - file number (FID)    <- was wrongly read from bytes 4-5
      bytes 4-5:   H.FSEQ  - file sequence number
      bytes 6-7:   H.FLEV  - structure level (0x0101 for all RSX-11M+ headers)
      bytes 8-9:   H.FOWN  - owner UIC             <- was wrongly used as struclev
      bytes 10-11: H.FPRO  - protection word
      bytes 12-13: H.FCHA  - characteristics word
      bytes 14+:   extended fixed area (FAT block, present when id_off >= 14)
    """
    if len(raw) < BLOCK:
        return None

    id_off  = raw[0] * 2   # byte offset to identification area
    map_off = raw[1] * 2   # byte offset to map area

    # Leave room for the fixed area, identification fields, map header,
    # and the checksum word at the end of the block.
    if id_off < 28 or id_off + 35 > map_off or map_off + 10 > BLOCK - 2:
        return None

    # FID at bytes 2-3 (H.FNUM); sequence at bytes 4-5 (H.FSEQ)
    fid     = struct.unpack_from('<H', raw, 2)[0]
    fid_seq = struct.unpack_from('<H', raw, 4)[0]
    if fid == 0:
        return None

    # Structure level at bytes 6-7 (H.FLEV); any non-zero value = valid header
    struct_lvl  = struct.unpack_from('<H', raw, 6)[0]
    if struct_lvl == 0:
        return None
    ods_version = 2    # this volume is ODS-2 (RSX-11M+ BL87)
    fid_rvn     = 0

    # Fixed offsets confirmed for all headers on this volume
    uic_off, prot_off, char_off = 8, 10, 12

    uic   = decode_uic(struct.unpack_from('<H', raw, uic_off)[0])
    prot  = decode_protection(struct.unpack_from('<H', raw, prot_off)[0])
    chars = decode_chars(struct.unpack_from('<H', raw, char_off)[0])

    # ── Identification area ──────────────────────────────────────────────────
    # +0   6 B  filename RAD50 (3 words)
    # +6   2 B  file type / ext (1 word)
    # +8   2 B  version (signed)
    # +10  2 B  revision count
    # +12  7 B  creation date DDMMMYY
    # +19  1 B  creation time (x 2 seconds)
    # +20  7 B  revision date
    # +27  1 B  revision time
    # +28  7 B  expiry date
    i = id_off
    fname          = rad50(raw[i:i+6]).strip()
    fext           = rad50(raw[i+6:i+8]).strip()
    version        = struct.unpack_from('<h', raw, i+8)[0]
    revision_count = struct.unpack_from('<H', raw, i+10)[0]
    created_date   = _date(raw, i+12)
    created_time   = _time(raw, i+19)
    revised_date   = _date(raw, i+20)
    revised_time   = _time(raw, i+27)
    expiry_date    = _date(raw, i+28)

    full_name = fname + ('.' + fext if fext else '') + f';{version}'

    # ── Map area ─────────────────────────────────────────────────────────────
    # +0   ESEGN (1B), ERVN (1B)
    # +2   EFID[0] (2B) - extension file number
    # +4   EFID[1] (2B) - extension file sequence
    # +6   CTSZ (1B), LBSZ (1B)
    # +8   USE (1B) - words of retrieval data used   <- BYTE not WORD
    # +9   MAX (1B) - words of retrieval data max    <- BYTE not WORD
    # +10  retrieval pointers start here
    m = map_off
    esegn    = raw[m]
    efid, efid_seq = struct.unpack_from('<HH', raw, m + 2)
    ctsz, lbsz, map_used, map_max = raw[m + 6:m + 10]

    # H.UFAT starts at byte 14 in header area (spec §3.4.5).
    # FCS attribute layout in H.UFAT (spec §6.2):
    #   +0  F.RTYP  (1B)
    #   +1  F.RATT  (1B)
    #   +2  F.RSIZ  (2B)
    #   +4  F.HIBK  (4B, high-word first)
    #   +8  F.EFBK  (4B, high-word first)
    #   +12 F.FFBY  (2B)
    if len(raw) >= 28:
        f_rtyp = raw[14]
        f_ratt_raw = raw[15]
        f_rsiz = struct.unpack_from('<H', raw, 16)[0]

        # Keep available for diagnostics if needed.
        _f_hibk_hi = struct.unpack_from('<H', raw, 18)[0]
        _f_hibk_lo = struct.unpack_from('<H', raw, 20)[0]
        _f_hibk = (_f_hibk_hi << 16) | _f_hibk_lo

        efblk_hi = struct.unpack_from('<H', raw, 22)[0]
        efblk_lo = struct.unpack_from('<H', raw, 24)[0]
        eof_vbn  = (efblk_hi << 16) | efblk_lo
        eof_byte = struct.unpack_from('<H', raw, 26)[0]
    else:
        f_rtyp = 0
        f_ratt_raw = 0
        f_rsiz = 0
        eof_vbn  = 0
        eof_byte = 0

    f_rtyp_name = decode_f_rtyp(f_rtyp)
    f_ratt = decode_f_ratt(f_ratt_raw)
    # Retrieval pointers start at map+10 (after the 5-word map header)
    # Pointer format for CTSZ=1, LBSZ=3 (PDP-11 middle-endian):
    #   byte 0: lbn_hi (bits 23:16)
    #   byte 1: count-1
    #   bytes 2-3: lbn_lo (bits 15:0, little-endian)
    retrieval, alloc = _parse_retrieval(raw, m + 10, map_used, ctsz, lbsz)
    file_size = _compute_file_size(eof_vbn, eof_byte, retrieval)

    return FileHeader(
        hdr_lbn=lbn, ods_version=ods_version,
        fid=fid, fid_seq=fid_seq, fid_rvn=fid_rvn, struct_lvl=struct_lvl,
        fname=fname, fext=fext, version=version, full_name=full_name,
        revision_count=revision_count,
        created_date=created_date, created_time=created_time,
        revised_date=revised_date,  revised_time=revised_time,
        expiry_date=expiry_date,
        uic=uic, protection=prot, chars=chars,
        ctsz=ctsz, lbsz=lbsz,
        map_words_used=map_used, map_words_max=map_max,
        f_rtyp=f_rtyp, f_rtyp_name=f_rtyp_name,
        f_ratt=f_ratt, f_rsiz=f_rsiz,
        alloc_blocks=alloc,
        eof_vbn=eof_vbn, eof_byte=eof_byte, file_size=file_size,
        esegn=esegn, efid=efid, efid_seq=efid_seq,
        retrieval=retrieval, num_ext_hdrs=0,
        raw=raw,
    )

# ─────────────────────────── multi-extent chain ───────────────────────────────

def _resolve_by_fid(disk: DiskImage, hb: Homeblock,
                    fid: int) -> Optional[FileHeader]:
    if fid == 0:
        return None
    lbn = hb.hdr_base + fid - 1
    try:
        hdr = _parse_one_header(disk.block(lbn), lbn)
        return hdr if hdr is not None and hdr.fid == fid else None
    except IndexError:
        return None


def _follow_extension_chain(primary: FileHeader, resolve) -> FileHeader:
    """
    Walk the EFID chain and merge all extension-header retrieval pointers
    into the primary FileHeader.  EOF position lives in the primary only.
    Infinite-loop guard via visited set.
    """
    visited   = {primary.fid}
    current   = primary
    ext_count = 0
    next_vbn  = 1 + sum(rp.count for rp in primary.retrieval)

    while current.efid != 0 and current.efid not in visited:
        visited.add(current.efid)
        ext = resolve(current.efid)
        if ext is None:
            break
        m = ext.raw[1] * 2
        ext_ptrs, ext_alloc = _parse_retrieval(
            ext.raw, m + 10, ext.map_words_used,
            primary.ctsz, primary.lbsz, next_vbn)
        primary.retrieval.extend(ext_ptrs)
        primary.alloc_blocks += ext_alloc
        next_vbn += sum(rp.count for rp in ext_ptrs)
        ext_count += 1
        current = ext

    primary.num_ext_hdrs = ext_count
    return primary

# ─────────────────────────── ODS-2 directory parser ──────────────────────────

def parse_directory_data(raw_bytes: bytes):
    """
    Parse RSX-11M+ ODS-2 directory file data.
    Returns list of (name_str, version_int, fid_num, fid_seq, fid_rvn).

    RSX-11M+ uses FIXED 16-byte RAD50 directory entries (confirmed from hex
    dump of 000000.DIR at LBN 1065971).  Each entry is exactly 8 words:
      word 0 (bytes  0-1):  FID file number
      word 1 (bytes  2-3):  FID sequence
      word 2 (bytes  4-5):  FID RVN
      word 3 (bytes  6-7):  filename chars 1-3 (RAD50)
      word 4 (bytes  8-9):  filename chars 4-6 (RAD50)
      word 5 (bytes 10-11): filename chars 7-9 (RAD50)
      word 6 (bytes 12-13): file type / extension (RAD50)
      word 7 (bytes 14-15): version number (signed integer)
    No block-size prefix word.  Caller passes data trimmed to file_size bytes.
    """
    entries = []
    off = 0
    while off + 16 <= len(raw_bytes):
        fid_num = struct.unpack_from('<H', raw_bytes, off)[0]
        fid_seq = struct.unpack_from('<H', raw_bytes, off + 2)[0]
        fid_rvn = struct.unpack_from('<H', raw_bytes, off + 4)[0]
        w1      = struct.unpack_from('<H', raw_bytes, off + 6)[0]
        w2      = struct.unpack_from('<H', raw_bytes, off + 8)[0]
        w3      = struct.unpack_from('<H', raw_bytes, off + 10)[0]
        wt      = struct.unpack_from('<H', raw_bytes, off + 12)[0]
        version = struct.unpack_from('<h', raw_bytes, off + 14)[0]
        off    += 16
        if fid_num == 0:
            continue
        fname = (rad50_word(w1) + rad50_word(w2) + rad50_word(w3)).rstrip()
        ftype = rad50_word(wt).rstrip()
        name  = fname + ('.' + ftype if ftype else '')
        entries.append((name, version, fid_num, fid_seq, fid_rvn))
    return entries


def build_dir_tree(disk, hb, headers: list) -> dict:
    """
    Walk the Files-11 directory tree from FID 4 (000000.DIR = MFD).

    Per §4.1 directories are just files and may be nested to arbitrary depth.
    This BFS walk handles both the conventional two-level UFD layout AND deep
    hierarchies created with --deep-dirs.

    Returns dict: fid_num -> relative extraction path (no leading slash).
      Directories end with '/'.
      Non-DIR entries in the MFD (system files) go into '_system/'.
      FIDs not reachable from the tree are placed in '_unlinked/'.
    """
    fid_to_hdr  = {h.fid: h for h in headers}
    fid_to_path: dict = {}

    mfd_hdr = fid_to_hdr.get(4)
    if mfd_hdr is None:
        return fid_to_path

    fid_to_path[4] = '000000/'

    # BFS queue: (dir_fid, path_prefix_for_children, is_mfd)
    # path_prefix is prepended to each child's name.
    visited_dirs: set = {4}
    queue: deque = deque([(4, '', True)])

    while queue:
        dir_fid, prefix, is_mfd = queue.popleft()
        dir_hdr = fid_to_hdr.get(dir_fid)
        if dir_hdr is None:
            continue

        try:
            entries = parse_directory_data(read_file(disk, dir_hdr))
        except Exception:
            continue

        for (fname, fver, ffid, fseq, frvn) in entries:
            if ffid == 0:
                continue

            if fname.upper().endswith('.DIR'):
                dir_name = fname[:-4].lower()          # strip .DIR suffix
                dir_path = prefix + dir_name + '/'
                fid_to_path.setdefault(ffid, dir_path)
                if ffid not in visited_dirs:
                    visited_dirs.add(ffid)
                    queue.append((ffid, dir_path, False))
            elif is_mfd:
                # Non-directory entry seen directly in MFD → system file
                fid_to_path.setdefault(
                    ffid, '_system/' + f'{fname};{fver}'.lower()
                )
            else:
                fid_to_path.setdefault(
                    ffid, prefix + f'{fname};{fver}'.lower()
                )

    return fid_to_path


# ─────────────────────────── index file scan ─────────────────────────────────

def scan_volume(disk: DiskImage, hb: Homeblock) -> List[FileHeader]:
    """Read header slots mapped by INDEXF.SYS, in file-number order."""
    limit = min(hb.maxfil, hb.ibmapsiz * BLOCK * 8)
    index = _resolve_by_fid(disk, hb, 1)
    if index is not None and index.fname == 'INDEXF' and index.fext == 'SYS':
        _follow_extension_chain(index, lambda fid: _resolve_by_fid(disk, hb, fid))
        # VBNs before the header slots cover the boot block, homeblock,
        # and index bitmap.
        first_vbn = 3 + hb.ibmapsiz
        slots = (
            (vbn - first_vbn + 1, rp.lbn + vbn - rp.vbn)
            for rp in index.retrieval if rp.lbn != 0
            for vbn in range(max(rp.vbn, first_vbn),
                             min(rp.vbn + rp.count, first_vbn + limit))
        )
    else:
        # Recover contiguous headers when the index header is unreadable.
        slots = ((i + 1, hb.hdr_base + i) for i in range(limit))

    headers: Dict[int, FileHeader] = {}
    for fid, lbn in slots:
        if not 0 <= lbn < disk.total_blocks:
            continue
        hdr = _parse_one_header(disk.block(lbn), lbn)
        if hdr is not None and hdr.fid == fid:
            hdr.ods_version = hb.ods_version
            headers[fid] = hdr

    return [_follow_extension_chain(hdr, headers.get)
            for _, hdr in sorted(headers.items()) if hdr.esegn == 0]


# ─────────────────────────── file data reader ─────────────────────────────────

def read_file(disk: DiskImage, hdr: FileHeader) -> bytes:
    chunks = []
    for rp in hdr.retrieval:
        if rp.count <= 0:
            continue
        if rp.lbn == 0:
            chunks.append(b'\x00' * (rp.count * BLOCK))
            continue
        for i in range(rp.count):
            try:
                chunks.append(disk.block(rp.lbn + i))
            except IndexError:
                break
    data = b''.join(chunks)
    if hdr.file_size > 0:
        data = data[:hdr.file_size]
    return data


def _convert_var_fdcr_to_stream(hdr: FileHeader, data: bytes) -> bytes:
    """
        Convert ODS/FCS variable-record file (R.VAR + FD.CR) to a text stream:
      - strip 2-byte record length prefixes
      - strip per-record odd-byte pad
      - if FD.BLK is set, honor 0xFFFF end-of-block marker and skip dead space
            - append LF (0x0A) after each record
    """
    if hdr.f_rtyp_name != 'R.VAR' or not hdr.f_ratt.get('fd_cr'):
        return data

    out = bytearray()
    p = 0
    n = len(data)
    blk_mode = bool(hdr.f_ratt.get('fd_blk'))

    while p + 2 <= n:
        cnt = struct.unpack_from('<h', data, p)[0]
        p += 2

        # FD.BLK mode: 0xFFFF marks no more records in this block.
        if blk_mode and cnt == -1:
            p = ((p + (BLOCK - 1)) // BLOCK) * BLOCK
            continue

        if cnt < 0:
            break

        if p + cnt > n:
            break

        if cnt:
            out.extend(data[p:p + cnt])
        p += cnt

        if cnt & 1:
            p += 1

        out.append(0x0A)  # LF

    return bytes(out)


def file_bytes_for_output(disk: DiskImage, hdr: FileHeader) -> bytes:
    raw = read_file(disk, hdr)
    return _convert_var_fdcr_to_stream(hdr, raw)

# ─────────────────────────── SQLite schema ────────────────────────────────────

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS volume (
    id              INTEGER PRIMARY KEY,
    image_path      TEXT NOT NULL,
    ods_version     INTEGER,
    volume_name     TEXT,
    ibmaplbn        INTEGER,
    ibmapsiz        INTEGER,
    hdr_base        INTEGER,
    maxfil          INTEGER,
    cluster         INTEGER,
    total_blocks    INTEGER,
    vol_owner_uic   TEXT,
    vol_protection  TEXT,
    homeblock_ok    INTEGER
);

CREATE TABLE IF NOT EXISTS files (
    -- identity
    fid             INTEGER NOT NULL,
    fid_seq         INTEGER NOT NULL,
    fid_rvn         INTEGER,          -- ODS-2: relative volume number
    struct_lvl      INTEGER,          -- 0x0101=ODS-1, 0x0201/0x0102=ODS-2
    ods_version     INTEGER,          -- 1 or 2
    hdr_lbn         INTEGER,

    -- name
    fname           TEXT,
    fext            TEXT,
    version         INTEGER,
    full_name       TEXT,

    -- access control
    uic_group       INTEGER,
    uic_member      INTEGER,
    uic_str         TEXT,
    prot_raw        INTEGER,
    prot_str        TEXT,
    prot_system     TEXT,
    prot_owner      TEXT,
    prot_group      TEXT,
    prot_world      TEXT,

    -- characteristics
    chars_raw       INTEGER,
    is_directory    INTEGER,
    is_backlink     INTEGER,
    is_markdelete   INTEGER,
    is_nobackup     INTEGER,
    is_contiguous   INTEGER,
    is_locked       INTEGER,
    is_badblock     INTEGER,
    is_notrunc      INTEGER,

    -- dates & times
    created_date    TEXT,
    created_time    TEXT,
    revised_date    TEXT,
    revised_time    TEXT,
    expiry_date     TEXT,
    revision_count  INTEGER,

    -- allocation
    f_rtyp          INTEGER,
    f_rtyp_str      TEXT,
    f_ratt          INTEGER,
    f_ratt_str      TEXT,
    f_ratt_ftn      INTEGER,
    f_ratt_cr       INTEGER,
    f_ratt_prn      INTEGER,
    f_ratt_blk      INTEGER,
    f_rsiz          INTEGER,
    eof_vbn         INTEGER,
    eof_byte        INTEGER,
    file_size_bytes INTEGER,
    alloc_blocks    INTEGER,
    num_ext_hdrs    INTEGER,
    ctsz            INTEGER,
    lbsz            INTEGER,
    map_words_used  INTEGER,
    map_words_max   INTEGER,
    esegn           INTEGER,
    efid            INTEGER,
    efid_seq        INTEGER,

    retrieval_json  TEXT,

    -- content / extraction
    sha256          TEXT,
    is_text         INTEGER,
    content         TEXT,
    extracted_path  TEXT,

    PRIMARY KEY (fid, fid_seq)
);

CREATE INDEX IF NOT EXISTS idx_fname    ON files(fname, fext);
CREATE INDEX IF NOT EXISTS idx_fullname ON files(full_name);
CREATE INDEX IF NOT EXISTS idx_sha256   ON files(sha256);
CREATE INDEX IF NOT EXISTS idx_dir      ON files(is_directory);
CREATE INDEX IF NOT EXISTS idx_created  ON files(created_date);
CREATE INDEX IF NOT EXISTS idx_extpath  ON files(extracted_path);
CREATE INDEX IF NOT EXISTS idx_exthdrs  ON files(num_ext_hdrs);

CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    full_name, content,
    content    = files,
    content_rowid = fid
);
"""

def open_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)

    # Lightweight migration for existing DBs created before new columns existed.
    existing_cols = {
        row['name']
        for row in conn.execute("PRAGMA table_info(files)")
    }
    required_cols = {
        'f_rtyp': 'INTEGER',
        'f_rtyp_str': 'TEXT',
        'f_ratt': 'INTEGER',
        'f_ratt_str': 'TEXT',
        'f_ratt_ftn': 'INTEGER',
        'f_ratt_cr': 'INTEGER',
        'f_ratt_prn': 'INTEGER',
        'f_ratt_blk': 'INTEGER',
        'f_rsiz': 'INTEGER',
    }
    for col, typ in required_cols.items():
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE files ADD COLUMN {col} {typ}")

    conn.commit()
    return conn

def upsert_volume(conn: sqlite3.Connection, disk: DiskImage, hb: Homeblock):
    conn.execute('DELETE FROM volume')
    conn.execute('''
        INSERT INTO volume
          (image_path,ods_version,volume_name,ibmaplbn,ibmapsiz,hdr_base,
           maxfil,cluster,total_blocks,vol_owner_uic,vol_protection,homeblock_ok)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''', (
        disk.path, hb.ods_version, hb.volname,
        hb.ibmaplbn, hb.ibmapsiz, hb.hdr_base,
        hb.maxfil, hb.cluster, hb.total_blocks,
        hb.volowner['str'], hb.volprot['str'], int(hb.checksum_ok),
    ))
    conn.commit()

def _file_row(hdr: FileHeader, sha256='', is_text=0,
              content='', extracted_path='') -> dict:
    rjson = json.dumps([{'lbn': r.lbn, 'count': r.count, 'vbn': r.vbn}
                        for r in hdr.retrieval])
    return dict(
        fid=hdr.fid, fid_seq=hdr.fid_seq, fid_rvn=hdr.fid_rvn,
        struct_lvl=hdr.struct_lvl, ods_version=hdr.ods_version,
        hdr_lbn=hdr.hdr_lbn,
        fname=hdr.fname, fext=hdr.fext, version=hdr.version,
        full_name=hdr.full_name,
        uic_group=hdr.uic['group'], uic_member=hdr.uic['member'],
        uic_str=hdr.uic['str'],
        prot_raw=hdr.protection['raw'], prot_str=hdr.protection['str'],
        prot_system=hdr.protection['system_allowed'],
        prot_owner=hdr.protection['owner_allowed'],
        prot_group=hdr.protection['group_allowed'],
        prot_world=hdr.protection['world_allowed'],
        chars_raw=hdr.chars['raw'],
        is_directory=int(hdr.chars['directory']),
        is_backlink=int(hdr.chars['backlink']),
        is_markdelete=int(hdr.chars['markdelete']),
        is_nobackup=int(hdr.chars['nobackup']),
        is_contiguous=int(hdr.chars['contiguous']),
        is_locked=int(hdr.chars['locked']),
        is_badblock=int(hdr.chars['badblock']),
        is_notrunc=int(hdr.chars['notrunc']),
        created_date=hdr.created_date, created_time=hdr.created_time,
        revised_date=hdr.revised_date,  revised_time=hdr.revised_time,
        expiry_date=hdr.expiry_date, revision_count=hdr.revision_count,
        f_rtyp=hdr.f_rtyp,
        f_rtyp_str=hdr.f_rtyp_name,
        f_ratt=hdr.f_ratt['raw'],
        f_ratt_str=f_ratt_mnemonics(hdr.f_ratt),
        f_ratt_ftn=int(hdr.f_ratt['fd_ftn']),
        f_ratt_cr=int(hdr.f_ratt['fd_cr']),
        f_ratt_prn=int(hdr.f_ratt['fd_prn']),
        f_ratt_blk=int(hdr.f_ratt['fd_blk']),
        f_rsiz=hdr.f_rsiz,
        eof_vbn=hdr.eof_vbn, eof_byte=hdr.eof_byte,
        file_size_bytes=hdr.file_size, alloc_blocks=hdr.alloc_blocks,
        num_ext_hdrs=hdr.num_ext_hdrs,
        ctsz=hdr.ctsz, lbsz=hdr.lbsz,
        map_words_used=hdr.map_words_used, map_words_max=hdr.map_words_max,
        esegn=hdr.esegn, efid=hdr.efid, efid_seq=hdr.efid_seq,
        retrieval_json=rjson,
        sha256=sha256, is_text=is_text,
        content=content if is_text else None,
        extracted_path=extracted_path,
    )

def upsert_file(conn: sqlite3.Connection, row: dict):
    cols = list(row.keys())
    ph   = ','.join('?' * len(cols))
    upd  = ','.join(f"{c}=excluded.{c}" for c in cols
                    if c not in ('fid', 'fid_seq'))
    conn.execute(
        f"INSERT INTO files ({','.join(cols)}) VALUES ({ph})\n"
        f"ON CONFLICT(fid,fid_seq) DO UPDATE SET {upd}",
        list(row.values()))

def rebuild_fts(conn: sqlite3.Connection):
    try:
        conn.execute("INSERT INTO files_fts(files_fts) VALUES('rebuild')")
    except Exception:
        pass
    conn.commit()

# ─────────────────────────── CLI commands ─────────────────────────────────────

def _flags(h: FileHeader) -> str:
    f = ''
    if h.chars['directory']:  f += 'D'
    if h.chars['markdelete']: f += 'M'
    if h.chars['nobackup']:   f += 'N'
    if h.chars['contiguous']: f += 'C'
    if h.chars['locked']:     f += 'L'
    if h.num_ext_hdrs:        f += f'+{h.num_ext_hdrs}x'
    return f


def cmd_info(disk, hb):
    trunc = f"  [WARNING: image read limited to {disk.total_blocks * BLOCK // (1024*1024)} MB — use --max-mb for more]" \
            if disk.truncated else ''
    print(f"\n{'═'*64}")
    print(f"  Image         : {disk.path}")
    print(f"  Loaded blocks : {disk.total_blocks:,}  ({disk.total_blocks*BLOCK:,} bytes)")
    if trunc: print(trunc)
    print(f"  ODS version   : {hb.ods_version}")
    print(f"  Volume name   : {hb.volname!r}")
    print(f"  Volume owner  : {hb.volowner['str']}")
    print(f"  Volume prot   : {hb.volprot['str']}")
    print(f"  Index bitmap  : LBN {hb.ibmaplbn}, {hb.ibmapsiz} block(s)")
    print(f"  Header base   : LBN {hb.hdr_base}")
    print(f"  Max files     : {hb.maxfil:,}  (from bitmap capacity)")
    print(f"  Cluster       : {hb.cluster}")
    print(f"  Homeblock ck  : {'OK' if hb.checksum_ok else 'BAD (0x%04X)' % hb.checksum}")
    print(f"{'═'*64}\n")


def cmd_catalog(disk, hb, headers):
    cmd_info(disk, hb)
    hdr_line = (f"  {'FID':>5}  {'Filename':<26}  {'Bytes':>9}  "
                f"{'LBN0':>7}  {'Owner':<10}  {'Protection':<32}  "
                f"{'Created':<8}  Fl")
    print(hdr_line)
    print('  ' + '─' * (len(hdr_line) - 2))
    for h in sorted(headers, key=lambda x: x.fid):
        lbn0 = next((rp.lbn for rp in h.retrieval if rp.lbn != 0), 0)
        print(f"  {h.fid:5d}  {h.full_name:<26}  {h.file_size:>9,}"
              f"  {lbn0:>7}  {h.uic['str']:<10}  {h.protection['str']:<32}"
              f"  {h.created_date:<8}  {_flags(h)}")
    ods2 = hb.ods_version == 2
    print(f"\n  {len(headers)} primary file(s)  "
          f"({'ODS-2' if ods2 else 'ODS-1'}  "
          f"{sum(1 for h in headers if h.num_ext_hdrs)} with extension chain(s))\n")


def cmd_extract(disk, hb, headers, dest, conn=None, versions=False):
    os.makedirs(dest, exist_ok=True)

    # Build directory tree from MFD -> UFD traversal
    print("[*] Building directory tree ...")
    dir_tree = build_dir_tree(disk, hb, headers)
    n_mapped = sum(1 for h in headers if h.fid in dir_tree and not dir_tree[h.fid].endswith('/'))
    n_dirs   = sum(1 for h in headers if h.fid in dir_tree and     dir_tree[h.fid].endswith('/'))
    n_unlink = sum(1 for h in headers if h.fid not in dir_tree)
    print(f"    {n_mapped} files mapped  |  {n_dirs} directories  |  {n_unlink} unlinked")

    print(f"[*] Extracting to {dest}/")
    # Select before writing: index/FID order is unrelated to version order.
    candidates = []
    for h in headers:
        rel = dir_tree.get(h.fid)
        if rel is None:
            rel = f"_unlinked/{h.fid}_{h.full_name.replace('/', '_').lower()}"
        candidates.append((h, rel))
    if not versions:
        latest = {}
        directories = []
        for h, rel in candidates:
            if rel.endswith('/'):
                directories.append((h, rel))
                continue
            base = rel.rsplit(';', 1)[0]
            # Group unlinked versions by their owning UIC and original name.
            key = (h.uic["group"], h.uic["member"], h.fname.lower(), h.fext.lower()) if rel.startswith("_unlinked/") else base
            version = int(rel.rsplit(';', 1)[1]) if ';' in rel else h.version
            if key not in latest or version > latest[key][0]:
                latest[key] = (version, h, base)
        candidates = directories + [(h, rel) for _, h, rel in latest.values()]
    extracted = skipped = 0
    for h, selected_path in sorted(candidates, key=lambda item: item[0].fid):
        rel_path = selected_path

        # .DIR entries map to folder paths (ending '/') — create the folder but
        # don't try to write file content to the directory path itself.
        if rel_path.endswith('/'):
            os.makedirs(os.path.join(dest, rel_path), exist_ok=True)
            skipped += 1
            continue

        fpath = os.path.join(dest, rel_path)
        os.makedirs(os.path.dirname(fpath), exist_ok=True)

        # Raw data trimmed to file_size, with optional FCS text-stream conversion.
        data = file_bytes_for_output(disk, h)
        with open(fpath, 'wb') as f:
            f.write(data)
        extracted += 1

        sha = hashlib.sha256(data).hexdigest()
        try:    text = data.decode('ascii', errors='replace'); is_text = 1
        except: text = '';                                     is_text = 0
        abspath = os.path.abspath(fpath)
        ext_note = f" +{h.num_ext_hdrs}ext" if h.num_ext_hdrs else ''
        print(f"    FID {h.fid:5d}  {h.full_name:<28}  {len(data):>9,} B{ext_note:6s}  -> {rel_path}")
        if conn:
            upsert_file(conn, _file_row(h, sha, is_text, text, abspath))
    if conn:
        rebuild_fts(conn)
        conn.commit()
    print(f"[*] Done. {extracted} files extracted, {skipped} directory entries skipped.")


def cmd_get(disk, headers, fid_str):
    try:
        target = int(fid_str)
    except ValueError:
        sys.exit("[!] FID must be an integer")
    for h in headers:
        if h.fid == target:
            data = read_file(disk, h)
            data = file_bytes_for_output(disk, h)
            print(f"─── {h.full_name}  ({len(data):,} B  "
                  f"| ODS-{h.ods_version}  | {h.num_ext_hdrs} ext hdr(s)  "
                  f"| alloc {h.alloc_blocks} blk) ───")
            print(f"    Owner: {h.uic['str']}  Prot: {h.protection['str']}")
            print(f"    Created: {h.created_date} {h.created_time}"
                  f"  Revised: {h.revised_date} {h.revised_time}"
                  f"  Rev#: {h.revision_count}")
            print(f"    Retrieval ({len(h.retrieval)} pointer(s)):")
            for rp in h.retrieval:
                print(f"      VBN {rp.vbn:6d}-{rp.vbn+rp.count-1:<6d}"
                      f"  →  LBN {rp.lbn:7d}-{rp.lbn+rp.count-1:<7d}"
                      f"  [{rp.count} block(s)]")
            print()
            print(data.decode('ascii', errors='replace'))
            return
    sys.exit(f"[!] FID {fid_str} not found")


def cmd_grep(disk, headers, pattern):
    rx = re.compile(pattern, re.IGNORECASE)
    total = 0
    for h in sorted(headers, key=lambda x: x.fid):
        data = file_bytes_for_output(disk, h)
        try:
            text = data.decode('ascii', errors='replace')
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                print(f"{h.full_name}:{lineno}: {line.rstrip()}")
                total += 1
    print(f"\n[*] {total} match(es) for /{pattern}/i")


def cmd_sqlcatalog(disk, hb, headers, dbpath):
    conn = open_db(dbpath)
    upsert_volume(conn, disk, hb)
    print(f"[*] Building catalog → {dbpath}  ({len(headers)} file(s))")
    for h in sorted(headers, key=lambda x: x.fid):
        data = file_bytes_for_output(disk, h)
        sha  = hashlib.sha256(data).hexdigest()
        try:    text = data.decode('ascii', errors='replace'); is_text = 1
        except: text = '';                                     is_text = 0
        upsert_file(conn, _file_row(h, sha, is_text, text, ''))
    rebuild_fts(conn)
    conn.commit()
    conn.close()
    print(f"[*] Done.  Useful queries:")
    print(f"    SELECT fid,full_name,file_size_bytes,uic_str,prot_str,")
    print(f"           created_date,num_ext_hdrs,ods_version FROM files ORDER BY fid;")
    print(f"    SELECT full_name FROM files_fts WHERE files_fts MATCH 'SYSGEN';")
    print(f"    SELECT fid,full_name,num_ext_hdrs,retrieval_json FROM files WHERE num_ext_hdrs>0;")
    print(f"    SELECT full_name,extracted_path FROM files WHERE extracted_path!='';")

# ─────────────────────────── main ─────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description='ODS-1 / ODS-2 / Files-11 disk image reader')
    ap.add_argument('image',   help='Disk image (.dsk or .dsk.gz)')
    ap.add_argument('command',
                    choices=['info','catalog','extract','get','grep','sqlcatalog'])
    ap.add_argument('args', nargs='*', metavar='ARG')
    ap.add_argument('--max-mb', type=int, default=None,
                    help=f'Max MB to read from .gz image '
                         f'(default {DEFAULT_MAX_MB_GZ}; increase for large disks)')
    ap.add_argument('--versions', action='store_true',
                    help='extract all versions with explicit ;n suffixes (default: newest only)')
    a = ap.parse_args()

    disk = DiskImage(a.image, max_mb=a.max_mb)
    print(f"[*] Loaded {disk.total_blocks:,} blocks  ({disk.total_blocks * BLOCK:,} bytes)"
          + ("  [truncated]" if disk.truncated else ""))

    hb      = parse_homeblock(disk)
    if a.command == 'info':
        cmd_info(disk, hb)
        return

    headers = scan_volume(disk, hb)
    if a.command == 'catalog':
        cmd_catalog(disk, hb, headers)

    elif a.command == 'extract':
        dest   = a.args[0] if a.args     else 'extracted'
        dbpath = a.args[1] if len(a.args) > 1 else os.path.join(dest, 'catalog.db')
        os.makedirs(dest, exist_ok=True)
        conn   = open_db(dbpath)
        upsert_volume(conn, disk, hb)
        cmd_extract(disk, hb, headers, dest, conn, versions=a.versions)
        conn.close()
        print(f"[*] DB with extraction paths: {dbpath}")

    elif a.command == 'get':
        if not a.args: ap.error('get requires a FID number')
        cmd_get(disk, headers, a.args[0])

    elif a.command == 'grep':
        if not a.args: ap.error('grep requires a pattern')
        cmd_grep(disk, headers, a.args[0])

    elif a.command == 'sqlcatalog':
        dbpath = a.args[0] if a.args else 'catalog.db'
        cmd_sqlcatalog(disk, hb, headers, dbpath)

if __name__ == '__main__':
    main()
