"""link11 gives a common without a header its APR map the way the native TKB does ($APRMP, word 0404 of the label):
a -HD -PI common at a base address (PTYCOM, PAR=GEN:140000) maps only the APRs it is in (0100, APR 6), and a -HD PI
one (SSHCOM, PAR=GEN:120000) also APR 0 (041, APRs 0 and 5).  The native SSHCOM.TSK has 041."""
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
OBJ = (rec(struct.pack('<H', 1) + gsd('COMMON', 0, 0, 0) + gsd('. ABS.', 0o104, 5, 0) + gsd('      ', 0o40, 5, 0o10)
           + gsd('      ', 0, 3, 0))
       + rec(struct.pack('<H', 2))
       + rec(struct.pack('<H', 4) + bytes([0o007, 0]) + r50('      ') + struct.pack('<H', 0))
       + rec(struct.pack('<H', 3) + struct.pack('<H', 0) + bytes(8))
       + rec(struct.pack('<H', 6)))


def aprmap(tmp_path, switches, par):
    (tmp_path / 'com.obj').write_bytes(OBJ)
    (tmp_path / 'com.tkb').write_text('COM.TSK/%s/LI/-CP,COM.MAP/MA/-SP=COM.OBJ\n/\nSTACK=0\nPAR=GEN:%s:4000\n//\n' % (switches, par))
    r = subprocess.run([LINK11, '--target=rsx11m', '--tkb', 'com.tkb'], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    d = next(f for f in tmp_path.iterdir() if f.name.lower() == 'com.tsk').read_bytes()   # link11 names it in lower case; a Linux file system is case-sensitive
    return struct.unpack_from('<H', d, 0o404)[0]


def test_headerless_position_independent_common_maps_apr0_too(tmp_path):
    assert aprmap(tmp_path, '-HD/PI', '120000') == 0o041


def test_headerless_common_that_is_not_position_independent_maps_only_its_apr(tmp_path):
    assert aprmap(tmp_path, '-HD/-PI', '140000') == 0o100
