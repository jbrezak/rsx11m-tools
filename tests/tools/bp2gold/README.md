# BP2 oracle scripts

Tools that produce and use the reference output of the DEC BP2 compiler, used by `tests/test_bp2c.py`
to verify `tools/bp2c.py`. They run against the target (one session at a time: take the target lock,
`bin/xtest --status`) and read the login from `$RSX_ROOT/target.env`.

- `corpus.py`  compile every httpd `.b2s` on the target with `BP2 NAME/MACRO`; keep `NAME.mac` and `NAME.log`
- `oracle.py NAME...`  the same for a few probe sources (`$BP2_PROBE/NAME.b2s`)
- `gcmp.py GOLD OURS`  compare two listings the way the test does
- `raw.py`  the small telnet session the other two use

The gold output is DEC compiler output: it stays out of git (the root ignores `bp2-gold/`) and is
regenerated with `corpus.py`.
