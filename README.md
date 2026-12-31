# rsx11m-tools

The RSX-11M / PDP-11 cross-development tools in one repository: an assembler, a task builder, a librarian, the generators that drive them from a
build model, C, C++ and Rust compilers for the PDP-11, and the tools that run, test and debug the result on a target.

**NOTICE: This project uses agentic-generated code. Use at your own risk. If this isn't for you, look somewhere else.**

## Components

| directory | what | origin | documents |
|---|---|---|---|
| `macro11/` | MACRO-11 assembler (C), `.MLB` macro libraries, `dumpobj` | fork of [j-hoppe/MACRO11](https://github.com/j-hoppe/MACRO11) | [user guide](doc/macro11-user-guide.md), [design](doc/macro11-design.md), [man page](doc/macro11.1) |
| `link11/` | TKB-compatible linker and task builder (C++, CMake) | fork of [andpp/pclink11](https://github.com/andpp/pclink11) | [user guide](doc/link11-user-guide.md), [design](doc/link11-design.md), [man page](doc/link11.1) |
| `lbr11/` | librarian: object, macro and universal libraries (Python) | new | [user guide](doc/lbr11-user-guide.md), [design](doc/lbr11-design.md), [man page](doc/lbr11.1) |
| `tools/bp2c.py` | BASIC-PLUS-2 cross compiler | new | [user guide](doc/bp2c-user-guide.md), [design](doc/bp2c-design.md) |
| `tools/rsxlib/` | RSXTL, the RSX11 Template Library (C++), the C runtime and adapters for the PDP-11 GCC | new | [user guide](doc/RSXTL-user-guide.md), [design](doc/RSXTL-design.md), [gcc-rsx11m](doc/gcc-rsx11m.md) |
| `rust/` | Rust for the PDP-11 through the Rustic toolchain: the runtime tiers `rsx11m-rt`, `rsx11m-sys`, `rsx11m-tty` and the probes | new | [user guide](doc/rust11-user-guide.md), [design](doc/rust11-toolchain-design.md), `rust/README.md` |
| `tools/` | the Python tools (below) | | per tool, below |
| `ci/` | the container build and the toolchain verification suite | | `ci/README.md` |
| `tests/` | the repository tests (pytest) | | |
| `doc/` | the documents above and the tool documents (below) | | |

Each of the first three directories has its own build and tests; see the README inside.
Not in git: `mlb/`, `olb/`, `bin/` and the contents of `gcc/` (system libraries harvested from a target, see `doc/system-libs.md`, and the build products; `gcc/README.md` says what the compiler directory holds and how to build it).

## Tools (`tools/`)

| tool | what | document |
|---|---|---|
| `mkcross` | build model (`rsx11m.build.json`) to makefile: cross-assembles, compiles (C, C++, Rust, BASIC-PLUS-2) and links on the host | [cross-tools](doc/cross-tools.md) |
| `mkegen` | build model to native RSX-11M MKE makefiles | [mkegen](doc/mkegen.md) |
| `bnf2tpars` | BNF grammar to RSX-11M TPARS state tables | [bnf2tpars](doc/bnf2tpars.md) |
| `idl2ndr` | MS-RPC IDL to PDP-11 NDR parser tables and the RPC server skeleton | [idl2ndr](doc/idl2ndr.md) |
| `asn1cg` | ASN.1 to MACRO-11 DER encoders and decoders | [asn1cg](doc/asn1cg.md) |
| `lint11` | static analysis of MACRO-11: peephole savings, dead code, register and stack balance | [lint11](doc/lint11.md), [sca](doc/sca.md) |
| `cda` | crash dump analysis | [cda](doc/cda.md), [rsx11m-debugging-playbook](doc/rsx11m-debugging-playbook.md) |
| `pmd` | post-mortem dump analysis | [pmd](doc/pmd.md) |
| `bru_reader` | reads DEC BRU backup tapes and tape images | [bru_tools](doc/bru_tools.md) |
| `ods1_reader`, `ods1_create` | read and build ODS-1 (Files-11) disk images | [ods1_tools](doc/ods1_tools.md) |
| `md2txt` | Markdown to plain 7-bit ASCII text (for the target) | |

The tools that wrap these in a build (`rsxcc`, `rsxtest`, `mkpkg`, ...) are installed with them in `bin/<system>/`; `./make-world.sh` builds the lot.

## The PDP-11 GCC and its patches

`tools/build-gcc-pdp11.sh [WORKDIR]` downloads GCC 16.2.0 and builds a `pdp11-aout` cross compiler (C and C++, no libstdc++; SJLJ exceptions) that
`rsxcc` drives; `RSXCC_GCC=WORKDIR/obj/gcc` points the tools at it.  The `pdp11` back end of GCC was written for the GNU assembler; this port
writes MACRO-11 (`-mdec-asm`) that runs on a real RSX-11M-PLUS system, which turned up faults in the back end and in two generic passes.  The ten patches in
`tools/` are applied in this order (`patch -p1` in the GCC source directory); each is a source fix found by a test in this repository.

| patch | file | what it fixes |
|---|---|---|
| `gcc-pdp11-labels.patch` | `pdp11.cc` | `.L3` and `.LC3` were both written as `4$`: a module with a string literal and a branch did not assemble.  Only code labels use the numeric form. |
| `gcc-pdp11-mulsi.patch` | `pdp11.md` | the widening 32-bit multiply is allocated wrongly when GCC expands `long a * b` inline (it multiplies the high word); disabled, so 32-bit multiplies call `__mulsi3` (`rsxlib/libgcc.c`). |
| `gcc-pdp11-cmpsi.patch` | `pdp11.md` | the two- and four-word compare insns set the signed flags from the low words (`long x < 0` was true for 100000); wide integers are compared by parts. |
| `gcc-pdp11-frameptr.patch` | `pdp11.cc` | functions that make calls get a frame pointer; without it reload addresses incoming arguments from SP with the offset from before a pending push and reads the wrong word (`-Os`). |
| `gcc-pdp11-dwarf.patch` | `pdp11.h`, `pdp11.cc` | `-g` writes DWARF 4 as text: `rsxcc` carries every record through MACRO-11 as a `;@DW` comment and rebuilds the sections on the host (16-bit addresses, no `.eh_frame`). |
| `gcc-pdp11-lshr.patch` | `pdp11.md` | a variable logical right shift by 0 lost the low bit (`x >> 0` came out as `(x >> 1) << 1`); also wrong for QImode. |
| `gcc-pdp11-movsi.patch` | `pdp11.cc` | a multiword load into a register pair from memory addressed through one of the pair's own registers fetched the second word through the clobbered address (`long x = *p`); the word that overwrites the address register is moved last. |
| `gcc-pdp11-exdce-ashift.patch` | `ext-dce.cc` (generic) | `ext-dce` mishandled a negative `ASHIFT` count (the pdp11 `ASH` shifts right on negative counts), stripped a live `zero_extend` and miscompiled a checked 16-bit multiply at `-Os`. |
| `gcc-pdp11-asciz.patch` | `pdp11.cc` | an empty string literal was written as a bare `.asciz`, which MACRO-11 assembles to no byte; a lone NUL stays `.ascii <0>`. |
| `gcc-pdp11-vtable.patch` | `cp/decl2.cc` (C++) | the virtual table of a class without a key function was defined with external linkage in every translation unit (no weak symbols on this target), so the task builder reported "multiply defines symbol"; the copies are internal. |

The build script applies each patch once to a fresh tree and again to an existing one when the comment the patch adds is missing, so a tree
built earlier can be brought up to date; the compiler configuration is chosen once per work directory (use a directory of its own to switch between
the SJLJ and the no-exception model).  The C and C++ runtime that goes with the compiler is `tools/rsxlib/` ([gcc-rsx11m](doc/gcc-rsx11m.md)).

## Build everything

    ./make-world.sh                 # everything for this machine: tools, the PDP-11 GCC (C, C++), the Rust path; then the tests and the verification
    ./make-world.sh --no-gcc        # without the GCC cross compiler (the slow part: hours the first time, then incremental)
    ./make-world.sh --no-rust       # without the Rust path (the pinned Rustic toolchain; see rust/README.md)
    ./make-world.sh --tools         # tools only (--no-gcc --no-rust)
    ./make-world.sh --no-tests      # build, but run no tests and no verification
    ./make-world.sh --docker        # the same, inside an Ubuntu 24.04 container (ci/Dockerfile); --docker ARCH uses ci/Dockerfile.ARCH
    ./make-world.sh --docker --no-rust --release 0.1.0     # switches work the same in a container; --release also makes the tarball in dist/

make-world always builds for the system it runs on, into `bin/<system>/` and `gcc/<system>/` (`darwin-arm64`, `linux-x86_64`, `linux-arm64` ...), so builds for
several systems sit side by side.  To get tools for another system, run make-world in an environment of that system: `--docker` does it in a container made
from the Dockerfile for that system (a new system is a new `ci/Dockerfile.<name>` that sets up the build environment), and runs the same `make-world.sh`
inside with the same switches.  A container has no Rustic checkouts, so give `--no-rust` with `--docker`.  On a Linux host or a Mac that has what is listed
below, plain `./make-world.sh` builds and tests the toolchain to run on that machine.  `ci/verify-toolchain.sh` checks the result (make-world runs it);
`./make-world.sh --help` lists every option.  Put `bin/<system>` on `PATH`; `rsx11m-build MODEL.json` builds a model.

What a machine needs:

| for | needs |
|---|---|
| the tools | a C and C++ compiler, `make`, `cmake`, `python3` 3.10 or later, `git` |
| the tests | `pytest` for python3, GoogleTest (link11's unit tests; 1.14 and 1.18 are in use) |
| the GCC cross compiler | `curl` or `wget`, `tar` with xz, `bzip2`, `patch`, `m4`, `perl`, `file`; hours of compile time the first time (work directory `build/gcc-pdp11`, kept for the next run; [gcc/README.md](gcc/README.md)) |
| the Rust path | `rustup`, `git`, a C toolchain and `python3`, and two clones in `~/Source/rustic` (`RUSTIC_DIR`), made as shown below; the Rustic compiler is built once from them, with the patches in `rust/rustic-patches` (minutes on a fast machine, over an hour on a small one) |
| `--docker` | a docker daemon (a remote one works: `DOCKER_HOST` or a docker context) |

The Rust path builds the compiler from two public repositories.  Clone them where make-world looks (`RUSTIC_DIR`, default `~/Source/rustic`):

    mkdir -p ~/Source/rustic && cd ~/Source/rustic
    git clone -b rustic-1.94.1 https://github.com/rustic-compiler/rust.git
    git clone -b rsx11-pdp11 https://github.com/jbrezak/rustc_codegen_c.git

`./make-world.sh` (or `tools/build-rustic-rsx.sh`) then applies the two patches in `rust/rustic-patches` to the `rust` clone, checks both pins, builds stage 2 and links it as the `rustic` rustup toolchain.  Without the clones make-world stops with a message; `--no-rust` leaves the Rust path out.  `rust/README.md` has the details.

Build environments tested:

| environment | result |
|---|---|
| macOS on Apple Silicon (`darwin-arm64`): Apple clang, Homebrew cmake, GoogleTest 1.18, Python 3.15 | tools, tests, verification |
| Ubuntu 24.04, x86_64, in a container (`--docker`, `ci/Dockerfile`) | tools, GCC, tests, verification, release tarball |

## Build and test

    make -C macro11/src macro11 && make -C macro11/src tests
    cmake -S link11 -B build/link11 -DPCLINK11_TESTS=ON && cmake --build build/link11 && ctest --test-dir build/link11
    python3 -m unittest discover -s lbr11/test
    python3 -m pytest tests

## References

- Original projects: [j-hoppe/MACRO11](https://github.com/j-hoppe/MACRO11) (our changes: [jbrezak/MACRO11](https://github.com/jbrezak/MACRO11), branch `rsx11`) (with [shattered/macro11](https://github.com/shattered/macro11) and the [simh/simtools](https://github.com/simh/simtools/tree/master/crossassemblers/macro11) cross assembler), [andpp/pclink11](https://github.com/andpp/pclink11) (from [nzeemin/pclink11](https://github.com/nzeemin/pclink11); our changes: [jbrezak/pclink11](https://github.com/jbrezak/pclink11), branch `rsx11`), [gcc-mirror/gcc](https://github.com/gcc-mirror/gcc), [rustic-compiler/rustc_codegen_c](https://github.com/rustic-compiler/rustc_codegen_c) (our changes: [jbrezak/rustc_codegen_c](https://github.com/jbrezak/rustc_codegen_c), branch `rsx11-pdp11`) and [rustic-compiler/rust](https://github.com/rustic-compiler/rust).
- Manuals: the RSX-11M-PLUS Task Builder Manual (TKB), Utilities Manual (LBR), MACRO-11 Language Reference Manual, Executive Reference Manual and I/O Drivers Reference Manual; the PDP-11 LINK-11 Linker and LIBR-11 Librarian manual.

## Licences

BSD 2-Clause for our own parts ([LICENSE](LICENSE)).  macro11 (MIT) and link11 (LGPL-3.0) keep their upstream licences: `macro11/LICENSE`, `link11/LICENSE`.
