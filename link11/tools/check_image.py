#!/usr/bin/env python3
"""Link a fixture with link11 and compare the loaded image with the native TKB task image.
Usage: python3 -I tools/check_image.py LINK11 FIXTURE_DIR
The fixture's image-check.json lists the input files, the link options, the native .TSK and, for each
address space ("spaces": one for a plain task, I and D for an ID task), the file offset of virtual
address 0 in our output and in the native task, the address range to compare and the ranges to ignore
(stubbed or TKB-created contents). For compatibility a single space can be given with the
keys native_image_offset, range and exclude. Exit 0 if every word outside the excluded ranges is equal."""
import json, os, re, shutil, struct, subprocess, sys, tempfile

linker, fx = sys.argv[1], sys.argv[2]
cfg = json.load(open(os.path.join(fx, 'image-check.json')))
out = cfg.get('output', 'image.sav')
spaces = cfg.get('spaces') or [{'name': 'image', 'ours_offset': 0, 'native_offset': cfg['native_image_offset'],
                                'range': cfg['range'], 'exclude': cfg['exclude']}]
with tempfile.TemporaryDirectory() as tmp:
    names = []
    for f in cfg['files']:
        shutil.copyfile(os.path.join(fx, f), os.path.join(tmp, os.path.basename(f)))
        names.append(os.path.basename(f))
    if cfg.get('tkb'):          # a TKB command file; LB: and SY: are the temporary directory holding the fixture's files
        env = dict(os.environ, LB=tmp, SY=tmp)
        for k in cfg.get('env', {}):     # more logical names (RESSUP=CRYPTO$LIB:CRPSMB), also the temporary directory
            env[k] = tmp
        r = subprocess.run([linker, '--tkb', cfg['tkb']], cwd=tmp, env=env, capture_output=True, text=True)
    else:
        r = subprocess.run([linker] + cfg['link_options'] + ['-o', out] + names, cwd=tmp,
                           capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-2000:])
        print('link failed, exit', r.returncode)
        sys.exit(1)
    oursstb = None
    if 'native_stb' in cfg:          # the symbol file the link writes next to the task (the STB=... output of the command file)
        stbname = os.path.splitext(out)[0]
        stbpath = next((os.path.join(tmp, stbname + e) for e in ('.STB', '.stb') if os.path.exists(os.path.join(tmp, stbname + e))), None)
        oursstb = open(stbpath, 'rb').read() if stbpath else b''
    outpath = next((os.path.join(tmp, o) for o in (out, out.lower(), out.upper()) if os.path.exists(os.path.join(tmp, o))), os.path.join(tmp, out))
    ours = open(outpath, 'rb').read()
    ourmap = None
    if 'native_map' in cfg:
        mapname = os.path.splitext(out)[0]
        mappath = next((os.path.join(tmp, mapname + e) for e in ('.MAP', '.map') if os.path.exists(os.path.join(tmp, mapname + e))), None)
        ourmap = open(mappath, 'rb').read().decode('latin1')
tsk = open(os.path.join(fx, cfg['native_task']), 'rb').read()
w = lambda b, o: struct.unpack_from('<H', b, o)[0] if o + 2 <= len(b) else -1   # past the end of a short image: different
failed = False
for sp in spaces:
    lo, hi = (int(x, 8) for x in sp['range'])
    excl = [(int(a, 8), int(b, 8)) for a, b, _ in sp['exclude']]
    oo, no = sp['ours_offset'], sp['native_offset']
    todo = [a for a in range(lo, hi, 2) if not any(x <= a < y for x, y in excl)]
    bad = [a for a in todo if w(ours, oo + a) != w(tsk, no + a)]
    for a in bad[:20]:
        print('%s differs at %06o: ours %06o native %06o' % (sp['name'], a, w(ours, oo + a), w(tsk, no + a)))
    print('%s: %d words compared, %d differ' % (sp['name'], len(todo), len(bad)))
    failed = failed or bool(bad)


if oursstb is not None:
    natstb = open(os.path.join(fx, cfg['native_stb']), 'rb').read()
    bad = [i for i in range(max(len(oursstb), len(natstb))) if oursstb[i:i + 1] != natstb[i:i + 1]]
    print('stb: %d bytes native, %d ours, %d differ' % (len(natstb), len(oursstb), len(bad)))
    for i in bad[:8]:
        print('stb differs at %04o: ours %s native %s' % (i, oursstb[i:i + 8].hex(' '), natstb[i:i + 8].hex(' ')))
    failed = failed or bool(bad)


def normalize(text, drop):
    # what is not comparable: the page title (tool and version), the date, the file versions, TKB's own statistics
    text = text.split('*** Task builder statistics')[0]
    lines = []
    for l in text.replace('\r', '').split('\n'):
        if 'Memory allocation map' in l:
            continue
        l = re.sub(r'\d\d-[A-Z]{3}-\d\d   \d\d:\d\d', '', l)
        l = re.sub(r';\d+$', '', l)
        if any(re.match(d, l) for d in drop):
            continue
        lines.append(l.rstrip())
    return lines


if ourmap is not None:
    natmap = open(os.path.join(fx, cfg['native_map']), 'rb').read().decode('latin1')
    a, b = normalize(natmap, cfg.get('map_ignore', [])), normalize(ourmap, cfg.get('map_ignore', []))
    diffs = [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if x != y]
    for i, x, y in diffs[:10]:
        print('map line %d\n  native: %s\n  ours:   %s' % (i + 1, x, y))
    print('map: %d lines compared, %d differ%s' % (min(len(a), len(b)), len(diffs), '' if len(a) == len(b) else ', line counts %d and %d' % (len(a), len(b))))
    failed = failed or bool(diffs) or len(a) != len(b)
sys.exit(1 if failed else 0)
