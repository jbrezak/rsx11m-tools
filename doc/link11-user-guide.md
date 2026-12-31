# link11 user guide

`link11` links MACRO-11 object modules into a program.  It has two modes:

- **RSX-11M-PLUS task builder** (`--target=rsx11m`, the mode the cross builds use): reads native `.OLB` libraries and `.STB` symbol files, TKB
  command files (`--tkb`) and overlay descriptions (`--odl`), and writes the task image (`.TSK`), the memory map, the symbol file and the cross
  reference.  I/D-space tasks, resident and supervisor-mode libraries, commons and overlays are supported.
- **RT-11 LINK** (the default of the code it was forked from): `.SAV`, `.REL`, `.BIN`, `.LDA` outputs.

<!-- toc -->

- [1. Building and testing](#1-building-and-testing)
- [2. A first link](#2-a-first-link)
- [3. Command line, switches and command files](#3-command-line-switches-and-command-files)
  - [LINK (RT-11) switch translation](#link-rt-11-switch-translation)
  - [TKB (RSX-11M-PLUS) switches](#tkb-rsx-11m-plus-switches)
  - [RSX file specifications](#rsx-file-specifications)
  - [Supervisor-mode libraries and the cross reference](#supervisor-mode-libraries-and-the-cross-reference)
  - [Native TKB switches link11 does not have](#native-tkb-switches-link11-does-not-have)
  - [TKB command files (--tkb) and overlay descriptions (--odl)](#tkb-command-files---tkb-and-overlay-descriptions---odl)
- [4. Diagnostics: TKB error messages](#4-diagnostics-tkb-error-messages)
- [5. Known differences from the native task builder](#5-known-differences-from-the-native-task-builder)
  - [The crypto tasks against their natives (2026-12-22)](#the-crypto-tasks-against-their-natives-2026-12-22)
  - [Resident libraries with overlays (done)](#resident-libraries-with-overlays-done)
- [References](#references)

<!-- /toc -->

The manual page is [link11.1](link11.1) (`man ./doc/link11.1`); the design is in [link11-design.md](link11-design.md).  Normally you do not run
link11 by hand: `mkcross` writes the command lines from the `tkb` block of a build model (see [cross-tools.md](cross-tools.md)).

## 1. Building and testing

    cmake -S link11 -B build/link11 -DPCLINK11_TESTS=ON
    cmake --build build/link11
    ctest --test-dir build/link11 --output-on-failure

The unit tests need GoogleTest 1.17 or later.  `./make-world.sh` builds link11 with the other tools (`bin/<system>/link11`).  Some tests read
copies of the target's own files; they are restored by hash from the system libraries when present and skipped otherwise.

## 2. A first link

    macro11 -s RSXMAC.MLB -o hello.obj hello.mac
    link11 --target=rsx11m --map -o HELLO.TSK hello.obj

With a command file from the target:

    link11 --tkb HELLO.TKB

The task builder finds the libraries named `LB:` and other logical names in the environment (`LB=/path/to/olb`), as the cross builds set them.
`SOURCE_DATE_EPOCH` fixes the link date in the task label and the map, so two links of the same input are byte-identical; `LINK11_REV` and
`LINK11_COMMIT` (build time) name the revision in the map header.

## 3. Command line, switches and command files

Unix style: `link11 [options] [--] input-file...` (the manual page is [link11.1](link11.1): `man ./doc/link11.1`)

Options may be written `-oFILE`, `-o FILE`, `--output=FILE` or `--output FILE`. Short flags can be
bundled (`-mswx`). `--` ends the options. A leading `/` is **not** an option prefix any more, so
paths like `/tmp/x.obj` are file names. Numeric values are octal (as in RT-11); use `0x` for hex or a
trailing `.` for decimal.

### LINK (RT-11) switch translation

| LINK switch | Unix style | Status |
|---|---|---|
| `/EXECUTE:file` | `-o FILE`, `--output=FILE` | done |
| `/MAP` | `-m`, `--map` | done |
| `/SYMBOLTABLE`, `/STB` | `-s`, `--symbol-table` | done |
| `/NOBITMAP`, `/X` | `-x`, `--no-bitmap` | done |
| `/WIDE`, `/W` | `-w`, `--wide` | done |
| `/ALPHABETIZE`, `/A` | `-a`, `--alphabetize` | done |
| `/FOREGROUND`, `/R[:n]` | `-r`, `--foreground` | flag only, stack size TODO |
| `/T:addr` | `-t ADDR`, `--transfer=ADDR` | done |
| `/M:addr` | `--stack=ADDR` | done |
| `/B:addr` | `-b ADDR`, `--bottom=ADDR` | done |
| `/H:addr` | `--high=ADDR` | done |
| (none) | `--allow-undefined` | new: see below |
| (none) | `-v`, `--verbose` | new: trace the input blocks, GSD items, relocations and library modules, and show the banner, the `PASS` lines and the section and symbol summary (off by default: a link prints only its diagnostics, the undefined-symbol list and the final `SUCCESS` or `ERROR` line) |
| (none; TKB `/DA`) | `--da` | RSX target: task with the debugging aid. TKB takes `LB:[1,1]ODT.OBJ` (`ODTID.OBJ` for `--id`) unless an input is named `ODT*`; that module's transfer address becomes the task start. With no ODT module the linker warns and starts the task at the program transfer address |
| (none; TKB `/ID`) | `--id` | RSX target: separate instruction and data space; the output is the I image then the D image |
| `file.STB/SS` | `--ss FILE.STB` | Symbol file searched like a library: only the symbols that are still undefined are taken, as absolute values. A `.STB` named as an ordinary input gives all of its symbols |
| `TASK=name` | `--task NAME` | RSX target: task name, default the output file name |
| `UNITS=n` | `--units N` | RSX target: number of LUNs, default 6 |
| `/PR[:n]`, `/AC[:n]` | `--pr`, `--ac`, `--apr N` | RSX target: privileged; ancillary control processor; the first APR (0, 4 or 5, default 5): the image is based at n*020000 |
| `/-CP`, `/-SE`, `/PI`, `/PM`, `/-HD` | `--no-checkpoint`, `--no-send`, `--pic`, `--pm`, `--no-header` | RSX target: label flag bits; `--no-header` writes no task header (drivers, libraries) |
| `/-IP` | `--no-io-page` | RSX target: leaves the I/O page APR (0200) out of the APR map and sets TS$IOP (020) in the label flags |
| `/-FP`, `/SL`, `/CM` | `--no-fp`, `--slave`, `--compat` | RSX target: no floating point save area (H.FPSA zero); TS$SLV; TS$CMP |
| `ODTV=sym:n`, `TSKV=sym:n`, `UIC=[g,m]` | `--odtv`, `--tskv`, `--uic` | RSX target: SST vectors (symbol and size in words, 1-31) go in H.ODVA/H.ODVL and H.TKVA/H.TKVL; the task UIC (octal) goes in H.CUIC and H.DUIC |
| `PRI=`, `EXTTSK=`, `PAR=name[:base:size]` | `--priority N`, `--extsk N`, `--par ...` | RSX target: priority and extension (decimal); partition, base and size (octal) give a driver its address and size |
| (none) | `--target=rt11\|rsx11m` | new: allocation rules, default `rt11`; `rsx11m` rounds every PSECT contribution to a word (as TKB does) and will carry the other TKB rules |
| `/BIN` | `--bin` | done (extension) |
| `/LDA` | `--lda` | done (extension) |
| `/U /E /Y /K /P /Z /V /I /F /S /D /N /G /Q /J` | not translated yet | TODO |

**Undefined globals.** LINK printed them and still exited with success. Here an unresolved strong global is an
error: the image, map and symbol table are still written for diagnosis, but the message is
`ERROR: undefined globals`, there is no `SUCCESS` line, and the exit status is 2. `--allow-undefined` restores the old
behaviour (exit 0, `SUCCESS (with undefined globals)`). Weak references are not affected.

Migration example:

    link11 /MAP /SYMBOLTABLE /EXECUTE:LD.SYS LD.OBJ SYSLIB.OBJ /X
    link11 -ms -o LD.SYS LD.OBJ SYSLIB.OBJ -x

### TKB (RSX-11M-PLUS) switches

A TKB command line (`tsk,map,stb=obj1,obj2/switches`) is read from a command file with `--tkb FILE` (see "TKB command files" below); the
LINK-flavoured options above name the same things: task image `-o`, map `--map[=FILE]`, symbol file `--symbol-table[=FILE]`, input files as
positional arguments.  The TKB switches and options that have a counterpart are listed under "RSX file specifications" and the sections after it.

### RSX file specifications

An input file written as `DEV:[g,m]NAME.EXT;VER/SWITCH` is resolved the way the cross-build (mkcross.py) does: the device is a logical name looked up as an
environment variable of that name (`LB`, `SY`, `CRYPTO$LIB`; upper or lower case; a list separated by `:` is searched in order), a numeric UIC is a subdirectory
(`[1,1]` is `001001`, `[5,54]` is `005054`), then the current directory. Both cases of the name and of the extension are tried. Without an extension the
default is `.OBJ`; `/LB` gives `.OLB`, `/SS` gives `.STB` (and makes the symbol file selective). Other switches are kept and ignored for now.

### Supervisor-mode libraries and the cross reference

| Option | TKB | Meaning |
|---|---|---|
| `--ressup FILE[/-SV][:APR]` | `RESSUP=` | A user-owned supervisor-mode library. FILE.TSK gives the library request entry in the label, FILE.STB the symbols. Each library entry the task refers to gets a 4-word vector in `$$SLVC` (`MOV #completion,-(SP)`, `CSM #entry`); with `/-SV` the references are direct. `:APR` is the first APR the library is mapped at; without it the libraries are placed from APR 7 down. |
| `--suplib FILE[/-SV][:APR]` | `SUPLIB=` | The same for a system-owned library. |
| `--cross-reference` | `/CR` | Appends the global cross reference (CREF 05.00 layout) to the map and implies `--map`. |

The library's symbols are not listed in the map, as in the native maps.

### Native TKB switches link11 does not have

These exist only because of how the native Task Builder is implemented. They have no equivalent here, and a converter that turns
`rsx11m.build.json` (or a `.TKB` command file) into a link11 command line should drop them rather than pass them on:

| Native | Why it is dropped |
|---|---|
| `/SB` | TKB slow mode: the slow and the default Task Builder are in one task image. It changes how TKB runs, not the task image. (smbacp is built with it.) |

If a native switch is ever added for compatibility, it is accepted as a no-op unless it changes the task image or the map.
Check the native TKB source and a built sample before assuming that it does not.

### TKB command files (`--tkb`) and overlay descriptions (`--odl`)

`link11 --tkb FILE` reads a TKB indirect command file (`.TKB` and `.CMD` are the same; the oracle uses `.CMD`, the
rsx11m.build.json projects `.TKB`) and turns it into the options below; any further command line options are applied after it. There is no
`@FILE` syntax. The first line is `TSK[/sw],MAP[/sw],STB=input[/sw],...` (a line ending in `,` continues), then a `/` line, the
options (`!` separates several on a line, `;` starts a comment) and `//`. An input with `/MP` is the overlay description, `--odl FILE`
(`src/odl.cpp` reads `.ROOT`, `.FCTR`, `.NAME`, `.PSECT`, `@file`, and the operators `- , ( ) * !`). Indirect ODL files are
resolved through the same RSX logical names as link inputs. The linker builds disk overlay trees and pulls their run-time modules
from the system library. See [OVERLAYS.md](link11-design.md) for supported allocation rules.

| TKB | link11 |
|---|---|
| `TSK/-MM/-HD,MAP/-SP,STB=` | `--output`, `--map`, `--symbol-table`, `--no-mm`, `--no-header` |
| `/PR:n`, `/AC:n`, `/ID`, `/DA`, `/-CP`, `/-SE`, `/PM`, `/PI`, `/MU`, `/LI` | `--pr`, `--ac` (`--apr=n`), `--id`, `--da`, `--no-checkpoint`, `--no-send`, `--pm`, `--pic`, `--mu`, `--library` |
| `/LB:mod:mod` on an input | the named modules are extracted unconditionally (no symbol search) |
| `TASK=`, `UNITS=`, `STACK=`, `WNDWS=`, `EXTTSK=`, `PRI=`, `IDENT=`, `PAR=`, `UIC=` | `--task`, `--units`, `--stack-size`, `--wndws`, `--extsk`, `--priority`, `--ident`, `--par`, `--uic` |
| `ODTV=`, `TSKV=`, `ASG=`, `GBLDEF=`, `GBLXCL=`, `CMPRT=`, `RESSUP=`, `SUPLIB=`, `VSECT=` | `--odtv`, `--tskv`, `--asg`, `--gbldef`, `--gblxcl`, `--cmprt`, `--ressup`, `--suplib`, `--vsect` |

Use `/CO` to build a headerless resident common image. `COMMON=` and `RESCOM=` create common-region requests,
named from the common file, in the caller's task label. `LIBR=` and `RESLIB=` create library requests.

Not implemented yet (an error): `GBLREF`, `GBLPAT`, `ABSPAT`, `EXTSCT`, `ROPAR`,
`ACTFIL`, `MAXBUF`, `FMTBUF`, `ABORT`, `/EA`, and a command file with more than one task.

`VSECT=psect:base:window[:phys]` (octal; the first name is a PSECT): the section sits at `base` with the size of the window, takes no space
in the task image, sets its window APRs in the APR bitmap, and `phys` (64-byte units, rounded up to 256 words) adds a mapped array area in
front of the image: label word `L$BOFF` (octal 022) and the map lines `Mapped  array  area:` and `Total  task  size  :`. Supervisor
libraries get their APRs from the top: `RESSUP` ones first, then `SUPLIB` ones; an explicit `:apr` is kept; the label lists them in
command order. With `/MA` the map lists all the symbols of each supervisor library.

A task with `/-HD` (a device driver) has no header: the image starts at the base of `PAR=name:base:size`, the map has no stack and
transfer address lines, and the size in the label is the PAR size while the image is only what the sections fill. The `.STB` of an
RSX task is the formatted binary GSD-only module TKB writes (15 items a record, ENDGSD, ENDMOD): the task's symbols and the
system-library symbols it refers to, as absolute values. Only the order of the relocatable symbols is not reproduced.

## 4. Diagnostics: TKB error messages

The messages are those of the task builder (ERMSG.MAC, the manual's appendix "ERROR MESSAGES"). They are printed as
`TKB -- *DIAG*-text` (the link goes on, the status is ERROR) or `TKB -- *FATAL*-text` (the link stops, the status is SEVERE; an option
error in a command file is fatal, at a terminal it is a diagnostic). Table and severities: `src/tkberror.cpp`.

| E | Message | link11 |
|---|---|---|
| 0 | ILLEGAL GET COMMAND LINE ERROR CODE | not applicable (no GET COMMAND LINE call) |
| 1 | COMMAND SYNTAX ERROR / %s | emitted (a task line without `=`, a task number the command file lacks) |
| 2 | REQUIRED INPUT FILE MISSING | emitted |
| 3 | ILLEGAL SWITCH / %s | emitted (a task or map switch of the command file that link11 does not have) |
| 4 | NO DYNAMIC STORAGE AVAILABLE | not applicable (host files, no work file or dynamic regions) |
| 5 | ILLEGAL ERROR-SEVERITY CODE %o %o %o | not applicable (host files, no work file or dynamic regions) |
| 6 | COMMAND I/O ERROR | not applicable (host files, no work file or dynamic regions) |
| 7 | INDIRECT FILE OPEN FAILURE / %s | emitted (the `--tkb` command file cannot be opened) |
| 8 | INDIRECT COMMAND SYNTAX ERROR / %s | not yet (no `@file` indirect command files; an `@` line is E29) |
| 9 | INDIRECT FILE DEPTH EXCEEDED / %s | not applicable (host files, no work file or dynamic regions) |
| 10 | I/O ERROR ON INPUT FILE %s | not applicable (host files, no work file or dynamic regions) |
| 11 | OPEN FAILURE ON FILE %s | emitted (the task image, map and symbol file cannot be created) |
| 12 | SEARCH STACK OVERFLOW ON SEGMENT %s | not applicable (host files, no work file or dynamic regions) |
| 13 | PASS CONTROL STACK OVERFLOW AT SEGMENT %s | not applicable (host files, no work file or dynamic regions) |
| 14 | FILE %s HAS ILLEGAL FORMAT | emitted (damaged object, symbol file or resident overlay records) |
| 15 | MODULE %s AMBIGUOUSLY DEFINES P-SECTION %s | not yet (overlay co-tree P-section merge, PRCLM 40$; a plain attribute clash is E16) |
| 16 | MODULE %s MULTIPLY DEFINES P-SECTION %s | emitted |
| 17 | MODULE %s MULTIPLY DEFINES XFR ADDR IN SEG %s | emitted (a second real transfer address; the first is kept) |
| 18 | MODULE %s ILLEGALLY DEFINES XFR ADDR %s %o | emitted (odd address, section not found, address in an overlay segment; the dummy address 1 is legal) |
| 19 | P-SECTION %s HAS OVERFLOWED | not yet (P-section length overflow past 64 KB; a section that large is E26 at the text record) |
| 20 | MODULE %s AMBIGUOUSLY DEFINES SYMBOL %s | emitted |
| 21 | MODULE %s MULTIPLY DEFINES SYMBOL %s | emitted |
| 22 | INSUFFICIENT APRS AVAILABLE TO MAP READ-ONLY ROOT | not yet (needs the APR assignment of the read-only root) |
| 23 | SEGMENT %s HAS ADDRESS OVERFLOW: ALLOCATION DELETED | not yet (segment address overflow; the overlay builder stops at E34) |
| 24 | ALLOCATION FAILURE ON FILE %s | not applicable (host files, no work file or dynamic regions) |
| 25 | I/O ERROR ON OUTPUT FILE %s | emitted (a write to the task image fails) |
| 26 | LOAD ADDR OUT OF RANGE IN MODULE %s | emitted |
| 27 | TRUNCATION ERROR IN MODULE %s | emitted |
| 28 | %d UNDEFINED SYMBOLS SEGMENT %s | emitted |
| 29 | INVALID KEYWORD IDENTIFIER / %s | emitted |
| 30 | OPTION SYNTAX ERROR / %s | emitted |
| 31 | TOO MANY PARAMETERS / %s | emitted |
| 32 | ILLEGAL MULTIPLE PARAMETER SETS / %s | emitted |
| 33 | INSUFFICIENT PARAMETERS / %s | emitted |
| 34 | TASK HAS ILLEGAL MEMORY LIMITS | emitted |
| 35 | OVERLAY DIRECTIVE HAS NO OPERANDS / %s | emitted by `odl.cpp` (ODL reader) |
| 36 | ILLEGAL OVERLAY DIRECTIVE / %s | emitted by `odl.cpp` (ODL reader) |
| 37 | OVERLAY DIRECTIVE SYNTAX ERROR / %s | emitted by `odl.cpp` (ODL reader) |
| 38 | ROOT SEGMENT IS MULTIPLY DEFINED / %s | emitted by `odl.cpp` (ODL reader) |
| 39 | LABEL OR NAME IS MULTIPLY DEFINED / %s | emitted by `odl.cpp` (ODL reader) |
| 40 | NO ROOT SEGMENT SPECIFIED | emitted by `odl.cpp` (ODL reader) |
| 41 | BLANK P-SECTION NAME IS ILLEGAL / %s | emitted by `odl.cpp` (ODL reader) |
| 42 | ILLEGAL P-SECTION/SEGMENT ATTRIBUTE / %s | emitted by `odl.cpp` (ODL reader) |
| 43 | ILLEGAL OVERLAY DESCRIPTION OPERATOR / %s | emitted by `odl.cpp` (ODL reader) |
| 44 | TOO MANY NESTED .ROOT/.FCTR DIRECTIVES / %s | emitted by `odl.cpp` (ODL reader) |
| 45 | TOO MANY PARENTHESES LEVELS / %s | emitted by `odl.cpp` (ODL reader) |
| 46 | UNBALANCED PARENTHESES / %s | emitted by `odl.cpp` (ODL reader) |
| 47 | ILLEGAL BASE OR TOP ADDRESS OFFSET %d | with the ODL work |
| 48 | ILLEGAL LOGICAL UNIT NUMBER / %s | emitted |
| 49 | ILLEGAL NUMBER OF LOGICAL UNITS / %s | emitted |
| 51 | ILLEGAL BASE OR TOP BOUNDRY VALUE / %s | not yet (the option that takes a base or top boundary is not implemented) |
| 52 | ILLEGAL POOL USAGE NUMBER SPECIFIED / %s | not yet (`POOL=` is not an option of link11, it gives E29) |
| 53 | ILLEGAL DEFAULT PRIORITY SPECIFIED / %s | emitted |
| 54 | ILLEGAL ODT OR TASK VECTOR SIZE | emitted |
| 55 | ILLEGAL FILENAME / %s | not yet (a bad file name is reported as E57 lookup failure) |
| 56 | ILLEGAL DEVICE/VOLUME / %s | not yet (a bad device is reported as E57 lookup failure) |
| 57 | LOOKUP FAILURE ON FILE %s | emitted |
| 58 | ILLEGAL DIRECTORY / %s | not yet (a bad directory is reported as E57 lookup failure) |
| 59 | INCOMPATABLE REFERENCE TO LIBRARY P-SECTION %s | not yet (resident library P-section attribute check, PRCLM) |
| 60 | ILLEGAL REFERENCE TO LIBRARY P-SECTION %s | not yet (resident library P-section referenced without `/RL`, PRCLM) |
| 61 | RESIDENT LIBRARY MEMORY ALLOCATION CONFLICT / %s | not yet (resident library address conflict; the APR scan in `tsk.cpp` stops with a plain message) |
| 62 | LOOKUP FAILURE RESIDENT LIBRARY FILE / %s | emitted |
| 64 | ILLEGAL PARTITION/COMMON BLOCK SPECIFIED / %s | not yet (`PAR=` is taken as given, link11 has no partition table) |
| 65 | NO MEMORY AVAILABLE FOR LIBRARY %s | not yet (libraries are placed from their STB, there is no memory pool) |
| 66 | PIC LIBRARIES MAY NOT REFERENCE OTHER LIBRARIES / %s | not yet (PIC library referencing another library) |
| 67 | ILLEGAL APR RESERVATION / %s | not yet (`APR=` is taken as given) |
| 68 | I/O ERROR LIBRARY IMAGE FILE / %s | not applicable (library image files are host files) |
| 70 | REQUIRED PARTITION NOT SPECIFIED | not yet (a task without `PAR=` takes the default partition; the oracle error is for a foreign system) |
| 71 | INVALID APR RESERVATION / %s | not yet (`APR=` is taken as given) |
| 72 | COMPLEX RELOCATION ERROR-DIVIDE BY ZERO MODULE %s | emitted |
| 73 | WORK FILE I/O ERROR | not applicable (host files, no work file or dynamic regions) |
| 74 | LOOKUP FAILURE ON SYSTEM LIBRARY FILE | not yet (a missing SYSLIB gives E57) |
| 75 | UNABLE TO OPEN WORK FILE | not applicable (host files, no work file or dynamic regions) |
| 76 | NO VIRTUAL MEMORY STORAGE AVAILABLE | not applicable (host files, no work file or dynamic regions) |
| 77 | MODULE %s NOT IN LIBRARY | emitted |
| 78 | INCORRECT LIBRARY MODULE SPECIFICATION / %s | not yet (library module names are not validated in the command) |
| 79 | LIBRARY FILE %s HAS INCORRECT FORMAT | emitted (a library module cannot be read, an old library format) |
| 80 | RESIDENT LIBRARY HAS INCORRECT ADDRESS ALIGNMENT / %s | not yet (resident library base alignment) |
| 81 | PARTITION %s HAS ILLEGAL MEMORY LIMITS | not yet (`PAR=` limits are not checked against a partition) |
| 82 | INVALID PARTITION/COMMON BLOCK SPECIFIED / %s | not yet (no partition or common block table) |
| 83 | TASK BUILD ABORTED VIA REQUEST / %s | emitted |
| 84 | DISK IMAGE CORE ALLOCATION TOO LARGE / %s | not applicable (host files, no work file or dynamic regions) |
| 85 | INVALID WINDOW BLOCK SPECIFICATION / %s | emitted |
| 86 | TASK REQUIRES TOO MANY WINDOW BLOCKS | emitted (header windows plus library windows above 8, 16 for an extended task; fatal) |
| 87 | TASK HAS ILLEGAL PHYSICAL MEMORY LIMITS / %o %o %o | not yet (physical limits are not computed) |
| 88 | LIBRARY REFERENCES OVERLAID LIBRARY / %s | not yet (needs overlaid resident libraries) |
| 89 | TASK IMAGE FILE %s IS NON-CONTIGUOUS | not applicable (host files have no contiguity) |
| 90 | VIRTUAL SECTION HAS ILLEGAL ADDRESS LIMITS / %s | emitted |
| 91 | FILE %s ATTEMPTED TO STORE DATA IN VIRTUAL SECTION | not yet (data stored into a `VSECT=` section; the check is in P5ELM) |
| 92 | RESIDENT LIBRARY MAPPED ARRAY ALLOCATION TOO LARGE / %s | not yet (mapped array allocation) |
| 93 | INVALID REFERENCE TO MAPPED ARRAY BY MODULE %s | not yet (mapped array references) |
| 94 | END OF FILE REACHED BEFORE .END IN %s | emitted (an ODL file without `.END`; fatal) |
| 96 | SYMBOL %s NOT FOUND FOR PATCH | emitted |
| 97 | SEGMENT %s NOT FOUND FOR PATCH | emitted |
| 98 | SUPERVISOR MODE COMPLETION ROUTINE IS UNDEFINED | not yet (supervisor-mode completion routine undefined) |
| 99 | LIBRARY NOT BUILD AS A SUPERVISOR MODE LIBRARY / %s | not yet (non-supervisor library named as supervisor) |
| 100 | SUPERVISOR-MODE LIBRARY REFERENCE ERROR / %s | not yet (supervisor-mode library reference check) |

## 5. Known differences from the native task builder

Tracked here; to be addressed once the overlay tasks pass for the models we have (testvmem, smbcli, smbacp, smsres, smbd, sshd, and the
rmd, httpd and rsxterm tasks).

| # | Task | Difference | Cause known |
|---|---|---|---|
| 1 | tstrsp | Two supervisor vector entries (HMACSI, HMACSF) are swapped (4 words) | Probably: the mount `SMBSIG.OBJ` (Dec 20) is newer than the native task (Dec 17); needs the older object |
| 2 | tstrsp | Word `$$OVDT+12` (W$KLUN) is 0, native 014 | The native task used `SYSLIB.OLB;3`; the mount copy is `;1` |
| 3 | tstrsp | 26 more global symbols (UX*, SM*, LD$SM) than the native map | Probably the CN*.OBJ (Dec 18) differ from the ones native read; smdrv lists the same symbols natively, so the rule is not a general one |
| 4 | tstfctrt | IO.WLB is listed, native omits it | Unknown: a reference from a non-system library module (BQTLIB TIQIO) to a symbol defined earlier by QIOSYM; with /MA and in tstrsp it is listed |
| 5 | ssh | 46 words with Dec 21 objects (3 date words, 43 words of the installed header: window blocks at `0o3076-0o3302`) | Header of the INSTALLed native task |
| 6 | sshdwork | 32 words in the D header | Native task is INSTALLed (header words by the INSTALL) |
| 7 | all | Words 036/072 (date) | Not reproducible |

### The crypto tasks against their natives (2026-12-22)

75 tasks built from the generated makefile, compared with the `.TSK` files on the target (`crypto/`). 60 match except the date
word (`0o36`, and `0o72` of a library request). The other 15 are all explained; none is known to be a link11 difference:

| Tasks | Words | What differs | Cause |
|---|---|---|---|
| testmd5, testrndrv, tstcc20, tstrnc, tstrng, tstrngf, tstrnk, dnsupd | 19-26 | `0o2014`, `0o2076..0o2210` (dnsupd: the same at the end of the image) | Written by INSTALL: flags word, LUN assignments (`TT`), window blocks |
| tstaeadxr, tstaexdx | 1095 | code from `0o6542` | Dec 19 natives: older sources; no native map to compare |
| tstaexsu, tsthkdfsu, tstpsv | 6-23 | library high limit and addresses, the size of CRPTLS/CRPSSH | Dec 19 natives were linked against the older library; the library STBs now match the Dec 21 natives byte for byte |
| rngcli, tstrimp | 41-50 | the order of the supervisor vectors (`.CLOSE .GET .WDFFP .PUT .OPEN`), the date of the library request | The native objects list their globals in DEC MACRO-11 order (`rngfil.obj` has `.CLOSE` first), the macro11 objects in source order; the natives used `LB:[1,1]FCSFSL` (Dec 18 1998), the local `olb` has the `[3,54]` one |

Found and fixed on the way (all in git): `CMPRT=` refers to its routine (CMPAL comes first, the root segment is `SYSLIB`) and sets `TS$SUP`
and the M+ system id; `GBLXCL=` is applied to the symbol file; the module name of a symbol file is the root segment name; library symbols
are ordered by section; `IO.RVB`/`IS.SUC` have the low flag bit; macro11 did not count a trailing `.EVEN` in the section size (a fix to
`assemble.c` is in a scratch copy, not in `~/Source/MACRO11`).

### Resident libraries with overlays (done)

A task linked to a same-mode resident library that was built with overlays (`LIBR=DAPRES:RO`, smb `tstrms`) now gets the
run-time tables `$$ALVC`, `$$RGDS`, `$$SGD1` (the library's descriptors only) and `$$WNDS`, as the native TKB does
(`ovl_tables_active()`, `stb_detect_resident`). Fixture: `fixtures/rsx11m/tstrms`; verified live on The target.

## References

- RSX-11M/M-PLUS Task Builder Manual (DEC AA-H266A-TC): switches, options, ODL, error messages (appendix), task image and map formats.
- PDP-11 LINK-11 Linker and LIBR-11 Librarian manual (DEC-11-ZLDA-D) for the RT-11 mode.
- [andpp/pclink11](https://github.com/andpp/pclink11), from [nzeemin/pclink11](https://github.com/nzeemin/pclink11): the RT-11 linker this is forked from (LGPL-3.0).
- [lbr11-user-guide.md](lbr11-user-guide.md) for the libraries and [macro11-user-guide.md](macro11-user-guide.md) for the objects.
