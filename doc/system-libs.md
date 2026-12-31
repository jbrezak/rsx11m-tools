# rsx11m-tools

The RSX-11M system libraries and tools the PDP-11 cross toolchain uses, in one
place on local disk.

<!-- toc -->

- [Layout](#layout)
- [Where each file came from](#where-each-file-came-from)
- [Copying from the share, carefully](#copying-from-the-share-carefully)
- [bin/](#bin)
- [Pointing the toolchain here](#pointing-the-toolchain-here)
- [tools/system: the libraries the cross tools build against, and their provenance](#toolssystem-the-libraries-the-cross-tools-build-against-and-their-provenance)

<!-- /toc -->

The cross toolchain is macro11 (assembler), link11/pclink11 (linker) and
lbr.py (librarian).  Until now its libraries lived in two places that had
drifted apart: the SMB share of the target at `~/net/target.lb`, which is what
a real RSX-11M build consumes, and the macro11 test libraries (`mlb`), which is what the
assembler's own test corpus carries.  They are not the same set.

## Layout

    mlb/    macro libraries -- .MLB and the .SML system library
    olb/    object libraries -- .OLB
    bin/    symlinks to the tools, so they track whatever is built

## Where each file came from

`mlb/` was seeded from the macro11 test libraries (`mlb`) and then checked against the share.
Six of the eight are identical; two were replaced with the share's copy, because
the share is the set a real build consumes:

| file | | local | share |
|---|---|---|---|
| bqtmac.mlb | identical | 62b1c61bc5ac315a | 62b1c61bc5ac315a |
| deuna.mlb | identical | f2c65c0b502f5bc1 | f2c65c0b502f5bc1 |
| **exemc.mlb** | **replaced** | 568cd949e60d2d6b (92308 bytes, 94 macros) | 36b49d0b67705bbb (99280 bytes, 96 macros) |
| fmsmac.mlb | identical | b3769cd280ae70a0 | b3769cd280ae70a0 |
| **ipmac.mlb** | **replaced** | (8814 bytes) | 2edf3fe09465bd8b (8876 bytes) |
| netlib.mlb | identical | 4553e240c4c1db3c | 4553e240c4c1db3c |
| rmsmac.mlb | identical | a5d1b168e0a2a4f2 | a5d1b168e0a2a4f2 |
| rsxmac.sml | identical | 2f87af0965a985db | 2f87af0965a985db |

The stale `exemc.mlb` in the macro11 test libraries (`mlb`) is still there and still stale.
Anything that reads that directory rather than this one gets 94 macros where a
real build gets 96.

`olb/` is all 26 `.OLB` files from `the target share, directory 001001`, none of which had a local
copy.

Hashes are SHA-256, truncated to 16 hex characters.

## Copying from the share, carefully

The mount has been unreliable.  A plain `cp` once produced a file of the right
size and the right mtime with the wrong contents -- `exemc.mlb` came across
corrupt and only the hash caught it.  Repeating reads of the same share file
were stable, so it is the transfer that fails, not the source.

Verify every copy: hash both sides and retry.  The script used for `olb/` is
`/tmp/plharness/pull_olb.py`, which does exactly that and reported 26/26 on the
first attempt once the mount was healthy.

## bin/

    macro11  -> ~/Source/MACRO11/src/macro11
    dumpobj  -> ~/Source/MACRO11/src/dumpobj
    lbr.py   -> ~/Source/MACRO11/tools/lbr.py
    link11   -> ~/Source/pclink11-build/link11

These are symlinks, so they follow a rebuild.  `link11` is pclink11 built with
CMake into `~/Source/pclink11-build` -- built outside the clone rather than in
it, because pclink11's CMake runs `git rev-list HEAD --count` at configure time
to synthesise `version.h` and its version string is that commit count.

pclink11 is LGPL v3 and is a work in progress.  It reads macro11's DEC-format
`.OBJ` including the whole RLD vocabulary, and links 110 of its own 116 test
cases to byte-identical output against RT-11 simulator etalons.  It does not
take `.OLB` inputs yet, which is why nothing in `olb/` is wired up to it.

## Pointing the toolchain here

    mkcross.py --mlb-root ~/Source/rsx11m-tools/mlb --syslib-root ~/Source/rsx11m-tools

Nothing consumes this directory yet.  The generated makefiles in
`/tmp/crosscrypto` and the SSH KAT loop still name the share and
the macro11 test libraries (`mlb`) directly; moving them over is a separate change, because
regenerating the crypto makefile does not reproduce the one on disk.

## tools/system: the libraries the cross tools build against, and their provenance

The cross tools look for the system libraries in this order (`tools/systemlibs.py`): `$RSX_SYSTEM` (`none` for no libraries), `tools/system`
in this checkout (filled by `--update` or `--fetch`; not in git), then `$RSX_ROOT/system/current`, the harvest of the build root.  A directory counts if it
has an `olb/` directory.  `mkcross` uses what it finds when no `--lib-dir`, `--mlb-root` or `--source-root` is given.

`tools/system` has the layout of a harvest (`olb/ mlb/ include/ sources/ MANIFEST`) plus:

| file | what | who writes it |
|---|---|---|
| `PROVENANCE.json` | the system (a label naming the system, the OS and its version), when it was harvested and when it was put here, the revision of the tools, and for every file its origin on the system (`001001/syslib.olb`), size, full SHA-256, owner and licence | `systemlibs.py --update` |
| `OWNERS.json` | rules that say whose a file is and what is known about sharing it (first match wins; the default is `unknown` / `unreviewed`) | by hand; carried across updates |
| `MANIFEST` | as harvested: 16 hex digits of the SHA-256, the name here, the origin | `harvest.py` |
| `SOURCE.txt` | a note: when, how many files, the MANIFEST hash | `systemlibs.py --update` |

The harvest itself now leaves `HARVEST.json` beside `MANIFEST`: the OS and version, the date, the revision of the tools, every file's size and full
SHA-256, and the transform applied.  No machine name or path is recorded anywhere: these files are committed to public repositories.

To bring it up to date from the target:

    tools/harvest.py --version 4.6 --dest /tmp/harvest          # reads the target (ftp or the share); ~75 files
    tools/systemlibs.py --update /tmp/harvest --label MYSYSTEM     # verifies the harvest against its MANIFEST, then replaces tools/system
    tools/systemlibs.py --check                                 # full hashes and sizes against PROVENANCE.json
    tools/systemlibs.py --report                                # the system, and the files by owner
    git diff --stat tools/system                                # what changed on the system since the last update

`--update` changes nothing when any file of the harvest does not match its MANIFEST (a copy over the share can come across corrupt: see above),
and replaces the directory as a whole, so a file the harvest no longer has disappears.  Git history says who changed `tools/system` and why: commit
an update with the `--report` output as its message.

**Licence, and where the files live.**  The files are the target's: Mentec's and Digital Equipment Corporation's (RSX-11M-PLUS and its libraries), and
Johnny Billquist's (BQTCP/IP).  `COPYRIGHT.md` records the notices found in the original material; `OWNERS.json` records `license: unreviewed`, which means
no permission.  So **the files are not in git**: `.gitignore` leaves `tools/system/{olb,mlb,include,sources}` out, and only `MANIFEST`, `PROVENANCE.json`,
`OWNERS.json`, `SOURCE.txt` and `COPYRIGHT.md` are tracked (they say which files are meant, with their hashes).  The release tarball carries the same notes.
A machine gets the files from a private copy:

    tools/systemlibs.py --pack /safe/place/rsx11m-system-libs-2026-12-29.tar.gz     # on the machine that has them (writes the .sha256 beside it)
    tools/systemlibs.py --fetch /safe/place/rsx11m-system-libs-2026-12-29.tar.gz    # elsewhere: checks the SHA-256, that the files are the ones MANIFEST lists, then unpacks
    tools/systemlibs.py --fetch gh:OWNER/REPO[@TAG]                                 # the same from a release asset of a private repository (gh CLI, your own credentials)

`--fetch` changes nothing if any check fails.  Keep the private copy's access list to the people the owners' terms allow.

**Test inputs that are the target's files.**  A few tests (link11's library, overlay and manifest checks; cda's symbol-table and map tests) read libraries,
symbol tables and maps of a real system.  Those files are not part of the repository; a test whose files are missing is skipped (pytest and GoogleTest skips, ctest status 77).
