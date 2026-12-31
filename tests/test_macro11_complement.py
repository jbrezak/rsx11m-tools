"""macro11 emits the complement operator for ^C<global>, not a negate.

BIC #^C<VPLNM>,R0 (RSXTERM, VPLNM a global) came out as BIC #-VPLNM: the evaluator copied an unresolved complement back
as a negate node, so the task builder cleared the wrong bits (RSXTERM and RSXVT printed garbage)."""
import os
import subprocess

import pytest

HERE = os.path.dirname(__file__)
MACRO11 = os.path.join(HERE, '..', 'macro11', 'src', 'macro11')
DUMPOBJ = os.path.join(HERE, '..', 'macro11', 'src', 'dumpobj')
pytestmark = pytest.mark.skipif(not (os.path.isfile(MACRO11) and os.path.isfile(DUMPOBJ)), reason='macro11 not built')


def complex_ops(tmp_path, expr):
    src = tmp_path / 'c.mac'
    src.write_text('\t.TITLE\tCPLX\n\t.GLOBL\tEXT\n\t.PSECT\tCODE,I\n\tBIC\t#%s,R0\n\t.END\n' % expr)
    obj = tmp_path / 'c.obj'
    subprocess.run([MACRO11, '-o', str(obj), str(src)], check=True, capture_output=True)
    out = subprocess.run([DUMPOBJ, str(obj)], check=True, capture_output=True, text=True).stdout
    return [l.strip() for l in out.splitlines() if l.strip().startswith('Complex')]


def test_complement_of_a_global_is_com(tmp_path):
    ops = complex_ops(tmp_path, '^C<EXT>')
    assert len(ops) == 1 and '^C' in ops[0] and 'neg' not in ops[0], ops


def test_negation_of_a_global_is_neg(tmp_path):
    ops = complex_ops(tmp_path, '-EXT')
    assert len(ops) == 1 and 'neg' in ops[0] and '^C' not in ops[0], ops
