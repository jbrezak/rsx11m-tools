#!/usr/bin/env python3
"""The /CR global cross reference appended to the map: the heading, the column layout (NAME, tab, value with -R for a
relocatable one, then one cell per module, # for the one that defines the symbol), the symbols in the order of the map.
Usage: python3 -I tools/check_cref.py LINK11 FIXTURE_DIR (TESTMD5)"""
import os, re, shutil, subprocess, sys, tempfile
linker, fx = sys.argv[1], sys.argv[2]
files = ['stub/layout.obj', 'md5.obj', 'testmd5.obj', 'hexencod.obj', 'verify.obj', 'stub/m32ops.obj', 'stub/bqtstub.obj']
with tempfile.TemporaryDirectory() as tmp:
    names = []
    for f in files:
        shutil.copyfile(os.path.join(fx, f), os.path.join(tmp, os.path.basename(f)))
        names.append(os.path.basename(f))
    r = subprocess.run([linker, '--target=rsx11m', '--da', '--units', '8', '--cross-reference', '-b', '264', '-o', 't.tsk'] + names,
                       cwd=tmp, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-1500:]); sys.exit(1)
    text = open(os.path.join(tmp, 't.map'), 'rb').read().decode('latin1')
bad = 0
i = text.rfind('\f')
page = text[i + 1:].split('\r\n')
if not re.match(r'T {0,10}CREATED BY  TKB    ON \d\d-[A-Z]{3}-\d\d AT \d\d:\d\d\tPAGE 1$', page[0]): print('heading', repr(page[0])); bad += 1
if page[2] != 'GLOBAL CROSS REFERENCE                                  CREF   05.00 ': print('title', repr(page[2])); bad += 1
if page[4] != 'SYMBOL\tVALUE\t   REFERENCES...': print('columns', repr(page[4])); bad += 1
rows = [l for l in page[6:] if l]
line = re.compile(r'^[^\t]{6}\t[0-7]{6}(-R|  )  ([# ] [^ ].{5})(  [# ] .{6})*$')
for l in rows:
    if not line.match(l): print('row', repr(l)); bad += 1
if not any('-R' in l and '# ' in l for l in rows): print('no relocatable defined symbol'); bad += 1
if not 0 < len(rows) <= 52: print('rows', len(rows)); bad += 1
sys.exit(1 if bad else 0)
