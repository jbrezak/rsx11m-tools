#!/usr/bin/env python3
"""Verify a fixture directory against its manifest.json (sizes and SHA-256).
Exit 0 if all present and unchanged, 1 otherwise. Usage: python3 -I tools/check_fixture_manifest.py [fixture-dir]"""
import argparse, hashlib, json, os, sys


def sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


ap = argparse.ArgumentParser()
ap.add_argument('fixture', nargs='?', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'fixtures', 'rsx11m', 'testmd5'))
a = ap.parse_args()
root = a.fixture
m = json.load(open(os.path.join(root, 'manifest.json')))
bad = 0
for nm, e in m['files'].items():
    p = os.path.join(root, nm)
    if not os.path.exists(p):
        print('MISSING ' + nm); bad += 1
    elif os.path.getsize(p) != e['size'] or sha256(p) != e['sha256']:
        print('CHANGED ' + nm); bad += 1
print('%s: %d files checked, %d problems' % (m['task'], len(m['files']), bad))
sys.exit(1 if bad else 0)
