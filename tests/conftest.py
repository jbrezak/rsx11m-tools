"""Restore, before collection, the test inputs that are the target's own files (tools/fixture-libs.json): not in git, copied by hash
from the user's tools/system or $EXTERNAL_TEST_FIXTURES.  A test module that needs them skips when they stay missing."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
try:
    import fixture_libs  # noqa: E402
except ImportError:                       # a tree without the tool (the public one) restores nothing
    fixture_libs = None

MISSING = set(fixture_libs.fill_quietly()) if fixture_libs else set()

# the tests that make git repositories commit in them: a CI container has no git identity
for _k, _v in (("GIT_AUTHOR_NAME", "test"), ("GIT_AUTHOR_EMAIL", "test@example.invalid"),
               ("GIT_COMMITTER_NAME", "test"), ("GIT_COMMITTER_EMAIL", "test@example.invalid")):
    os.environ.setdefault(_k, _v)
