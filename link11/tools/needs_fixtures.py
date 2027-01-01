#!/usr/bin/env python3
"""needs_fixtures.py [--require PATH]... -- COMMAND...: run COMMAND once the target's own test inputs are in place, else report a skip (exit status 77).

The inputs are system libraries, symbol tables and maps of a real system (not in git).  A tree where tools/fixture_libs.py exists restores them
from the user's tools/system or $EXTERNAL_TEST_FIXTURES; if any stays missing the test is skipped.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
try:
    import fixture_libs  # noqa: E402
except ImportError:                                           # a tree without the tool cannot restore anything
    fixture_libs = None

args = sys.argv[1:]
required = []
while args and args[0] == "--require":                       # --require PATH: a fixture the public tree may not carry
    required.append(args[1])
    args = args[2:]
if args and args[0] == "--":
    args = args[1:]
absent = [r for r in required if not os.path.exists(r)]
if absent:
    print("SKIP: not in this tree: %s" % ", ".join(os.path.basename(r) for r in absent))
    sys.exit(77)
if fixture_libs is None:
    print("SKIP: the target's own test files are not part of this tree")
    sys.exit(77)
left = fixture_libs.fill_quietly()
if left:
    print("SKIP: %d of the target's own test files are not available (tools/system or "
          "$EXTERNAL_TEST_FIXTURES): %s" % (len(left), ", ".join(os.path.basename(p) for p in left[:4])))
    sys.exit(77)
sys.exit(subprocess.call(args))
