#!/usr/bin/env python3
"""A task that calls a supervisor-mode library (RESSUP=CRPSMB/SV:0): the references to library entries are resolved to vectors in
$$SLVC, each MOV #completion,-(SP) / CSM #entry (TKB manual B.4.5), the library's request entry is in the label, and with /-SV the
calls are direct. usage: check_suplib.py LINK11 crpsmb.tsk crpsmb.stb (the TSK needs only its label)"""
import os, re, shutil, struct, subprocess, sys, tempfile
from pathlib import Path
linker, tsk, stb = sys.argv[1:4]
AESVER, CMACIN, COMPLETION = 0o1300, 0o17626, 0o110   # from CRPSMB.STB

def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i+1]) * 40 + s.index(n[i+2])) for i in (0, 3))
def rec(p):
    r = b'\x01\x00' + struct.pack('<H', len(p) + 4) + p
    return r + bytes([(-sum(r)) & 0xff])
def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)

obj = rec(struct.pack('<H', 1) + gsd('USESUP', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0) + gsd('      ', 0o40, 5, 0o1004)
          + gsd('AESVER', 0, 4, 0) + gsd('CMACIN', 0, 4, 0) + gsd('      ', 0, 3, 0))
obj += rec(struct.pack('<H', 2))
obj += rec(struct.pack('<H', 4) + bytes([0o007, 0]) + r50('      ') + struct.pack('<H', 0))   # the location counter: the start of the blank psect
obj += rec(struct.pack('<H', 3) + struct.pack('<H', 0) + bytes(4))
obj += rec(struct.pack('<H', 4) + bytes([0o002, 4]) + r50('AESVER') + bytes([0o002, 6]) + r50('CMACIN'))
obj += rec(struct.pack('<H', 6))

bad = 0
for variant in ('vectors', 'direct'):
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, 'use.obj'), 'wb').write(obj)
        shutil.copyfile(tsk, os.path.join(tmp, 'crpsmb.tsk'))
        shutil.copyfile(stb, os.path.join(tmp, 'crpsmb.stb'))
        sv = '/SV:0' if variant == 'vectors' else '/-SV:0'
        r = subprocess.run([linker, '--target=rsx11m', '-o', 'use.tsk', 'use.obj', '--ressup', 'crpsmb' + sv],
                           cwd=tmp, capture_output=True, text=True)
        if r.returncode != 0:
            print(variant, 'link failed', r.returncode); print(r.stdout[-1500:]); bad += 1; continue
        d = open(os.path.join(tmp, 'use.tsk'), 'rb').read()
        w = lambda off: struct.unpack_from('<H', d, off)[0]
        ent = [w(0o40 + 2 * i) for i in range(14)]
        if ent[:2] != [0o12640, 0o74312] or ent[2] != 0 or ent[8] != 0o2001 or ent[10] != 0o14:
            print(variant, 'request entry', [oct(x) for x in ent]); bad += 1
        if w(0o30) & 0o10:
            print(variant, 'the task has the supervisor library flag'); bad += 1
        base = w(0o710)                                          # the program starts after the header and the stack (the length of the absolute section is not an extent)
        a, c = struct.unpack_from('<HH', d, 1024 + base)       # the image starts after the 2 block label, base address 0
        if variant == 'vectors':
            for addr, entry in ((a, AESVER), (c, CMACIN)):
                if addr == 0 or addr & 1 or struct.unpack_from('<4H', d, 1024 + addr) != (0o12746, COMPLETION, 0o7027, entry):
                    print(variant, 'vector at', oct(addr), [oct(x) for x in struct.unpack_from('<4H', d, 1024 + addr)]); bad += 1
        elif (a, c) != (AESVER, CMACIN):
            print(variant, 'direct', oct(a), oct(c)); bad += 1

# RESLIB: a shared region of the task's own mode uses direct addresses and a standard combined-space label.
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'use.obj'), 'wb').write(obj)
    shutil.copyfile(tsk, os.path.join(tmp, 'crpsmb.tsk'))
    shutil.copyfile(stb, os.path.join(tmp, 'crpsmb.stb'))
    r = subprocess.run([linker, '--target=rsx11m', '-o', 'use.tsk', 'use.obj', '--reslib', 'crpsmb/RW'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('reslib link failed', r.returncode); print(r.stdout[-1500:]); bad += 1
    else:
        d = open(os.path.join(tmp, 'use.tsk'), 'rb').read()
        ent = [struct.unpack_from('<H', d, 0o40 + 2 * i)[0] for i in range(14)]
        if ent[:2] != [0o12640, 0o74312] or ent[10] != (0o100000 | 0o4):
            print('reslib request entry', [oct(x) for x in ent]); bad += 1
        if ent[2] != 0o60000 or struct.unpack_from('<H', d, 0o24)[0] >> 8 != 1:
            print('reslib APR or label format', oct(ent[2])); bad += 1
def segment_object(name, ident, entry, root=False):
    items = gsd(name, 0, 0, 0) + gsd(ident, 0, 6, 0) + gsd('. ABS.', 0o104, 5, 0)
    if root:
        items += gsd('.NOVLY', 0o110, 4, 0)
    items += gsd('CODE', 0o60, 5, 2) + gsd(entry, 0, 4, 0)
    if root:
        items += gsd('CODE', 0, 3, 0)
    return (rec(struct.pack('<H', 1) + items) + rec(struct.pack('<H', 2))
            + rec(struct.pack('<HBB', 4, 7, 0) + r50('CODE') + struct.pack('<H', 0))
            + rec(struct.pack('<HHH', 3, 0, 0))
            + rec(struct.pack('<HBB', 4, 2, 4) + r50(entry))
            + rec(struct.pack('<H', 6)))

with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    (directory / 'root.obj').write_bytes(segment_object('ROOT', 'ROOTID', 'AESVER', root=True))
    (directory / 'child.obj').write_bytes(segment_object('CHILD', 'LEAFID', 'CMACIN'))
    (directory / 'use.odl').write_text('.ROOT ROOT-(CHILD)\n.END\n')
    (directory / 'use.tkb').write_text('USE.TSK/ID,USE.MAP/CR=USE/MP\nSTACK=0\nRESSUP=CRPSMB/SV:0\n//\n')
    shutil.copyfile(tsk, directory / 'crpsmb.tsk')
    shutil.copyfile(stb, directory / 'crpsmb.stb')
    r = subprocess.run([linker, '--tkb', 'use.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('overlay supervisor link failed', r.returncode, (r.stdout + r.stderr)[-1200:])
        bad += 1
    else:
        image = (directory / 'use.tsk').read_bytes()
        mp = (directory / 'use.map').read_text()
        sections = re.split(r'\*\*\* (?:Root segment|Segment): ', mp)[1:]
        if 'Identification : ROOTID' not in mp or len(sections) != 2:
            print('overlay supervisor identification or segment count')
            bad += 1
        if not re.search(r'^CHILD\s+CHILD\s*$', mp, re.M) or not re.search(r'^ROOT\s+ROOT\s*$', mp, re.M):
            print('overlay cross-reference is missing resident modules')
            bad += 1
        for section, entry in zip(sections, (AESVER, CMACIN)):
            code = re.search(r'^CODE  :.*?([0-7]{6}) 000002 ', section, re.M)
            vector = re.search(r'^\$\$SLVC:.*?([0-7]{6}) 000010 ', section, re.M)
            disk = re.search(r'^Disk blk limits: ([0-7]{6})', section, re.M)
            if not (code and vector and disk):
                print('overlay supervisor map is missing CODE or its local vector', section[:140])
                bad += 1
                continue
            start = int(disk[1], 8) * 512
            addr = int(vector[1], 8)
            # The root is based at zero. The child image starts at its CODE.
            base = 0 if entry == AESVER else int(code[1], 8)
            call = struct.unpack_from('<H', image, start + int(code[1], 8) - base)[0]
            words = struct.unpack_from('<4H', image, start + addr - base)
            if call != addr or words != (0o12746, COMPLETION, 0o7027, entry):
                print('overlay supervisor relocation or vector', oct(call), oct(addr), words)
                bad += 1
sys.exit(1 if bad else 0)
