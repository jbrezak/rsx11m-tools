# Build tree: the Files-11 shape

Status: design, 2026-12-23. Nothing here is implemented yet.

<!-- toc -->

- [Vision](#vision)
- [What exists today (three shapes that do not agree)](#what-exists-today-three-shapes-that-do-not-agree)
- [The conforming layout](#the-conforming-layout)
- [Tools](#tools)
- [Open points and risks](#open-points-and-risks)
- [Steps](#steps)
- [Decisions (2026-12-23)](#decisions-2026-12-23)
- [Using the mke makefiles directly (mkcross step)](#using-the-mke-makefiles-directly-mkcross-step)
- [Audit: one object per source (2026-12-23)](#audit-one-object-per-source-2026-12-23)
  - [Fixing the gap: variant object names](#fixing-the-gap-variant-object-names)
- [Configurations: the tree is REL, developers opt in to ODT](#configurations-the-tree-is-rel-developers-opt-in-to-odt)
- [Status](#status)
- [Status 2026-12-23: crypto builds in place](#status-2026-12-23-crypto-builds-in-place)
- [Status 2026-12-23: all seven projects build in place, with packages](#status-2026-12-23-all-seven-projects-build-in-place-with-packages)

<!-- /toc -->

## Vision

One directory tree whose shape is exactly what the build leaves on the target:

    tree/                 a Files-11 (ODS-1) volume, as a host directory
      SMB/                SY:[SMB]    sources, makefile, .OBJ, .TSK, .MAP, .LST ...
      SSH/  SSHD/         SY:[SSH]  SY:[SSHD]
      CRYPTO/             SY:[CRYPTO] (producers' products sit where consumers expect them)
      ...

Mounted on an RSX system, `SET DEF SY:[SMB]` and `MKE` build in place with the
native tools. From the root environment the same tree is staged from the models
and built in place with macro11/link11/lbr. A release is the tree cleaned and
imaged with `ods1_create.py`.

## What exists today (three shapes that do not agree)

| tool | shape | notes |
|---|---|---|
| on-target upload | one directory per `remoteRoot` (`SY:[SMB]`), flat | sources uploaded, MKE builds beside them |
| `releasegen.py` | `release/<remoteroot>/` with lowercase 6.3-ish file names, sources only | no products, no makefile |
| `mkegen.py` | `<out>/<remoteroot>/makefile` | needs the sources next to it |
| `mkcross.py` / `xbuild` | `build/<TARGET>/` per target, symlinked inputs, flat `olb/` for `LB:`, `artifacts/<repo>/` for other repos' products | not the target's layout |

Sizes to plan for (cross build dirs, with maps and listings): crypto 52 MB,
smb 104 MB. Source files per project: 149 (crypto), 315 (smb).

## The conforming layout

1. **Directory per `remoteRoot`.** `SY:[SMB]` -> `tree/SMB/`; `LB:[1,2]` ->
   `tree/001002/`. Targets with the same `remoteRoot` share the directory, as on
   the target (so one `.OBJ` per source, `all` builds everything).
2. **Flat.** `sources` and `additionalFiles` are copied by base name (model
   paths like `ssh/sshmain.mac` lose the `ssh/`). Checked against all
   models: the only base-name collisions are RSX-resident names (`PA:1`,
   `CRYPTO$LIB:RNPRE`) which are not files to stage. The stager must still
   fail on a real collision.
3. **Names.** Upper case, `name.ext` within ODS-1 limits (name 9, type 3) with a
   check at staging. The host tree may be stored lower case (as releasegen does
   today) provided every cross tool resolves names case-insensitively (the RAD50
   rule; already audited). `ods1_create` writes them upper case with `;1`.
4. **Everything generated lives in the directory:** the MKE `makefile` from
   `mkegen`, the generated `.TKB`/`.ODL` command files, `hostBuild` outputs
   (`readme.txt` from `README.md`, ...), and then the products and
   by-products of the build.
5. **Cross-project dependencies are directories, not artifacts.** A consumer's
   `CRYPTO$LIB` points at `[CRYPTO]` in the same volume. The tree carries an
   indirect file (`tree/SY/LOGICALS.CMD`, generated from `deps.conf`) of the
   `ASN` commands the native build needs; the cross build maps the same logicals
   to the same directories. `artifacts/<repo>/` and `exports.conf` become the
   list of which products a consumer may rely on, not a separate store.
6. **System libraries** (`LB:[1,1]`, `[1,2]`, `[11,10]`) remain outside the
   tree: on the target they are the system, in the root they are `system/<name>`
   with the flat `olb/`. They are not copied into the image.

## Tools

- `mktree.py` (new, supersedes the staging half of `releasegen.py`): model(s) ->
  tree. Creates directories, stages sources and `hostBuild` outputs, runs
  `mkegen` for each `remoteRoot`, writes `LOGICALS.CMD`, records a manifest
  (what was staged from where) so a clean can remove exactly the products.
- `mkcross.py`: emits one makefile **per tree directory** (next to the MKE
  one, e.g. `XMAKEFILE`) that builds in place with macro11/link11/lbr. The
  per-target `build/<TARGET>/` directories and the symlink farms go away
  (symlinks are needed only for the `LB:` flat library, which stays outside).
- `xbuild` (root): `mktree` then `make -C tree/<DIR> -f XMAKEFILE`, then
  `export` (packages) as now.
- `mkrelease`: `mktree --clean` (remove products, keep staged sources and
  makefiles) then `ods1_create.py --label <NAME> tree <name>.dsk`. A variant
  keeps the products ("release with binaries").
- `releasegen.py`: kept for the per-repo release packaging until
  `mkrelease` replaces it.

## Open points and risks

1. **Per-target build directories exist for a reason.** The cross build has
   targets whose objects differ by option (macro11 defines, `/-XH`, different
   `tkb` switches for the same source). In a flat directory one source has one
   object. The mke path already has that restriction, so a model that needs two
   objects from one source must be rewritten (distinct source copies or an
   explicit `object` name) before it can build natively. Survey the models for
   this before changing mkcross.
2. **mke is only mostly compatible.** `mkegen` output has never been run on the
   target against these models end to end; the first native build of a tree will
   find the gaps. Needs a SIMH target with the image mounted (the the target
   environment) as the acceptance test.
3. **Command-file dialects.** link11's `--tkb` mode and native TKB differ in
   places (what we patched: `/-XH`, symbol-file naming, ODL text). A tree built
   by link11 and by native TKB should produce the same `.MAP`/task layout; the
   fixtures under the link11 fixtures are the oracle.
4. **Volume geometry.** ODS-1 file count per directory, index file size and
   volume size must hold a project with its listings and maps (smb ~100 MB).
   `ods1_create.py` limits need checking; the image size is a parameter.
5. **Timestamps.** `make` and `mke` compare times (MKE uses file creation
   dates). `ods1_create` must keep host mtimes as creation dates, and the clean
   image must have sources older than any product it later builds.
6. **Case-sensitive hosts.** Linux checkouts: a case-insensitive lookup layer in
   the stager and mkcross (done for the cross tools; not for `mktree`).
7. **Combined versus per-repo volume.** Proposed: one tree for the root (all
   repos, so cross-repo dependencies resolve as directories); `mkrelease`
   images either the whole tree or one repo's directories plus the products it
   depends on.

## Steps

1. Survey: models needing more than one object per source; names beyond 9.3;
   directories sharing a name across repos (`SY:[SSH]` in two models).
2. `mktree.py` with tests (stage, collisions, manifest, clean) on crypto, ssh.
3. mkcross in-place mode for one project (crypto), compare products with the
   current per-target build byte for byte; then the rest.
4. `xbuild` on the tree; drop `artifacts/` as a store.
5. `mkrelease` and the image; mount on the SIMH target; native `MKE` build of
   `[CRYPTO]`; compare with the cross products.
6. Move the on-target upload step to the same stager (one definition of the remote layout).

## Decisions (2026-12-23)

- One Files-11 volume for the whole root; per-repo release packaging stays
  `releasegen` + `mkegen` + `ods1_create` until `mkrelease` replaces them.
- Host file names lower case in the tree; every lookup case-insensitive.
- `releasegen.py` and the per-repo copies stay until the release
  workflows use the new tools.
- TKB command files are generated once and are the same for link11 and native TKB.
- The cross build uses the mke makefiles (below), kept split into targets by
  the model's `makefile` field: `MKE` fails with "No virtual storage available"
  on a large one (see `doc/mkegen.md`; crypto's release workflow shows the
  split in use).

## Using the mke makefiles directly (mkcross step)

The generated makefiles use a small vocabulary. Counted over all seven models
(10 files): `MAC` 863, `LBR` 443, `TKB` 271, `BP2` 80 (no cross tool: skipped as
now), `-PIP *.x;*/DE` (clean), `^Z` (end of an LBR/TKB input list), `OLD`/`COMPILE`
(BP2 only). So the same file can drive both: native `MKE`, or a runner on the
host that executes the rules and maps each command onto the cross tool:

    MAC o,l=[lib/ML,]src[/PA:1,...]   -> macro11 (-m libraries, -I, -o, -l)
    TKB @x.TKB                        -> link11 --tkb x.TKB
    LBR x.OLB/CR, /RP=mod, ^Z lists   -> lbr.py create / replace
    -PIP *.OBJ;*/DE                   -> remove

Two ways to run them: translate to GNU make (`mke2make`, then the existing
`make -j`), or a small MKE-subset interpreter (`mke11.py`) that reads the same
syntax (column-1 targets, tab commands, `$(VAR)`, `\` and `-` continuations).
Preferred: the translation to GNU make, since parallel builds, `-n` and the
timestamp logic already work and the mke subset used is small; the MAC/TKB/LBR
command lines become `$(MACRO11)`, `$(LINK11)`, `$(LBR)` recipes. The check that
the translation is faithful is that both makefiles come from `mkegen` once and
the cross products equal today's products byte for byte.

Gaps to close first:
- the `.TKB` files must exist in the directory: mkcross already generates them
  for link11's `--tkb` mode, so the generator moves into the shared stager
  (`mktree`) and mkegen/mkcross both read the files, not the model's `tkb` block;
- logical names in the commands (`LB:`, `CRYPTO$LIB:`, `SY:[X]`) resolve through
  the generated `LOGICALS.CMD` mapping on the cross side;
- per-target objects (below).

## Audit: one object per source (2026-12-23)

`tools/audit_variants.py MODEL...` lists the sources that several targets compile
with different options, the ones a flat directory would give one shared object
name. Over the seven models (httpd after dropping `en:dbg`):

| model | sources shared by >1 target | differing options | differing macro libraries only |
|---|---|---|---|
| crypto | 52 | 0 | 2 |
| smb | 47 | 0 | 16 |
| ssh | 10 | 0 | 1 |
| krb5 | 11 | 0 | 0 |
| httpd | 49 | 4 (BP2 only) | 0 |
| x11 | 18 | 0 | 2 |
| rmd | 3 | 0 | 0 |

(Counts are within one `remoteRoot`; the same file name in two roots is two
objects.) No other model has variants; x11's RSXTERM/RSXVT build as separate
tasks from separate sources.

httpd had 14 sources with variants; 10 of them came from the legacy no-op
`macFlags` `en:dbg` / `en` (target and DBG/REL config level), which are removed
from the model (the legacy no-op `macFlags` were dropped). `cr`
(cross-reference listing) and `en`/`en:dbg` are listing-only and ignored by the
audit. What is left, four sources, is real:

- `wwslib` has `toolchainFlags` `BP2: VARIANT:2` for `b64dec`, `b64enc`, `wsrcv`
  and `wwwtls` (`.b2s`), which other targets build without it. BASIC-PLUS-2 has
  no cross tool, so they are not built here, but the native `MKE` would collide.

Differences in `macroLibraries` alone (EXEMC added for one target) are not
variants: the extra library only supplies macros. The object name stays the
source name and the rule uses the union of the libraries of the targets that
share it.

### Fixing the gap: variant object names

A target that compiles a shared source with different code-affecting options
gets its own intermediate names: the object, listing and (for BP2) intermediate
file take a variant suffix, `MAC TLSRECD,TLSRECD=TLSREC`, `TLSREC.MAC` itself
unchanged. Rules:
- the default variant keeps the plain name; the first different set of options
  gets one suffix letter chosen from the options (`D` for `en:dbg`, `V` for a BP2
  variant) or a digit if none is distinctive;
- the suffix keeps the base within 9 characters (the longest variant source name
  in the models is 8); the stager fails if it does not;
- `/CR`-style listing-only flags are not variants (the object is identical);
- `mkegen` and `mkcross` use one function for the naming so the native and
  cross makefiles agree; `audit_variants.py` is the test that no flat name is
  ambiguous.

## Configurations: the tree is REL, developers opt in to ODT

The tree is created in **REL** form: the base `tkb` settings of each target, no
ODT (the models' `DBG` configurations add `DA` for ODT or `PM` for post-mortem
dumps). `mkrelease` uses the same tree. A developer turns ODT on only where it is
wanted:

    mktree.py stage --tree T --model M --debug ssh,sshkeygen     # these targets: DBG settings
    mktree.py stage --tree T --model M --debug all                # every target that has a DBG config
    mktree.py stage --tree T --model M --debug none               # back to REL

The override is per target, is recorded in the tree manifest and applies to the
next stages of that model; it changes only the generated `.tkb` files and
makefiles, so the next build relinks exactly those tasks. (`--config DBG` still
selects DBG for a whole model.)

## Status

`tools/mktree.py` exists (stage, clean, list; `tests/test_mktree.py`). It stages
all seven models into one tree: one lower-case directory per remoteRoot, `[g,m]`
as the six-digit UIC directory (`001002`), generated `.tkb` files and mkegen
makefiles (with the `makefile` splits), duplicate-name and generated-vs-source
checks, and a manifest from which `clean` removes only products. Not done: the
variant object names, `LOGICALS.CMD`, mkcross building in place from the tree,
link11's `SY:`/directory mapping (`[CRYPTO]file` in a tkb resolves to the
tree directory, upper/lower case), `mkrelease` and the image.
The staging found two model defects, fixed in the root clones: seven x11 targets
had both a hand-written `.tkb` and a `tkb` block (now `commandFile`).

## Status 2026-12-23: crypto builds in place

`xtree [--config DBG] crypto` stages the model into
`tree/` (`mktree`), translates each directory's mkegen makefile with
`tools/mke2make.py` into `xmake.mk`, and runs it with macro11, link11 and lbr.py
in `tree/crypto/`. The 75 tasks, 5 symbol files, `crypto.olb` and both macro
libraries are **byte-identical** to the per-target `build/<TARGET>/` outputs of
the old mkcross build (compared in DBG, which that build used; the REL tree has
no `/DA`). Changes it needed:

- `mke2make.py` (new): MAC/TKB/LBR translation, all names lower case, `.LIBRARY`
  libraries found in the system mlb directory or built by the same makefile (made
  a prerequisite), `/PA:1` pass-one files and `-I` for the system sources,
  logical names as environment, macro11 failures detected from the log as before.
- link11: `LINK11_LOWER_NAMES` / `--lower-names` writes the task, map and symbol
  files in lower case.
- macro11: `.INCLUDE /NAME.INC/`, `/LB:[11,10]RSXMC/` resolve to the lower-case
  `.inc`/`.mac` of the tree (case-insensitive, `.MAC` default).
- Two model defects were found by the flat tree and fixed in the clones:
  `tstmkk` did not list the `kemkvec.inc` it includes; seven x11 test targets had
  both a `.tkb` and a generated one.

Not done: the other six repos in the tree (resident-library tasks, `SY:` lists,
BASIC-PLUS-2 rules, packages, `export`), `LOGICALS.CMD`, variant object names,
`mkrelease` and the image, running the same tree under native MKE.

## Status 2026-12-23: all seven projects build in place, with packages

`xtree [--deps] [--config CFG] REPO` (a build-root script) stages the model into the shared tree, translates each
mke makefile with `mke2make.py`, runs make, and then turns every staged `.rpm` into an RPM `.PKG` next to it
(`mkpkg.py`, named by the package name: `sshkeygen.rpm` makes `sshkey.pkg`) and verifies it with `mkpkg --verify`.

- crypto, smb, ssh, krb5, httpd, rmd and x11 all build (DBG and REL); the eight packages (crypto, dnsupd, smb,
  ssh, sshd, sshkey, krb5, x11) verify.
- x11: the 46 hand-written TKB command files are gone. `tkb2model.py` converted each into a model `tkb` block;
  the generated files give byte-identical TSK and STB (and MAP, apart from the elapsed-time line). The one rename
  is `x11pocp`, whose hand-written file wrote `X11POCT.TSK` (a typo). `tkb.stbName` names a symbol file that
  differs from the target.
- Logicals reach macro11 and link11 as environment variables (`$` doubled for make). `.LIBRARY` names resolve
  through a producer's logical (`CRYPTO$LIB:CRYPTO`), `LB:[DIR]` or `SY:[DIR]` to the tree directory that makes them.
- BP2/OLD/COMPILE targets and everything made from them are skipped, as the mkcross build did. httpd's four
  BASIC-PLUS-2 sources are therefore not built here.
- Packages are makefile rules now: mkegen writes `packages.mke` (`NAME.PKG: NAME.RPM payload`, `MKRPM NAME`);
  mke2make turns it into mkpkg + verify; xtree runs it after every directory has built.
- Deferred: BP2 variant object names (until there is a BP2 toolchain), `mkrelease` and the ODS-1 image (on hold).
- Still to do: the native MKE acceptance test, the
  release-set export from the tree (replacing `exports.conf`).
