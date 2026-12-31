# lbr11 user guide

`lbr11` (`lbr11/src/lbr.py`, installed as `lbr`) is the host-side RSX-11M librarian.  It reads and writes the object libraries (`.OLB`), macro
libraries (`.MLB`, `.SML`) and universal libraries of the RSX-11M-PLUS LBR, so that a cross build does not need the target's `LBR`.  It does not
link and does not change a library in place.  The manual page is [lbr11.1](lbr11.1) (`man ./doc/lbr11.1`), with a switch-by-switch mapping to the
target's `LBR`; the format and the evidence behind it are in [lbr11-design.md](lbr11-design.md).

<!-- toc -->

- [1. Commands](#1-commands)
- [2. Macro libraries](#2-macro-libraries)
- [3. Object libraries](#3-object-libraries)
- [4. Universal libraries](#4-universal-libraries)
- [5. Exit status and checking](#5-exit-status-and-checking)
- [6. Moving a library to the target](#6-moving-a-library-to-the-target)
- [7. Limits](#7-limits)
- [References](#references)

<!-- /toc -->

## 1. Commands

    lbr.py list       LIBRARY...                     one line per module (and per entry point for an object library)
    lbr.py extract    [-o DIR] LIBRARY [NAME...]     write module source (macro) or the object module out
    lbr.py check      LIBRARY...                     decode every module and validate the container
    lbr.py create     LIBRARY [-m NAME=FILE]... [-P] [SOURCE...]    build a macro library from source files
    lbr.py create-olb LIBRARY OBJECT...              build an object library from MACRO-11 objects
    lbr.py create-uni [--ext EXT] LIBRARY NAME=FILE[:EXT]...         build a universal library of host files

Run it isolated, because it reads files it did not write: `python3 -I lbr11/src/lbr.py ...` (the installed wrapper does).

    lbr list     $RSX_SYSTEM/mlb/RSXMAC.MLB
    lbr extract  -o /tmp/out $RSX_SYSTEM/mlb/RSXMAC.MLB DIRDF$
    lbr create   MYLIB.MLB mymac.mac othermac.mac
    lbr create-olb MYLIB.OLB a.obj b.obj
    lbr check    MYLIB.MLB MYLIB.OLB

## 2. Macro libraries

`create` names a module after the base name of its file unless `-m NAME=FILE` says otherwise.  Names are MACRO-11 module names: up to six characters
from the RAD50 alphabet, case-insensitive.  `extract` writes `NAME.MAC` with CR LF line ends, as the target stores them.  `macro11 -m LIB` and
`macro11 -s LIB` read the result; `macro11 -x -m LIB` expands a library to files the same way `extract` does.

## 3. Object libraries

`create-olb` sorts the modules by name; duplicate module names and duplicate global entry points are errors (a silent last-one-wins would lose a
symbol).  The entry point table is filled from each module's global definitions.  `link11` searches the library for the undefined globals of a task
exactly as the native task builder does (`/LB`).

## 4. Universal libraries

`create-uni` stores whole host files as modules; `mkpkg` uses it to build the packages that are installed on the target.  The library is
reproducible: with `SOURCE_DATE_EPOCH` set, every date is that instant in UTC.

## 5. Exit status and checking

The exit status is 0 when the command succeeded.  `check` validates the container as well as the modules: slot accounting, table bounds and overlap,
module bounds and overlap, and the correspondence of entry points and modules.  A library is written to a temporary file and renamed, so a failed
`create` leaves the previous library intact.

## 6. Moving a library to the target

RSX FTP moves a binary file correctly only in block mode (`TYPE I` and `BLOCK`); in stream mode the file arrives mangled and native LBR rejects it
with `Bad library header`.  The same applies to the other host-built binaries (objects, task images).  See the design document, appendix A.

## 7. Limits

- It does not insert, replace, delete or compress modules in place; build a new library instead.
- `create` does not check for duplicate module names: two sources whose names agree in their first six RAD50 characters build a library that
  `list` and `check` then refuse; `create-olb` does check.
- Tests: `python3 -I -m unittest discover -s lbr11/test -t lbr11/test -v`.  Nothing here is certified against every native LBR operation yet:
  native `/LI` and `/EX` on a host-built object library are verified; native linking against one is covered by the `link11` tests with
  libraries built by DEC's LBR.

## References

- RSX-11M-PLUS Utilities Manual, chapter 10, Librarian Utility Program (LBR): library, entry point table, module name table and module header formats.
- The MACRO-11 source `src/mlb.c` and `src/rad50.c`: the other implementation of the macro library format (see [macro11-design.md](macro11-design.md)).
- [j-hoppe/MACRO11](https://github.com/j-hoppe/MACRO11) and [shattered/macro11](https://github.com/shattered/macro11): the assembler projects the macro library reader and the first `lbr.py` come from.
