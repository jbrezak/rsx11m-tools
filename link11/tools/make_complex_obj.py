#!/usr/bin/env python3
"""Writes unittests/data/complex.obj and complexbad.obj: complex relocation strings whose results are
known from the TKB source (P5ELM.MAC): SUB is SECOND-TOP, DIV is signed and truncates toward zero,
divide by zero warns and stores 0, NEG, COM, XOR, MUL.  complexbad.obj has an ADD with one item (illegal).
usage: make_complex_obj.py OUTDIR"""
import struct, sys, os

def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i+1]) * 40 + s.index(n[i+2])) for i in (0, 3))

def rec(payload):
    r = b'\x01\x00' + struct.pack('<H', len(payload) + 4) + payload
    return r + bytes([(-sum(r)) & 0xff])

def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)

C = lambda v: bytes([0o20]) + struct.pack('<H', v & 0xffff)   # push constant
ADD, SUB, MUL, DIV, AND, OR, XOR, NEG, COM, STORE = (bytes([x]) for x in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10))

def build(strings):
    out = rec(struct.pack('<H', 1) + gsd('COMPLX', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0o1000 + 2 * len(strings))
              + gsd('. ABS.', 0, 3, 0o1000))
    out += rec(struct.pack('<H', 2))
    out += rec(struct.pack('<H', 3) + struct.pack('<H', 0o1000) + bytes(2 * len(strings)))
    rld = struct.pack('<H', 4)
    for k, s in enumerate(strings):
        rld += bytes([0o17, 4 + 2 * k]) + s + STORE
    out += rec(rld)
    out += rec(struct.pack('<H', 6))
    return out

CASES = [  # (string, expected word)
    (C(10) + C(3) + SUB, 7),                  # SECOND - TOP
    (C(6) + C(7) + MUL, 42),
    (C(-7) + C(2) + DIV, (-3) & 0xffff),      # signed, toward zero
    (C(7) + C(-2) + DIV, (-3) & 0xffff),
    (C(5) + C(0) + DIV, 0),                   # warning, 0
    (C(0xF0F0) + C(0x0FF0) + XOR, 0xFF00),
    (C(3) + NEG, (-3) & 0xffff),
    (C(0) + COM, 0xFFFF),
    (C(0xFF00) + C(0x0FF0) + AND, 0x0F00),
    (C(0xFF00) + C(0x00F0) + OR, 0xFFF0),
]

if __name__ == '__main__':
    d = sys.argv[1]
    open(os.path.join(d, 'complex.obj'), 'wb').write(build([c[0] for c in CASES]))
    open(os.path.join(d, 'complexbad.obj'), 'wb').write(build([C(1) + ADD]))
    print(' '.join('%o' % c[1] for c in CASES))
