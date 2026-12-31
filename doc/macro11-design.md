# macro11 design

macro11 is a one-pass-per-source cross assembler written in C (about 10,600 lines).  This document describes how it is built and how it is
tested.  How to use it is in [macro11-user-guide.md](macro11-user-guide.md).

<!-- toc -->

- [1. Source layout (macro11/src)](#1-source-layout-macro11src)
- [2. Behaviour that the tools depend on](#2-behaviour-that-the-tools-depend-on)
- [3. Tests (macro11/src/makefile, macro11/src/tests)](#3-tests-macro11srcmakefile-macro11srctests)
- [4. Known gaps](#4-known-gaps)

<!-- /toc -->

## 1. Source layout (`macro11/src`)

| file | role |
|---|---|
| `macro11.c` | `main`: option parsing, the list of input files, the two passes over the source, the exit status |
| `assemble.c` | the statement assembler: directives (`.PSECT`, `.WORD`, `.IF`, `.MACRO` ...), instruction encoding, operand modes |
| `assemble_aux.c` | sections, storing of words and bytes with their relocation, complex relocation, branch range checks |
| `assemble_globals.c` | global assembler state (current section, location counter, flags) |
| `parse.c`, `extree.c` | operand and expression parser, expression trees, evaluation, the diagnostic tree dump |
| `symbols.c` | symbol tables, local-label blocks, program sections, global symbols |
| `macros.c`, `rept_irpc.c` | macro definition and expansion, `.REPT`, `.IRP`, `.IRPC` |
| `stream2.c` | the stack of input streams (files, macro bodies, repeat buffers) |
| `mlb.c` | reading macro libraries: RT-11 `.SML` and RSX `.MLB` formats |
| `object.c` | writing the object module: GSD, text, RLD, end of module |
| `listing.c` | the listing: source lines, binary words (octal or hexadecimal), cross reference of errors |
| `rad50.c`, `util.c` | RAD50 conversion, helpers |
| `dumpobj.c` | the separate `dumpobj` tool (object module dumper) |

## 2. Behaviour that the tools depend on

- **Object modules.**  Formatted binary, one module per assembly: GSD (module, program sections, globals), text blocks, RLD (simple and complex
  relocation, byte and word), end of module.  `link11` and the target's TKB read them; the 16 known sources produce the same words as MACRO V05.05.
- **Exit status.**  Every diagnostic that prints `***ERROR` counts; a non-zero status ends a build.  A missing library is a failure.
- **Symbols.**  Local labels (`n$`) live between two non-local labels; stacked labels (`A:B:C:`) all define; a name that RAD50 cannot hold
  exactly (as a global or section name) is an error; `-ysl` and `-yus` are the only extensions to the symbol syntax.
- **Absolute sections.**  A `.BLKB`/`.BLKW` that crosses zero in an absolute section wraps at 16 bits.
- **Complex relocation.**  `^C<external>` is a complement (not a negation); an external reference inside an expression keeps its reference.
- **Case.**  Include names are matched case-insensitively, so a cross build in place on a case-sensitive host finds `.INCLUDE /X.MAC/`.
- **Repeat blocks.**  `.IRP` counts a trailing empty argument.

## 3. Tests (`macro11/src/makefile`, `macro11/src/tests`)

`make tests` runs:

| target | checks |
|---|---|
| `argtests` | every value-taking option exits with 1 when its value is missing |
| `tests` | `test-undef.mac`: `.MCALL` of a name in no library is not an error |
| `nestedtests` | nested and stacked local labels emit the exact word column (`test-nested-labels.py`, `test-stacked-labels.py`) |
| `formtests` | the assembly forms of the smb sources (`test-smb-forms.py`) |
| `rsxtests` | RSX sources: object names, exit status (`test-rsx-sources.py`, `test-object-names.py`, `test-exit-status.py`) |
| `iftests` | `.IF` forms: word column and error line numbers |

Two larger checks need real sources and the target's macro libraries, so they are not part of `make tests`: `sshtests` (the sources assemble
without a crash or hang) and `katcmp` (the object code against listings of MACRO V05.05, compared by `macro11/tools/katcmp.py`).  Set `TESTDIR`
to a tree with `ssh/*.mac`, `mlb/*` and `kat/*.LST`.  The repository tests in `tests/` (pytest) also assemble through `mkcross` and compare
objects with the target's.

## 4. Known gaps

- `JMP R5`/`JMP PC` print `JMP Rn is illegal` and still encode (the mode is not a valid one for `JMP`); the listing says error, so the status
  is non-zero as expected.
- A regression suite that compares the full listing with MACRO's is not built; the KAT comparison covers the object words only.
