#!/usr/bin/env python3
"""Link the TESTMD5 objects with the label options (--pr, --priority, --extsk, --par ...) and check the label words
against the values the native TKB writes for the same switches (see doc/link11-design.md, TSK label).
Usage: python3 -I tools/check_label_options.py LINK11 FIXTURE_DIR"""
import os, shutil, struct, subprocess, sys, tempfile
linker, fx = sys.argv[1], sys.argv[2]
files = ['stub/layout.obj', 'md5.obj', 'testmd5.obj', 'hexencod.obj', 'verify.obj', 'stub/m32ops.obj', 'stub/bqtstub.obj']
w = lambda b, o: struct.unpack_from('<H', b, o)[0]
with tempfile.TemporaryDirectory() as tmp:
    names = []
    for f in files:
        shutil.copyfile(os.path.join(fx, f), os.path.join(tmp, os.path.basename(f)))
        names.append(os.path.basename(f))
    r = subprocess.run([linker, '--target=rsx11m', '--da', '--units', '8', '--pr', '--apr', '5', '--priority', '100',
                        '--extsk', '4096', '-b', '120264', '-o', 't.tsk'] + names, cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-1500:]); sys.exit(1)
    d = open(os.path.join(tmp, 't.tsk'), 'rb').read()
want = {'L$BSA': (0o10, 0o120000), 'L$BFLG': (0o30, 0o401), 'L$BPRI': (0o346, 0o144), 'L$BEXT': (0o352, 0o200),
        'APR map': (0o404, 0o277), 'header size': (1024 + 2, 0o202)}
bad = 0
for k, (o, v) in want.items():
    if w(d, o) != v:
        print('%s: got %o want %o' % (k, w(d, o), v)); bad += 1
# /AC:5 with and without /-IP: P2POP reserves the I/O page APR (0200) for both /PR and /AC; /-IP (TS$IOP, 020) leaves it out
# (the native smbacp: flags 020521, APR map 077; testentr /PR: 0277)
for extra, flg, apr in ((['--no-io-page'], 0o20421, 0o77), ([], 0o20401, 0o277)):
    with tempfile.TemporaryDirectory() as tmp:
        for f in files:
            shutil.copyfile(os.path.join(fx, f), os.path.join(tmp, os.path.basename(f)))
        r = subprocess.run([linker, '--target=rsx11m', '--da', '--units', '8', '--ac', '--apr', '5', '-b', '120264',
                            '-o', 't.tsk'] + extra + names, cwd=tmp, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stdout[-1500:]); sys.exit(1)
        d = open(os.path.join(tmp, 't.tsk'), 'rb').read()
    if w(d, 0o30) != flg or w(d, 0o404) != apr:
        print('/AC %s: flags %o (want %o) APR map %o (want %o)' % (extra, w(d, 0o30), flg, w(d, 0o404), apr)); bad += 1
sys.exit(1 if bad else 0)
