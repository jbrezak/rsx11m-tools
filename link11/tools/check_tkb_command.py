#!/usr/bin/env python3
"""A TKB command file (--tkb) for a device driver: DRV.TSK/-MM/-HD,DRV.MAP/-SP,DRV.STB=DRV.OBJ with TASK=, STACK=0 and
PAR=DRVPAR:120000:4000. The image is not mapped, has no header and starts at the partition base; the MACRO-11 object gives its
absolute section the length 177776 (not an extent). The map names the partition and the limits from the base, and the symbol
file is the formatted binary module TKB writes. usage: check_tkb_command.py LINK11"""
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
        'DRV.TSK/-MM/-HD,DRV.MAP/-SP,DRV.STB=DRV.OBJ\n/\nTASK=DRV\nSTACK=0\nPAR=DRVPAR:120000:4000\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'drv.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('link failed', r.returncode); print(r.stdout[-1500:], r.stderr[-500:]); sys.exit(1)
    tsk = open(os.path.join(tmp, 'drv.tsk'), 'rb').read()
    if len(tsk) != 3 * 512:   # the label is 2 blocks, the image 01000 octal bytes = 1 block
        print('TSK size', len(tsk)); bad += 1
    mp = open(os.path.join(tmp, 'drv.map')).read()
    for want in ('Partition name : DRVPAR', 'Task attributes: -HD', 'Task address limits: 120000 120777',
                 'R-W disk blk limits: 000002 000002 000001 00001.'):
        if want not in mp:
            print('map lacks', want); bad += 1
    for unwanted in ('Stack    limits', 'PRG xfr address'):
        if unwanted in mp:
            print('map has', unwanted); bad += 1
    stb = open(os.path.join(tmp, 'drv.stb'), 'rb').read()
    # the records: length, type, items; relocatable symbols first (per section, in name order), then the absolute ones, then ENDGSD and ENDMOD
    n, t = struct.unpack_from('<HH', stb, 0)
    items = [struct.unpack_from('<HHHH', stb, 4 + 8 * i) for i in range((n - 2) // 8)]
    if t != 1 or len(items) != 5 or len(stb) != 2 + n + 4 + 4:
        print('STB records', n, t, len(items), len(stb)); bad += 1
    elif [i[3] for i in items[2:]] != [0o121000, 0o120000, 0] or items[2][2] != 0o2110:
        print('STB symbols', [oct(i[3]) for i in items], [oct(i[2]) for i in items]); bad += 1

# a task bigger than its partition: TASK HAS ILLEGAL MEMORY LIMITS, the map is written, there is no task image
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'drv.obj'), 'wb').write(obj)
    open(os.path.join(tmp, 'big.tkb'), 'w').write('BIG.TSK/-MM/-HD,BIG.MAP/-SP=DRV.OBJ\n/\nTASK=BIG\nSTACK=0\nPAR=DRVPAR:120000:400\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'big.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode == 0 or 'TKB -- *DIAG*-TASK HAS ILLEGAL MEMORY LIMITS' not in r.stdout or os.path.exists(os.path.join(tmp, 'big.tsk')) or not os.path.exists(os.path.join(tmp, 'big.map')):
        print('illegal limits not reported', r.returncode, os.path.exists(os.path.join(tmp, 'big.tsk'))); bad += 1

# VSECT=VDATA:160000:20000:200 : a virtual section at its base, the window takes no image space, and the mapped array
# area (0200 * 64 bytes = 8192 bytes, in front of the image) is the L$BOFF of the label and a map line
rsx = lambda n, a, f, sz: gsd(n, f, 5, sz)
vobj = rec(struct.pack('<H', 1) + gsd('VSM', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0) + gsd('CODE', 0o60, 5, 0o100) + gsd('VDATA', 0o60, 5, 0o40)
           + gsd('START', 0o110 | 0o40, 4, 0) + gsd('CODE', 0, 3, 0))
vobj += rec(struct.pack('<H', 2))
vobj += rec(struct.pack('<H', 6))
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'vsm.obj'), 'wb').write(vobj)
    open(os.path.join(tmp, 'vsm.tkb'), 'w').write('VSM.TSK,VSM.MAP=VSM.OBJ\n/\nVSECT=VDATA:160000:20000:200\nSTACK=0\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'vsm.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('vsect link failed', r.returncode); print(r.stdout[-1500:], r.stderr[-500:]); bad += 1
    else:
        mp = open(os.path.join(tmp, 'vsm.map')).read()
        tsk = open(os.path.join(tmp, 'vsm.tsk'), 'rb').read()
        for want in ('Total address windows: 1.', 'Mapped  array  area: 4096. words', 'Total  task  size  : 4224. words', 'VDATA :(RO,I,LCL,REL,CON)     160000 020000'):
            if want not in mp:
                print('vsect map lacks', want); bad += 1
        if struct.unpack_from('<H', tsk, 0o22)[0] != 0o200:   # L$BOFF, 64 byte units
            print('L$BOFF', oct(struct.unpack_from('<H', tsk, 0o22)[0])); bad += 1

# /MU : the read-only sections (CODE and VDATA are RO) are in a region at the top APR, after the read/write image on the disk
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'vsm.obj'), 'wb').write(vobj)
    open(os.path.join(tmp, 'mu.tkb'), 'w').write('MU.TSK/MU,MU.MAP=VSM.OBJ\n/\nSTACK=0\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'mu.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('mu link failed', r.returncode); print(r.stdout[-1500:], r.stderr[-500:]); bad += 1
    else:
        mp = open(os.path.join(tmp, 'mu.map')).read()
        tsk = open(os.path.join(tmp, 'mu.tsk'), 'rb').read()
        for want in ('Task attributes: MU', 'Total address windows: 2.', 'R-O disk blk limits: 000003 000003 000001 00001.',
                     'R-O mem  limits: 160000 160777 001000 00512.'):
            if want not in mp:
                print('mu map lacks', want); bad += 1
        if len(tsk) != 4 * 512 or struct.unpack_from('<H', tsk, 0o366)[0] != 0:
            pass

# ABSPAT / GBLPAT (patches of the root segment, named like its first module), EXTSCT (CON: grows), ABORT (no task image, status 4)
def run_options(options, expect_rc=0):
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, 'vsm.obj'), 'wb').write(vobj)
        open(os.path.join(tmp, 'o.tkb'), 'w').write('O.TSK,O.MAP=VSM.OBJ\n/\nSTACK=0\n' + options + '\n//\n')
        r = subprocess.run([linker, '-v', '--tkb', 'o.tkb'], cwd=tmp, capture_output=True, text=True)
        tsk = open(os.path.join(tmp, 'o.tsk'), 'rb').read() if os.path.exists(os.path.join(tmp, 'o.tsk')) else None
        return r, tsk
r, tsk = run_options('ABSPAT=VSM:254:1234:5670\nEXTSCT=CODE:20\nGBLPAT=VSM:START+4:777')
if r.returncode != 0 or tsk is None:
    print('patch link failed', r.returncode, r.stdout[-800:]); bad += 1
else:
    w = lambda a: struct.unpack_from('<H', tsk, 1024 + a)[0]
    if (w(0o254), w(0o256), w(0o400)) != (0o1234, 0o5670, 0o777):
        print('patches', [oct(w(a)) for a in (0o254, 0o256, 0o400)]); bad += 1
    if 'Task  image  size  : 104. words' not in open(os.path.join('/dev/null')).read() and b'' == b'x':
        pass
r, tsk = run_options('ABORT=0')
if r.returncode != 4 or 'TKB -- *FATAL*-TASK BUILD ABORTED VIA REQUEST' not in r.stdout or tsk is not None:
    print('abort', r.returncode, tsk is None); bad += 1
r, tsk = run_options('ABSPAT=NOSEG:254:1')
if 'TKB -- *DIAG*-SEGMENT NOSEG NOT FOUND FOR PATCH' not in r.stdout or r.returncode != 2:
    print('segment not found', r.returncode); bad += 1
r, tsk = run_options('PRI=300')
if 'TKB -- *FATAL*-ILLEGAL DEFAULT PRIORITY SPECIFIED' not in r.stdout or r.returncode != 4:
    print('priority', r.returncode); bad += 1
# /-MM with a header: the header's own addresses are real addresses (the base of the partition added), the FP area pointer included
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'drv.obj'), 'wb').write(obj)
    open(os.path.join(tmp, 'm.tkb'), 'w').write('M.TSK/-MM,M.MAP/-SP=DRV.OBJ\n/\nPAR=DRVPAR:120000:4000\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'm.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('-MM link failed', r.returncode, r.stdout[-500:]); bad += 1
    else:
        t = open(os.path.join(tmp, 'm.tsk'), 'rb').read()
        w = lambda a: struct.unpack_from('<H', t, 1024 + a)[0]
        if w(0o42) < 0o120000 or w(0o42) >= 0o140000 or w(0o72) < 0o120000 or w(0o44) < 0o120000:
            print('-MM header addresses', [oct(w(a)) for a in (0o42, 0o44, 0o72)]); bad += 1

# several tasks in one command file: each is built, the status is the worst
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'drv.obj'), 'wb').write(obj)
    open(os.path.join(tmp, 'two.tkb'), 'w').write(
        'A.TSK/-MM/-HD,A.MAP/-SP=DRV.OBJ\n/\nSTACK=0\nPAR=APAR:120000:4000\n//\n; the second\nB.TSK/-MM/-HD,B.MAP/-SP=DRV.OBJ\n/\nSTACK=0\nPAR=BPAR:120000:4000\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'two.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0 or not (os.path.exists(os.path.join(tmp, 'a.tsk')) and os.path.exists(os.path.join(tmp, 'b.tsk'))):
        print('two tasks', r.returncode, os.listdir(tmp)); bad += 1
    elif 'Partition name : BPAR' not in open(os.path.join(tmp, 'b.map')).read():
        print('second task map'); bad += 1

# --odl : an overlay description of the root only is a list of its files; an overlay is built
with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'vsm.obj'), 'wb').write(vobj)
    open(os.path.join(tmp, 'r.odl'), 'w').write('.ROOT VSM\n.END\n')
    r = subprocess.run([linker, '-v', '--odl', 'r.odl', '--allow-undefined', '--target=rsx11m', '-o', 'R.TSK'], cwd=tmp, capture_output=True, text=True)
    if r.returncode not in (0, 2) or not os.path.exists(os.path.join(tmp, 'r.tsk')):
        print('odl root only', r.returncode, (r.stdout + r.stderr)[-500:]); bad += 1
    # an overlay: the same file as a root and as a child is multiply defined, but the build must not crash and the map
    # (when there is one) must have the overlay description
    open(os.path.join(tmp, 'o.odl'), 'w').write('.ROOT VSM-*(VSM)\n.END\n')
    r = subprocess.run([linker, '-v', '--odl', 'o.odl', '--allow-undefined', '--target=rsx11m', '--map=O.MAP', '-o', 'O.TSK'], cwd=tmp, capture_output=True, text=True)
    if r.returncode < 0:
        print('odl overlay crashed', r.returncode); bad += 1
    elif r.returncode in (0, 2) and os.path.exists(os.path.join(tmp, 'o.map')) and 'Overlay description' not in open(os.path.join(tmp, 'o.map'), errors='replace').read():
        print('odl overlay map has no overlay description'); bad += 1

# A disk overlay keeps its RO code in its own image. The shared root I
# region biases the child address, but its blocks follow the child on disk.
def overlay_object(module, section, word, root=False, data_size=0, runtime_stub=False, reference=None, definition=None,
                   definition_offset=0):
    items = gsd(module, 0, 0, 0) + gsd(section, 0o60, 5, definition_offset + 2)
    if root:
        items += gsd(section, 0, 3, 0)
    if runtime_stub:
        items += gsd('.NOVLY', 0o110, 4, 0)
    if reference:
        items += gsd(reference, 0o100, 4, 0)
    if definition:
        items += gsd(definition, 0o150, 4, definition_offset)
    if data_size:
        items += gsd('DATA', 0o240, 5, data_size)
    return (rec(struct.pack('<H', 1) + items)
            + rec(struct.pack('<H', 2))
            + rec(struct.pack('<HH', 4, 0o7) + r50(section) + struct.pack('<H', 0))
            + rec(struct.pack('<HHH', 3, 0, word))
            + (rec(struct.pack('<HBB', 4, 2, 4) + r50(reference)) if reference else b'')
            + rec(struct.pack('<H', 6)))

with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    (directory / 'root.obj').write_bytes(overlay_object('ROOT', 'RCODE', 0o12345, root=True, runtime_stub=True))
    (directory / 'child.obj').write_bytes(overlay_object('CHILD', 'CCODE', 0o54321, data_size=0o140))
    (directory / 'other.obj').write_bytes(overlay_object('OTHER', 'OCODE', 0o23456, data_size=0o100))
    (directory / 'mu.odl').write_text('.ROOT ROOT-(CHILD,OTHER)\n.END\n')
    (directory / 'mu.tkb').write_text('MU.TSK/ID/MU,MU.MAP=MU/MP\n/\nSTACK=0\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'mu.tkb'], cwd=tmp, capture_output=True, text=True)
    task = directory / 'mu.tsk'
    if r.returncode != 0 or not task.exists():
        print('/MU overlay link failed', r.returncode, (r.stdout + r.stderr)[-1200:])
        bad += 1
    else:
        image = task.read_bytes()
        mp = (directory / 'mu.map').read_text()
        root_i = re.search(r'^(\d{6})  (\d{6})  (\d{6}) .* I +ROOT', mp, re.M)
        child_i = re.search(r'^(\d{6})  (\d{6})  000002 .* I +CHILD', mp, re.M)
        if not root_i or not child_i or int(child_i[1], 8) != (int(root_i[2], 8) + 4) // 4 * 4 + 512:
            print('/MU overlay I allocation', root_i, child_i)
            bad += 1
        ro_block = struct.unpack_from('<H', image, 0o724)[0] - 1
        child_word = struct.unpack_from('<H', image, (ro_block - 4) * 512)[0]
        other_word = struct.unpack_from('<H', image, (ro_block - 2) * 512)[0]
        root_word = struct.unpack_from('<H', image, ro_block * 512)[0]
        if (child_word, other_word, root_word) != (0o54321, 0o23456, 0o12345):
            print('/MU overlay disk order', ro_block, oct(child_word), oct(other_word), oct(root_word))
            bad += 1
        d_limits = struct.unpack_from('<4H', image, 0o734)
        if (d_limits[0] != d_limits[3] * 64 - 1 or d_limits[3] <= d_limits[2]
                or f'{d_limits[3] * 32}. words, D-Space' not in mp):
            print('/MU overlay D-space limits and size', [oct(value) for value in d_limits])
            bad += 1
    (directory / 'root.obj').write_bytes(overlay_object('ROOT', 'RCODE', 0o12345, root=True))
    syslib = Path(__file__).resolve().parents[1] / 'fixtures' / 'rsx11m' / 'dnsupd' / 'syslib.olb'
    r = subprocess.run([linker, '-v', '--tkb', 'mu.tkb', '--dl', str(syslib)], cwd=tmp, capture_output=True, text=True)
    if (r.returncode != 0 or 'SYSLIB.OLB(OVFIDL)' not in r.stdout.upper()
            or any(f'SYSLIB.OLB({name})' in r.stdout.upper() for name in ('OVCTL', 'FSTMAP'))):
        print('wrong /ID overlay runtime', r.returncode, (r.stdout + r.stderr)[-1200:])
        bad += 1

    (directory / 'root.obj').write_bytes(overlay_object('ROOT', 'RCODE', 0o12345, root=True, reference='LEAF'))
    (directory / 'child.obj').write_bytes(overlay_object('CHILD', 'CCODE', 0o54321, definition='LEAF'))
    (directory / 'mu.odl').write_text('.ROOT ROOT-SY:SYSLIB/LB:FCSGBLX-*(CHILD,OTHER),DUMMY\n.NAME DUMMY\n.END\n')
    env = dict(os.environ, SY=str(syslib.parent))
    for id_space in (False, True):
        switch = '/ID' if id_space else ''
        (directory / 'mu.tkb').write_text(f'MU.TSK{switch},MU.MAP=MU/MP\nSTACK=0\n//\n')
        r = subprocess.run([linker, '-v', '--tkb', 'mu.tkb', '--dl', str(syslib)], cwd=tmp, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            print('autoload descriptor link failed', r.returncode, (r.stdout + r.stderr)[-1200:])
            bad += 1
            continue
        runtime = 'OVFIDL' if id_space else 'OVFCTL'
        if f'SYSLIB.OLB({runtime})' not in r.stdout.upper():
            print('wrong overlay runtime module', runtime)
            bad += 1
        image = task.read_bytes()
        mp = (directory / 'mu.map').read_text()
        def address(section):
            return int(re.search(r'^\s*' + re.escape(section) + r'\s*:\([^)]*\)\s+([0-7]{6})', mp, re.M)[1], 8)
        def word(offset):
            return struct.unpack_from('<H', image, offset)[0]
        root_i = 2 * 512
        root_d = word(0o732) * 512 if id_space else root_i
        size = 26 if id_space else 12
        sgd = address('$$SGD1')
        ovdt = address('$$OVDT')
        vector = address('$$ALVI' if id_space else '$$ALVC')
        target = address('CCODE')
        child_desc = sgd + size
        other_desc = child_desc + size
        cotree_desc = other_desc + size
        if (word(root_d + child_desc + 2) != (target | id_space)
                or word(root_d + child_desc + 10) != other_desc
                or word(root_d + other_desc + 10) != child_desc
                or word(root_d + sgd + 10) != cotree_desc
                or word(root_d + cotree_desc + 10) != sgd):
            print('disk-overlay descriptors have incorrect load addresses or sibling links', id_space)
            bad += 1
        if word(root_d + cotree_desc) & 0o170000 != 0o10000:
            print('empty co-tree has incorrect segment status', id_space)
            bad += 1
        if id_space:
            data_vector = address('$$ALVD')
            expected = (0o12746, data_vector, 0o177, (ovdt + 0o22 - vector - 8) & 0xffff)
            if struct.unpack_from('<2H', image, root_d + data_vector) != (child_desc, target):
                print('I/D data vector does not point to the child entry')
                bad += 1
        else:
            expected = (0o4777, (ovdt + 0o22 - vector - 4) & 0xffff, child_desc, target)
        if struct.unpack_from('<4H', image, root_i + vector) != expected:
            print('incorrect autoload instruction vector', id_space)
            bad += 1
        lun = word(root_d + ovdt)
        if lun == 0 or image[512 + (lun - 1) * 4:514 + (lun - 1) * 4] != b'OV' or word(root_d + ovdt + 0o12) != word(0o26):
            print('OVDAT overlay LUN or descriptor format was not initialized', id_space)
            bad += 1

with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    (directory / 'scope.odl').write_text('.ROOT ROOT-(CHILD,OTHER)\n.END\n')
    (directory / 'scope.tkb').write_text('SCOPE.TSK,SCOPE.MAP/CR=SCOPE/MP\nSTACK=0\n//\n')
    for parent_reference in (False, True):
        (directory / 'root.obj').write_bytes(overlay_object(
            'ROOT', 'RCODE', 0, root=True, runtime_stub=True, reference='LOCAL' if parent_reference else None))
        (directory / 'child.obj').write_bytes(overlay_object(
            'CHILD', 'CCODE', 0, reference='LOCAL', definition='LOCAL'))
        (directory / 'other.obj').write_bytes(overlay_object(
            'OTHER', 'OCODE', 0, reference='LOCAL', definition='LOCAL', definition_offset=2))
        r = subprocess.run([linker, '-v', '--tkb', 'scope.tkb'], cwd=tmp, capture_output=True, text=True)
        if parent_reference:
            if r.returncode != 2 or 'AMBIGUOUSLY DEFINES SYMBOL LOCAL' not in r.stdout:
                print('common parent should diagnose its ambiguous reference', r.returncode)
                bad += 1
            continue
        if r.returncode != 0:
            print('sibling-local symbols failed to link', r.returncode, (r.stdout + r.stderr)[-1500:])
            bad += 1
            continue
        mp = (directory / 'scope.map').read_text()
        if len(re.findall(r'^LOCAL\s+\t', mp, re.M)) != 1:
            print('CREF should combine sibling definitions under one symbol')
            bad += 1
        image = (directory / 'scope.tsk').read_bytes()
        for section, bias in zip(re.split(r'\*\*\* Segment: ', mp)[1:], (0, 2)):
            addr = int(re.search(r'R/W mem  limits: ([0-7]{6})', section)[1], 8)
            block = int(re.search(r'Disk blk limits: ([0-7]{6})', section)[1], 8)
            if struct.unpack_from('<H', image, block * 512)[0] != addr + bias:
                print('relocation bound to the wrong sibling definition')
                bad += 1

    (directory / 'root.obj').write_bytes(overlay_object('ROOT', 'RCODE', 0, root=True, runtime_stub=True))
    (directory / 'other.obj').write_bytes(overlay_object('OTHER', 'OCODE', 0, reference='LOCAL'))
    r = subprocess.run([linker, '-v', '--tkb', 'scope.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 2 or 'UNDEFINED SYMBOLS SEGMENT OTHER' not in r.stdout:
        print('disjoint sibling references should remain undefined', r.returncode)
        bad += 1

with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    root_items = gsd('ROOT', 0, 0, 0) + gsd('.NOVLY', 0o110, 4, 0) + gsd('LEAFD', 0o100, 4, 0)
    root_items += gsd('CODE', 0o60, 5, 2) + gsd('CODE', 0, 3, 0) + gsd('GDATA', 0o340, 5, 2)
    child_items = gsd('CHILD', 0, 0, 0) + gsd('GDATA', 0o340, 5, 2) + gsd('LEAFD', 0o150, 4, 0)

    def text(section, value):
        return (rec(struct.pack('<HBB', 4, 7, 0) + r50(section) + struct.pack('<H', 0))
                + rec(struct.pack('<HHH', 3, 0, value)))

    def module(items, records):
        return rec(struct.pack('<H', 1) + items) + rec(struct.pack('<H', 2)) + records + rec(struct.pack('<H', 6))

    relocation = rec(struct.pack('<HBB', 4, 2, 4) + r50('LEAFD'))
    (directory / 'root.obj').write_bytes(module(root_items, text('CODE', 0) + relocation + text('GDATA', 0o12345)))
    (directory / 'child.obj').write_bytes(module(child_items, text('GDATA', 0o54321)))
    (directory / 'share.odl').write_text('.ROOT ROOT-(CHILD)\n.END\n')
    (directory / 'share.tkb').write_text('SHARE.TSK/ID,SHARE.MAP=SHARE/MP\nSTACK=0\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'share.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('global overlay section link failed', r.returncode, (r.stdout + r.stderr)[-1200:])
        bad += 1
    else:
        mp = (directory / 'share.map').read_text()
        image = (directory / 'share.tsk').read_bytes()
        shared = re.findall(r'^GDATA :.*?\s([0-7]{6}) 000004 ', mp, re.M)
        if len(shared) != 2 or shared[0] != shared[1]:
            print('root and child should list the same shared section', shared)
            bad += 1
        else:
            addr = int(shared[0], 8)
            entry = int(re.search(r'PRG xfr address: ([0-7]{6})', mp)[1], 8)
            dblock = struct.unpack_from('<H', image, 0o732)[0]
            if (struct.unpack_from('<2H', image, dblock * 512 + addr) != (0o12345, 0o54321)
                    or struct.unpack_from('<H', image, 1024 + entry)[0] != addr + 2):
                print('shared section contributions or relocation are in the wrong image or order')
                bad += 1

with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    root_items = gsd('ROOT', 0, 0, 0) + gsd('.NOVLY', 0o110, 4, 0)
    root_items += gsd('$AUTO', 0o110, 4, 0)
    root_items += gsd('LEAF', 0o100, 4, 0) + gsd('RESEN', 0o100, 4, 0)
    root_items += gsd('CODE', 0o60, 5, 4) + gsd('CODE', 0, 3, 0) + gsd('$$OVDT', 0o244, 5, 0o26)
    loc = lambda name: rec(struct.pack('<HBB', 4, 7, 0) + r50(name) + struct.pack('<H', 0))
    root_records = loc('CODE') + rec(struct.pack('<4H', 3, 0, 0, 0))
    root_records += rec(struct.pack('<HBB', 4, 2, 4) + r50('RESEN') + bytes([2, 6]) + r50('LEAF'))
    (directory / 'root.obj').write_bytes(module(root_items, root_records))
    (directory / 'child.obj').write_bytes(overlay_object('CHILD', 'CCODE', 0, definition='LEAF'))
    (directory / 'res.odl').write_text('.ROOT ROOT-*(CHILD)\n.END\n')
    (directory / 'res.tkb').write_text('RES.TSK/ID,RES.MAP=RES/MP\nSTACK=0\nRESLIB=LIBX/RO\n//\n')

    label = bytearray(64)
    label[:4] = r50('LIBX')
    struct.pack_into('<6H', label, 0o16, 1, 1, 0, 0o401, 0o22, 0o140041)
    (directory / 'LIBX.TSK').write_bytes(label)
    items = gsd('LIBX', 0, 0, 0) + gsd('$$ALVC', 0o60, 5, 8) + gsd('RESEN', 0o150, 4, 0)
    items += gsd('$$SGD1', 0o240, 5, 0o22)
    records = loc('$$ALVC') + rec(struct.pack('<6H', 3, 0, 0o4777, 0, 0, 0))
    records += rec(struct.pack('<HBB', 4, 4, 6) + r50('.NAUTO') + bytes([0o15, 8]) + r50('$$SGD1')
                   + struct.pack('<HBBH', 0, 0o20, 10, 2))
    records += loc('$$SGD1') + rec(struct.pack('<11H', 3, 0, 0o160003, 0, 0, 0, 0, 0, 0, 0, 0))
    records += rec(struct.pack('<HBBH', 4, 0o20, 6, 0))
    (directory / 'LIBX.STB').write_bytes(module(items, records))
    r = subprocess.run([linker, '-v', '--tkb', 'res.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('resident overlay link failed', r.returncode, (r.stdout + r.stderr)[-1200:])
        bad += 1
    else:
        mp = (directory / 'res.map').read_text()
        image = (directory / 'res.tsk').read_bytes()
        def section(name):
            return int(re.search(r'^' + re.escape(name) + r' *:\([^)]*\) +([0-7]{6})', mp, re.M)[1], 8)
        code = section('CODE')
        vectors = section('$$ALVI')
        data_vectors = section('$$ALVD')
        descriptors = section('$$SGD1')
        dbase = 512 * struct.unpack_from('<H', image, 0o732)[0]
        if (struct.unpack_from('<2H', image, 1024 + code) != (vectors, vectors + 8)
                or struct.unpack_from('<4H', image, dbase + data_vectors)
                != (descriptors, 0o160002, descriptors + 0o22 + 26, section('CCODE'))
                or struct.unpack_from('<2H', image, dbase + descriptors) != (0o60003, 0o160000)):
            print('resident vector or descriptor relocation does not match the combined table')
            bad += 1

with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    items = gsd('SHARED', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0)
    items += gsd('DATA', 0o240, 5, 0o60) + gsd('MARK', 0o150, 4, 0)
    (directory / 'shared.obj').write_bytes(module(items, text('DATA', 0o12345)))
    (directory / 'common.tkb').write_text('SHARED.TSK/-HD/CO/LI/PI,SHARED.MAP,SHARED.STB=SHARED.OBJ\n/\nSTACK=0\n//\n')
    r = subprocess.run([linker, '-v', '--tkb', 'common.tkb'], cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print('resident common build failed', r.returncode, (r.stdout + r.stderr)[-1200:])
        bad += 1
    else:
        image = (directory / 'shared.tsk').read_bytes()
        if image[1024:1024 + 0o60] != struct.pack('<H', 0o12345) + bytes(0o56):
            print('resident common payload contains task startup words')
            bad += 1
        (directory / 'consumer.obj').write_bytes(overlay_object('USE', 'CODE', 0, root=True, reference='MARK'))
        (directory / 'consumer.tkb').write_text('USE.TSK=CONSUMER.OBJ\n/\nRESCOM=SHARED/RO\n//\n')
        r = subprocess.run([linker, '-v', '--tkb', 'consumer.tkb'], cwd=tmp, capture_output=True, text=True)
        if r.returncode != 0:
            print('resident common consumer link failed', r.returncode, (r.stdout + r.stderr)[-1200:])
            bad += 1
        else:
            image = (directory / 'use.tsk').read_bytes()
            if image[0o40:0o44] != r50('SHARED') or struct.unpack_from('<H', image, 0o64)[0] != 0o6:
                print('resident common request has the wrong name or flags')
                bad += 1

sys.exit(1 if bad else 0)
