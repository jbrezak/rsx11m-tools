# lbr11

Documents: [user guide](../doc/lbr11-user-guide.md), [design](../doc/lbr11-design.md), manual page [lbr11.1](../doc/lbr11.1).

Host-side RSX-11M librarian: reads and writes DEC `.OLB` object libraries
and `.MLB`/`.SML` macro libraries, and is meant to be the tool the
cross-build and KAT harnesses call instead of the target's `LBR`.

This repository is the single maintained home for `lbr.py`. See
`doc/lbr11-design.md` for the plan.

## Layout

    src/     the tool.  lbr.py is the whole implementation for now.
    (the handoff, format notes and man page are in the top-level doc/)
    test/    fixtures, a canonical decoder, and the regression tests.

## Running it

`lbr.py` reads files it did not write, so run it isolated:

    python3 -I src/lbr.py list   <library>
    python3 -I src/lbr.py extract -o /tmp/out <library> [NAME...]
    python3 -I src/lbr.py check  <library>
    python3 -I src/lbr.py create <out.olb> ...
    python3 -I src/lbr.py create-olb <out.olb> <module.obj> ...

Tests:

    python3 -I -m unittest discover -s test -t test -v

`doc/lbr11.1` is the manual page. It carries a switch-by-switch mapping
to the target's `LBR`, including which of its switches have no
counterpart here — everything that mutates a library in place does not.

## Provenance

`src/lbr.py` was seeded 2026-12-19 from `vscode-rsx11m/tools/lbr.py` at
commit `94198bf`, SHA-256
`f0e3252d6b60d14625c9d1d4f0a3801565d938fb3bf1bad80c0eebf4eaeadf7f`.
That copy is the newer of two: `MACRO11/tools/lbr.py`
(SHA-256 `a28fbff5...`) is macro-only and older. Both originals are left
in place — nothing here has been repointed yet.

Until the callers move, `lbr.py` is reached three ways, and they do not
all land on the same file:

- `~/Source/rsx11m-tools/bin/lbr.py` is a symlink to
  `~/Source/MACRO11/tools/lbr.py`, i.e. the macro-only copy.
- `MACRO11/tools/mkcross.py` and `vscode-rsx11m/tools/mkcross.py` both
  default to a bare `lbr.py` on `PATH`.
- `doc/lbr11-user-guide.md` documents the tool; the macro-only copy is described there too.

Phase B of the plan is what resolves this. Do not treat the symlink as
already pointing here.

## Status

Phase B is done for the two confirmed header defects. Phase C has been
run against RSX-11M-PLUS V4.6 BL87 far enough to prove native LBR
lists and extracts a host-created `.OLB`, and no further; nothing here
is certified compatible with native LBR yet. See `doc/lbr11-design.md`.

The transfer blocker that stopped the first Phase C pass was not the
writer at all: RSX FTP moves a binary correctly only in block mode,
`TYPE I` followed by `BLOCK`. Without it the file arrives as a byte
stream and native LBR rejects it with `Bad library header`.

Fixed since the handoff was written:

- `L$ES` (offset 18) and `L$NX` (offset 42) are now written by both
  writers. They were zero, which is why the generated `CRYPTO.OLB` was
  unusable by native LBR.
- The single `O_ES` constant at 26 is split into `O_EPT_ENTRY_SIZE` (18)
  and `O_MNT_ENTRY_SIZE` (26). The reader no longer substitutes its own
  stride; an unsupported one is an error.
- `check` validates the container, not just the modules: slot
  accounting, table bounds and overlap, module bounds and overlap, and
  EPT-to-module correspondence. It reported 0 bad for `CRYPTO.OLB` while
  both header fields were zero, because none of that is visible from
  inside a module.
- `create` wrote a four-byte free-slot sentinel into an eight-byte slot,
  so the MNT was half written and a one-module library claimed 32 used
  slots. Found by the new validator, not by any earlier test.
- Output is written to a temporary and renamed, so a failed `create`
  leaves the previous library intact.

What is left:

- Phase C. Native LBR `/LI` and `/EX` on a host-created OLB are done.
  Native TKB linking against one, a crypto KAT through TKB, and native
  mutation (insert/replace/delete/compress) have not been run.
- `L$LD` is still zero. `L$LA` is written and native LBR reads it back
  correctly, so this is the only header field left unexplained.
- `create` does not check for duplicate module names. Two sources whose
  base names agree in their first six RAD50 characters build a library
  that `list` and `check` then refuse to read; `create-olb` does check,
  and `create -m NAME=` twice with the same `NAME` does the same thing.
- 492 of 11586 EPT entries in `rsx11m-tools/olb` do not point at the
  module that defines their symbol, though all of them point at a module
  that exists. That is DEC's own output, so it is reported rather than
  failed; it is not yet explained.