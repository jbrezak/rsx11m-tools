"""link11 bases a /PR task at APR n (/PR:5 is 120000) whatever its PAR=name:base:length says, as the native TKB does.
WRMD (WRMD.TSK/PR:5/-IP/..., PAR=GEN:0:0) is 120000..171677 in the native image; a headerless common keeps the PAR base as its virtual address
(PTYCOM, /-HD/-PI, PAR=GEN:140000:4000)."""
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
BUILT = HERE.parent / 'link11' / 'build' / 'link11'
LINK11 = str(BUILT) if BUILT.exists() else (shutil.which('link11') or str(BUILT))

pytestmark = pytest.mark.skipif(not Path(LINK11).exists(), reason='link11 not built')


def r50(name):
    s = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ$.%0123456789'
    n = (name + '      ')[:6]
    return b''.join(struct.pack('<H', s.index(n[i]) * 1600 + s.index(n[i + 1]) * 40 + s.index(n[i + 2])) for i in (0, 3))


def rec(p):
    r = b'\x01\x00' + struct.pack('<H', len(p) + 4) + p
    return r + bytes([(-sum(r)) & 0xff])


def gsd(name, flags, typ, val):
    return r50(name) + bytes([flags, typ]) + struct.pack('<H', val)


# a module with one psect of 8 bytes (RW, I, REL, CON) holding zeros
OBJ = (rec(struct.pack('<H', 1) + gsd('TASK', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0) + gsd('      ', 0o40, 5, 0o10)
           + gsd('      ', 0, 3, 0))
       + rec(struct.pack('<H', 2))
       + rec(struct.pack('<H', 4) + bytes([0o007, 0]) + r50('      ') + struct.pack('<H', 0))
       + rec(struct.pack('<H', 3) + struct.pack('<H', 0) + bytes(8))
       + rec(struct.pack('<H', 6)))


def label_low_limit(tmp_path, switches, par):
    (tmp_path / 'tsk.obj').write_bytes(OBJ)
    (tmp_path / 'tsk.tkb').write_text('TSK.TSK/%s,TSK.MAP/MA/-SP=TSK.OBJ\n/\nSTACK=0\n%s\n//\n' % (switches, par))
    r = subprocess.run([LINK11, '--target=rsx11m', '--tkb', 'tsk.tkb'], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    d = next(f for f in tmp_path.iterdir() if f.name.lower() == 'tsk.tsk').read_bytes()
    return struct.unpack_from('<H', d, 0o10)[0]            # the label's low address limit


def test_pr_task_is_based_at_its_apr_whatever_the_par_base_says(tmp_path):
    assert label_low_limit(tmp_path, 'PR:5/-IP', 'PAR=GEN:0:0') == 0o120000
    (tmp_path / 'x').mkdir()
    assert label_low_limit(tmp_path / 'x', 'PR:5/-IP', 'PAR=GEN') == 0o120000


def test_pr_task_without_par_is_unchanged(tmp_path):
    assert label_low_limit(tmp_path, 'PR:4/-IP', 'UNITS=1') == 0o100000


def test_headerless_common_keeps_the_par_base(tmp_path):
    assert label_low_limit(tmp_path, '-HD/-PI/LI', 'PAR=GEN:140000:4000') == 0o140000
