"""Survey: link every plain (DA/ID) task of the native sample set from its .tkb and the host-built objects, and compare
the label and header words with the native TSK. Usage: python3 -I tools/survey_native.py LINK11
Sizes differ where the host objects/libraries are not the ones the native task was built with."""
import os, re, struct, subprocess, sys, shutil, glob, tempfile
LINK = sys.argv[1]
NAT = os.path.expanduser('~/net/target.lb/crypto')
BLD = os.path.expanduser(os.environ.get('SURVEY_BUILD', '~/crypto/.vscode/rsx11m/targets/local/build'))
FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'fixtures', 'rsx11m', 'dnsupd')
libs = {'BQTLIB': FX + '/bqtlib.olb', 'IPLIB': FX + '/iplib.olb', 'SYSLIB': FX + '/syslib.olb'}
w = lambda b, o: struct.unpack_from('<H', b, o)[0]

def find_obj(dirname, name):
    for f in os.listdir(dirname):
        if f.upper() == name.upper():
            return os.path.join(dirname, f)
    for sub in os.listdir(dirname):
        p = os.path.join(dirname, sub)
        if os.path.isdir(p):
            for f in os.listdir(p):
                if f.upper() == name.upper():
                    return os.path.join(p, f)
    return None

results = []
for tkb in sorted(glob.glob(NAT + '/*.tkb')):
    base = os.path.basename(tkb)[:-4].upper()
    txt = open(tkb, errors='replace').read().replace('\r', '')
    cmd, _, opts = txt.partition('\n/\n')
    cmd = cmd.replace('\n', '')
    m = re.match(r'(\S+?\.TSK)((?:/[-A-Z]+(?::\S*?)?)*)\s*(?:,(\S+?\.MAP)(?:/\S+)?)?\s*=(.*)', cmd, re.I)
    if not m:
        results.append((base, 'skip: unparsed command')); continue
    sw = m.group(2).upper()
    inputs = [x for x in re.split(r',(?![^\[]*\])', m.group(4)) if x]
    o = opts.upper()
    unsupported = [k for k in ('SUPLIB', 'RESSUP', 'PAR=', 'STACK', 'CMPRT', 'GBLXCL', 'COMMON', 'LIBR', 'ASG', 'PRI', 'UIC', 'EXTTSK') if k in o]
    flags = [s for s in re.findall(r'/([-A-Z]+)', sw)]
    bad = [f for f in flags if f not in ('DA', 'ID', 'MA')]
    if bad or unsupported:
        results.append((base, 'skip: %s %s' % (bad, unsupported))); continue
    units = re.search(r'UNITS=(\d+)', o)
    d = os.path.join(BLD, base)
    if not os.path.isdir(d):
        results.append((base, 'skip: no build dir')); continue
    mp = open(os.path.join(NAT, base.lower() + '.map'), errors='replace').read()
    sl = re.search(r'Stack\s+limits:\s+(\d+)', mp)
    if not sl:
        results.append((base, 'skip: no stack limits')); continue
    with tempfile.TemporaryDirectory() as tmp:
        args = [LINK, '--target=rsx11m', '--map', '-b', '%o' % int(sl.group(1), 8)]
        if 'DA' in flags: args.append('--da')
        if 'ID' in flags: args.append('--id')
        tn = re.search(r'TASK=(\w+)', o)
        if tn: args += ['--task', tn.group(1)]
        if units: args += ['--units', units.group(1)]
        files = []; missing = []
        for i in inputs:
            i = i.split('/')[0].strip()
            if i.upper().startswith('LB:'):
                n = re.split(r'[\]:]', i)[-1].split('.')[0].strip().upper()
                if n in libs:
                    p = os.path.join(tmp, n.lower() + '.olb'); shutil.copy(libs[n], p); files.append(p)
                else: missing.append(i)
            elif i.upper().startswith('SY:') and i.upper().endswith('.OLB'):
                p = find_obj(os.path.join(BLD, 'CRYPTO'), 'CRYPTO.OLB')
                if p: q = os.path.join(tmp, 'crypto.olb'); shutil.copy(p, q); files.append(q)
                else: missing.append(i)
            else:
                p = find_obj(d, os.path.basename(i.split(':')[-1].split(']')[-1]))
                if p: q = os.path.join(tmp, os.path.basename(p)); shutil.copy(p, q); files.append(q)
                else: missing.append(i)
        if missing:
            results.append((base, 'skip: missing ' + ','.join(missing))); continue
        if 'DA' in flags:
            q = os.path.join(tmp, 'odtid.obj'); shutil.copy(FX + '/odtid.obj', q); files.append(q)
        out = os.path.join(tmp, base.lower() + '.tsk')
        r = subprocess.run(args + ['-o', out] + files, cwd=tmp, capture_output=True, text=True)
        if os.environ.get('KEEP') == base: shutil.copytree(tmp, 'keep_' + base, dirs_exist_ok=True)
        if r.returncode not in (0,) and not os.path.exists(out):
            results.append((base, 'link failed rc=%d' % r.returncode)); continue
        ours = open(out, 'rb').read(); nat = open(os.path.join(NAT, base.lower() + '.tsk'), 'rb').read()
        # label + header
        hs = w(nat, 1024 + 2)
        diffs = [a for a in range(0, 1024 + hs, 2) if not (0o32 <= a < 0o40) and w(ours, a) != w(nat, a)]
        results.append((base, 'undef=%s lab+hdr diffs=%d %s' % ('undefined' in r.stdout.lower(), len(diffs), ' '.join('%o:%o/%o' % (a, w(ours,a), w(nat,a)) for a in diffs[:14]))))
for r in results: print(*r)
