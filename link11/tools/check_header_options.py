#!/usr/bin/env python3
"""The task header words the UIC=, ODTV= and TSKV= options set (HDRDF/HEADR: H.CUIC, H.DUIC, H.ODVA/ODVL, H.TKVA/TKVL).
An undefined vector symbol leaves both words zero. Usage: python3 -I tools/check_header_options.py LINK11 FIXTURE_DIR (TESTMD5)"""
import os, re, shutil, struct, subprocess, sys, tempfile
linker, fx = sys.argv[1], sys.argv[2]
files = ['stub/layout.obj', 'md5.obj', 'testmd5.obj', 'hexencod.obj', 'verify.obj', 'stub/m32ops.obj', 'stub/bqtstub.obj']
with tempfile.TemporaryDirectory() as tmp:
    names = []
    for f in files:
        shutil.copyfile(os.path.join(fx, f), os.path.join(tmp, os.path.basename(f)))
        names.append(os.path.basename(f))
    def link(*extra):
        r = subprocess.run([linker, '--target=rsx11m', '--da', '--units', '8', '--map', '-b', '264', '-o', 't.tsk'] + list(extra) + names,
                           cwd=tmp, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stdout[-1500:], r.stderr[-500:]); sys.exit(1)
        return open(os.path.join(tmp, 't.tsk'), 'rb').read(), open(os.path.join(tmp, 't.map'), 'rb').read().decode('latin1')
    img, _ = link()
    word = lambda d, o: struct.unpack_from('<H', d, 1024 + o)[0]
    bad = 0
    if (word(img, 0o10), word(img, 0o12)) != (0o401, 0o401): print('default uic'); bad += 1
    img, text = link('--uic', '[7,10]', '--odtv', 'MD5INI:4', '--tskv', 'NOSUCH:2')
    if (word(img, 0o10), word(img, 0o12)) != ((7 << 8) | 8, (7 << 8) | 8):
        print('uic', oct(word(img, 0o10)), oct(word(img, 0o12))); bad += 1
    m = re.search(r'MD5INI (\d{6})', text)
    if not m: print('no MD5INI in the map'); sys.exit(1)
    if (word(img, 0o22), word(img, 0o24)) != (int(m.group(1), 8), 8): print('odtv', oct(word(img, 0o22)), oct(word(img, 0o24))); bad += 1
    if (word(img, 0o26), word(img, 0o30)) != (0, 0): print('tskv', oct(word(img, 0o26)), oct(word(img, 0o30))); bad += 1
    if word(img, 0o42) != 0o140000 + word(img, 2): print('H.FPSA default', oct(word(img, 0o42))); bad += 1
    img, _ = link('--no-fp', '--slave', '--compat')
    if word(img, 0o42) != 0: print('H.FPSA with --no-fp', oct(word(img, 0o42))); bad += 1
    flg = struct.unpack_from('<H', img, 0o30)[0]
    if (flg & 0o4200) != 0o4200: print('TS$SLV, TS$CMP', oct(flg)); bad += 1
sys.exit(1 if bad else 0)
