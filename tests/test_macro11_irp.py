"""macro11 .IRP counts a trailing empty argument as MACRO-11 does (RSX-11M-PLUS MAC: <A,B,,,,> is six arguments).

QDPB$S/QIOW$S count their arguments with .IRP and push one CLR -(SP) for each missing one of six; macro11 counted five,
so a QIOW$S with a trailing ',,,,' pushed an extra word (SMBD's SMSRES, found by the native task comparison)."""
import os
import shutil
import subprocess

import pytest

MACRO11 = os.path.join(os.path.dirname(__file__), '..', 'macro11', 'src', 'macro11')
pytestmark = pytest.mark.skipif(not os.path.isfile(MACRO11), reason='macro11 not built')


def words(tmp_path, items):
    """the number of words .IRP X,<items> emits for .WORD X"""
    src = tmp_path / 'irp.mac'
    src.write_text('\t.TITLE\tIRP\n\t.PSECT\tCODE,I\nSTART:\n\t.IRP\tX,<%s>\n\t.WORD\t1\n\t.ENDR\nEND:\n\t.WORD\tEND-START\n\t.END\n' % items)
    lst = tmp_path / 'irp.lst'
    subprocess.run([MACRO11, '-o', str(tmp_path / 'irp.obj'), '-l', str(lst), str(src)], check=True, capture_output=True)
    for line in lst.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-2:] == ['END-START'] or (len(parts) >= 3 and parts[-1] == 'END-START'):
            for tok in parts:
                if len(tok) == 6 and tok.isdigit():
                    return int(tok, 8) // 2
    raise AssertionError(lst.read_text())


@pytest.mark.parametrize('items,count', [
    ('A,B', 2),
    ('A,B,', 3),                # a trailing comma starts one more (empty) argument
    ('#W,#R,,,,', 6),           # the QIOW$S case: four empty arguments after #R
    ('A,,B', 3),
    ('A', 1),
])
def test_irp_counts_trailing_empty_argument(tmp_path, items, count):
    assert words(tmp_path, items) == count
