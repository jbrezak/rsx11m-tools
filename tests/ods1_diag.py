#!/usr/bin/env python3
"""
ods1_diag.py — Identify the format of a disk image and dump key
structural information to guide parser development.

Correctly handles:
  ODS-1           (RSX-11, RT-11)  : STRUCLEV=0x0101 @ homeblock byte 12
  ODS-2 RSX-11M+  (this disk)      : STRUCLEV=0x0102 @ homeblock byte 12
  ODS-2 VMS                        : STRUCLEV=0x0201 @ homeblock byte 12 or 16

ODS-1 homeblock field positions (§5.1.2):
  H.IBSZ  bytes  0-1   bitmap size
  H.IBLB  bytes  2-5   bitmap LBN (high word first)
  H.FMAX  bytes  6-7   max files
  H.SBCL  bytes  8-9   cluster factor
  H.DVTY  bytes 10-11  device type
  H.VLEV  bytes 12-13  structure level (0x0101 = ODS-1)
  H.VNAM  bytes 14-25  volume name (12-byte ASCII)
  H.VOWN  bytes 30-31  volume owner UIC
  H.VPRO  bytes 32-33  volume protection
  H.CHK1  bytes 58-59  first checksum (words 0-28)
  H.CHK2  bytes 510-511 second checksum (words 0-254)

Usage:  python3 ods1_diag.py <image.dsk[.gz]>
"""

import sys, struct, gzip, os, argparse
from collections import Counter
from pathlib import Path

# Allow running from any directory.
# ods1_reader.py is in tools/ (or next to this script, when it is copied elsewhere).
_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here))
sys.path.insert(0, str(_here.parent / "tools"))
import ods1_reader as reader  # noqa: E402

BLOCK        = 512
PROBE_BLOCKS = 200   # covers first 100 KB; hdr_base dump uses full IBLB offset

RAD50 = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.?0123456789'

def r50w(w):
    c3 = w % 40; w //= 40
    c2 = w % 40; w //= 40
    c1 = w % 40
    return RAD50[c1] + RAD50[c2] + RAD50[c3]

def rad50(b):
    return ''.join(r50w(struct.unpack_from('<H', b, i)[0])
                   for i in range(0, len(b), 2))

def hexdump(data, offset=0, rows=4):
    for r in range(rows):
        base = r * 16
        if base >= len(data): break
        chunk = data[base:base + 16]
        hex_  = ' '.join(f'{b:02X}' for b in chunk)
        asc   = ''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)
        print(f"  {offset+base:06X}: {hex_:<48}  {asc}")

def checksum_result(block, word_start=0, word_end=60, stored_word=60):
    csum = 0
    for i in range(word_start * 2, word_end * 2, 2):
        csum = (csum + struct.unpack_from('<H', block, i)[0]) & 0xFFFF
    stored = struct.unpack_from('<H', block, stored_word * 2)[0]
    # RSX-11M+ stores plain running sum (stored == computed sum), not one's complement.
    ok = (csum == stored)
    return ok, csum, stored


def _slvl_name(v):
    return {0x0101: 'ODS-1', 0x0201: 'ODS-2/VMS', 0x0102: 'ODS-2/RSX'}.get(v, 'unknown')


def probe_homeblock(block, lbn):
    # H.IBSZ [0-1] = bitmap SIZE; H.IBLB [2-5] = bitmap LBN (HIGH WORD FIRST)
    ibmapsiz = struct.unpack_from('<H', block, 0)[0]
    iblb_hi  = struct.unpack_from('<H', block, 2)[0]
    iblb_lo  = struct.unpack_from('<H', block, 4)[0]
    ibmaplbn = (iblb_hi << 16) | iblb_lo

    # H.VLEV is at byte 12 for both ODS-1 and ODS-2 RSX-11M+
    # ODS-2 VMS also stores struclev at byte 16
    slvl12 = struct.unpack_from('<H', block, 12)[0]
    slvl16 = struct.unpack_from('<H', block, 16)[0]

    is_ods2_rsx = slvl12 == 0x0102
    is_ods2_vms = slvl12 == 0x0201 or slvl16 == 0x0201
    is_ods1     = slvl12 == 0x0101
    plausible   = is_ods1 or is_ods2_rsx or is_ods2_vms

    # Checksum: ODS-1 H.CHK1 at byte 58 (words 0-28); ODS-2 at byte 120 (words 0-59)
    if is_ods1:
        ok1, csum1, stored1 = checksum_result(block, 0, 29, 29)   # H.CHK1 at word 29
        ok2, csum2, stored2 = checksum_result(block, 0, 255, 255)  # H.CHK2 at word 255
    else:
        ok1, csum1, stored1 = checksum_result(block, 0, 60, 60)    # ODS-2 position
        ok2, csum2, stored2 = checksum_result(block, 1, 255, 255)

    print(f"\n  LBN {lbn} as homeblock:")
    tag12 = ''
    if is_ods1:     tag12 = '  *** ODS-1 match'
    if is_ods2_rsx: tag12 = '  *** ODS-2 RSX-11M+ match'
    if is_ods2_vms and slvl12 == 0x0201: tag12 = '  *** ODS-2 VMS match'
    print(f"    H.VLEV @b12             : 0x{slvl12:04X}  {_slvl_name(slvl12)}{tag12}")
    if slvl16 != slvl12:
        tag16 = '  *** ODS-2 VMS match' if slvl16 == 0x0201 else ''
        print(f"    @b16 (VMS alt)          : 0x{slvl16:04X}  {_slvl_name(slvl16)}{tag16}")

    if is_ods1:
        print(f"    H.CHK1 (w0-28 @b58)    : {'OK' if ok1 else 'BAD'}  "
              f"(rolling=0x{csum1:04X}, stored=0x{stored1:04X})")
        print(f"    H.CHK2 (w0-254 @b510)  : {'OK' if ok2 else 'BAD'}  "
              f"(rolling=0x{csum2:04X}, stored=0x{stored2:04X})")
    else:
        print(f"    CHECKSUM1 (w0-59)       : {'OK' if ok1 else 'BAD'}  "
              f"(rolling=0x{csum1:04X}, stored=0x{stored1:04X})")
        print(f"    CHECKSUM2 (w1-254)      : {'OK' if ok2 else 'BAD'}  "
              f"(rolling=0x{csum2:04X}, stored=0x{stored2:04X})")

    print(f"    H.IBSZ (bitmap size)    : {ibmapsiz} blocks")
    print(f"    H.IBLB (bitmap LBN)     : ({iblb_hi}<<16)|{iblb_lo} = {ibmaplbn:,}"
          f"  hdr_base={ibmaplbn+ibmapsiz:,}")

    if is_ods2_rsx:
        volnam = block[14:26].rstrip(b'\x00').decode('ascii', 'replace').strip()
        volown = struct.unpack_from('<H', block, 30)[0]
        volpro = struct.unpack_from('<H', block, 36)[0]
        clust  = struct.unpack_from('<H', block, 46)[0]
        print(f"    VOLNAM ASCII @b14       : {volnam!r}")
        print(f"    VOLOWN @b30             : 0x{volown:04X}  [{(volown>>8)&0xFF:03o},{volown&0xFF:03o}]")
        print(f"    VOLPRO @b36             : 0x{volpro:04X}")
        print(f"    CLUSTER @b46            : {clust}")
        print(f"    Max files (bitmap cap)  : {ibmapsiz * BLOCK * 8:,}")
    elif is_ods1:
        # RSX-11M+ extended ODS-1 homeblock layout (same as ODS-2 RSX):
        # H.FMAX@6, H.SBCL@8, H.VNAM@14, H.VOWN@30,
        # H.VCHA@32, H.DFPR@34, H.VPRO@36
        maxfil  = struct.unpack_from('<H', block,  6)[0]
        cluster = struct.unpack_from('<H', block,  8)[0]
        volown  = struct.unpack_from('<H', block, 30)[0]
        vcha    = struct.unpack_from('<H', block, 32)[0]
        dfpr    = struct.unpack_from('<H', block, 34)[0]
        volpro  = struct.unpack_from('<H', block, 36)[0]
        volnam  = block[14:26].rstrip(b'\x00').decode('ascii', 'replace').strip()
        print(f"    H.FMAX @b6              : {maxfil}")
        print(f"    H.SBCL @b8              : {cluster}")
        print(f"    H.VNAM ASCII @b14       : {volnam!r}")
        print(f"    H.VOWN @b30             : 0x{volown:04X}  [{(volown>>8)&0xFF:03o},{volown&0xFF:03o}]")
        print(f"    H.VCHA @b32             : 0x{vcha:04X}")
        print(f"    H.DFPR @b34             : 0x{dfpr:04X}")
        print(f"    H.VPRO @b36             : 0x{volpro:04X}")
    else:
        # Unknown structure — show raw fields for analysis
        maxfil  = struct.unpack_from('<H', block,  6)[0]
        cluster = struct.unpack_from('<H', block,  8)[0]
        volown  = struct.unpack_from('<H', block, 20)[0]
        volnam  = rad50(block[56:64]).strip()
        print(f"    MAXFIL @b6              : {maxfil}")
        print(f"    CLUSTER @b8             : {cluster}")
        print(f"    VOLOWN @b20             : [{(volown>>8)&0xFF:03o},{volown&0xFF:03o}]")
        print(f"    VOLNAM RAD50 @b56       : {volnam!r}")

    return ok1 or ok2, plausible


def scan_file_headers(data):
    n_blocks = len(data) // BLOCK
    count = 0
    for lbn in range(n_blocks):
        block = data[lbn * BLOCK:(lbn + 1) * BLOCK]
        if not any(block):
            continue

        fid = struct.unpack_from('<H', block, 4)[0]
        if fid == 0:
            continue

        id_off  = block[0] * 2
        map_off = block[1] * 2
        if id_off == 0 or map_off == 0:
            continue
        if id_off >= BLOCK or map_off >= BLOCK or map_off <= id_off:
            continue

        slvl8  = struct.unpack_from('<H', block,  8)[0]
        slvl10 = struct.unpack_from('<H', block, 10)[0]

        if slvl8 in (0x0000, 0x0101):
            ods = 1; slvl = slvl8;  slvl_off = 8
        elif slvl10 in (0x0201, 0x0102):
            ods = 2; slvl = slvl10; slvl_off = 10
        else:
            continue

        fname_bytes = block[id_off:id_off + 8]
        fname_words = [struct.unpack_from('<H', fname_bytes, i)[0]
                       for i in range(0, 8, 2)]
        if not all(w <= 63999 for w in fname_words):
            continue

        fname = rad50(fname_bytes[:6]).strip()
        fext  = rad50(fname_bytes[6:8]).strip()
        ver   = struct.unpack_from('<h', block, id_off + 8)[0]
        esegn = block[map_off]

        name = fname + ('.' + fext if fext else '') + f';{ver}'
        print(f"    LBN {lbn:5d}: FID={fid:<5} ODS-{ods}"
              f"  struclev=0x{slvl:04X}@b{slvl_off}"
              f"  id={block[0]:<3} map={block[1]:<3}"
              f"  esegn={esegn}  {name}")
        count += 1

    return count


def validate_structure(path):
    """
    Run the same structural checks used during manual validation:
      - parse the homeblock with the reader
      - scan primary headers
      - build the directory tree reachability map
      - report record-format counts
    """
    disk = reader.DiskImage(path)
    hb = reader.parse_homeblock(disk)
    headers = reader.scan_volume(disk, hb)
    dir_tree = reader.build_dir_tree(disk, hb, headers)
    hdr_by_fid = {h.fid: h for h in headers}
    hdr_by_name = {h.full_name.upper(): h for h in headers}

    sep = '-' * 66
    print(f"\n{sep}")
    print("  Reader validation summary:")
    print(f"    ODS version   : {hb.ods_version}")
    print(f"    Homeblock CK  : {'OK' if hb.checksum_ok else 'BAD'}")
    print(f"    Header base   : {hb.hdr_base}")
    print(f"    Header count   : {len(headers)}")
    print(f"    Tree mapped    : {len(dir_tree)}/{len(headers)}")
    print(f"    MFD path       : {dir_tree.get(4, '<missing>')}")

    # Directory consistency.
    dir_count = 0
    dir_entries = 0
    missing_targets = []
    mismatched_entries = []
    for h in headers:
        is_dir = (h.fext or '').upper() == 'DIR' or h.chars.get('directory')
        if not is_dir:
            continue
        dir_count += 1
        try:
            raw_dir = reader.read_file(disk, h)
            entries = reader.parse_directory_data(raw_dir)
        except Exception as exc:
            mismatched_entries.append((h.full_name, f"unreadable directory: {exc}"))
            continue
        for name, ver, fid, fseq, frvn in entries:
            if fid == 0:
                continue
            dir_entries += 1
            target = hdr_by_fid.get(fid)
            if target is None:
                missing_targets.append((h.full_name, name, ver, fid))
                continue
            want_name = target.full_name.rsplit(';', 1)[0].upper()
            if name.upper() != want_name or ver != target.version:
                mismatched_entries.append(
                    (h.full_name, f"{name};{ver}", target.full_name)
                )

    print("    Directory check:")
    print(f"      directories   : {dir_count}")
    print(f"      entries       : {dir_entries}")
    print(f"      missing hdrs  : {len(missing_targets)}")
    print(f"      mismatches    : {len(mismatched_entries)}")
    for item in missing_targets[:5]:
        dname, ename, ever, fid = item
        print(f"        missing FID {fid:5d} listed by {dname}: {ename};{ever}")
    for item in mismatched_entries[:5]:
        dname, got, want = item
        print(f"        mismatch in {dname}: saw {got}, expected {want}")

    # Unlinked files.
    unlinked = [h for h in headers if h.fid not in dir_tree]
    print("    Reachability   :")
    print(f"      unlinked files: {len(unlinked)}")
    for h in unlinked[:10]:
        print(f"        FID {h.fid:5d}  {h.full_name:<28}  size={h.file_size:<8d}")

    # File readability.
    unreadable = []
    short_reads = []
    for h in headers:
        try:
            data = reader.read_file(disk, h)
        except Exception as exc:
            unreadable.append((h.full_name, str(exc)))
            continue
        if len(data) < h.file_size:
            short_reads.append((h.full_name, len(data), h.file_size))

    print("    Readability    :")
    print(f"      unreadable    : {len(unreadable)}")
    print(f"      short reads   : {len(short_reads)}")
    for item in unreadable[:5]:
        print(f"        {item[0]} -> {item[1]}")
    for item in short_reads[:5]:
        print(f"        {item[0]} -> read {item[1]} of {item[2]} bytes")

    # Storage bitmap / available space / allocation consistency.
    bmp_hdr = hdr_by_name.get('BITMAP.SYS;1')
    if bmp_hdr is not None:
        raw_bmp = reader.read_file(disk, bmp_hdr)
        if len(raw_bmp) < BLOCK * 2:
            print("    Bitmap check   : unable to parse BITMAP.SYS (too short)")
        else:
            n_bm = raw_bmp[3]
            total_off = 4 + n_bm * 4
            if len(raw_bmp) >= total_off + 4:
                hi = struct.unpack_from('<H', raw_bmp, total_off)[0]
                lo = struct.unpack_from('<H', raw_bmp, total_off + 2)[0]
                total_blocks = (hi << 16) | lo
                bitmap_bytes = raw_bmp[BLOCK:BLOCK * (1 + n_bm)]
                free_blocks = 0
                used_blocks = 0
                scb_mismatches = []
                for lbn in range(total_blocks):
                    bit = (bitmap_bytes[lbn // 8] >> (lbn % 8)) & 1
                    if bit:
                        free_blocks += 1
                    else:
                        used_blocks += 1
                for i in range(n_bm):
                    base = i * 4096
                    end = min(base + 4096, total_blocks)
                    computed_free = 0
                    for lbn in range(base, end):
                        if (bitmap_bytes[lbn // 8] >> (lbn % 8)) & 1:
                            computed_free += 1
                    stored_free = struct.unpack_from('<H', raw_bmp, 4 + i * 4)[0]
                    if computed_free != stored_free:
                        scb_mismatches.append((i, stored_free, computed_free))
                alloc_used = sum(h.alloc_blocks for h in headers) + 1  # boot block
                alloc_free = max(0, disk.total_blocks - alloc_used)

                print("    Bitmap check   :")
                print(f"      volume space  : {free_blocks:,} blocks free, {used_blocks:,} blocks used out of {total_blocks:,}")
                print(f"      header scan   : {alloc_free:,} blocks free, {alloc_used:,} blocks used out of {disk.total_blocks:,}")
                print(f"      consistency   : {'OK' if free_blocks == alloc_free and used_blocks == alloc_used else 'BAD'}")
                print(f"      bitmap blocks : {n_bm}")
                print(f"      SCB total blk : {total_blocks:,}")
                print(f"      SCB mismatches: {len(scb_mismatches)}")
                for idx, stored_free, computed_free in scb_mismatches[:5]:
                    print(f"        block {idx}: stored free={stored_free}, computed free={computed_free}")
            else:
                print("    Bitmap check   : unable to parse BITMAP.SYS (missing total-block field)")
    else:
        print("    Bitmap check   : BITMAP.SYS not found")

    if headers:
        ext_ctr = Counter((h.fext or '', h.f_rtyp_name, bool(h.f_ratt.get('fd_cr')),
                           bool(h.f_ratt.get('fd_blk'))) for h in headers)
        print("    File classes   :")
        for (ext, rtyp, fd_cr, fd_blk), count in ext_ctr.most_common(12):
            flags = []
            if fd_cr:
                flags.append('FD.CR')
            if fd_blk:
                flags.append('FD.BLK')
            flag_str = '+'.join(flags) if flags else '-'
            print(f"      {ext or '<none>' :<8} {rtyp:<6} {flag_str:<8} {count}")

        print("    First files    :")
        for h in headers[:10]:
            print(f"      FID {h.fid:5d}  {h.full_name:<28}  "
                  f"size={h.file_size:<8d}  alloc={h.alloc_blocks:<6d}")

    return disk, hb, headers, dir_tree


def main():
    parser = argparse.ArgumentParser(
        prog="ods1_diag.py",
        description="Identify the format of a disk image and dump key structural information.",
    )
    parser.add_argument(
        "image",
        nargs="?",
        help="Disk image to inspect (`.dsk` or `.dsk.gz`)",
    )
    args = parser.parse_args()

    if not args.image:
        parser.print_help()
        return

    path = args.image

    SEP = '-' * 66
    print('=' * 66)
    print(f"  DISK IMAGE DIAGNOSTICS: {path}")
    print('=' * 66)

    raw_size = os.path.getsize(path)
    print(f"\n  File size on disk : {raw_size:,} bytes")

    with open(path, 'rb') as f:
        magic = f.read(8)
    is_gzip = magic[:2] == b'\x1f\x8b'
    fmt = 'gzip' if is_gzip else 'raw'
    print(f"  Magic bytes       : {magic.hex()}  ({fmt})")

    if is_gzip or path.endswith('.gz'):
        with gzip.open(path, 'rb') as f:
            data = f.read(PROBE_BLOCKS * BLOCK)
        with open(path, 'rb') as f:
            f.seek(-4, 2)
            isize = struct.unpack('<I', f.read(4))[0]
        print(f"  Probe read        : {len(data):,} bytes ({len(data)//BLOCK} blocks)")
        print(f"  ISIZE (mod 2^32)  : {isize:,} bytes  ({isize//BLOCK:,} blocks)")
    else:
        with open(path, 'rb') as f:
            data = f.read(PROBE_BLOCKS * BLOCK)
        print(f"  Probe read        : {len(data):,} bytes ({len(data)//BLOCK} blocks)")

    for lbn in range(min(4, len(data) // BLOCK)):
        print(f"\n{SEP}")
        print(f"  LBN {lbn} (byte offset {lbn*BLOCK:#x}) -- first 64 bytes:")
        hexdump(data[lbn * BLOCK:(lbn + 1) * BLOCK], lbn * BLOCK)

    print(f"\n{SEP}")
    print(f"  Homeblock probe (LBN 1 expected):")
    checksum_lbns = []
    plausible_lbns = []
    if len(data) // BLOCK > 1:
        ok, plaus = probe_homeblock(data[BLOCK:(2 * BLOCK)], 1)
        if ok:
            checksum_lbns.append(1)
        if plaus:
            plausible_lbns.append(1)

    if not plausible_lbns:
        print(f"  LBN 1 was not structurally plausible; scanning LBNs 0-9 as fallback.")
        for lbn in range(min(10, len(data) // BLOCK)):
            if lbn == 1:
                continue
            ok, plaus = probe_homeblock(data[lbn * BLOCK:(lbn + 1) * BLOCK], lbn)
            if ok:    checksum_lbns.append(lbn)
            if plaus: plausible_lbns.append(lbn)

    print(f"\n{SEP}")
    if checksum_lbns:
        print(f"  Checksum-valid homeblock at LBN(s): {checksum_lbns}")
    else:
        print(f"  No checksum-valid homeblock in expected slot")
        print(f"  (Some RSX-11M+ images omit the homeblock checksum -- structure may still be valid)")
    if plausible_lbns:
        print(f"  Structurally plausible ODS homeblock at LBN(s): {plausible_lbns}")


    # ── Dump first 14 blocks at hdr_base (file header slots 1-14) ─────────
    candidates = plausible_lbns or checksum_lbns or [1]
    hb_lbn = candidates[0]
    hb = data[hb_lbn * BLOCK:(hb_lbn + 1) * BLOCK]
    ibmapsiz = struct.unpack_from('<H', hb, 0)[0]
    iblb_hi  = struct.unpack_from('<H', hb, 2)[0]
    iblb_lo  = struct.unpack_from('<H', hb, 4)[0]
    hdr_base = ((iblb_hi << 16) | iblb_lo) + ibmapsiz

    print(f"\n{SEP}")
    print(f"  Candidate header area probe: hdr_base={hdr_base:,} (slots 1-14)")

    if is_gzip or path.endswith('.gz'):
        with gzip.open(path, 'rb') as f:
            f.seek(hdr_base * BLOCK)
            hdr_data = f.read(14 * BLOCK)
    else:
        with open(path, 'rb') as f:
            f.seek(hdr_base * BLOCK)
            hdr_data = f.read(14 * BLOCK)

    for i in range(min(14, len(hdr_data) // BLOCK)):
        blk = hdr_data[i * BLOCK:(i + 1) * BLOCK]
        print(f"\n  Header slot {i+1:2d} @ LBN {hdr_base+i}:")
        hexdump(blk, (hdr_base + i) * BLOCK, rows=2)

    print(f"\n{SEP}")
    print(f"  Heuristic file header scan in probe window:")
    n = scan_file_headers(data)
    print(f"\n  Candidate headers found: {n}")

    try:
        validate_structure(path)
    except Exception as exc:
        print(f"\n{SEP}")
        print(f"  Reader validation failed: {exc}")

if __name__ == '__main__':
    main()
