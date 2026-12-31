#!/usr/bin/env python3
"""A TKB command file names the symbol file as its third output: DRV.TSK,DRV.MAP,SYMS.STB=DRV.OBJ writes SYMS.STB, not DRV.STB
(the --stb=FILE option the command reader passes). usage: check_tkb_stb_name.py LINK11"""
import os, re, struct, subprocess, sys, tempfile
from pathlib import Path
linker = sys.argv[1]

def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i+1]) * 40 + s.index(n[i+2])) for i in (0, 3))
def rec(p):
    r = b'\x01\x00' + struct.pack('<H', len(p) + 4) + p
    return r + bytes([(-sum(r)) & 0xff])
def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)

obj = rec(struct.pack('<H', 1) + gsd('DRV', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0o177776) + gsd('      ', 0o40, 5, 0o1000)
          + gsd('$DRTBL', 0o150, 4, 0) + gsd('$DREND', 0o150, 4, 0o1000) + gsd('D.VINT', 0o110, 4, 0) + gsd('. ABS.', 0, 3, 1))
obj += rec(struct.pack('<H', 2))
obj += rec(struct.pack('<H', 6))


bad = 0
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'drv.obj'), 'wb').write(obj)
    open(os.path.join(tmp, 'drv.tkb'), 'w').write(
        'DRV.TSK/-MM/-HD,DRV.MAP/-SP,SYMS.STB=DRV.OBJ\n/\nTASK=DRV\nSTACK=0\nPAR=DRVPAR:120000:4000\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'drv.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('link failed', r.returncode); print(r.stdout[-1500:], r.stderr[-500:]); sys.exit(1)
    for name, want in (('syms.stb', True), ('drv.stb', False)):
        if os.path.exists(os.path.join(tmp, name)) != want:
            print(name, 'exists' if not want else 'is missing'); bad += 1
    if os.path.exists(os.path.join(tmp, 'syms.stb')) and os.path.getsize(os.path.join(tmp, 'syms.stb')) == 0:
        print('SYMS.STB is empty'); bad += 1
print('tkb stb name:', 'FAIL' if bad else 'ok')
sys.exit(1 if bad else 0)
