# GCC for RSX-11M-PLUS (design and as-built)

C for the cross toolchain: GCC 16.2.0 (`pdp11-aout`, C only) compiles to MACRO-11, `macro11` assembles, `link11` links, and
`rsxtest.py` runs the task on the target. This document is the design of that path and what is built. The native DEC
compiler (PDP-11 C V1.2-006, `CCC`) is the oracle for names, sections and calling conventions.

<!-- toc -->

- [1. Pipeline](#1-pipeline)
- [2. The compiler and the one patch](#2-the-compiler-and-the-one-patch)
- [3. Naming policy: DEC C's](#3-naming-policy-dec-cs)
- [4. Calling conventions](#4-calling-conventions)
  - [SYSLIB adapters](#syslib-adapters)
- [5. Runtime library tools/rsxlib/](#5-runtime-library-toolsrsxlib)
  - [DEC runtime mode (BQT IPC library, CEISRSX stdio)](#dec-runtime-mode-bqt-ipc-library-ceisrsx-stdio)
- [6. Tests](#6-tests)
- [7. Known gaps and plan](#7-known-gaps-and-plan)
- [8. Licensing](#8-licensing)

<!-- /toc -->

Status (2026-12-23): the pipeline builds and runs `hello`, `cprobe`, `ttio` and `stack` (without ReGIS) from the unchanged
`rsx11m-powertoys` sources on the target. Build-model rules for C (`mkcross --gcc`) and a reproducible GCC build script (`tools/build-gcc-pdp11.sh`) are done. Not done: split I/D
checks, a ReGIS terminal run, C++.

## 1. Pipeline

```
x.c --xgcc (-mdec-asm -m45 -mint16 -msoft-float -Os -ffreestanding -fno-builtin)--> x.s
    --rsxcc.py (rewrite names and sections)--> x.mac --macro11 -yus -ysl 31--> x.obj --link11--> task
```

`tools/rsxcc.py SRC -o OBJ [-I DIR] [-O LEVEL] [--gcc DIR] [--macro11 PATH] [--keep]` drives it. `--gcc` or `RSXCC_GCC`
names the directory holding `xgcc`. The driver uses argument vectors only, fails on any name collision and removes partial
outputs.

## 2. The compiler and the one patch

* Configure: `--target=pdp11-aout --enable-languages=c --disable-bootstrap --disable-multilib --disable-nls
  --without-headers`; build with `make all-gcc`. The build takes a few minutes. `-mdec-asm` must be given explicitly
  (the default is `-mgnu-asm`).
* Data model: `int` 16 bits, `long` 32, `long long` 64, `size_t` 16. Longs are stored high word first, floats the other
  way round.
* Output shape: `.psect code,i,ro,con`, numeric `N$` local labels, one `.enabl lsb,reg`, no BSS or COMMON section
  (uninitialized data is `.blkb` in `data`; `-fno-common` is required), switch tables as byte tables in `rodata`.
* **Patch `tools/gcc-pdp11-labels.patch`** (to `gcc/config/pdp11/pdp11.cc` of the GCC source tree, function `pdp11_gen_int_label`): with
  `-mdec-asm` GCC writes both `.L3` and `.LC3` as `4$`, so any module with a string literal and a branch collides. The
  patch makes only the `L` class numeric and writes other classes as `LC3$`. Apply with `patch -p1` before
  `make all-gcc`; a rebuild without it fails on such modules.

## 3. Naming policy: DEC C's

Measured on the native compiler (`CCC/MACRO`): an external name is upper-cased, `_` becomes `.`, it is truncated to six
characters, nothing is added, and globals are defined with `::`. Two different C names mapping to the same object name is
only a warning in DEC C; the objects then link wrongly.

Policy for the GCC path:

1. Object names are DEC C's names, so the same source links against either compiler's libraries. `macro11` enforces the
   six-character RAD50 limit as an error, not a truncation.
2. Two C names that map to the same object name are an **error** in `rsxcc.py` (stricter than DEC C).
3. Static functions, locals and labels are not restricted; `macro11 -yus -ysl 31` keeps long names inside the module.
4. Names the compiler introduces (libgcc helpers, `memcpy`/`memset` calls) go through one table, `tools/rsxnames.def`
   (for example `__udivsi3` to `G$UDL`, `__divsi3` to `G$DVL`, `__umodsi3` to `G$UML`, `__modsi3` to `G$MDL`).
5. Program sections map through one table: `code` to `$CODEI`, `data`/`bss` to `$READW`, `rodata` to `$READO`, so DEC's
   library objects and ours share sections and existing `.TKB` files work. Every module gets `.TITLE` and `.IDENT /V1.0  /`.
6. Libraries are the existing ones: `LB:[1,1]SYSLIB`, plus our `GCC.OLB` (the SYSLIB adapters and the freestanding C library).

`macro11` and `link11` facts that drove this: `_` ends a symbol unless `-yus` is given; the object writer stores global
names as six RAD50 characters, so a longer or underscored name silently collides at link time; `macro11` exits non-zero on
a reported error (fixed; duplicate global labels used to exit 0).

## 4. Calling conventions

| | GCC (`pdp11-aout`) | DEC C (`CCC`) | SYSLIB (FORTRAN linkage) |
|---|---|---|---|
| Arguments | on the stack, first at `2(SP)`; caller pops | pushed last-first after a reserved result slot; caller pops | R5 points at `[count, &a1, &a2 ...]`, by reference, `-1` is a null argument |
| Result | R0 | in the caller's stack slot | R0, R0:R1 or R0..R3 |
| Registers | R0, R1 clobbered; R2..R5 callee-saved | callee saves all but R1/F1 (`C$SAVR`, `C$SA40`, `C$SA43`) | callee saves nothing |

Consequence: GCC code cannot call or be called by DEC C library code directly, and GCC's ABI is not changed to DEC's. The
boundary uses adapters.

### SYSLIB adapters

`tools/mkadapt.py` with `tools/rsxadapt.json` generates one MACRO-11 module per SYSLIB routine named `G$xxx` (six
characters at most, different from the routine), gathers them in an OLB with `lbr.py create-olb`, and writes `rsxsys.h` for
GCC (`extern void GETTIM(short *, short *) __asm__("G$TIM");`). An adapter saves R2..R5, overwrites the return-address
slot with the argument count (keeping the return address on top), points R5 at it, calls the routine and restores.
Arguments are already pointers in C, so they are passed through unchanged. Adapters present: GETTIM (2 args), WTQIO, QIO,
WAITFR (2), ASNLUN, MARK, CANMT, CLREF, WFLORS, READEF.

## 5. Runtime library `tools/rsxlib/`

Freestanding, GCC-compiled, with DEC C external names so one source links with either library:

* `stdio.h`/`stdio.c`: `putchar`, `puts`, `printf` (`%d %u %x %c %s`, the `l` modifier, width and `0` flag) through `WTQIO` on
  LUN 1.
* `string.h`/`string.c`: `memcpy`, `memset`, `memcmp`, `memmove`, `strlen`, `strcmp`, `strcpy`.
* `libgcc.c`: `__udivhi3`, `__umodhi3`, `__divhi3`, `__modhi3`, `__udivsi3`, `__umodsi3`, `__divsi3`, `__modsi3`. `-m45`
  does the rest inline (including 32-bit multiply).

Startup is `tools/rsxlib/start.mac` (entry `START`, `JSR PC,MAIN`, exit directive). DEC's own startup (`C$MAI` from `CEISRSX`) is
not used by GCC programs.

### DEC runtime mode (BQT IPC library, CEISRSX stdio)

GCC programs can also run on DEC C's runtime and call DEC library code. This is how the BQT IPC samples and the EMACS
skeleton run unchanged:

* Startup: `rsxcc.py --dec-main` renames `main` to `G$MAIN` and makes the module reference `C$MAIN`, so the linker pulls DEC's
  startup (`C$MAIN`, which parses the command line; `C$MAI` is the no-argument variant) out of CEISRSX. `tools/rsxlib/decmain.mac`
  (`DECMAIN.OBJ`, linked as an object, not out of the library, because libraries are searched once in order) is the `MAIN` that
  `C$MAIN` calls: it converts DEC's frame (return, result slot, argc, argv) to GCC's and stores the result in the slot.
  `START.OBJ` is not used.
* Calls: adapters with `"conv": "dec"` in `tools/rsxdec.json` (generated by `mkadapt.py` into `GCC.OLB`). DEC pushes the
  arguments last-first, then one reserved result slot, and the callee leaves the result in the slot. An adapter copies N
  argument words (variadic routines such as `printf` copy 8; extra words are harmless), reserves the slot, calls, and returns
  the slot in R0. The DEC entry names are what `CCC/MACRO` emits (`fopen` is `$POPE`, `printf` is `$PPRIN`, `malloc` is `C$MLLC`,
  the IPC `tcp` is `TCP`, `_gep` is `.GEP`).
* Headers (`stdio.h`, `stdlib.h`, `string.h`, `ctype.h`, `inet.h`, `netif.h`, `signal.h`) declare the
  routines with `__asm__("G$xxx")` labels. Put that directory first on the include path.
* Source dialect: the samples are K&R. They compile with `--cflag=-std=gnu99 --cflag=-fpermissive --cflag=-w`. `-std=gnu89` is
  wrong: it drops the implicit `return 0` of `main` and the task runs off the end of the function.
* Link: `OBJS,DECMAIN.OBJ,GCC.OLB/LB,LB:[1,1]IPC.OLB/LB,LB:[1,1]IPLIB.OLB/LB,LB:[1,1]CEISRSX.OLB/LB`.
* Limits: adapters pass 16-bit words; `long` arguments and results (DEC's word order is unverified), `float` and structures by
  value are not supported. `GCC.OLB` cannot be searched for `MAIN` and `C$MAIN` in the same pass, which is why `DECMAIN.OBJ`
  is an object. `mkcross` has no rule for this mode yet; `tests/gcc/build.sh` builds the samples.

## 6. Tests

`tests/gcc/build.sh` builds `gcc.olb` (adapters plus C library) and the tasks (`cprobe`, `ttprb`, `ttio`, `stack`, `hello`) from the
powertoys sources; `tests/gcc/rsx11m.build.json` models them for `rsxtest.py`.

| Test | Result on the target |
|---|---|
| `hello` | passes: SYSLIB `GETTIM` and `WTQIO` through adapters |
| `cprobe` | passes: `CPROBE: char=8 int=16 long=32`, from the DEC C source and our `printf` |
| `ttio` | passes: terminal I/O through ASNLUN, attach, QIO read, MARK, CANMT, WFLORS, READEF on a telnet terminal |
| `stack_noregis` | passes: `STACK: The terminal must have ReGIS enabled` (DEC C prints the same) |
| `bqt_test7`, `bqt_test8`, `bqt_testif`, `bqt_testc` | pass: the BQT IPC samples `test7` (`_isme`), `test8` (`tcp`, `_gep`, `neterr`), `testif` (`getif`, `getrt`, `ip2host`), `testc` (`host2ip`) from the catalog's `ipc` directory, unchanged; output identical to the same sources built by `CCC` and TKB on the target (the oracle) |
| `ema_args` | passes: the EMACS skeleton (`emacs.c`, `file.c`, `buf.c`, `mem.c` from the catalog's `ema` directory) with three file arguments; output identical to the DEC build |
| `ttprb`, `stack` drawing | need a ReGIS terminal; they compile and link, but there is no automated run (`ttopen` returns -2 on telnet with DEC C as well) |

Unit tests: `tests/test_rsxcc.py` (name mapping, collisions, section mapping, adapter generation).

## 7. Known gaps and plan

| Item | State |
|---|---|
| Build-model rules in `mkcross.py` (`--gcc DIR` or `RSXCC_GCC`): `.C` units compile with `rsxcc.py`; C targets get `START.OBJ` and `GCC.OLB` built under `build/gcc/`. Verified: a `hello.c` model builds and runs on the target | done |
| DEC-runtime targets in `mkcross`: `"gcc": {"dec": true}` | done |
| `mke2make.py` verb for C (`CC x.C`, `--rsxcc`), `-MMD` dependencies (`rsxcc.py --deps`, read back with `-include`), `PDP11C$INCLUDE` mapped to `-I` | done 2026-12-24; without `--rsxcc` the target and what is made from it are skipped, as for BP2. A task that links such objects still needs START.OBJ/GCC.OLB in its TKB file (mkcross adds them; mke2make takes the TKB file as written) |
| `tools/build-gcc-pdp11.sh` (download, label patch, configure, `make all-gcc`; prints `RSXCC_GCC`) | done on macOS; Linux and arm64 hosts untested |
| Split I/D (`link11 --id`) | done 2026-12-24: every GCC-path test also runs as an ID task (`NAMEi`); START's exit DPB is in D space; `mkcross` builds an ID task from `tkb.taskSwitches: ["ID"]` (portable) or `tkb.idSpace: true` (mkcross only; refused with `gcc.dec`, DEC C's run-time is flat) |
| DEC C interoperability (GCC calls DEC C library, DEC C calls GCC) | not planned; adapters and the freestanding library replace it |
| DEC C run-time library (`CEISRSX`) | replaced by `rsxlib` for freestanding tasks |
| `.blkb` zero-fill by TKB | measured by `stack` and `cprobe` running correctly; keep a test for statics |
| Overlays | done: `link11` reads ODL files; a C or C++ target with `tkb.overlay` links through its ODL (which names `SY:START`, the objects, `GCC/LB` and `LB:[1,1]SYSLIB/LB`, the last for `.NOVLY` and `$AUTO`); `mkcross` stages the ODL, `START.OBJ` and `GCC.OLB`; tests `ovl1` (C++) and `test_c_overlay_target_links_through_its_odl` |
| C++ | done (see `tests/gcc/cxx`): constructor and destructor tables, mangled names mapped to `Z`+5 base-36 digits, a key function in every polymorphic class (no COMDAT), `rsx::` streams and the `Terminal`/`Tty` classes; a model builds a C++ target `-fexceptions -fno-rtti` (`"gcc": {"exceptions": false}` for `-fno-exceptions`; `rsxcc.py` itself compiles `-fno-exceptions` unless given `--cflag=-fexceptions`) |
| Files11 and RMS for DEC C compatibility | done in DEC-runtime mode: DEC's own CEISRSX stdio (FCS or RMS underneath) through `G$` adapters; tests `dec_fileio` and `dec_eofq` print what native DEC C prints. Link `CEISRSX.OLB/LB:$PFCXF` first. Not done: a freestanding rsxlib stdio; `vsprintf`/`vfprintf`/`vprintf` swap the longs of a GCC `va_list` themselves (`rsxlib/dec/vfmt.c`), `double` arguments are not translated |
| Rust | research only |
| ReGIS run of `stack` and `ttprb` | needs a ReGIS terminal |

## 8. Licensing

GCC and libgcc are GPL with the runtime exception. DEC headers, libraries, listings and objects stay out of the repository
(a private sysroot on the target). References: the PDP-11 C Run-Time Library Reference Manual (AA-NA45B-TC, 1990; linkages
in chapter 10) and the GCC "PDP-11 Options" page.
