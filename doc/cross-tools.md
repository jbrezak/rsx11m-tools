# Cross-building on the host (mkcross)

`tools/mkcross.py` reads an `rsx11m.build.json` model and writes a GNU makefile that builds it on the host: sources are
assembled with `macro11` (BASIC-PLUS-2 sources go through `bp2c` first, see [bp2c-user-guide.md](bp2c-user-guide.md)), libraries are built with
`lbr.py`, and tasks are linked with `link11 --tkb`. The remote (on-target) build, MKE generation and CMake integration are
separate and unchanged. A build-root script wraps it.

<!-- toc -->

- [Requirements](#requirements)
- [Command line](#command-line)
- [Output layout](#output-layout)
- [Inputs](#inputs)
- [Staging and diagnostics](#staging-and-diagnostics)
- [Lint report](#lint-report)
- [RSX packages (.PKG)](#rsx-packages-pkg)
- [Scope and limitations](#scope-and-limitations)
- [Rust crates](#rust-crates)

<!-- /toc -->

## Requirements

* `python3`, GNU `make`, [macro11](https://github.com/shattered/macro11), `lbr.py` from lbr11, and an RSX-capable `link11`
  supporting `--tkb` on the PATH. The older RT-11-only `link11` is not sufficient. A Unix-like host is required.
* Prepared macro libraries for the target's system macro library and any other libraries the sources use, found through
  `--mlb-root`, `--syslib-root` (or `$MACRO11_SYSLIB`) and `--map`.
* For BP2 targets: `bp2c.py` (`$(BP2C)` in the makefile) and the system `.odl` files and BP2 libraries in the library
  directory.

## Command line

```
mkcross.py --model rsx11m.build.json [--workspace-root DIR] [--build-dir build] [--macro11 CMD] [--map LOGICAL=DIR]...
           [--lib-dir DIR] [--mlb-root DIR]... [--syslib-root DIR] [--source-root DIR] [--lbr CMD] [--mkpkg CMD]
           [--syslib NAME]... [--link11 CMD] [--config CFG] [--target NAME]... [--stdout | --output FILE] [--strict]
```

| Option | Meaning |
|---|---|
| `--map LOGICAL=DIR` | map an RSX logical name to a host directory (repeatable); also set in the link environment |
| `--lib-dir DIR` | one flat directory of libraries, symbol tables and resident libraries; link inputs come only from it and `LB` names it in every link |
| `--mlb-root DIR` | where macro libraries are searched (repeatable) |
| `--target NAME` | limit to one target and its model dependencies (repeatable) |
| `--config CFG` | build configuration that contributes TKB switches, libraries and options |
| `--gcc DIR` | GCC `pdp11-aout` build directory (default: env `RSXCC_GCC`). Enables C targets: `.C` units compile with `rsxcc.py` and link with the freestanding runtime. Without it C sources are skipped |
| `--strict` | fail rather than write a makefile with unresolved inputs |

Relative directories are resolved from the workspace root. Paths containing spaces or shell or Make metacharacters are
unsupported and are reported as errors. Missing inputs stop the run before Make starts.

## Output layout

Per-target build directories under the build directory:

```
makefile                    generated GNU makefile
olb/                        default search directory for linker inputs
build/<TARGET>/*.obj        assembled objects
build/<TARGET>/*.lst        assembler listings
build/<TARGET>/*.olb        model-defined object libraries
build/<TARGET>/*.tsk        linked task images (lower case)
build/<TARGET>/*.map        task maps
build/<TARGET>/*.tkb        linker command files
build/<TARGET>/*            staged source files (original filenames)
build/*.mlb                 model-defined macro libraries
```

## Inputs

* **Logical names.** `--map` entries and logical-name environment variables give logicals a host directory; both take
  precedence over the generic search. `OLBPATH` (colon separated) is the search path for object libraries and symbol
  tables when no `--lib-dir` is given; each entry is a flat directory and files use unversioned host names such as
  `RSX11M.OLB`.
* **`--lib-dir`.** This directory is the only place link inputs are looked up and is `LB` in the environment of every link
  command, so the library prerequisites, their symlinks and `LB` all name the same directory. It holds `syslib.olb` and the
  other libraries, `RSX11M.OLB`, `RSXVEC.STB`, `fcsfsl.tsk`/`fcsfsl.stb` (`ODT.OBJ` and `ODTID.OBJ` are added by link11
  itself for `/DA`). UIC subdirectories are needed only for a name that means different files under different UICs, such as
  `RSXVEC.STB` for `[3,54]` and `[5,54]`: keep them in `olb/003054/` and `olb/005054/` and leave the flat copy out. Lookup is
  link11's: `olb/NAME`, then `olb/<uic>/NAME`; the generator warns when different UICs resolve to one file.
* **Resident and supervisor libraries.** A `RESSUP`, `SUPLIB`, `LIBR`, `RESLIB`, `COMMON` or `RESCOM` option that names a
  task the model builds makes that task's `.TSK` a prerequisite. Named bare (`RESSUP=CRPTLS/SV:0`), its `.TSK` and `.STB`
  are symlinked into the consumer's build directory; named through a logical (`RESSUP=CRYPTO$LIB:CRPSSH/SV:0`), the
  logical is set to the producer's build directory in that task's link environment.
* **Macro sources.** The generator searches the mappings, the logical-name variables, the workspace and the prepared macro
  libraries. System preludes (`LB:[11,10]`) come from the target's harvested macro libraries.

## Staging and diagnostics

Staged sources keep their original filenames. When additional files are specified, the staged source contains their text
followed by the source; an include that would share its name goes in a per-source `.source/` subdirectory.

The runner detects missing tools, unresolved inputs, assembler diagnostics reported as `***ERROR` even with a zero exit
status, and missing object or listing output. A failed assembly removes its partial object and listing so a later Make
invocation cannot mistake them for successful outputs.

## Lint report

The makefile also has a lint rule for every assembled module (`build/<TARGET>/lint/<MODULE>.json`, from lint11 over the listing and
the staged source, plus the task's link map once linked). `make lint` builds and then merges them with `lintreport.py` into
`build/lint-report.md` and `.json`; `make lint-json` writes only the per-module files. `lint11.ignore` in the project root is read
automatically. See [lint11.md](lint11.md).

## RSX packages (.PKG)

A bundle target that lists a `.rpm` file as a source gets a package rule: `build/pkg/<NAME>.PKG`, part of `all`. These are
the packages [RPM](rpm.md) installs, which MKRPM builds on the target by driving LBR from an indirect command file.
`tools/mkpkg.py` reads the same `.rpm` file and writes the same universal library on the host, using `lbr.py`
(`create_universal`; also `lbr.py create-uni`, `list` and `extract`):

- one module per payload file, named by the `(MODULE)` in `-FILES` or else the first three characters of the file name plus
  its type, holding the file as RMS holds it (text as variable-length records, task images and libraries as 512-byte
  records, `.STB` as the records they are);
- the generated `.MAIN.` (from `-DESCR`), `DEP`, `FILES`, the script sections (`BOOT`, `SHUT`, `PREI`, ...) and `VERS`,
  inserted in section order.

Payload files come from what the makefile builds (tasks, libraries, macro libraries) and are otherwise found by name under
the build directory and the workspace. The package depends on every task. `lbr.py` has to be a version that writes
universal libraries (lbr11's); with an older copy mkcross says so and builds no packages. `mkpkg.py --list FILE.rpm` prints
a package's name and inputs. Set `SOURCE_DATE_EPOCH` for a reproducible package. A version written `@TASK.TSK` (read from
the task image on the target) needs `--version` and is an error otherwise.

## Scope and limitations

Supported: MACRO-11 and BP2 sources, model-defined macro and object libraries, tasks with a `tkb` entry, `.rpm` packages.
Bundle dependencies are skipped. Not done: executing tests (see [test-runner.md](test-runner.md)), RSX assembler
configuration flags, `/PA` pass restrictions. C, FORTRAN and plain BASIC sources are rejected unless they go through the GCC
path ([gcc-rsx11m.md](gcc-rsx11m.md), not yet wired into mkcross). Linker feature support depends on the installed `link11`
version; validate generated tasks on the target.

## Rust crates

A `sources` entry naming a `Cargo.toml` is a Rust crate: mkcross builds it with `rsxrustc.py` (rustic rustc + rustc_codegen_c, then
rsxcc and macro11) and links `<STEM>.OBJ` with `START.OBJ`, the core subset's C (`RSTCORE.OBJ`) and `GCC.OLB`.  It needs `--gcc`.
Options ride the dict after the source: `{"rust": {"name": "STEM", "rustflags": [...]}}`.  See [rust11-toolchain-design.md](rust11-toolchain-design.md) §5.3.
