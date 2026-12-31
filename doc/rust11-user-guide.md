# Rust user guide

How to build a Rust crate into an RSX-11M-PLUS task with this toolchain: a freestanding `#![no_std]` crate is compiled by the pinned Rustic
toolchain to C, and the C goes through `rsxcc`, `macro11` and `link11` like any other source.  The design, the requirements and the limits are in
[rust11-toolchain-design.md](rust11-toolchain-design.md); the pinned revisions and the build of the toolchain itself are in `rust/README.md`.

<!-- toc -->

- [1. What you need](#1-what-you-need)
- [2. The crate](#2-the-crate)
- [3. The build-model entry](#3-the-build-model-entry)
- [4. Building](#4-building)
- [5. What the generated makefile does](#5-what-the-generated-makefile-does)
- [6. Checking the result](#6-checking-the-result)
- [7. Troubleshooting](#7-troubleshooting)
- [References](#references)

<!-- /toc -->


## 1. What you need

- The cross toolchain: `macro11`, `link11`, `lbr.py`, `mkcross.py` (`./setup.sh tools`) and the retained cross
  GCC (`RSXCC_GCC`, normally `gcc/<system>`).  Without a GCC, `mkcross` skips Rust (and C) sources, as it always has.
- The pinned Rustic toolchain, linked into rustup as `rustic` (`tools/build-rustic-rsx.sh`; design §2.2).  `rustup` has to be on `PATH`
  (on macOS `~/.cargo/bin`).  Another rustc command goes in the make variable `RUSTC_RSX`.
- Python 3.11+ (the driver reads `Cargo.toml` with `tomllib`).
- A crate that stays inside the profile of design §4 and §5.4: `#![no_std]`, a `#[panic_handler]`, `extern "C"` to the RSX adapters,
  no dependencies beyond the core subset.

## 2. The crate

A normal `Cargo.toml` plus `src/main.rs` (or `lib.rs`).  The package name only matters for the default object stem.
The crate is host-only source: nothing in it names RSX files, and the RSX specifics (system calls, terminal) come from the
adapters it declares `extern "C"`.  `rust/hello` is the smallest example, `src/stackrs` of the powertoys the largest.

## 3. The build-model entry

The crate is a `sources` entry of an ordinary task target; the dict after it holds the node's options.

```json
{ "name": "stackrs", "output": "STACKRS", "remoteRoot": "[STACKRS]",
  "sources": ["src/stackrs/Cargo.toml", { "rust": { "name": "SRSTACK", "rustflags": ["-Cdebuginfo=0"] } }],
  "tkb": { "task": "STACKRS", "units": 8, "asg": ["TI:1"], "options": ["STACK=2048"],
           "libs": ["LB:[1,1]SYSLIB.OLB/LB"] } }
```

| Option | Meaning |
|---|---|
| `rust.name` | the object stem (`SRSTACK.OBJ`); default the crate directory's name (`src/stackrs/` gives `STACKRS`), upper-cased, at most 9 characters |
| `rust.rustflags` | extra rustc flags after the qualified profile, each passed as `--rustflag` |

Notes:

- The path is host layout, relative to the workspace root, like every source.  A Cargo workspace is not read: name each crate.
- The target's `tkb` is the usual one.  The Rust node adds nothing to it except the link inputs below; `tkb.libs` must still name
  `LB:[1,1]SYSLIB.OLB/LB` if the crate calls the system library, and `STACK=` has to cover the crate's frames.
- Flat or split I/D: a second target with the same sources and `tkb.idSpace` (name it `STACKRSI`, the tests/gcc convention).
- A crate and C or C++ sources can sit in one target; they link together.

## 4. Building

```text
bin/xbuild <repo>            # the whole model; the crate is one object of the task
bin/xbuild --generate-only <repo>   # just the makefile (build dir .vscode/rsx11m/targets/local)
make -f makefile build/STACKRS/SRSTACK.OBJ    # a single object
```

or call `mkcross.py --model rsx11m.build.json --gcc $RSXCC_GCC --link11 link11 --output makefile` and run `make`.  The result
is `build/<TARGET>/<OUTPUT>.TSK` (+ `.MAP`), uploaded and run like any task (`bin/xtest`, `bin/xgui`).  An unchanged crate is not
rebuilt; a change to any `*.rs` or `Cargo.toml` under the crate directory is.

The test tree has no rustc, so a Rust target is not staged into it (`bin/xtree`).  `bin/xtree` hands the build directory to
`mktree`, which copies the node-built image (`build/<TARGET>/<OUTPUT>.TSK`) into the tree directory under its test name instead;
run `bin/xbuild` first, or the copy is only a warning and the tests find no image.

## 5. What the generated makefile does

| Rule | Product | Built |
|---|---|---|
| core subset | `build/gcc/rust/libcore.rmeta`, `libcompiler_builtins.rmeta`, `core_cs/core_*.c` (`rust/core/build.sh`) | once per makefile |
| core C | `build/gcc/RSTCORE.OBJ` (the C of the panic lang items, through rsxcc) | once |
| crate | `build/<TARGET>/<STEM>.OBJ` + `rsxrustc.json` (`rsxrustc.py --emit-obj ... --core-dir build/gcc/rust --name <STEM>`) | per crate |
| link | `START.OBJ, <STEM>.OBJ, RSTCORE.OBJ, GCC.OLB` + the target's `tkb.libs` | per task |

The make variables `RSXRUSTC` (the driver command), `RUSTC_RSX` (the rustc command) and `RSXRUST` (the `rust/` directory) can be
overridden on the make command line.  The rustc notices and warnings (static-mut references and similar) appear in the make log;
the build fails only on an error of the compiler or the driver, and a failed crate leaves no partial object.

## 6. Checking the result

- `tests/test_mkcross_gcc.py` holds the makefile-text tests and a guarded end-to-end build of `rust/hello` (it does nothing where
  the cross GCC, rustic or `make` is missing).
- Verified: the stackrs crate builds through this node into a 21504-byte `STACKRS.TSK` (22016 with split I/D) with the model
  above, and runs on the target through this route.  The powertoys model's `stackrs_vt100` / `stackrs_vt100_id` tests pass on
  The target -- `bin/xtest powertoys stackrs stackrsi`, 2/2.
- The image size tracks the length of the source paths rustc embeds for panic locations, not the link options.  The hand-written
  builder (since retired; it stays in git history) made a 20992-byte image from the sibling checkout, whose paths are eight
  characters shorter per site; about sixty sites account for the 479 bytes of object difference, which block alignment lands as
  the 512.  The code is identical -- those strings are diagnostic data the panic handler never reads.
- To debug a crate, build it by hand with `rsxrustc.py <crate>/Cargo.toml --emit-obj DIR --core-dir build/gcc/rust --keep --emit-c`:
  the exported C, the `.mac` and the `.lst` stay in the work directory, and `rsxrustc.json` records the rustc command line.

## 7. Troubleshooting

| Symptom | Cause |
|---|---|
| `skipped` for the crate's rule | no `--gcc` / `RSXCC_GCC` |
| `rustup: command not found` | `~/.cargo/bin` is not on `PATH` |
| `toolchain 'rustic' is not installed` | `tools/build-rustic-rsx.sh` not run or not linked |
| `cannot resolve source '...Cargo.toml'` | the path is not relative to the workspace root (a symlink is fine) |
| undefined `core_*` / panic symbols at link | `RSTCORE.OBJ` missing from the link: the target has no Rust source, or `tkb` inputs were written by hand |
| duplicate `START`/`GCC` | a hand-written `tkb` command file that lists them as well; leave them out |
| task too big or stack faults | raise `STACK=` and `UNITS`; the generated C is more stack-hungry than hand-written code |
| `xtest` finds no image for a Rust target | the tree has no rustc: run `bin/xbuild <repo>` first, then `bin/xtree <repo>` copies the image into the tree |

## References

- [rust11-toolchain-design.md](rust11-toolchain-design.md) and `rust/README.md`.
- Rustic: [rustic-compiler/rustc_codegen_c](https://github.com/rustic-compiler/rustc_codegen_c) and [rustic-compiler/rust](https://github.com/rustic-compiler/rust).
