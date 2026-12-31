#!/usr/bin/env python3
"""A task builder symbol file (.STB, here the RNDRV one in the form the SMB mount gives) as a source of symbol
definitions: an object refers to $RNTBL and $RNTBE, both defined by the STB as absolute (0120000, 0120014).
--ss takes only the symbols that are undefined, a plain .STB all of them. usage: check_stb.py LINK11 rndrv.stb"""
import os, shutil, struct, subprocess, sys, tempfile
linker, stb = sys.argv[1], sys.argv[2]

def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i+1]) * 40 + s.index(n[i+2])) for i in (0, 3))
def rec(p):
    r = b'\x01\x00' + struct.pack('<H', len(p) + 4) + p
    return r + bytes([(-sum(r)) & 0xff])
def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)

obj = rec(struct.pack('<H', 1) + gsd('USESTB', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0o1004)
          + gsd('$RNTBL', 0, 4, 0) + gsd('$RNTBE', 0, 4, 0) + gsd('. ABS.', 0, 3, 0o1000))
obj += rec(struct.pack('<H', 2))
obj += rec(struct.pack('<H', 3) + struct.pack('<H', 0o1000) + bytes(4))
obj += rec(struct.pack('<H', 4) + bytes([0o002, 4]) + r50('$RNTBL') + bytes([0o002, 6]) + r50('$RNTBE'))
obj += rec(struct.pack('<H', 6))

bad = 0
for variant in ('ss', 'plain', 'spec'):
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, 'use.obj'), 'wb').write(obj)
        shutil.copyfile(stb, os.path.join(tmp, 'rndrv.stb'))
        env = dict(os.environ)
        if variant == 'spec':  # an RSX specification: the logical name is an environment variable, [5,54] the directory 005054
            os.makedirs(os.path.join(tmp, 'lib', '005054'))
            shutil.copyfile(stb, os.path.join(tmp, 'lib', '005054', 'rndrv.stb'))
            env['STBLIB'] = os.path.join(tmp, 'lib')
            args = [linker, '-o', 'use.sav', 'use.obj', '--ss', 'STBLIB:[5,54]RNDRV/SS']
        else:
            args = [linker, '-o', 'use.sav', 'use.obj'] + (['--ss', 'rndrv.stb'] if variant == 'ss' else ['rndrv.stb'])
        r = subprocess.run(args, cwd=tmp, capture_output=True, text=True, env=env)
        if r.returncode != 0:
            print(variant, 'link failed', r.returncode); print(r.stdout[-1500:]); bad += 1; continue
        d = open(os.path.join(tmp, 'use.sav'), 'rb').read()
        got = struct.unpack_from('<HH', d, 0o1000)
        if got != (0o120000, 0o120014):
            print(variant, 'got %s want (0o120000, 0o120014)' % (tuple(oct(x) for x in got),)); bad += 1
sys.exit(1 if bad else 0)
