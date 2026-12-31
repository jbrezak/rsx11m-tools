#!/usr/bin/env python3
"""In RSX (TKB) mode the task, map and symbol files are written with lower-case file names whatever case the command file uses
(RSX names have no case; the build tree is lower case). usage: check_lower_names.py LINK11"""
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
    env = dict(os.environ)
    env.pop('LINK11_LOWER_NAMES', None)
    r = subprocess.run([linker, '-v', '--tkb', 'drv.tkb'], cwd=tmp, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        print('link failed', r.returncode); print(r.stdout[-1500:], r.stderr[-500:]); sys.exit(1)
    names = sorted(f for f in os.listdir(tmp) if f.lower().startswith(('drv.', 'syms.')) and not f.lower().endswith(('.obj', '.tkb')))
    if names != ['drv.map', 'drv.tsk', 'syms.stb']:
        print('output names', names); bad += 1
print('lower names:', 'FAIL' if bad else 'ok')
sys.exit(1 if bad else 0)
