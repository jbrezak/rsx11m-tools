# Toolchain build (`make-world.sh`)

The cross toolchain as an Ubuntu 24.04 x86_64 release tarball, built by `make-world.sh` (top level): for the machine it runs on, or with `--docker [ARCH]` inside a container made from `Dockerfile[.ARCH]`, which runs the same make-world with the same switches; it puts `bin/<system>` and `gcc/<system>` in the repository.  These are the only two builds.  The toolchain
itself needs none of the target's system libraries (`tools/system`, not in the repository: `tools/system/COPYRIGHT.md`); the samples and the models that link
against them do, so they are run locally.

| file | |
|---|---|
| `Dockerfile`, `Dockerfile.<arch>` | the build environment of `make-world.sh --docker [arch]`: the packages the build and the tests need, nothing of the toolchain; the GCC work directory lives in a docker volume between runs |
| `build-tools.sh`, `package.sh` | what make-world runs (`--release` for the tarball); usable by hand |
| `test-release.sh`, `build-sample.sh`, `build-c-sample.sh`, `sample/` | what a downstream repository does with the release; the sample task, package, C task, C++ with exceptions, BASIC-PLUS-2 |
| `verify-toolchain.sh`, `verify/` | the basic toolchain verification: assemble, link (known-answer hashes), library, package, model build, C/C++/exceptions compile; run by `make-world.sh`, or by hand: `ci/verify-toolchain.sh [DIR]` |
| `target-check.sh` | runs the sample tasks on the real target (credentials stay local) |

## Using the release

Unpack the tarball, `. rsx11m-env.sh`, and run `rsx11m-build rsx11m.build.json` (mkcross + make; the `.rpm` bundles end as `build/pkg/*.PKG`).  A model that links
against the system libraries needs them: the release carries only their notes (`tools/system/MANIFEST`, `PROVENANCE.json`, `OWNERS.json`, `COPYRIGHT.md`).
Put the files in place with `tools/systemlibs.py --fetch` (a tarball made by `--pack`, or `gh:OWNER/REPO[@TAG]` for a release asset of a private repository),
or set `RSX_SYSTEM` to a directory that has them.  On the target a package is pulled over FTP or `curl` and installed with the RSX Package Manager (`doc/rpm.md`).

## Replacing the per-repository copies of `tools/`

Several repositories carry their own copies of tools (mkegen, releasegen, ods1_create, md2txt ...), which drift from this repository.  The release holds all of them on `PATH` (`rsx11m-env.sh` or `bin/`), so a repository can drop its copies and take the toolchain from one pinned release.  A repository then takes the tarball (see above); nothing else changes.  Doing this per repository is a separate step.

## Not yet decided

* **Licence of `tools/system`.**  The libraries are the target's (Mentec's and Digital Equipment Corporation's, and Johnny Billquist's BQTCP/IP); `tools/system/COPYRIGHT.md` records the notices and `OWNERS.json` marks them `unreviewed`.  The files are not in the repository and not in the release; a task linked against them contains their code, so a published task needs the owners' terms too.
* Build time: the GCC stage is the cost (a few hours on one core); the work directory (`build/gcc-pdp11`, or the docker volume) keeps the next run to what changed.
