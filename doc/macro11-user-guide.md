# macro11 user guide

`macro11` is a cross assembler for the DEC MACRO-11 language.  It reads MACRO-11 source on the host and writes the same object modules (`.OBJ`)
and listings (`.LST`) that the target's MACRO produces, so that `link11` (or the target's TKB) can link them.  `dumpobj` prints an object
module.  The manual page is [macro11.1](macro11.1) (`man ./doc/macro11.1`); this guide says how the assembler is used in a build.

<!-- toc -->

- [1. Building](#1-building)
- [2. Assembling a file](#2-assembling-a-file)
- [3. Macro libraries](#3-macro-libraries)
- [4. What a build usually does](#4-what-a-build-usually-does)
- [5. dumpobj](#5-dumpobj)
- [6. Differences from the target's MACRO](#6-differences-from-the-targets-macro)

<!-- /toc -->

macro11 is a fork of Richard Krehbiel's 2001 MACRO-11 as maintained by Joerg Hoppe (2009-2016) and merged with github.com/shattered/macro11.  Its
licence is in `macro11/LICENSE`.

## 1. Building

    make -C macro11/src macro11 dumpobj
    make -C macro11/src tests

`./make-world.sh` builds both with the other tools and puts them in `bin/<system>/`.

## 2. Assembling a file

    macro11 -o hello.obj -l hello.lst -s RSXMAC.MLB hello.mac

- `-o FILE` names the object module, `-l [FILE]` the listing (`-l -` is standard output).  Several input files are assembled into one object.
- The exit status is non-zero whenever `***ERROR` was printed, a library could not be read, or an option is missing its value; a build can rely on it.
- `-ysl N` raises the symbol length from 6 to at most 64 characters, `-yus` allows `_` in symbols.  The object module still names global and
  program-section symbols in RAD50, so a global or psect name that RAD50 cannot hold exactly is an error.
- `-e OPTION` and `-d OPTION` enable and disable `AMA`, `GBL`, `ME`, `BEX`, `MD` and `LISTHEX` (listing in hexadecimal) as `.ENABL` and `.DSABL` do.
  They set the state at the start of each file; the source can still change it.

## 3. Macro libraries

`.MCALL` finds macros in this order: libraries given with `-m` (RT-11 `.SML` and RSX `.MLB`; repeatable), then the system libraries given with `-s`,
then the directory of `-p DIR` (`MCALL` in the environment).  The system libraries are searched after every `-m` library (Language Reference 7.8).

    macro11 -s $RSX_SYSTEM/mlb/RSXMAC.MLB -m app.mlb -o app.obj app.mac

- `MACRO11_SYSLIB` holds a default list of system libraries (path-separator list); any `-s` replaces it.
- `MACRO11_INCLUDE` holds a default list of `.INCLUDE` directories; `-I LIST` replaces it.  An `.INCLUDE` is searched in the directory of the
  including file, then in the `-I` list, then the current directory.  The name is matched without regard to case.
- A logical device in an `.INCLUDE` (`.INCLUDE /CRYPTO$LIB:FILE/`) is read from the environment variable of that name, as the cross builds
  set them.  An unknown device is an error.
- `macro11 -x -m LIB` expands a library into one `.MAC` file per module in the current directory (no assembly).  The library tool for creating
  and listing libraries is [lbr11](lbr11-user-guide.md).

The system macro libraries (`RSXMAC.MLB` and the others) are the target's own files; they are not distributed with these tools (see
[system-libs.md](system-libs.md) for how a build finds them).

## 4. What a build usually does

`mkcross` (see [cross-tools.md](cross-tools.md)) writes the macro11 command lines from a build model: the system macro library `-s`, the project
libraries `-m`, `-I` for the include directories and logical devices in the environment.  A hand-written build only needs the command in section 2.

## 5. dumpobj

    dumpobj file.obj

prints the records of an object module: the GSD items (module name, program sections, global symbols), the text blocks with their load
addresses, the relocation entries (including complex relocation) and the end-of-module record.  It is the quickest check that two assemblers
produced the same module.

## 6. Differences from the target's MACRO

The object module and the listing follow MACRO V05.05; the listings of 16 real sources were compared with the target's.  Known differences are
tracked in the tests (section 3 of [macro11-design.md](macro11-design.md)); the ones that matter for a build:

- `JMP Rn` is reported as an error (and the status is non-zero) but still encoded.
