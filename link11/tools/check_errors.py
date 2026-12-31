#!/usr/bin/env python3
"""TKB diagnostics that the pass 1 / pass 2 code raises (RSX target), checked with small hand-made object modules:
E17 (a second module defines the transfer address), E18 (an odd transfer address, a section that is not there),
and that a dummy transfer address (value 1) is not an error. usage: check_errors.py LINK11"""
import os, re, struct, subprocess, sys, tempfile
linker = os.path.abspath(sys.argv[1])

def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i+1]) * 40 + s.index(n[i+2])) for i in (0, 3))
def rec(p):
    r = b'\x01\x00' + struct.pack('<H', len(p) + 4) + p
    return r + bytes([(-sum(r)) & 0xff])
def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)
def module(name, xfr_section, xfr_value, extra=b''):
    body = (struct.pack('<H', 1) + gsd(name, 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0o1000) + extra
            + gsd(xfr_section, 0, 3, xfr_value))
    return rec(body) + rec(struct.pack('<H', 2)) + rec(struct.pack('<H', 6))

bad = 0
def check(label, cond, text=''):
    global bad
    if not cond:
        bad += 1
        print('FAIL', label, text[-600:])

def link(tmp, objs, expect_rc):
    for name, data in objs.items():
        open(os.path.join(tmp, name), 'wb').write(data)
    r = subprocess.run([linker, '--target=rsx11m', '--allow-undefined', '-o', 'T.TSK'] + list(objs), cwd=tmp,
                       capture_output=True, text=True)
    return r.returncode, re.sub(r' +', ' ', r.stdout + r.stderr)

with tempfile.TemporaryDirectory() as tmp:
    # one transfer address: no diagnostic
    rc, out = link(tmp, {'a.obj': module('MODA', '. ABS.', 0o1000)}, 0)
    check('one transfer address', rc == 0 and 'DIAG' not in out, out)
    # a dummy transfer address (1) next to a real one: no diagnostic
    rc, out = link(tmp, {'a.obj': module('MODA', '. ABS.', 0o1000), 'b.obj': module('MODB', '. ABS.', 1)}, 0)
    check('dummy transfer address', rc == 0 and 'DIAG' not in out, out)
    # two real ones: E17 naming the second module, status ERROR
    rc, out = link(tmp, {'a.obj': module('MODA', '. ABS.', 0o1000), 'b.obj': module('MODB', '. ABS.', 0o1002)}, 2)
    check('E17 diagnostic', 'MODULE MODB MULTIPLY DEFINES XFR ADDR IN SEG' in out, out)
    check('E17 status', rc == 2, out)
    check('E17 keeps the first', 'MODA' not in out.split('MULTIPLY')[0].split('DIAG')[-1], out)
    # an odd transfer address: E18, status ERROR
    rc, out = link(tmp, {'a.obj': module('MODC', '. ABS.', 0o1001)}, 2)
    check('E18 odd', 'MODULE MODC ILLEGALLY DEFINES XFR ADDR' in out and ' 1001' in out, out)
    check('E18 status', rc == 2, out)
    # a section that is not in the module: E18 and no fatal error
    rc, out = link(tmp, {'a.obj': module('MODD', 'NOSECT', 0o10)}, 2)
    check('E18 no section', 'MODULE MODD ILLEGALLY DEFINES XFR ADDR NOSECT 10' in out and 'FATAL' not in out, out)

    # a damaged object file: E14, status SEVERE (fatal)
    junk = rec(struct.pack('<H', 1) + gsd('BAD', 0, 0, 0)) + rec(struct.pack('<H', 99))
    rc, out = link(tmp, {'j.obj': junk}, 4)
    check('E14 damaged object', 'FILE j.obj HAS ILLEGAL FORMAT' in out.replace('/', ' ').replace('  ', ' ') or 'HAS ILLEGAL FORMAT' in out, out)
    check('E14 status', rc == 4, out)
    # the task image cannot be created: E11
    open(os.path.join(tmp, 'a.obj'), 'wb').write(module('MODA', '. ABS.', 0o1000))
    r = subprocess.run([linker, '--target=rsx11m', '-o', 'nodir/T.TSK', 'a.obj'], cwd=tmp, capture_output=True, text=True)
    check('E11 output open', 'OPEN FAILURE ON FILE' in r.stdout and r.returncode == 4, r.stdout)

    # command file errors: unknown switch E3, no '=' E1, missing command file E7
    def tkb(text):
        open(os.path.join(tmp, 'c.tkb'), 'w').write(text)
        r = subprocess.run([linker, '--tkb', 'c.tkb'], cwd=tmp, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr
    rc, out = tkb('T.TSK/ZZ=A.OBJ\n/\n//\n')
    check('E3 task switch', 'ILLEGAL SWITCH' in out and '/ZZ' in out and rc == 4, out)
    rc, out = tkb('T.TSK,T.MAP/ZZ=A.OBJ\n/\n//\n')
    check('E3 map switch', 'ILLEGAL SWITCH' in out and rc == 4, out)
    rc, out = tkb('T.TSK A.OBJ\n/\n//\n')
    check('E1 no equals sign', 'COMMAND SYNTAX ERROR' in out and rc == 4, out)
    r = subprocess.run([linker, '--tkb', 'nothere.tkb'], cwd=tmp, capture_output=True, text=True)
    check('E7 command file open', 'INDIRECT FILE OPEN FAILURE' in r.stdout and r.returncode == 4, r.stdout)

    # WNDWS=15 is the most that can be asked for; an ID task has 2 windows of its own, 2 + 15 is more than an extended task (16) can have
    open(os.path.join(tmp, 'a.obj'), 'wb').write(module('MODA', '. ABS.', 0o1000))
    open(os.path.join(tmp, 'w.tkb'), 'w').write('W.TSK/ID=A.OBJ\n/\nWNDWS=15\n//\n')
    r = subprocess.run([linker, '--tkb', 'w.tkb'], cwd=tmp, capture_output=True, text=True)
    check('E86 too many windows', 'TASK REQUIRES TOO MANY WINDOW BLOCKS' in r.stdout and r.returncode == 4, r.stdout)

    # an ODL file that ends without .END: E94
    open(os.path.join(tmp, 'noend.odl'), 'w').write('.ROOT A\n')
    r = subprocess.run([linker, '--target=rsx11m', '--odl', 'noend.odl', '-o', 'T.TSK', 'a.obj'], cwd=tmp, capture_output=True, text=True)
    check('E94 ODL without .END', 'END OF FILE REACHED BEFORE .END' in r.stdout and r.returncode == 4, r.stdout)

sys.exit(1 if bad else 0)
