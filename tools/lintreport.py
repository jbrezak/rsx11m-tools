#!/usr/bin/env python3
"""lintreport.py - merge lint11 --json files into one report that can be reviewed.

    lintreport.py [--ignore FILE] [-o REPORT.md] [--json MERGED.json] [--fail-on-error] PATH...

PATH is a lint11 JSON file or a directory searched for *.json.  The build writes one file
per module and target (build/TARGET/lint/MODULE.json); a module linked into several tasks
appears several times, so findings are merged on (module, line, rule) and list the targets
they were seen in.

Findings are grouped by how far they can be trusted:

  1. errors      what MAC or TKB would reject, or what breaks at run time (MK01, MK03-MK06, MK08)
  2. confirmed   peephole and analysis findings the tool proved
  3. warnings    close to a limit (MK02, MK03 near 132)
  4. advisory    worth a look, not proven

Nothing here edits a source.  A finding is silenced where it lives, with a comment on its own
line (or the line above):   ; lint11: ignore P52,P53   (no rule list: every rule), or for a
whole project in an ignore file, one entry per line:

    RULE   MODULE-GLOB   [REGEX-ON-THE-SOURCE-LINE]   # why

RULE may be *, MODULE-GLOB is matched against the source file name, case-insensitively.
"""
import argparse
import fnmatch
import json
import os
import re
import sys
from collections import Counter, defaultdict

ERROR_RULES = {'MK01', 'MK03', 'MK04', 'MK05', 'MK06', 'MK08'}


def load_ignore(path):
    rules = []
    if not path or not os.path.exists(path):
        return rules
    for n, raw in enumerate(open(path, errors='replace'), 1):
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 2)
        if len(parts) < 2:
            print('%s:%d: need RULE and MODULE-GLOB' % (path, n), file=sys.stderr)
            continue
        rx = re.compile(parts[2]) if len(parts) > 2 else None
        rules.append((parts[0].upper(), parts[1].lower(), rx))
    return rules


def ignored(rules, module, rule, text):
    for r, glob, rx in rules:
        if r not in ('*', rule):
            continue
        if not fnmatch.fnmatch(module, glob):
            continue
        if rx and not rx.search(text):
            continue
        return True
    return False


def find_json(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for d, _, files in os.walk(p):
                out += [os.path.join(d, f) for f in files if f.endswith('.json')]
        else:
            out.append(p)
    return sorted(out)


def target_of(path):
    parts = os.path.normpath(path).split(os.sep)
    if len(parts) >= 3 and parts[-2] == 'lint':
        return parts[-3]
    return ''


def merge(paths, ignore_rules):
    """-> (findings list, number of reports, per-module report counts)"""
    found = {}
    reports = defaultdict(set)         # module -> {target or file}
    bad = 0
    for f in find_json(paths):
        try:
            j = json.load(open(f))
        except (OSError, ValueError):
            print('%s: not a lint11 report, skipped' % f, file=sys.stderr)
            continue
        if 'suggestions' not in j:
            continue
        module = os.path.basename(j.get('source') or j.get('file') or f).lower()
        tgt = target_of(f) or f
        reports[module].add(tgt)
        for s in j['suggestions']:
            text = s.get('original', '')
            if ignored(ignore_rules, module, s['rule'], text):
                continue
            key = (module, s['line'], s['rule'])
            e = found.setdefault(key, dict(s, module=module, targets=set()))
            e['targets'].add(tgt)
    out = []
    for (module, line, rule), e in found.items():
        # an unreferenced-symbol finding holds only if every task the module is in agrees
        if rule in ('UD01', 'UC01') and e['targets'] != reports[module]:
            continue
        e['targets'] = sorted(t for t in e['targets'] if t)
        out.append(e)
    out.sort(key=lambda e: (e['module'], e['line'], e['rule']))
    return out, sum(len(v) for v in reports.values()), reports


def tier(e):
    if e.get('severity') == 'error':
        return 1
    if e['confirmed']:
        return 2
    if e.get('severity') == 'warning':
        return 3
    return 4


TIER_NAMES = {1: 'Errors', 2: 'Confirmed findings', 3: 'Warnings', 4: 'Advisory'}


def render(findings, nreports, nmodules):
    L = []
    w = L.append
    byt = defaultdict(list)
    for e in findings:
        byt[tier(e)].append(e)
    w('# lint11 report')
    w('')
    w('%d findings in %d modules (%d module/target reports). Nothing in this report edits a source.'
      % (len(findings), nmodules, nreports))
    w('')
    w('| tier | findings |')
    w('|---|---|')
    for t in (1, 2, 3, 4):
        w('| %s | %d |' % (TIER_NAMES[t], len(byt[t])))
    w('')
    for t in (1, 2, 3, 4):
        items = byt[t]
        if not items:
            continue
        w('## %s' % TIER_NAMES[t])
        w('')
        c = Counter(e['rule'] for e in items)
        w('By rule: ' + ', '.join('%s %d' % (r, n) for r, n in sorted(c.items())))
        w('')
        saved = sum(e.get('saves_words', 0) for e in items if e['rule'].startswith('P'))
        if saved and t == 2:
            w('Confirmed savings: %d words.' % saved)
            w('')
        cur = None
        for e in items:
            if e['module'] != cur:
                cur = e['module']
                w('### %s' % cur)
                w('')
            tg = (' [%s]' % ','.join(e['targets'])) if e['targets'] else ''
            w('- `%s:%d` **%s**%s: %s' % (e['module'], e['line'], e['rule'], tg, e['reason']))
            if e.get('original'):
                w('  - `%s`' % e['original'].replace('`', "'")[:120])
            if e.get('suggested') and t in (2, 4) and e['rule'].startswith('P'):
                w('  - suggested: `%s`' % e['suggested'].replace('`', "'")[:120])
        w('')
    return '\n'.join(L) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--ignore', help='project ignore file (default: lint11.ignore in the current directory)')
    ap.add_argument('-o', '--output', help='write the report here (default stdout)')
    ap.add_argument('--json', help='also write the merged findings as JSON')
    ap.add_argument('--fail-on-error', action='store_true', help='exit 1 when there is an error-tier finding')
    a = ap.parse_args(argv)
    ig = load_ignore(a.ignore or ('lint11.ignore' if os.path.exists('lint11.ignore') else None))
    findings, nrep, reports = merge(a.paths, ig)
    text = render(findings, nrep, len(reports))
    if a.output:
        os.makedirs(os.path.dirname(os.path.abspath(a.output)), exist_ok=True)
        open(a.output, 'w').write(text)
    else:
        sys.stdout.write(text)
    if a.json:
        json.dump(findings, open(a.json, 'w'), indent=1)
    errors = sum(1 for e in findings if tier(e) == 1)
    if a.output:
        print('%s: %d findings, %d errors' % (a.output, len(findings), errors), file=sys.stderr)
    return 1 if (a.fail_on_error and errors) else 0


if __name__ == '__main__':
    sys.exit(main())
