#!/usr/bin/env python3
"""Import one native RSX-11M-PLUS TKB task as a self-contained fixture directory.

Copies the native .TSK/.MAP/.TKB(/.STB) and every input file the map names into the fixture directory and
writes manifest.json (SHA-256, sizes, native command line, parsed map fields). Example:
  python3 -I tools/make_fixture_manifest.py --artifacts ~/net/target.lb/crypto --task TESTMD5 \\
      --dest fixtures/rsx11m/testmd5 --source-repo PATH/TO/PROJECT \\
      --extra BQTLIB.OLB=~/Source/rsx11m-tools/olb/bqtlib.olb \\
      --extra ODT.OBJ="$EXTERNAL_TEST_FIXTURES/001001/odt.obj;2"
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def fileinfo(path):
    return {'size': os.path.getsize(path), 'sha256': sha256(path)}


def obj_framing(path):
    """'framed' = formatted-binary records (01 00 <len> ...); 'length-prefixed' = ODS-1 R.VAR block copy: <count><data> records padded
    to even (record structure preserved, e.g. an extraction of the RSX11M system files); 'stripped' = record data only; 'other'."""
    with open(path, 'rb') as f:
        d = f.read()
    if len(d) < 6:
        return 'other'
    w = lambda o: d[o] | d[o + 1] << 8
    if w(0) == 1 and w(2) >= 6 and w(4) == 1:
        return 'framed'
    o, n = 0, 0
    while o + 2 <= len(d):
        if w(o) == 0xffff:                       # FD.BLK: rest of the block is dead space
            o = (o // 512 + 1) * 512
            continue
        if not (o + 4 <= len(d) and 0 < w(o) < 0x1000 and w(o + 2) in (1, 2, 3, 4, 5, 6, 7)):
            break
        o += 2 + w(o) + (w(o) & 1)
        n += 1
    if o == len(d) and n > 1:
        return 'length-prefixed'
    if w(0) == 1:
        return 'stripped'
    return 'other'


MAP_FIELDS = [
    ('task_name', r'^Task\s+name\s*:\s*(.*?)\s*$'),
    ('partition', r'^Partition name\s*:\s*(.*?)\s*$'),
    ('ident', r'^Identification\s*:\s*(.*?)\s*$'),
    ('uic', r'^Task\s+UIC\s*:\s*(.*?)\s*$'),
    ('stack_limits', r'^Stack\s+limits:\s*(.*?)\s*$'),
    ('odt_xfr', r'^ODT xfr address:\s*(.*?)\s*$'),
    ('prg_xfr', r'^PRG xfr address:\s*(.*?)\s*$'),
    ('attributes', r'^Task attributes:\s*(.*?)\s*$'),
    ('windows', r'^Total address windows:\s*(.*?)\s*$'),
    ('image_size', r'^Task\s+image\s+size\s*:\s*(.*?)\s*$'),
    ('address_limits', r'^Task address limits:\s*(.*?)\s*$'),
    ('disk_blocks', r'^R-W disk blk limits:\s*(.*?)\s*$'),
]


def parse_map(path):
    text = open(path, encoding='latin-1').read()
    lines = text.splitlines()
    out = {}
    for line in lines[:5]:
        m = re.search(r'(\S+)\s+Memory allocation map\s+(TKB \S+)', line)
        if m:
            out['task_image'], out['tkb_version'] = m.group(1), m.group(2)
            break
    for key, rx in MAP_FIELDS:
        for line in lines[:40]:
            mm = re.match(rx, line)
            if mm:
                out[key] = mm.group(1)
                break
    # Contributing files, from section synopsis rows: "addr size words MODULE IDENT FILE;ver"
    files = []
    for line in lines:
        mm = re.match(r'^\s+[0-7]{6}\s+[0-7]{6}\s+\d+\.\s+(\S+)\s+(\S+)\s+(\S+;\d+)\s*$', line)
        if mm and mm.group(3) not in files:
            files.append(mm.group(3))
    out['input_files'] = files
    out['segments'] = [l.split(':', 1)[1].strip() for l in lines if l.startswith('*** Root segment:')]
    out['overlaid'] = any('Overlay' in l or 'overlay' in l for l in lines)
    return out


def git_info(repo):
    def run(*a):
        return subprocess.run(['git', '-C', repo, *a], capture_output=True, text=True, check=True).stdout.strip()
    try:
        return {'commit': run('rev-parse', 'HEAD'), 'dirty': bool(run('status', '--porcelain', '--', 'src', 'test'))}
    except Exception as e:  # not a repo or no git
        return {'error': str(e)}


def main():
    ap = argparse.ArgumentParser(description='Import one native task as a self-contained fixture')
    ap.add_argument('--artifacts', required=True, help='directory with the native TSK/MAP/TKB/OBJ files')
    ap.add_argument('--task', required=True, help='task base name, e.g. TESTMD5')
    ap.add_argument('--dest', required=True, help='fixture directory to create, e.g. fixtures/rsx11m/testmd5')
    ap.add_argument('--source-repo', help='git repo the sources came from (records its commit)')
    ap.add_argument('--host-objs', help='directory of macro11-built OBJ files (formatted binary). They become the '
                    'input objects; the native copies from --artifacts go to native/ as reference only')
    ap.add_argument('--extra', action='append', default=[], metavar='NAME=PATH',
                    help='input not in the artifacts directory (e.g. BQTLIB.OLB=path); recorded as provenance')
    a = ap.parse_args()
    root = os.path.expanduser(a.artifacts)
    names = {n.lower(): n for n in os.listdir(root)}
    base = a.task.lower()
    os.makedirs(a.dest, exist_ok=True)
    copied = {}

    def take(src, name, role, **extra):
        dst = os.path.join(a.dest, name)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        e = fileinfo(dst)
        e['role'] = role
        e.update(extra)
        copied[name] = e

    for ext in ('tkb', 'tsk', 'map', 'stb'):
        if base + '.' + ext in names:
            take(os.path.join(root, names[base + '.' + ext]), a.task.lower() + '.' + ext, 'native-' + ext)
    mp = parse_map(os.path.join(a.dest, base + '.map'))
    for ref in mp['input_files']:
        nm, ver = ref.split(';')
        low = nm.lower()
        if low in names:
            path = os.path.join(root, names[low])
            kind = 'input-olb' if low.endswith('.olb') else 'input-obj'
            extra = {'map_reference': ref, 'source_dir': a.artifacts}
            hostnames = {n.lower(): n for n in os.listdir(os.path.expanduser(a.host_objs))} if a.host_objs else {}
            if kind == 'input-obj' and low in hostnames:
                hp = os.path.join(os.path.expanduser(a.host_objs), hostnames[low])
                take(hp, low, 'input-obj', map_reference=ref, source_dir=a.host_objs, framing=obj_framing(hp),
                     origin='macro11')
                take(path, 'native/' + low, 'native-obj', map_reference=ref, source_dir=a.artifacts,
                     framing=obj_framing(path), origin='native MACRO')
            else:
                if kind == 'input-obj':
                    extra['framing'] = obj_framing(path)
                take(path, low, kind, **extra)
            stem = low.rsplit('.', 1)[0]
            for ext in ('mac', 'lst'):   # provenance for the module sources and listings
                if stem + '.' + ext in names and kind == 'input-obj':
                    take(os.path.join(root, names[stem + '.' + ext]), stem + '.' + ext, 'provenance-' + ext)
    for item in a.extra:
        nm, path = item.split('=', 1)
        path = os.path.expanduser(path)
        ref = [r for r in mp['input_files'] if r.split(';')[0].lower() == nm.lower()]
        isolb = nm.lower().endswith('.olb')
        extra = {'map_reference': ref[0] if ref else None, 'source_path': path}
        if not isolb:
            extra['framing'] = obj_framing(path)
        take(path, nm.lower(), 'input-olb' if isolb else 'input-obj', **extra)
    # files written by hand in the fixture (host stubs and the image check) are kept and recorded
    for sub, role in (('stub', 'host-stub'), ('image-check.json', 'image-check-config')):
        full = os.path.join(a.dest, sub)
        paths = [full] if os.path.isfile(full) else [os.path.join(full, n) for n in sorted(os.listdir(full))] if os.path.isdir(full) else []
        for pth in paths:
            e = fileinfo(pth)
            e['role'] = role
            copied[os.path.relpath(pth, a.dest)] = e
    missing = [r for r in mp['input_files'] if r.split(';')[0].lower() not in copied]
    manifest = {
        'task': a.task.upper(),
        'native_command_file': open(os.path.join(a.dest, base + '.tkb'), encoding='latin-1').read(),
        'native_map': mp,
        'source_repo': git_info(os.path.expanduser(a.source_repo)) if a.source_repo else None,
        'unresolved_inputs': missing,
        'files': dict(sorted(copied.items())),
        'notes': [
            'origin=macro11 inputs are formatted-binary objects from the host cross-assembler; native/ holds the '
            'target-assembled objects (framing as copied) for the later native-input work.',
            'framing=stripped means the OBJ lost its formatted-binary record framing in transfer; link11 cannot read it.',
            'Native OBJ/OLB were taken after the TSK was built; the map cites versions (map_reference) that cannot be '
            'read from the files. The pairing is confirmed only when the host link reproduces the native map.',
        ],
    }
    with open(os.path.join(a.dest, 'manifest.json'), 'w') as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
        f.write('\n')
    print('%s: %d files copied to %s; unresolved inputs: %s' % (a.task.upper(), len(copied), a.dest, missing))


if __name__ == '__main__':
    sys.exit(main())
