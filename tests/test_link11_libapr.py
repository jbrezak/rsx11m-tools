"""link11 gives the position-independent libraries of a task their APRs the way the native TKB does (P2POP, APRAL): libraries with
a fixed address (absolute) or an explicit APR first, then the others largest first, each at the highest free APRs.  X11RES (a
user-owned, position-independent supervisor library of 0o26000 bytes) and FCSFSL (the system's, 0o40000 bytes) are linked into
one task: FCSFSL takes 140000 and X11RES 100000, whatever the order of the options (the native RSXTERM)."""
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
BUILT = HERE.parent / 'link11' / 'build' / 'link11'
LINK11 = str(BUILT) if BUILT.exists() else (shutil.which('link11') or str(BUILT))
FIX = HERE / 'fixtures' / 'libapr'

pytestmark = [pytest.mark.skipif(not Path(LINK11).exists(), reason='link11 not built'),
              pytest.mark.skipif(not all((FIX / n).exists() for n in ('fcsfsl.stb', 'fcsfsl.tsk', 'x11res.stb', 'x11res.tsk')),
                                 reason="the library task fixtures are not present (fcsfsl.stb is a file of the target)")]


def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i + 1]) * 40 + s.index(n[i + 2])) for i in (0, 3))


def rec(p):
    r = b'\x01\x00' + struct.pack('<H', len(p) + 4) + p
    return r + bytes([(-sum(r)) & 0xff])


def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)


OBJ = (rec(struct.pack('<H', 1) + gsd('LIBAPR', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0) + gsd('      ', 0o40, 5, 0o1004)
           + gsd('      ', 0, 3, 0))
       + rec(struct.pack('<H', 2))
       + rec(struct.pack('<H', 4) + bytes([0o007, 0]) + r50('      ') + struct.pack('<H', 0))
       + rec(struct.pack('<H', 3) + struct.pack('<H', 0) + bytes(4))
       + rec(struct.pack('<H', 6)))


def link(tmp_path, *libopts):
    for f in FIX.iterdir():
        shutil.copyfile(f, tmp_path / f.name)
    (tmp_path / 'use.obj').write_bytes(OBJ)
    r = subprocess.run([LINK11, '--target=rsx11m', '-o', 'use.tsk', 'use.obj', *libopts], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    d = (tmp_path / 'use.tsk').read_bytes()
    w = lambda off: struct.unpack_from('<H', d, off)[0]
    return {i: (w(0o40 + 28 * i + 4), w(0o40 + 28 * i + 6), w(0o40 + 28 * i + 8)) for i in range(2)}


@pytest.mark.parametrize('opts', [('--ressup', 'x11res/SV', '--suplib', 'fcsfsl/SV'),
                                  ('--suplib', 'fcsfsl/SV', '--ressup', 'x11res/SV')])
def test_largest_pi_library_takes_the_top_apr(tmp_path, opts):
    ents = link(tmp_path, *opts)
    by_sa = sorted(v[0] for v in ents.values())
    assert by_sa == [0o100000, 0o140000], [oct(v[0]) for v in ents.values()]
    sizes = {v[0]: v[2] - v[0] + 1 for v in ents.values()}
    assert sizes[0o140000] == 0o40000 and sizes[0o100000] == 0o26000
