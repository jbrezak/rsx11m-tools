"""mkcross builds the DEC C samples (BQT IPC, EMACS skeleton) on DEC C's run-time (gcc.dec).

Needs the GCC build (RSXCC_GCC), the RSX11M system files (EXTERNAL_TEST_FIXTURES), link11 and the target's libraries; skipped without them.  The tasks are
the ones tests/gcc/build.sh makes by hand (they were compared byte for byte when this was written)."""
import glob
import json
import os
import shutil
import subprocess
import sys

import pytest

TOOLS = os.path.join(os.path.dirname(__file__), '..', 'tools')
ROOT = os.environ.get('RSX_ROOT', '')      # a build root with tools/gcc-pdp11 and system/current (skips when unset)
CATALOG = os.environ.get('EXTERNAL_TEST_FIXTURES', '')   # the extracted RSX11M system files
GCC = os.environ.get('RSXCC_GCC') or os.path.join(ROOT, 'tools', 'gcc-pdp11', 'obj', 'gcc')
OLB = os.environ.get('RSX_OLB') or os.path.join(ROOT, 'system', 'current', 'olb')
BQT = os.environ.get('BQT_SRC') or os.path.join(CATALOG, 'ipc')
EMA = os.environ.get('EMA_SRC') or os.path.join(CATALOG + '.mim', 'ema')
LINK11 = os.environ.get('LINK11') or shutil.which('link11') or os.path.join(ROOT, 'tools', 'rsx11m-tools', 'link11', 'build', 'link11')

pytestmark = pytest.mark.skipif(
    not (os.path.isfile(os.path.join(TOOLS, 'rsxlib', 'dec', 'vfmt.c')) and os.path.isfile(os.path.join(GCC, 'xgcc')) and os.path.isdir(OLB) and os.path.isfile(LINK11)
         and shutil.which('macro11')),
    reason='needs the GCC build, The target libraries, link11 and macro11')


def _target(name, sources, libs):
    return {'name': name, 'output': name.upper(), 'remoteRoot': 'SY:[GCCT]', 'sources': sources, 'gcc': {'dec': True},
            'tkb': {'task': name.upper(), 'units': 8, 'options': ['STACK=512'], 'libs': libs}}


def _build(tmp_path, targets):
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': targets}))
    env = dict(os.environ, RSXCC_GCC=GCC)
    gen = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model', 'rsx11m.build.json',
                          '--link11', LINK11, '--lib-dir', OLB, '--output', 'Makefile'],
                         cwd=tmp_path, capture_output=True, text=True, env=env)
    assert gen.returncode == 0, gen.stderr
    made = subprocess.run(['make', '-k', '-j4'], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert made.returncode == 0, made.stdout[-2000:] + made.stderr[-2000:]


@pytest.mark.skipif(not os.path.isdir(BQT), reason='no BQT ipc catalog')
def test_ipc_samples_build_through_mkcross(tmp_path):
    names = []
    for t in ('test7', 'test8', 'testif', 'testc'):
        found = sorted(glob.glob(os.path.join(BQT, t + '.c;*')), key=lambda p: int(p.rsplit(';', 1)[1]))
        if not found:
            pytest.skip('no %s.c in the catalog' % t)
        shutil.copy(found[-1], tmp_path / (t + '.c'))
        names.append(t)
    libs = ['LB:[1,1]IPC.OLB/LB', 'LB:[1,1]IPLIB.OLB/LB', 'LB:[1,1]CEISRSX.OLB/LB']
    _build(tmp_path, [_target(t, [t + '.c'], libs) for t in names])
    for t in names:
        tsk = tmp_path / 'build' / t.upper() / (t + '.tsk')
        assert tsk.is_file() and tsk.stat().st_size > 512, t


@pytest.mark.skipif(not os.path.isfile(os.path.join(EMA, 'EMACS.C')), reason='no EMACS catalog')
def test_emacs_skeleton_builds_through_mkcross(tmp_path):
    for f in ('EMACS', 'FILE', 'BUF', 'MEM'):
        shutil.copy(os.path.join(EMA, f + '.C'), tmp_path / (f.lower() + '.c'))
    for f in ('BUF', 'FILE', 'MEM'):
        shutil.copy(os.path.join(EMA, f + '.H'), tmp_path / (f.lower() + '.h'))
    _build(tmp_path, [_target('emacs', ['emacs.c', 'file.c', 'buf.c', 'mem.c'], ['LB:[1,1]CEISRSX.OLB/LB'])])
    assert (tmp_path / 'build' / 'EMACS' / 'emacs.tsk').stat().st_size > 512
