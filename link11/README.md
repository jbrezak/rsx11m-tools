# pclink11
[![License: LGPL v3](https://img.shields.io/badge/License-LGPL%20v3-blue.svg)](https://www.gnu.org/licenses/lgpl-3.0)
[![Build status](https://ci.appveyor.com/api/projects/status/3lt4c9rxx2bv0g0g?svg=true)](https://ci.appveyor.com/project/nzeemin/pclink11)
[![Build Status](https://travis-ci.org/nzeemin/pclink11.svg?branch=master)](https://travis-ci.org/nzeemin/pclink11)
[![CodeFactor](https://www.codefactor.io/repository/github/nzeemin/pclink11/badge)](https://www.codefactor.io/repository/github/nzeemin/pclink11)

> **link11** is a fork of [andpp/pclink11](https://github.com/andpp/pclink11) (itself from [nzeemin/pclink11](https://github.com/nzeemin/pclink11)).  It keeps the
> RT-11 linker and is a host-native RSX-11M-PLUS task builder: native libraries, symbol files, TKB command files, I/D space, resident and
> supervisor-mode libraries and overlays.  Documents: [user guide](../doc/link11-user-guide.md), [design](../doc/link11-design.md), manual page
> [link11.1](../doc/link11.1).  What follows is the README of the original RT-11 linker, kept for its test strategy.

Attempt to port PDP-11 LINKer to PC C/C++ — learning how the linker works, the hard way.

The code (partially) ported from MACRO-11 sources to C/C++.
Port source: RT-11 LINK V05.45.

## Status of the RT-11 mode

Currently the PCLINK11 links most of test OBJ files properly, but we have some troubles linking tests with libraries.

## Usage
The source code is able to compile under Windows (VS2013), and also under Linux/MacOS (gcc/clang, use CMake).

Command line, Unix style (details and the LINK switch translation table: [doc/link11-user-guide.md](../doc/link11-user-guide.md)):

`pclink11 [options] [--] input-file...`

Options:
- `-o FILE`, `--output=FILE` — Name of the memory image file (was `/EXECUTE:filespec`)
- `-x`, `--no-bitmap` — Do not emit bit map
- `-w`, `--wide` — Produces a load map that is 132-columns wide
- `-a`, `--alphabetize` — Lists global symbols on the link map in alphabetical order
- `-s`, `--symbol-table` — Generates a symbol table file (.STB file)
- `-m`, `--map` — Generates map file
- `-t ADDR`, `--transfer=ADDR`, `--stack=ADDR`, `-b ADDR`/`--bottom=ADDR`, `--high=ADDR` — transfer, stack, bottom and top addresses (octal)
- `--bin` — Generates `.bin` memory image (load address, byte count, data) instead of `.SAV`
- `--lda` — Generates absolute loader (paper tape) `.LDA` file instead of `.SAV`: one block per run of loaded bytes, then the transfer address block (odd if `.END` gives no start address)
- `--version` — Show the program version information
- `-v`, `--verbose` — Trace the input blocks, symbols and relocations, and print the banner, the `PASS` lines and the section summary (off by default: only diagnostics and the final status line are printed)
- `--help` — Show quick help on the command line options

Examples:
- `pclink11 HELLO.OBJ` — link the object file, will produce `HELLO.SAV` executable
- `pclink11 -ms -o LD.SYS LD.OBJ SYSLIB.OBJ -x` — link object file with system library, produce map file and symbol file, save output as `LD.SYS`, do not put bitmap in the first block
- `pclink11 TEST1.OBJ TEST2.OBJ -mwa` — link two object files, generate map file with wide format, alphabetize list of symbols

## Unit Tests
Folder `unittests` contains GoogleTest unit tests (needs GoogleTest 1.17+ and CMake):
- `test_options` — command line option parsing, including error cases;
- `test_lda` — end-to-end checks of `/LDA` output for the `.obj` fixtures in `unittests/data`
  (format, checksums, block layout, transfer address, and loaded bytes equal to the `.SAV` image).

```
cmake -S . -B build        # add -DCMAKE_PREFIX_PATH=/opt/local for MacPorts GTest; -DPCLINK11_TESTS=OFF to skip tests
cmake --build build
ctest --test-dir build --output-on-failure
```

The fixtures' MACRO-11 sources are in `unittests/data/*.mac`; `unittests/data/regen.sh` rebuilds
 the `. obj` files with `macro11`.

## Testing Strategy
Folder `tests` contains several dozens sub-folders with .OBJ files.

First, we use [RT-11 simulator](http://emulator.pdp-11.org.ru/RT-11/distr/) written by Dmitry Patronov to produce "etalon"/"original" output files, they renamed with `-11` suffix — see `!runtest11.cmd` command file.
Then, we run the `pclink11` with to produce "our" output files, they renamed with `-my` suffix — see `!runtestmy.cmd` command file and `testrunner` utility.
And finally, we compare "original" files with "our" files, line-to-line or byte-to-byte, using `testanalyzer` utility.

"Our" MAP files differs in the first line (program name, date/time, no page number), and there's no paging, so no page header lines.
SAV/SYS/REL and STB files are binary, compared byte-to-byte, should be no differences.
Log files are absolutely different, we're not comparing them, but in "our" log files we're looking for "SUCCESS"/"ERROR" and so on.

## TODO

First priority:
- Fix bugs for the failing test cases
 
Second priority:
- Need more tests, currently we have 115 test cases
- Reduce amount of logging, add option for verbosity level
- Process other command-line options, including file-specific ones

Not implemented in the RT-11 mode (the RSX-11M-PLUS mode has overlays and separated instruction and data spaces, see the user guide):
- Link for foreground execution with /R or /FOREGROUND option, produce .REL file

## Links
- [DEC-11-ZLDA-D PDP-11 LINK-11 Linker and LIBR-11 Librarian May71](https://archive.org/details/bitsavers_decpdp11do11LINK11LinkerandLIBR11LibrarianMay71_1259623)
- [macro-11 - cross-assembler by Richard Krehbiel](https://github.com/simh/simtools/tree/master/crossassemblers/macro11)
