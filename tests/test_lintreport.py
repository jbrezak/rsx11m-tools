"""Tests for tools/lintreport.py."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
import lintreport


def _report(d, target, module, suggestions):
    p = d / 'build' / target / 'lint'
    p.mkdir(parents=True, exist_ok=True)
    f = p / (module + '.json')
    f.write_text(json.dumps({'file': module + '.lst', 'source': '/x/' + module + '.mac', 'suggestions': suggestions}))


def S(rule, line, confirmed=True, severity='', original='MOV R0,R1'):
    return {'rule': rule, 'line': line, 'confirmed': confirmed, 'severity': severity, 'original': original,
            'suggested': '', 'reason': 'r', 'saves_words': 1, 'saves_insns': 0}


def test_merge_dedupes_and_lists_targets(tmp_path):
    _report(tmp_path, 'A', 'm', [S('P52', 5)])
    _report(tmp_path, 'B', 'm', [S('P52', 5)])
    f, n, mods = lintreport.merge([str(tmp_path)], [])
    assert len(f) == 1 and f[0]['targets'] == ['A', 'B'] and n == 2


def test_unreferenced_needs_every_target(tmp_path):
    _report(tmp_path, 'A', 'm', [S('UD01', 3, False)])
    _report(tmp_path, 'B', 'm', [])
    assert lintreport.merge([str(tmp_path)], [])[0] == []


def test_tiers(tmp_path):
    _report(tmp_path, 'A', 'm', [S('MK01', 1, True, 'error'), S('P52', 2), S('MK02', 3, False, 'warning'), S('P10', 4, False)])
    f = lintreport.merge([str(tmp_path)], [])[0]
    assert [lintreport.tier(e) for e in f] == [1, 2, 3, 4]


def test_ignore_file(tmp_path):
    _report(tmp_path, 'A', 'm', [S('P52', 2, original='JMP 90$'), S('P53', 3)])
    ig = tmp_path / 'lint11.ignore'
    ig.write_text('P52 m.mac JMP 90\\$   # reviewed\n')
    f = lintreport.merge([str(tmp_path)], lintreport.load_ignore(str(ig)))[0]
    assert [e['rule'] for e in f] == ['P53']


def test_report_text_and_exit_status(tmp_path):
    _report(tmp_path, 'A', 'm', [S('MK01', 1, True, 'error')])
    out = tmp_path / 'r.md'
    assert lintreport.main([str(tmp_path), '-o', str(out), '--fail-on-error']) == 1
    assert '## Errors' in out.read_text()
