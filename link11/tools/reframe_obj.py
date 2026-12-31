#!/usr/bin/env python3
"""Reframe a native OBJ read over the SMB mount (the R.VAR record counts are gone; BASIC-PLUS-2 objects keep a CR LF after each
record) into the formatted-binary form link11 reads: 0001, length, the record (its type word first), checksum.
usage: reframe_obj.py IN.OBJ OUT.OBJ.  A CR LF inside a record is told from a separator by the next piece starting with a record type (1..8)."""
import struct, sys

RLD_EXTRA = {1: 2, 2: 4, 3: 2, 4: 4, 5: 6, 6: 6, 7: 6, 8: 2, 9: 0, 10: 4, 12: 4, 13: 6, 14: 6, 16: 2}   # bytes after cmd+disp
CPLX_EXTRA = {14: 4, 15: 3, 16: 2, 17: 2}   # the operand bytes of the complex operators; 10 and 11 (octal 012, 013) store and end


def rld_entries(d, pos):
    """Parse the entries of an RLD record starting after its type word: returns (end, max displacement) or None."""
    maxdisp = 0
    while pos + 2 <= len(d) and struct.unpack_from('<H', d, pos)[0] not in (3, 4, 6):
        cmd, disp = d[pos] & 0x7f, d[pos + 1]
        pos += 2
        if cmd == 15:
            while True:
                if pos >= len(d):
                    return None
                op = d[pos]; pos += 1
                if op in (10, 11):
                    break
                pos += CPLX_EXTRA.get(op, 0)
        elif cmd in RLD_EXTRA:
            pos += RLD_EXTRA[cmd]
        else:
            return None
        if cmd not in (7, 8, 9):
            maxdisp = max(maxdisp, disp)
    return (pos, maxdisp) if pos <= len(d) else None


def split_records(d):
    """The records of an object without separators, by the structure of the module: GSD+ ENDGSD (TXT RLD*)* ENDMOD."""
    n = len(d)
    w = lambda p: struct.unpack_from('<H', d, p)[0] if p + 2 <= n else None
    memo = {}

    def chain(pos, prev):   # list of (start, end) from pos to the end of the module, or None
        if pos == n:
            return [] if prev == 6 else None
        if (pos, prev) in memo:
            return memo[(pos, prev)]
        t = w(pos)
        result = None
        if t == 1 and prev in (0, 1):
            q = pos + 2
            while q + 8 <= n and result is None:
                q += 8
                if w(q) in (1, 2):
                    rest = chain(q, 1)
                    if rest is not None:
                        result = [(pos, q)] + rest
        elif t == 2 and prev == 1:
            rest = chain(pos + 2, 2)
            result = [(pos, pos + 2)] + rest if rest is not None else None
        elif t == 3 and prev in (2, 3, 4):
            q = pos + 5
            while q <= n and result is None:
                if q == n or w(q) in (3, 4, 6):
                    nxt = w(q)
                    ok = True
                    if nxt == 4:
                        r = rld_entries(d, q + 2)
                        ok = r is not None and r[1] <= q - pos
                    rest = chain(q, 3) if ok else None
                    if rest is not None:
                        result = [(pos, q)] + rest
                q += 1
        elif t == 4 and prev in (3, 4):
            r = rld_entries(d, pos + 2)
            if r is not None:
                rest = chain(r[0], 4)
                if rest is not None:
                    result = [(pos, r[0])] + rest
        elif t == 6 and prev in (2, 3, 4):
            result = [(pos, pos + 2)] if pos + 2 == n else None
        memo[(pos, prev)] = result
        return result

    sys.setrecursionlimit(100000)
    ch = chain(0, 0)
    return None if ch is None else [d[a:b] for a, b in ch]


def counted_records(d):
    """The records of an object that keeps its R.VAR count words (a count, the record, a pad byte if the count is odd), or None."""
    pos, recs = 0, []
    while pos + 2 <= len(d):
        n = struct.unpack_from('<H', d, pos)[0]
        if n == 0xffff:
            break
        if n < 2 or pos + 2 + n > len(d) or not 1 <= struct.unpack_from('<H', d, pos + 2)[0] <= 8:
            return None
        recs.append(d[pos + 2:pos + 2 + n])
        pos += 2 + n + (n & 1)
    return recs if recs and struct.unpack_from('<H', recs[-1], 0)[0] == 6 else None


def reframe(data):
    recs = counted_records(data)
    if recs is not None:
        return frame(recs)
    if b'\r\n' not in data:
        recs = split_records(data)
        if recs is None:
            raise SystemExit('cannot split the records of this object')
        return frame(recs)
    parts = data.split(b'\r\n')
    if parts and parts[-1] == b'':
        parts.pop()
    recs = []
    for p in parts:
        valid = len(p) >= 2 and 1 <= struct.unpack_from('<H', p, 0)[0] <= 8
        if recs and not valid:
            recs[-1] += b'\r\n' + p     # a CR LF that belongs to the data
        else:
            recs.append(p)
    return frame(recs)


def frame(recs):
    out = bytearray()
    for r in recs:
        h = b'\x01\x00' + struct.pack('<H', len(r) + 4)
        s = h + r
        out += s + bytes([(-sum(s)) & 0xff])
    return bytes(out)

if __name__ == '__main__':
    open(sys.argv[2], 'wb').write(reframe(open(sys.argv[1], 'rb').read()))
