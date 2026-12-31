# RSX Package Manager packaging

This plan uses the [RSX Package Manager (RPM)](http://mim.softjar.se/rpm),
not the Linux package format. RPM packages are RSX universal libraries built
on the target by MKRPM. This document records the CRYPTO, SSHD and SSH proofs
of concept and the remaining validation work.

<!-- toc -->

- [Proof of concept](#proof-of-concept)
  - [SSH, SSHD and shared SSHKEY](#ssh-sshd-and-shared-sshkey)
  - [a second target local RPM lifecycle patch](#a-second-target-local-rpm-lifecycle-patch)
  - [CRYPTO layout and lifecycle](#crypto-layout-and-lifecycle)
- [Package format and build](#package-format-and-build)
- [FTP repository and clients](#ftp-repository-and-clients)
- [Side-loading a host-built package](#side-loading-a-host-built-package)
- [Dependencies and next steps](#dependencies-and-next-steps)

<!-- /toc -->

## Proof of concept

On 10 December 2026, `SY:[RPMD]` on THE TARGET contained:

- `CRYPTO.PKG;2`: experimental CRYPTO X0.1 package, 598 blocks.
- `RPM.LST;3`: repository catalog with the matching CRYPTO version record.
- `CRYPTO.RPM;2`: the original package description. The local
  `packaging/crypto.rpm` now contains an
  unpublished X0.2 revision with repeated-boot checks.

MKRPM built the package from the existing `SY:[CRYPTO]` files; it did not
rebuild them. The 14 extracted payload files were compared to their source
files over binary FTP using SHA-256; all matched. The package and catalog
were also downloaded over FTP using an existing account. The package SHA-256
was `a53a6b452d253713878ad02d8391211e15e837ec9037c2730e21e8a251c06f5b`.
That hash identifies this particular build, not subsequent builds.

a second target installed CRYPTO and restored its existing RNG seed. All four CRYPTO
common regions appeared in `CBD`, and `RN0:` was loaded. Thirteen installed
payloads matched their THE TARGET sources byte-for-byte; the installed `RNGCLI.TSK`
had 12 differing bytes, whose cause remains unverified. a second target's 20 previous
installed-package records were preserved. a second target was not a clean system.

A targeted CRYPTO shutdown on a second target saved a protected 32-byte seed, and a
subsequent CRYPTO boot reported that it absorbed exactly 32 bytes. The seed
contents were not inspected. A test of the unpublished X0.2 boot checks
confirmed that already-loaded RN and installed common regions are skipped;
the complete X0.2 package has not been built or installed.

Automatic startup after reboot, full shutdown, update, removal, and a clean
dependency installation remain unverified. Do not treat this proof of concept
as a production release.

### SSH, SSHD and shared SSHKEY

The experimental repository also contains `SSHKEY` X0.1, `SSHD` X0.4 and
`SSH` X0.1, described by `packaging/sshkey.rpm`,
`packaging/sshd.rpm` and
`packaging/ssh.rpm`. SSHKEY owns the release
`KEYGEN.TSK` in `LB:[SSHKEY]` and depends on CRYPTO. Both SSHD and SSH depend
on CRYPTO and SSHKEY; SSHKEY is the package containing SSHKEYGEN. SSHD
installs its daemon, worker, SSHCOM, and symbol files in `LB:[SSHPKG]`.
SSH installs the client task in `LB:[SSHCLI]`, leaving an existing `LB:[SSH]`
tree alone. Its boot hook checks RN0 and CRPSSH and installs `...SSH` if it
is not already installed, following `[SSHD]PREAPPL.CMD`. It does not replace
an existing `...SSH` task entry. Its pre-install hook refuses to overwrite an
existing `LB:[SSHCLI]SSH.TSK`. SSHKEYGEN can be run for user keys with
`RUN LB:[SSHKEY]KEYGEN/CMD="SSHKEYGEN USER"`.
RPM removal deletes all versions of the listed `LB:[SSHCLI]SSH.TSK`; as with
SSHD, RPM can record installation even if the BOOT hook fails.

On a second target, SSH X0.1 installed from THE TARGET with CRYPTO and SSHKEY already
installed. RPM recorded it after those dependencies, and the 20 pre-existing
package records remained intact. The original `LB:[SSH]SSH.TSK` versions
were not modified. The collision guard rejected an attempted second
pre-install. After removing the inactive `...SSH` entry, `@RPM BOOT SSH`
reinstalled it, and `SSH STATUS` reported no active connection.

The package payload extracted on THE TARGET and a second target matched THE TARGET's release
`SY:[SSH]SSH.TSK;17` byte-for-byte. The installed image differed in nine
bytes near its header; a separate controlled `INS` of an extracted copy also
changed bytes in that area. The precise purpose of every changed byte has not
been verified. No client connection or clean dependency installation was
tested; in particular, avoid assuming the earlier SSHD outage was resolved.

Do not give multiple packages ownership of the same key generator.

On installation, SSHD preserves an existing host key. If the default
`LB:[1,2]` location has neither a private key nor a public key, its post-install
hook runs SSHKEYGEN there and restricts both generated files to system and
owner access. It does not replace a configured `SSHD$KEYS` location. A
pre-existing public key without a private key, or an `SSHD.PND` marker from
an incomplete generation, requires operator review; the hook will not
overwrite the files. Never package a private host key.

SSHD's boot hook checks that RN0 is loaded and online and that all four
CRYPTO common regions are installed before starting SSHD. It also checks
for an incomplete key-generation marker. a second target's locally patched RPM runs
boot hooks in installed-list order and shutdown hooks in reverse order; it
does not sort or validate dependencies at boot. Ensure CRYPTO precedes SSHD
in `INSTALLED.LST`. RPM's installation code does not check its BOOT hook's
exit status before recording installation, so verify the actual daemon and
dependencies rather than relying on `RPM LIST`.
Before the patch, `@RPM SHUT` aborted at TZ, which has no SHUT module.
Targeted `@RPM SHUT SSHD` followed by `@RPM SHUT CRYPTO` succeeded.
The patched global shutdown has not been exercised on a second target; test it as part
of a planned shutdown rather than assuming it works for every site package.
Removal/update may also leave installed task entries pointing at old images;
stop consumers and remove the relevant task entries before replacing images.

On a second target, an initial SSHD X0.1 installation accepted an encrypted SSH
connection, RSX login, and `DEV TI:`. After removing that test installation,
installing SSHD X0.4 automatically installed SSHKEY first and retained the
existing host key, whose group/world access was restricted with operator
approval. SSHD became active with CRPSHD and SSHCOM attached. An isolated
test of the post-install procedure generated protected keys using the shared
utility, preserved them on a second invocation, and rejected an incomplete
generation marker. The existing 20 RPM records remained intact; the
installed order was CRYPTO, SSHKEY, SSHD.

The subsequent SSH login smoke test did not complete, and a second target stopped
responding on the network. The cause is unknown; X0.4's functional SSH login
is **not verified**. After a second target was rebooted, `@RPM BOOT` failed because the
experimental catalog lacked dependencies of a second target's other packages. A
temporary local catalog merged the saved upstream catalog with the three
experimental records; the unpatched `@RPM BOOT` then started CRYPTO before
SSHD. A login-time ACD logical-name warning also disappeared after the boot.
Fetching the THE TARGET catalog again replaces this merged catalog. The local RPM
patch below removes the catalog dependency from boot and shutdown, but does
not make other servers' packages available for installation or updates.
a second target's existing `LB:[SSHD]` directory was not removed.

### a second target local RPM lifecycle patch

a second target's `LB:[RPM]RPM.CLB;34` is a patched copy of Y0.57. The original
`RPM.CLB;33` remains available for rollback. The replacement modules are
`fboot.cmd` and
`fshut.cmd`; the additional change to `MAIN`
is recorded in `main.patch`.

BOOT and SHUT use the installed package file version recorded by RPM,
independent of the current repository catalog. They use capability flags
to skip packages without the relevant hook and fail if those flags are
missing or a hook fails. Shutdown reverses installation order. For a
noninteractive lifecycle command, MAIN propagates the failure status.
Neither command resolves missing dependencies or topologically sorts the
installed list. Packages must be compatible with the local RPM format,
and their dependencies and installed package files must remain present.
RPM initialization can still modify `INSTALLED.LST` when package files are
missing.

An isolated RPM clone with no catalog verified boot order, reverse shutdown,
targeted commands, absent hooks and error propagation. All 23 a second target package
files had capability flags consistent with their BOOT and SHUT modules.
On the live system, targeted BOOT and SHUT of SSHKEY, SHUT of TZ, and BOOT
of SSHD succeeded; SSHD and RN remained active. A full live boot or shutdown
was not run because it would affect running services, including networking.

An RPM update can replace the patch; reapply and retest it after updates.
To roll back on a second target, when RPM is not running, copy the saved original to a
new highest version with `PIP LB:[RPM]RPM.CLB=LB:[RPM]RPM.CLB;33`. Verify
the resulting version before using RPM. Retain the original until the patch
has been validated during a planned reboot and shutdown.

### CRYPTO layout and lifecycle

| Payload | Installation destination |
| --- | --- |
| `CRYPTO.OLB`, `CRYPTO.MLB`, `CRYPTO.INC` | `LB:[CRYPKG]` |
| `CRPSMB`, `CRPSSH`, `CRPSHD`, `CRPTLS` task images and symbol files | `LB:[CRYPKG]` |
| `RNDRV.TSK`, `RNDRV.STB` | `LB:[3,54]` |
| `RNGCLI.TSK` | `LB:[1,54]` |

In the X0.2 recipe, `PREI` creates `LB:[CRYPKG]` if needed. `BOOT` defines
`CRYPTO$LIB` globally for that directory, performing the role of
`[CRYPTO]IPCUSTOM.CMD` without replacing a site's shared `IPCUSTOM.CMD`.
It then loads RN, brings `RN0:` online, installs the four shareable libraries,
and restores the saved seed if present, following the intent of
`PREAPPL.CMD` and `POSTAPPL.CMD`. `SHUT` saves the seed as in
`RNSHUTUP.CMD`. Save and restore explicitly use
`LB:[1,54]RNGSEED.DAT`; the hook checks the task exit status before purging
older versions. The existing target scripts use their default seed path; on
THE TARGET, `LB:` and the relevant system disk resolve to the same device.

The package does not wire RPM into the site's startup or shutdown procedures.
Arrange `@RPM BOOT` early enough that `CRYPTO$LIB`, RN and the shareable
libraries exist before dependent services start. Arrange `@RPM SHUT` after
consumers stop and before RN is unloaded. Check ordering with the site's IP
startup and shutdown procedures; do not overwrite `IPCUSTOM.CMD` blindly.

The package defines a global logical name and installs files into shared
system directories. On THE TARGET those RNG files already exist. RPM's FILES
removal code deletes **all versions** of each listed destination, not just
the version installed by this package. In particular, installing or removing
this package on the live system can replace or delete existing RN files, and
the global logical can redirect other applications. Test on a disposable
system with backups and a recovery plan. Updates also invoke the old package's
`SHUT`; a loaded driver or installed shareable library may still need an
orderly restart before its new image is used.

## Package format and build

The version of `MKRPM` inspected on THE TARGET requires `-NAME`, `-VERSION`,
`-DESCR`, `-DEP` and `-FILES`. `-NAME` must come first and supplies the
package name and short catalog description on the following two lines.
Sections start with a hyphen; `#` and `!` start comments. `-FILES` entries
have the form:

```text
destination=source(module)
```

MKRPM inserts source files into the universal library and writes destination
to module mappings into `FILES`. Use explicit, unique module names of at most
six RAD-50 characters; the default derived names can collide. Additional
sections such as `-PREI`, `-BOOT`, `-SHUT`, `-PREU` and `-POSTU` become
indirect-command modules. `VERS` contains the name, build timestamp, version,
description and capability flags. `DEP` contains dependency records following
its `.EXIT` line.

For a new package:

1. Build and verify its target artifacts. Inventory the binary files, support
   files, logical names, privilege requirements and lifecycle actions.
2. Write and review an `.RPM` description. Name every dependency, choose
   destinations deliberately, and review install, update, removal, boot and
   shutdown effects. CRYPTO's current `-DEP` is empty; investigate actual
   platform prerequisites before release.
3. Use a **dedicated, otherwise empty working directory** on the target,
   distinct from the output directory. MKRPM creates and deletes `RPM.TMP`,
   `RPM2.TMP` and `<package>.PKG` there, including some wildcard version
   deletions. Never point it at a directory containing files to preserve.
4. Ensure the output directory exists and has an initial `RPM.LST` (even a
   comment-only file). MKRPM's `NEWPKG` updates that catalog; without it,
   the package may be copied but not listed.
5. In a privileged terminal, for example after creating a scratch
   `SY:[RPMW]` directory and uploading the description as ASCII:

   ```text
   SET DEF SY:[RPMW]
   DFL SY:[RPMD]=RPM$DIR
   @SY:[RPM]RPM/LB:MKRPM SY:[RPMD]CRYPTO.RPM
   DIR SY:[RPMD]CRYPTO.PKG,SY:[RPMD]RPM.LST
   TYPE SY:[RPMD]RPM.LST
   LBR SY:[RPMD]CRYPTO.PKG/LI
   ```

   The proof of concept was built with `SY:[RPM]` as the working directory
   after confirming its temporary files and `CRYPTO.PKG` were absent. A
   dedicated scratch directory is safer for future builds.
6. Confirm the catalog's complete version record agrees with `VERS`, and
   extract and compare **every** payload, including task images and symbol
   tables. Verify record attributes as well as contents. Exercise lifecycle
   hooks and installation in an isolated system before publishing.

MKRPM timestamps `VERS` at build time and `NEWPKG` updates the catalog.
Publish the matching package and catalog together; clients compare the full
version record. Avoid simultaneous builds in the same working directory or
publishing partially written files.

## FTP repository and clients

The intended repository is `SY:[RPMD]`, containing `RPM.LST` and the
corresponding `.PKG` files. BQTCP's TCP/IP manual, section 6.3.2, describes
FTP-only anonymous users using the global logical name `FTP$USER_name`.
For an `rpm` user, the intended configuration is:

```text
DFL SY:[RPMD]=FTP$USER_RPM/GBL
```

The manual says anonymous users run as `[377,377]`, are confined to the
directory specified by the logical, and do not require a password. Ensure
that UIC can list the directory and read the catalog and packages. If the
global `FTP$UPLOAD` logical exists and points to a valid directory, anonymous
users can upload there; review that setting for all anonymous users before
enabling this account. Persist the logical in the site's IP startup
configuration.

On THE TARGET, this logical is active and is persisted in the new
`LB:[IP]POSTIP.CMD`, which `IPINS.CMD` runs before application daemons start.
The startup hook was executed successfully, but a reboot has not been tested.
On 10 December 2026, anonymous login as `rpm` listed the repository and
downloaded both files; the package hash matched the published package. An
attempt to enter `SY:[RPM]` and an anonymous upload were both rejected.
THE TARGET's RSX FTP client also downloaded both files in native RSX mode, and
LBR listed the downloaded package successfully. This was not an RPM
installation test.

Alternatively, a normal account must be enabled for remote and network login
and must have appropriately restricted permissions; it authenticates against
the accounting file.

On 10 December 2026, a second target's RPM source was changed from MIM to `target.example`.
`@LB:[RPM]RPM FETCH` succeeded and `@LB:[RPM]RPM LIST` displayed CRYPTO X0.1.
The installed-package list was verified unchanged. Backups of the previous
configuration, catalog and installed list are `LB:[RPM]CFGBAK.CMD`,
`LSTBAK.LST` and `INSBAK.LST`, respectively. The THE TARGET catalog currently lists only the experimental packages, so a second target
cannot use it to discover updates to its other installed packages. After the
boot failure described above, the active a second target catalog was temporarily merged
with the saved upstream catalog. `CURCAT.LST` contains the experimental-only
catalog and `FIXCAT.LST` the earlier merged catalog. For the SSH installation,
its THE TARGET catalog record was added to a second target's merged catalog as
`RPM.LST;365`; `SSHBAK.LST` on each system preserves its respective catalog
from before SSH was published or added. The THE TARGET source remains configured:
do not run `FETCH` or `ALL` if the merged catalog must be retained for
discovery and updates; neither command provides a combined repository.

The RPM `FETCH` module inspected on THE TARGET uses `$SRC` as the FTP host and
`$USER` as the account, and sends `x` as the FTP password. It retrieves names
relative to the account's FTP home. Anonymous FTP accepts the client's `x`
without requiring a corresponding password. With `$ALL` enabled it also issues
`MGET *.PKG;`, so decide deliberately whether clients should mirror all
packages and file versions. FTP is unencrypted: use a restricted network and
an account with no write access or reusable privileged credentials.

The TCP/IP manual also warns that ordinary binary uploads from a non-RSX
client can produce incorrect file attributes. RSX-to-RSX FTP can use its RSX
transfer mode to preserve attributes; for fixed-block files sent from a
non-RSX client, the documented alternative is binary mode followed by the
server's `BLOCK` command. The PoC package was created on RSX, not uploaded
as a binary file. A successful host-side byte comparison alone does not
verify Files-11 attributes.

Configure clients through RPM's configuration procedure, pointing `$SRC`
and `$USER` at the new repository and `$RPM` at the client's local RPM
directory. Back up `CONFIG.CMD`, `RPM.LST`, `INSTALLED.LST` and installed
package files before switching an existing installation: `FETCH` replaces the
available catalog and RPM relies on `INSTALLED.LST` to track installed
packages. Use an isolated client for initial `@RPM FETCH`, `@RPM LIST`,
`@RPM INSTALL CRYPTO`, boot and shutdown tests.

## Side-loading a host-built package

A package built on the host (`mkpkg.py`) can be installed without MKRPM, FTP or a repository:

1. Upload the `.PKG` files to the RPM directory (`SY:[RPM]`) in FTP binary mode with `BLOCK`.
   LBR lists them correctly; the library needs no further attributes.
2. Put their version records in the catalog (`RPM.LST`).  RPM compares the whole record
   (`NAME,YYYYMMDDHHMM,VERSION,DESCRIPTION`) with the package's `VERS` module; if they differ
   it tries to fetch the package from the configured repository.  Read the record from the
   package (`lbr.py extract PKG VERS`, the `$VERS` line), replace that package's line in a copy
   of the catalog and upload the copy as an **ASCII** file, so it gets variable-length text
   records (a binary upload leaves the records unreadable and RPM reports "Package ... does not
   exist").  Keep the old catalog, `INSTALLED.LST` and `CONFIG.CMD` (copy them to a scratch directory first).
3. `SET DEFAULT SY:[RPM]` and `@RPM INSTALL SSHD`.  RPM installs the dependencies named in the
   catalog first (CRYPTO, SSHKEY), then SSHD, and runs each package's boot script.

Use a version different from any in the catalog, otherwise the old record and the new package
are easy to confuse.  `RPM UPDATE` applies to an installed package whose catalog entry is newer.

## Dependencies and next steps

- Make CRYPTO an explicit `-DEP` entry for SSH, SMB and other packages
  that require it, and make SSH depend on SSHKEY. RPM reads dependency lines following `.EXIT` in the
  generated `DEP` module and resolves them against its catalog. Test both a
  clean install and an update before relying on dependency ordering. Verify
  minimum-version syntax and comparison behavior with the installed RPM
  version before using version constraints.
- Test install, reboot/boot, seed save and restore, update and removal on a
  disposable target, including an existing seed, a missing seed, failed RNG
  operations and pre-existing destination files. Confirm task status and
  record attributes survive packaging.
- Develop a host-side packaging command that validates descriptions, source
  files, unique module names and dependency graphs; stages a private target
  working directory; invokes MKRPM; verifies the package and catalog; and
  publishes only after successful validation. Preserve the native `.RPM`
  descriptions in source control and keep a build/version manifest.
- Add automated integration tests with an isolated RSX target and FTP
  repository. Cover dependency resolution, catalog/package consistency,
  binary and record-attribute round trips, lifecycle ordering, failures and
  safe recovery.
