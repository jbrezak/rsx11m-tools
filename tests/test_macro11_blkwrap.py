"""macro11: an absolute section that reserves space across address 0 wraps at 16 bits.

The executive's UCB offset table (UCBDF$) is an .ASECT that starts just below the top (".=177756") and counts through zero
with .BLKW/.BLKB.  The location counter went on to 200000 instead of 0, so every label after the crossing (U.CCBA and
the rest) had bit 16 set.  It was invisible in a listing (the low 16 bits are printed) but "<UCBEXT-UTEMP>"-style
differences and "ULEN/2" carried it: PTYINI's "MOV #ULEN/2,R2" assembled as 100054 instead of 54, the unit-copy loop ran
32812 words, and the cross-built PTYINI crashed RSX-11M-PLUS during the RPM boot."""
import os
import subprocess

import pytest

HERE = os.path.dirname(__file__)
MACRO11 = os.path.join(HERE, '..', 'macro11', 'src', 'macro11')
pytestmark = pytest.mark.skipif(not os.path.isfile(MACRO11), reason='macro11 not built')


def listing(tmp_path, text):
    src = tmp_path / 't.mac'
    src.write_text(text)
    lst = tmp_path / 't.lst'
    subprocess.run([MACRO11, '-o', str(tmp_path / 't.obj'), '-l', str(lst), str(src)], check=True, capture_output=True)
    return lst.read_text()


def word_after(lst, tag):
    """the first value column of the listing line that carries the source text 'tag'"""
    for line in lst.splitlines():
        if tag in line:
            fields = line.split()
            for f in fields[1:]:
                if len(f) == 6 and f.isdigit():
                    return int(f, 8)
    raise AssertionError('no listing line for %r' % tag)


def test_blkw_across_zero_wraps(tmp_path):
    lst = listing(tmp_path, '''\t.TITLE\tWRAP
\t.ASECT
\t.=177776
X0:\t.BLKW\t1
X1:\t.BLKW\t1
Y:\t.BLKB\t6
\t.PSECT\tCODE,I,RO
\t.WORD\tX1/2,Y/2,Y-X1
\t.END
''')
    assert word_after(lst, '.WORD\tX1/2') == 0          # was 100000: X1 = 200000
    line = [l for l in lst.splitlines() if '.WORD\tX1/2' in l][0].split()
    assert [int(w, 8) for w in line[2:5]] == [0, 1, 2], line


def test_ucb_style_count_is_unaffected(tmp_path):
    """the shape that broke PTYINI: an absolute offset used in a .BLKB count, then a size computed from labels"""
    lst = listing(tmp_path, '''\t.TITLE\tUCBX
\t.ASECT
\t.=177756
U.A:\t.BLKW\t4
U.B:\t.BLKW\t1
\t.PSECT\tDATA,D,RO
START:\t.BLKW\t4
UTEMP:\t.WORD\t0,0
UCBEXT:
\t.BLKB\t<U.B+2>-<UCBEXT-UTEMP>
UEND:
ULEN\t=\tUEND-START
\t.PSECT\tCODE,I,RO
\tMOV\t#ULEN/2,R2
\t.END
''')
    count = word_after(lst, 'MOV\t#ULEN/2')
    assert count < 0o1000, oct(count)                  # was 1000nn, a count of tens of thousands of words


def test_negative_origin_table_still_counts_up(tmp_path):
    """.=-20. counts up through zero in 32 bits; labels before and after keep their distance"""
    lst = listing(tmp_path, '''\t.TITLE\tNEG
\t.ASECT
\t.=-20.
A:\t.BLKW\t1
B:\t.BLKW\t12.
C:\t.BLKW\t1
\t.PSECT\tCODE,I,RO
\t.WORD\tB-A,C-B,C
\t.END
''')
    line = [l for l in lst.splitlines() if '.WORD\tB-A' in l][0].split()
    assert [int(w, 8) for w in line[2:5]] == [2, 0o30, 0o6], line
