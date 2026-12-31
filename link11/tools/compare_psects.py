#!/usr/bin/env python3
"""Compare per-module PSECT sizes: macro11-built OBJ files (formatted-binary) against the contributions
listed in a native TKB map.  Usage: python3 -I tools/compare_psects.py NATIVE.MAP OBJDIR   (OBJDIR/NAME.OBJ)"""
import os, re, struct, sys

R50 = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'


def r50(w):
    return R50[w // 1600] + R50[(w // 40) % 40] + R50[w % 40]


def name(w0, w1):
    return (r50(w0) + r50(w1)).rstrip()


def read_records(d):
    o = 0
    while o < len(d):
        if d[o] == 0:
            o += 1
            continue
        assert d[o] == 1 and d[o + 1] == 0, 'bad record marker at %d' % o
        n = d[o + 2] | d[o + 3] << 8
        yield d[o + 4:o + n]
        o += n + 1


def psects(path):
    """{section name: total length in bytes} for a macro11 OBJ; also returns module name."""
    d = open(path, 'rb').read()
    out, mod = {}, None
    for r in read_records(d):
        if struct.unpack_from('<H', r)[0] != 1:
            continue
        for i in range(2, len(r) - 7, 8):
            w0, w1, flags, typ, val = struct.unpack_from('<HHBBH', r, i)
            if typ == 0:
                mod = name(w0, w1)
            elif typ == 5:
                out[name(w0, w1)] = out.get(name(w0, w1), 0) + val
    return mod, out


def native(mapfile):
    """{(section, module, file): size in bytes} from the synopsis of a native map."""
    sec, rows = None, {}
    for line in open(mapfile, encoding='latin-1'):
        m = re.match(r'^(\S.{5}):\(.*\)\s+[0-7]{6}\s+([0-7]{6})\s+\d+\.', line)
        if m:
            sec = m.group(1).rstrip()
            continue
        m = re.match(r'^\s+[0-7]{6}\s+([0-7]{6})\s+\d+\.\s+(\S+)\s+(\S+)\s+(\S+);\d+\s*$', line)
        if m and sec:
            rows.setdefault(m.group(4), {})[sec] = int(m.group(1), 8)
    return rows


if __name__ == '__main__':
    nat, objdir = native(sys.argv[1]), sys.argv[2]
    bad = ok = 0
    for fname, secs in sorted(nat.items()):
        p = os.path.join(objdir, fname)
        if not os.path.exists(p):
            print('no host OBJ for', fname)
            continue
        try:
            mod, mine = psects(p)
        except AssertionError:
            print('%s: not formatted-binary, skipped' % fname)
            continue
        for s, n in sorted(secs.items()):
            h = mine.get(s)
            if h == n or (h is not None and h % 2 == 1 and h + 1 == n):   # TKB pads odd contributions
                ok += 1
            else:
                bad += 1
                print('%-14s %-8s native %5d  macro11 %s' % (fname, s, n, h))
    print('sections equal: %d, different: %d' % (ok, bad))
    sys.exit(1 if bad else 0)
