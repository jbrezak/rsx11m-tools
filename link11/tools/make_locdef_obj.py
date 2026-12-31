#!/usr/bin/env python3
"""Writes unittests/data/locdef.obj: an absolute section with one text block at 01000 and an RLD
block that relocates 01000, then does a location counter definition to 01004 and relocates
the entry after it, then a location counter modification to 01006 and relocates again.
A linker that ignores LOCDEF/LOCMOD for the entries that follow patches 01000 three times.
usage: make_locdef_obj.py OUT.obj"""
import struct, sys

def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i+1]) * 40 + s.index(n[i+2])) for i in (0, 3))

def rec(payload):
    r = b'\x01\x00' + struct.pack('<H', len(payload) + 4) + payload
    return r + bytes([(-sum(r)) & 0xff])

def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)

out = rec(struct.pack('<H', 1) + gsd('LOCDEF', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0o1014)
          + gsd('VAL', 0o10, 4, 0o1234) + gsd('. ABS.', 0, 3, 0o1000))
out += rec(struct.pack('<H', 2))
out += rec(struct.pack('<H', 3) + struct.pack('<H', 0o1000) + bytes(10))
rld = struct.pack('<H', 4)
rld += bytes([0o002, 4]) + r50('VAL')                                   # at 01000
rld += bytes([0o007, 0]) + r50('. ABS.') + struct.pack('<H', 0o1004)    # LOCDEF 01004
rld += bytes([0o002, 4]) + r50('VAL')                                   # at 01004
rld += bytes([0o010, 0]) + struct.pack('<H', 0o1006)                    # LOCMOD 01006
rld += bytes([0o002, 4]) + r50('VAL')                                   # at 01006
out += rec(rld)
out += rec(struct.pack('<H', 6))
open(sys.argv[1], 'wb').write(out)
