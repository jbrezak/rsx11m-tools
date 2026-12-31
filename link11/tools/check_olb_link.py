#!/usr/bin/env python3
"""Link the DNSUPD fixture against its native libraries and compare which library modules
were pulled in with the ones the native TKB map lists.

usage: check_olb_link.py LINK11 FIXTURE_DIR

Differences that are expected and listed here:
  odtid.obj is the oracle's block copy (counted records), read through the record-file conversion;
  it stands in for the ODT the native task had from /DA, so .ODCVT is pulled from SYSLIB as natively
  the others define only absolute symbols (no PSECT contribution), so a native map has no
  line for them even though TKB read them
"""
import os, re, subprocess, sys, tempfile

ABSOLUTE_ONLY = {('iplib', 'IP'), ('iplib', 'RESSYM'), ('syslib', 'DIRSYM'),
                 ('syslib', 'FCSGBL'), ('syslib', 'QIOSYM'), ('syslib', 'VCTDF')}
NATIVE_ONLY_OK = set()

OBJECTS = 'dnsupd dnscfg dnskey dnstim dnswir dnsnet dnsver hmsha256 sha256 m32ops rngcore rngmix chacha20 odtid'.split()
LIBRARIES = ['iplib', 'bqtlib', 'syslib']


def main(link11, fixture):
    fixture = os.path.abspath(fixture)
    with tempfile.TemporaryDirectory() as work:
        cmd = [os.path.abspath(link11), '-v', '--da', '--target=rsx11m', '--map', '-o', os.path.join(work, 'd.tsk')]
        cmd += [os.path.join(fixture, o + '.obj') for o in OBJECTS]
        cmd += [os.path.join(fixture, l + '.olb') for l in LIBRARIES]
        r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, errors='replace')
        if r.returncode != 0:
            print(r.stdout[-2000:], r.stderr[-1000:])
            print('FAIL: link exited %d (undefined globals or error)' % r.returncode)
            return 1
        ours = set(re.findall(r'found in \S*?(\w+)\.olb\((\S+?)\)', r.stdout))
    native = set()
    with open(os.path.join(fixture, 'dnsupd.map'), errors='replace') as f:
        for line in f:
            m = re.search(r'(\S+)\s+\S+\s+(\w+)\.OLB;\d+', line)
            if m:
                native.add((m.group(2).lower(), m.group(1)))
    only_native = native - ours - NATIVE_ONLY_OK
    only_ours = ours - native - ABSOLUTE_ONLY
    print('library modules: native map %d, pulled %d' % (len(native), len(ours)))
    if only_native or only_ours:
        print('FAIL: in the native map only:', sorted(only_native))
        print('FAIL: pulled only:', sorted(only_ours))
        return 1
    print('OK')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1], sys.argv[2]))
