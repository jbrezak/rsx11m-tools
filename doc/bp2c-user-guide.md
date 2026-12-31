# bp2c user guide

`bp2c` (`tools/bp2c.py`) compiles BASIC-PLUS-2 (BP2 V2.7) source on the host to MACRO-11.  The output is the threaded code that DEC's `BP2 NAME/MACRO`
writes, so it assembles with `macro11` and links with `link11` (or the target's TKB) against DEC's own object-time system (`LB:[1,1]BP2OTS.OLB`).
Nothing of DEC's runtime is copied into the repository.  How it works, how it was verified and what is missing is in
[bp2c-design.md](bp2c-design.md).

<!-- toc -->

- [1. Use](#1-use)
- [2. From source to task](#2-from-source-to-task)
- [3. In a build model](#3-in-a-build-model)
- [4. The language supported](#4-the-language-supported)
- [5. Calling conventions to know](#5-calling-conventions-to-know)
- [6. Checking](#6-checking)
- [References](#references)

<!-- /toc -->

## 1. Use

    bp2c.py [-I DIR]... [--variant N] [-o OUT.mac] SOURCE.b2s

- `-I DIR` adds a directory to the search path of `%INCLUDE` (repeatable).  The directory of the source is always searched.
- `--variant N` is the `/VARIANT:n` value that `%IF` and `%VARIANT` see.
- `-o` names the MACRO-11 output; without it the text goes to standard output.
- An unsupported construct stops the compile with a message that names the source file and line.  The compiler never emits different semantics.

The compiler runs on any host with Python 3.  To build a task you also need `macro11` and `link11` (see [macro11-user-guide.md](macro11-user-guide.md),
[link11-user-guide.md](link11-user-guide.md)) and the target's `BP2OTS.OLB`, RMS and IP libraries (see [system-libs.md](system-libs.md)).

## 2. From source to task

    bp2c.py -I inc --variant 2 -o out/ws.mac ws.b2s
    macro11 -yus -o out/ws.obj out/ws.mac
    link11 --tkb ws.tkb            # or the target's TKB with the same command file

`-yus` lets the assembler accept the underscore in the generated names.  The task link keeps DEC's shape: the command file names the BP2 and RMS
overlay description (`.odl`) files of the system and `RESSUP=LB:[3,54]RMSRES/SV:0`; the system `.odl` files and the resident library's task and symbol files come
from the target's `LB:[1,1]` (design, section 3).  Objects copied from the target as RMS variable records cannot be read by `link11`: everything
that is linked on the host should be built by `bp2c` and `macro11`.

## 3. In a build model

`mkcross` (see [cross-tools.md](cross-tools.md)) builds `.B2S` sources with `bp2c` and `macro11 -yus` when a model lists them; the include
directories are the directory of the source, its dependency directories and any directory holding `.INC` or `.B2S` files; the variant comes from the
source configuration or `toolchainFlags.BP2`.  `mke2make --bp2c` turns the `BP2`, `OLD` and `COMPILE` rules of a native MKE makefile into the same
two-step rule (without `--bp2c` they stay skipped); `--bp2-inc` adds include directories.  Both paths produce byte-identical tasks.

Sources compiled with different `/VARIANT` flag sets get different object names inside one library, so that two variants of a module do not collide:
the first signature keeps the plain name, the others take the variant number (`B64IDX2.OBJ` for `VARIANT:2`) or an ordinal; `mkegen` and `mktree`
rewrite the task's command file and overlay description to match.

## 4. The language supported

BP2 V2.7 as the production sources of the test application use it: implicit main programs, `SUB` and `FUNCTION` modules, `DEF` functions,
`EXTERNAL` declarations with `BY VALUE`, `BY REF` and `BY DESC`, `MAP` and `COMMON`, `LONG` arithmetic, labelled `IF` with `EXIT label`, `FOR` with a
constant or variable step, `DATA` and `READ`, `PRINT USING`, `OPEN` with constant clauses, `MOVE FROM`, the string intrinsics, `%INCLUDE`, `%IF`,
`%VARIANT`, `%IDENT` and `%TITLE`.  Constants are REAL unless `OPTION CONSTANT TYPE=INTEGER`; `OPTION TYPE=EXPLICIT` makes an undeclared name an error.

Not supported: `MAT` statements, virtual arrays, indexed RMS beyond what the application uses, RSTS/E BASIC-PLUS and VAX BASIC dialects.

## 5. Calling conventions to know

- A call pushes the arguments last-first and `CAL$ ,n` carries the argument count; an external call receives R5 pointing at the argument vector with
  the count in the low byte of the first word.
- A string descriptor is two words: the address of the first byte and the length in bytes.  Binary data, including NUL, is preserved.  External code must
  not resize a BP2 string.
- External names are at most six characters of the RAD50 set.

## 6. Checking

`tests/test_bp2c.py` compares the output with DEC's `/MACRO` output when the gold files are present (they are not distributed; those tests skip) and
runs unit and probe tests that need nothing from DEC.  The behaviour of host-built tasks is checked on the target with `rsxtest`.

## References

- BASIC-PLUS-2 (BP2) Reference Manual and the BP2 Object Time System documentation for RSX-11M-PLUS.
- RSX-11M-PLUS Task Builder Manual (overlay description, `RESSUP`), Utilities Manual, and the MACRO-11 Language Reference Manual.
- [bp2c-design.md](bp2c-design.md), [cross-tools.md](cross-tools.md), [mkegen.md](mkegen.md).
