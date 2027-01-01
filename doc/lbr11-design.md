# lbr11 design

lbr11 is the host-side RSX-11M librarian: a reader and writer of the LBR formats (object, macro and universal libraries) that native LBR and TKB, and
MACRO-11's own library reader, accept.  This document is the format as it was established from the manual, from real libraries and from the target,
the checks the tool makes, and the evidence of the native validation.  How to use the tool is in [lbr11-user-guide.md](lbr11-user-guide.md).

<!-- toc -->

- [1. Goal and reference sources](#1-goal-and-reference-sources)
  - [Independent reference sources](#independent-reference-sources)
- [2. Observations from actual files](#2-observations-from-actual-files)
- [3. Confirmed header fields](#3-confirmed-header-fields)
  - [A. L$ES: EPT entry stride](#a-les-ept-entry-stride)
  - [B. L$NX: next module insertion address](#b-lnx-next-module-insertion-address)
- [4. Format audit](#4-format-audit)
- [5. Where the format comes from and the layout](#5-where-the-format-comes-from-and-the-layout)
  - [The layout](#the-layout)
  - [Library header](#library-header)
  - [Module name table](#module-name-table)
  - [RAD50](#rad50)
  - [Module header](#module-header)
  - [Module body](#module-body)
- [6. What create produces, and what it does not](#6-what-create-produces-and-what-it-does-not)
  - [Known rough edges](#known-rough-edges)
- [7. Plan, acceptance and status](#7-plan-acceptance-and-status)
  - [Phase A — Freeze independent fixtures and baseline](#phase-a--freeze-independent-fixtures-and-baseline)
  - [Phase B — Header, validation and consolidation](#phase-b--header-validation-and-consolidation)
  - [Phase C — Native validation](#phase-c--native-validation)
  - [Phase D — Regression / integration gate](#phase-d--regression--integration-gate)
  - [Acceptance checklist](#acceptance-checklist)
  - [Found while doing Phase B](#found-while-doing-phase-b)
  - [Phase C results](#phase-c-results)
- [Appendix A. Native validation against RSX-11M-PLUS V4.6](#appendix-a-native-validation-against-rsx-11m-plus-v46)
  - [What was moved](#what-was-moved)
  - [Results](#results)
  - [Header comparison](#header-comparison)
  - [What the native macro library confirms](#what-the-native-macro-library-confirms)
  - [The isolation: it is the file, not the header](#the-isolation-it-is-the-file-not-the-header)
  - [L$LA is now fully explained, and the handoff was half right](#lla-is-now-fully-explained-and-the-handoff-was-half-right)
  - [The transfer route that works](#the-transfer-route-that-works)
  - [Two operational notes about the share](#two-operational-notes-about-the-share)
  - [Next](#next)
- [References](#references)

<!-- /toc -->

Contents: 1 goal and reference sources, 2 observations, 3 the confirmed header fields, 4 the format audit, 5 the layout, 6 what `create` writes and
what is a guess, 7 the plan, acceptance checklist and status, and appendix A, the native validation against RSX-11M-PLUS V4.6.

## 1. Goal and reference sources

Make the host librarian a trustworthy generator and reader of DEC RSX object and
macro libraries. Native DEC LBR and TKB must be able to read and use the output,
not merely the host's own reader. Preserve the assembler's existing macro-library
workflow and avoid regressing real library harvesting.

Two local implementations currently exist:

| Path under ~/Source | Observed status |
|---|---|
| MACRO11/tools/lbr.py | Macro libraries only (create/list/check/extract). Commit d1f1e22 for the file; rejects OLB. |
| vscode-rsx11m/tools/lbr.py | Supports macro and object libraries, including create-olb, extract and check. Uncommitted changes at review; file last committed at b407f3c. |

Do not overwrite the newer implementation or discard working-tree modifications.
Choose a single maintained implementation after inspecting repository ownership and
integration, with a wrapper/symlink/package arrangement as appropriate. The
existing rsx11m-tools/bin/lbr.py points to MACRO11/tools/lbr.py (macro-only at review);
ensure tool resolution selects the intended implementation before testing.

### Independent reference sources

The local oracle is the RSX11M system files (`EXTERNAL_TEST_FIXTURES`).

- `extracted.rsxv32/042010/` (UIC [42,10]): 28 original DEC Librarian source
  modules, generally .MAC;1. In particular:
  - LBRDF: library header, entry tables and module header definitions.
  - LBRCR: initial header, EPT/MNT allocation, date and first insertion pointer.
  - LBRRHD / LBRRLH: header reading and validation, logical EOF initialization.
  - LBRIN: record conversion, module insertion and module size/header update.
  - LBRPUT: EPT/MNT insertion and associated addresses.
  - LBRWHD: table/header writing.
  - LBRFLA: free module space counters.
  - LBREX: extraction.
  - LBRDL / LBRDLM / LBRCM: delete, reclaim, compress.
  - LBRTBL: table management.
- `extracted.rsxv32/042020/LBRASM.CMD;1`: native build procedure.
- `../RSX11M-Plus/utilities.txt`, ch. 10 LBR manual and section 10.1.4 file
  formats. OCR figure columns are unreliable; prefer original source and bytes.
- `extracted/001001/syslib.olb;3` (native library, 313 modules).
- `extracted/001024/tkb.olb;3` (native library, 101 modules, zero EPT entries).
- `extracted/001024/lbr.olb;3`, `extracted/003054/lbr.tsk;3`, newer LBR binaries.
- `~/Source/rsx11m-tools/olb/`: 26 actual RSX libraries from native system,
  including SYSLIB, IPLIB, BQTLIB, RMSLIB, VMLIB, EXELIB etc.
- `mlb/`: macro fixtures, and the macro11 test libraries.
- Native running BL87 LBR/TKB are the final behavioral oracle; older DEC source
  explains on-disk structure, but verify the live version and actual file attributes.

Use documented formats and independently written host code; honor source licensing.
Preserve original fixture bytes, including file record representation and attributes
where relevant, and hash copies (SMB transfers have previously had issues).

## 2. Observations from actual files

Compared native DEC-generated OLBs with:
a CRYPTO.OLB built by the cross tools.

| Field | Native SYSLIB | Native TKB | Host CRYPTO |
|---|---:|---:|---:|
| bytes | 143254 | 172876 | 123900 |
| L$TYP (0) | 0 | 0 | 0 |
| L$ID (1) | 2 | 2 | 2 |
| L$ES byte 18 | 8 | 8 | **0 (wrong)** |
| L$MS byte 26 | 8 | 8 | 8 |
| L$NX VBN (42) | 280 | 338 | **0 (wrong)** |
| L$NX offset (44) | 406 | 332 | **0 (wrong)** |
| EPT slots/free | 2304/271 | 0/0 | 256/3 |
| MNT modules | 313 | 101 | 44 |
| EPT used | 2033 | 0 | 253 |
| EPT target pointer unmatched to MNT | 0 | none | 0 |

All offsets and counts above are decimal. VBNs are one-based, blocks 512 bytes.
The generated CRYPTO library's physical EOF is VBN 242, offset 508. All 44 module
bodies in that library matched the repacked object module data from its local
original OBJ inputs. Extracting MD5 and M32OPS produces byte-identical formatted
binary OBJ files (7925 and 707 bytes respectively). The generated EPT entries
matched all 253 parsed defined global names and their module locations. No
unparsed originals in the tested directory.

The newer Python tool's check reported 0 bad modules for all three libraries,
but failed to detect the missing header fields. Roundtrip tests alone are not
sufficient. The generated CRYPTO file is a useful diagnostic fixture, not a
certified good native OLB.

Separately, current pclink11 rejects both native SYSLIB and native TKB at
their first word (octal 001000). It expects RT-11 library formatted records.
Fixing LBR.py does not resolve that separate linker incompatibility.

## 3. Confirmed header fields

### A. L$ES: EPT entry stride

LBRDF declares separate EPT and MNT entry-size bytes; LBRCR initializes both.
The writer in vscode-rsx11m/tools/lbr.py uses one O_ES constant (26) for the
MNT and doesn't write the EPT size at 18.

Introduce distinct names, e.g.:

    O_EPT_ENTRY_SIZE = 18
    O_MNT_ENTRY_SIZE = 26

Set EPT size to 8 for standard object libraries, even when EPT allocation is zero
(as seen in native TKB.OLB); for macro libraries validate the zero-EPT convention.
Use the correct entry-size field when reading either table. Reject unsupported
strides instead of silently substituting an inappropriate size.

### B. L$NX: next module insertion address

LBRDF defines L$NX as VBN plus byte offset. LBRIN starts writing modules at
this location and updates it from the FCS record position. LBRRLH sets the FCS
logical EOF fields from L$NX on opening the library. Zero is therefore not a
valid position for the generated CRYPTO.OLB.

For a packed image where logical EOF equals the length of the generated data:

    vbn = len(data) // 512 + 1
    offset = len(data) % 512
    struct.pack_into('<HH', header, 42, vbn, offset)

Compute this after layout is finalized. Distinguish logical EOF from physically
allocated file padding/free capacity; for native libraries compare L$NX with
the meaningful EOF, not blindly the raw disk allocation size. Check boundary
positions (offset 0 at exact block end), VBN range and correct FCS metadata.

These are confirmed discrepancies and source-verified omissions. The exact
effect on native LBR/TKB has not yet been tested with the generated or patched
library. TKB might consume some incomplete headers because it reads its own
subset of fields; that would not establish native LBR compatibility.

## 4. Format audit

From LBRDF (byte offsets, decimal), first 512-byte header block:

| Offset | Field | Size | Audit |
|---:|---|---:|---|
| 0 | L$TYP | 1 | OBJ=0, MAC=1; universal library type is out of current scope |
| 1 | L$ID | 1 | 2 |
| 2 | L$VER | 4 | Two-word librarian version, not merely a magic number |
| 6 | L$DAT | 12 | Last insertion time |
| 18 | L$ES | 1 | EPT entry size (missing in generated OBJ) |
| 20 | L$ET | 2 | First EPT VBN |
| 22 | L$EI | 2 | Allocated EPT slots |
| 24 | L$EA | 2 | Available EPT slots |
| 26 | L$MS | 1 | MNT entry size |
| 28 | L$MT | 2 | First MNT VBN |
| 30 | L$MI | 2 | Allocated MNT slots |
| 32 | L$MA | 2 | Available MNT slots |
| 34 | L$LD | 4 | Logically deleted module bytes |
| 38 | L$LA | 4 | Available module bytes |
| 42 | L$NX | 4 | Next module VBN and byte offset (missing) |
| 46 | L$UEX | 2 | Universal default extension, not needed for standard OBJ |

Check reserved bytes, version representation, date encoding, counts, free space,
VBN offset alignment, table extent vs module area and EOF, and any padding.
L$LD and L$LA use PDP-11 double-word ordering; derive free-space semantics
from LBRFLA, not a guess. L$NX is two separate words, not a 32-bit byte offset.
An immutable packed library may have different free capacity from a native
preallocated mutable library; document and verify the chosen behavior.

EPT and MNT are 8-byte standard entries: two RAD50 words followed by module
header VBN and byte offset. Free names are FFFF FFFF. Verify ordering (including
RAD50 vs ASCII ordering of punctuation), free-slot placement, duplicate names,
counts, pointers, and entry-point flags against native sources. Native TKB.OLB
has no EPT: support explicit named extraction and do not assume at least one
EPT block. Check actual LBR behavior for weak definitions, selective search
module attributes, duplicate global definitions and explicit no-EPT libraries.

Object modules in a native library are variable-length records, preceded by a
module header. The observed 16-byte module header record has a 2-byte record
count, then status, attributes, size (double word), date and type-specific
data (IDENT) as applicable. Check the actual source offsets and record
alignment/padding, module spans and the logical end position. Existing writer
stores only low 16 bits of module size and rejects >65535; determine native
double-word size support before expanding. Validate the full size and not
merely a low word; avoid crossing limits and corrupting adjacent modules.
Native LBRIN has special block alignment behavior for universal modules, not
necessarily object modules. Check native FCS/RMS variable record semantics,
including records spanning blocks and any padding/reserved markers, rather
than assuming the current writer's padding policy is mandatory.

A host formatted-binary OBJ contains 000001 sync, count, type/payload and checksum.
LBR body records use length and payload with even alignment; extraction must
rebuild the formatted binary framing/checksum when host OBJ is the requested
format. DEC-native OBJ export may have different file-level framing or record
attributes; verify native-tool extraction and transport instead of conflating
those formats. Validate all scopes, type/length fields, checksums, GSD termination
and ENDMOD, RAD50 validity, extended names policy, section/symbol definitions,
multi-module files and padding. Reject malformed input and avoid silent loss.

## 5. Where the format comes from and the layout

The specification is chapter 10 of the **RSX-11M Utilities Manual**,
"Librarian Utility Program (LBR)":

| section | subject | figure |
|---|---|---|
| 10.1.2 | Macro Library Files (MLB) | — |
| 10.1.4 | Format of Library Files | 10-1 |
| 10.1.4.1 | Library Header | 10-3 |
| 10.1.4.2 | Entry Point Table (EPT) | 10-4 |
| 10.1.4.3 | Module Name Table (MNT) | 10-5 |
| 10.1.4.4 | Module Header | 10-6 |

The OCR is at `utilities.txt` (the RSX-11M-PLUS Utilities manual), from the PDF beside
it. **The figures did not survive OCR.** Figure 10-3's offset column is
unreadable, and figure 10-6 lost its column breaks, so the header
layout below is not taken from them. What the text does give, and what
this tool relies on, is the structure:

> A library file consists of a library header, an EPT, an MNT, the
> library modules and their headers, and any available space. The EPT
> has zero length for macro and universal libraries. (10.1.4)

> The module name table (MNT) ... is made up of two 4-word elements: a
> module name (words 0 to 1) and a pointer to the module header (words
> 2 to 3). ... The MNT presents the module names in ascending order.
> (10.1.4.3)

> Each module starts with a header of eight words for object and macro
> modules ... (10.1.4.4)

Two words is four bytes, so "two 4-word elements" is eight bytes an
entry, and "eight words" for the module header is sixteen — which with
the two-byte RMS record count in front of it is the eighteen a reader
steps over.

The other source is **MACRO-11's own reader**, `src/mlb.c` and
`src/rad50.c`. It is the implementation that has to keep working, and
its comments record what was checked byte-for-byte against
`samples/CRYLIB.MLB` when it was written. Where this tool and `src/mlb.c`
disagree, the samples decide; that happened once, at `O_MI` below.

---

### The layout

```
  block 0     library header          512 bytes
  block 1..k  module name table       O_MI * 8 bytes, k = that / 512
  block k+1.. modules, packed         each: 18-byte header + records
```

Relative block numbers start at one and block one is the header, so
relative block *n* is at file offset `(n - 1) * 512`. `src/mlb.c` calls
this `LBR_BLOCK(vbn)` and subtracts one the same way.

A macro library has **no EPT** — 10.1.4 says it is zero length for macro
and universal libraries — so the MNT begins one block in and the first
module after it.

### Library header

Only five offsets matter to a reader. Everything else in the block is
zeroed by `create`.

| offset | name | value |
|---|---|---|
| 0 | `L$TYP` | `1` — a macro library |
| 1 | `L$ID` | `2` |
| 2 | version | `0xc13c` in six of the eight; `bqtmac.mlb` and `ipmac.mlb` carry `0xc18c` |
| 4 | `.IDENT` format | `0xc030` in all eight |
| 26 | `L$ES` | entry size in bytes — `8` |
| 28 | `L$MT` | first relative block of the MNT — `2` |
| 30 | `L$MI` | number of MNT slots |

Bytes 0 and 1 together are the word `src/mlb.c` tests as `!= 01001`:
type and id in one little-endian word.

**`O_MI` is 30.** Figure 10-3 would not say, and offset 32 looks like a
count too — deuna 60, bqtmac 209, rsxmac 2. What settles it is where
the modules start. The MNT occupies `O_MI * 8` bytes from offset 512 and
the modules begin at the next block boundary, so the first module's
relative block number has to be `2 + O_MI * 8 / 512`:

| library | `O_MI` | MNT ends at | first module | observed |
|---|---|---|---|---|
| deuna.mlb | 64 | 1024 | VBN 3 | DLXDF$ at VBN 3 |
| bqtmac.mlb | 256 | 2560 | VBN 6 | VBN 6 |
| ipmac.mlb | 256 | 2560 | VBN 6 | VBN 6 |
| rsxmac.sml | 512 | 4608 | VBN 10 | VBN 10 |

All four agree at 30 and none does at 32. `src/mlb.c` reads it at
`buff + 036` octal, which is the same byte 30.

### Module name table

Eight bytes an entry (figure 10-5):

| offset | contents |
|---|---|
| 0 | RAD50 word, name characters 0–2 |
| 2 | RAD50 word, name characters 3–5 |
| 4 | relative block number of the module header |
| 6 | byte position within that block |

An unused entry is `0177777 0177777`, which is not legal RAD50 — that is
how `src/mlb.c`'s `mlb_open` tells a used entry from a free one, and
`create` writes the same sentinel into the slots it does not fill.

The MNT holds **no length**. `src/mlb.c` recovers it by sorting the
entries by file position and differencing neighbours; its own comment
says the size "isn't actually stored in the directory". That is only
right when LBR laid the modules out in order. `lbr.py` reads the size
from each module's own header instead, which is exact and does not care
what order they were inserted in.

### RAD50

Six characters per name, three to a word:

```
word = c1 * 1600 + c2 * 40 + c3
```

which is `src/rad50.c`'s `acc = (rp - radtbl) * 03100; acc += ... * 050;`
in octal. The alphabet is `src/rad50.c`'s `radtbl`, forty characters:

```
' ' A–Z $ . ' ' 0–9
```

A character outside the alphabet ends the name there, as it does in
`rad50()`.

### Module header

Eighteen bytes: a two-byte RMS record count, then the sixteen-byte
buffer LBRIN.MAC writes. `src/mlb.c` lays this out and the samples agree:

| offset | contents |
|---|---|
| 0 | record count — `16`, i.e. `020` octal |
| 2 | `$MHST` module status; `0` is normal |
| 3 | `$MHAT` attributes |
| 4 | `$MOSZ` module size, a longword |
| 6 | — its significant half, because PDP-11 is middle-endian |
| 8 | `$MHDA` insertion date, six bytes |
| 14 | `$MHID` type-dependent, two bytes — undefined for macro modules (10.1.4.4) |

The size at +4 counts the whole module, header included, so the body
length is `size - 18`.

`create` writes status 0, attributes 0, and leaves the date and
type-dependent words zero. **The date encoder is not recovered.** The
samples carry what look like year, month, day, hour, minute, second as
six bytes — deuna's module header reads `54 00 03 00 0e 00`, and its
library header carries `54` in the same field — but figure 10-3 is what
would confirm the order and it is unreadable. Neither `src/mlb.c` nor
this tool reads it, so leaving it zero costs nothing today; it would
matter to a librarian that sorted or reported by insertion date.

### Module body

The source as a run of variable-length RMS records:

```
<len:2> <line bytes>            repeated
```

An odd-length line is followed by a single `0` byte so the next record
starts on a word boundary. `src/mlb.c`'s `mlb_entry` strips that padding
back out when it re-joins the lines, and `pack_module` writes it back.

---

## 6. What `create` produces, and what it does not

`create` writes the layout above: header block, MNT padded to whole
blocks with the `0177777` sentinel, then the modules packed back to back
and rolled to the next block only when one would not fit in the rest of
its block.

That last rule matters because **a module may be larger than a block and
is not split** — deuna's `CHRDF$` is 3158 bytes. An MNT element holds
one block number and one byte offset and has nowhere to put a chain, so
the module simply runs on across whatever blocks it needs and the next
one starts after it ends. LBR does the same.

Three things about the output are guesses rather than readings:

- **The date fields are zero.** See above.
- **The version word is `0xc13c`**, which is what six of the eight
  libraries carry, not what figure 10-3 says it should be.
- **The insertion order is name order.** 10.1.4.3 says LBR keeps the MNT
  in ascending name order, so `create` sorts; but the *modules* in the
  samples are not laid out in name order — deuna's are at blocks 6, 6,
  3, 12 — so LBR evidently placed them by something else, probably
  insertion history. `create` has no history to follow.

None of the three is consulted by `macro11` or by this tool, and the
round-trip above passes with all three as described. What has not been
established is whether real `LBR` on a target would accept the result
unchanged; that needs a target to test on.

---

### Known rough edges

- `macro11` segfaulted once on a library this tool wrote, when an
  earlier bug in `create` produced a truncated file whose MNT entries
  pointed past the end. It has not been reproduced since: corrupting
  the entries by hand — pointing one into another module's body, and
  pointing one past the end of the file — makes `macro11` report
  `MACRO ... not found` and carry on. Whether anything still reaches
  that fault is unknown.
- `check` decodes every module and reports failures, but it does not
  check that modules do not overlap or that the MNT is in name order.
- `extract` writes `<NAME>.MAC` with `\r\n` endings, matching what an
  RSX source file carries. `create` strips them again on the way in.

## 7. Plan, acceptance and status

### Phase A — Freeze independent fixtures and baseline

- Record repo status/commits; do not revert user edits. Record SHA-256, target
  version, file attributes and source provenance for all test fixtures.
- Native OLBs: SYSLIB and TKB plus all 26 rsx11m-tools libraries; macro corpus from
  rsx11m-tools and the macro11 test libraries. Test old reader behavior separately.
- Freeze generated CRYPTO fixture or reproducibly regenerate from exact OBJ inputs.
  Build synthetic tiny fixtures with multiple modules, multiple global symbols,
  references and no globals.
- Establish a canonical decoder using DEC layouts and direct reads, separate from
  writer logic. Tests must fail on the two observed header defects even if module
  extraction passes.

### Phase B — Header, validation and consolidation

- Consolidate library reader/writer while retaining compatible command interface
  (create, list, extract, check, create-olb).
- Fix EPT and MNT sizes, logical EOF pointer, and source-verified remaining
  header/record details. Add meaningful full-container checks: table bounds,
  free slots, sorting, uniqueness, validity of RAD50/module pointers, module
  header lengths, nonoverlap, records, EPT-to-GSD correspondence, logical EOF.
- Validate each independently computed table entry, not just number of entries.
  Ensure checks distinguish intentionally omitted EPT and selective search.
- Check old macro workflows, including .MLB and RSXMAC.SML, and MACRO11 .MCALL.
  Do not regress macro readers; validate native macro libraries separately.
- Add deterministic errors for invalid input, collisions and unsupported formats;
  prevent partial replacement of output if create fails (write temporary then
  atomically rename). Limit writes to explicitly requested outputs.
- Prefer a shared reusable library parser API or documented module extraction
  interface suited for TKB integration. Do not require Python library writer to
  silently convert OLB into a different format in the linker.

### Phase C — Native validation

Use an isolated UIC/directory and unique output names. Verify transfer format
and file attributes; retain unmodified sources and generated bytes. On native
V4.6 create a known-good library from the exact test OBJ modules using LBR
(the representative MCR syntax is LBR LIB/CR:...=MOD1,MOD2; confirm switches
via HELP LBR on the target before executing). Native LBR /LI must correctly
list host-generated libraries; /EX must yield equivalent object modules.
Test the native library using the host reader independently.

Compare host-generated vs native-generated header fields, EPT/MNT module
locations adjusted for packing, GSD/TXT/RLD payloads, record lengths, attributes
and module sizes. Dates, free space and table capacity may legitimately differ
if valid and documented. Do not require byte identity where semantics differ;
require byte equivalence for the normalized object modules and expected link
output. For native extraction, compare decoded records rather than line-ending
or transfer artifacts.

Native TKB tests:
- Minimal main module references a symbol in an OLB, auto-extract appropriate
  module; inspect native map and runtime behavior.
- Use explicit /LB:MODULE and module with no global exports.
- Dependency from selected module to another library module; weak and missing
  references; EPT omission/selective search as supported by target.
- Repeat with host-produced CRYPTO.OLB and simple MD5/SHA KAT, checking native
  TKB map and native task execution against expected KAT results.
- Native LBR list/extract, then insert/replace/delete/compress test copies as
  applicable. This specifically exercises L$NX/available space counters that
  native TKB's basic read-only path might not use. No production library changes.

### Phase D — Regression / integration gate

Run native and host creation/extraction tests, macro assembler KATs, golden
header comparisons, library search behaviors, corrupted input negative tests,
boundaries (empty/no-EPT, full table, 63/64/65 entries, odd records, exact block
end, >64KiB module/large file, duplicate/truncated names, RAD50 punctuation,
multi-module input, corrupted checksum, bad VBN/offset, invalid EOF).
Document supported limits and reject unsupported cases deterministically.

Use native fixture libraries plus validated generated libraries for link11
development; never use a host writer's own successful check as sole evidence.
Wire a native-library-read test into cross-linker CI even before host writer
completion. Update mkcross.py and rsx11m-tools tool resolution, and document
where the maintained implementation lives. Keep existing remote LBR/TKB as
a fallback and independent comparison path.

### Acceptance checklist

Updated 2026-12-19 after Phase A and Phase B landed in this repository
(commits 3a24d6f and 6e65166).  Phases C and D have not been started.

- [x] Native library fixture set captured and hashes verified.
      `test/fixtures.py` pins 13 fixtures by SHA-256 and reads them from
      `~/Source` rather than copying them in.
- [x] Both confirmed missing header fields fixed and tests regress them.
      `L$ES` and `L$NX` are written by both writers; `test/test_write.py`
      asserts them against constants from LBRDF, not from the writer.
- [x] Full header, EPT/MNT, module and EOF validation covers supported library types.
      `validate()` in src/lbr.py.  Every rule was confirmed against DEC's
      own output first -- 105 OLBs and 8 macro libraries, all clean -- so
      it does not fail on native files.
- [x] Existing macro-library and MACRO11 KATs pass.
      All 8 macro libraries and 26 OLBs still report 0 bad, and a library
      this tool creates is read back by MACRO-11 through `.MCALL`.
- [ ] All supported native OLB modules enumerate/extract correctly.
      Enumeration is covered; extraction of native OLBs is not.
- [ ] Native LBR accepts host-created OLB and lists/extracts expected modules.
- [ ] Native mutation operations on scratch OLBs work or scope limitations are explicitly documented and accepted.
- [ ] Native TKB links against host-created OLB by symbol search and /LB:MOD selection.
- [ ] At least one real crypto KAT linked through native TKB using the host OLB executes successfully.
- [ ] Canonical host library tool selected and cross-build tooling updated.
      lbr11 is now that home, but nothing points at it: the
      `rsx11m-tools/bin/lbr.py` symlink still goes to
      `MACRO11/tools/lbr.py`, and both mkcross.py copies still default to
      a bare `lbr.py` on `PATH`.
- [ ] Golden fixtures/tests documented and usable by cross-task-builder agent.

### Found while doing Phase B

Not in the handoff, and worth carrying forward:

- **`create()` wrote a four-byte free-slot sentinel into an eight-byte
  MNT slot.**  The table came out half written and a one-module library
  claimed 32 used slots.  Invisible to every earlier test, because the
  reader walks the sentinel count rather than the slot count.  Fixed.
- **`L$ES` is decided by library type, not by allocation.**  All eight
  macro libraries carry 0 and every object library carries 8, including
  `tkb.olb;3`, which allocates no EPT slots at all.  Section 4A's "even
  when EPT allocation is zero" is right for object libraries but the
  macro case is the opposite of what it implies.
- **492 of 11586 EPT entries in `rsx11m-tools/olb` do not point at the
  module that defines their symbol**, though all 29636 across 105 OLBs
  point at a module that exists.  That is DEC's own output, so the
  validator reports it rather than failing on it.  Unexplained.
- **Binary transfers to or from RSX FTP must be block mode.**  `TYPE I`
  then `BLOCK`; without the `BLOCK` the file arrives or leaves as a byte
  stream, and native LBR will not open it.  `macroHarvest.ts` already
  does this; `remotes/transfer.ts` uses `TYPE A` and never sends
  `BLOCK`, which is safe today only because every artifact through it is
  text.
- **`L$NX` equals the file length in 32 of 34 libraries.**  The two that
  do not -- `exemc.mlb` and `netlib.mlb`, each 18 bytes short, one macro
  module header -- were built by insertion rather than by one create.
- **L$LA stores its words high-word-first, unlike every other field.**
  Section 5's offset (38, size 4) is right; what it does not say is that
  `$FIXLA` in LBRFLA.MAC puts the high word at L$LA and the low word at
  L$LA+2, the reverse of L$NX.  A writer that follows L$NX's convention
  puts the value in the wrong half.  The value itself is
  `(allocated_blocks - L$NX_vbn + 1) * 512 - L$NX_byte`, confirmed
  against DEUNA.MLB and against a library created this run.  See
  doc/lbr11-phase-c-native.md.

### Phase C results

Run 2026-12-20 against RSX-11M-PLUS V4.6 BL87.  Not complete; see
doc/lbr11-phase-c-native.md for the detail.

**Transfer correction, which invalidates the first pass's conclusions.**
RSX FTP moves a file either as a byte stream or preserving Files-11
**block structure**, and a library must be the second.  `TYPE I` sets
the data representation and says nothing about structure.  `BLOCK` is
the server's command for it (`200 BLOCK structured files enabled.`) and
must follow `TYPE`, since the server reads the next token as the type.
`STRU` is accepted and ignored -- it answers `200 STRU F ok.` to both
`STRU F` and `STRU R`.

With `TYPE I` + `BLOCK`, native LBR opens the host writer's output,
lists all three modules, and extracts them back byte-identically after
`library_module_to_object`.  It also opens a block-mode copy of a
native library.  Every `Bad library header` in the first pass was the
transfer mode.  A host-built `.OLB` can be pushed to a target; the SMB
share is a second route that agrees.

The earlier reading -- that FTP STOR is the blocker -- was wrong and is
recorded in doc/lbr11-phase-c-native.md only as the wrong turn it was.  The
useful half of it survives: the header was never the cause.  Native LBR
accepted L$VER, L$DAT and L$LA as the host wrote them, printing
`created by: LBR V06.00`, `Last insert occurred 0--00` and `File space
available: 00000 words`.

Still open, and the reason Phase C is not done:

- Native LBR will not insert a host `.OBJ`; a target-produced `.OBJ`
  does not begin like bare formatted binary.  Framing unidentified on
  both sides.  This no longer blocks anything -- a finished library
  reaches the target intact -- but building one on the target still
  does not work.
- L$LA is now written by both writers and native LBR reads it back
  correctly (`File space available: 00072 words` for a 1904-byte
  library).  One of the four Phase C items is closed.
- Native TKB linking, a crypto KAT through TKB, and native mutation
  (insert/replace/delete/compress) have not been run.

Do not claim native compatibility until native tests are actually performed.
The present evidence proves list and extract against a real target for one
real generated library; it does not prove full ABI compatibility or
complete coverage of native LBR behavior.

## Appendix A. Native validation against RSX-11M-PLUS V4.6

Run 2026-12-20 against `target.example`, UIC `[1,1]`, scratch area
`LB:[SCRATCH]`. Nothing outside that directory was written; every file
created here is new and named `LBR11*`, `SYN.*`, or one of the three
synthetic objects.

Phase C is **not** complete. This is the first pass. It does establish
something the handoff did not know: the host writer's output is
acceptable to native LBR, and native LBR opens it, lists all three
modules, and extracts them back byte-exactly. The failures reported
below were FTP transferring in byte-stream mode, not anything about
what the writer produced. See "The transfer route that works".

### What was moved

| File | Direction | Bytes |
|---|---|---:|
| `LEAD.OBJ`, `TRAIL.OBJ`, `DATA.OBJ` | host to target | 131, 150, 93 |
| `SYN.OLB` | host to target | 1904 |
| `LBR11REF.OLB` | target to host | 2048 |
| `SYN.OLB` | target back to host | 1904 |

FTP `TYPE Image`, and the round trip hashes the same both ways
(`ab76e573...`). So the target saw exactly what the host wrote, and
every conclusion below is about the writer, not about the transfer.

**This table is wrong and kept for the record.** `TYPE Image` alone is
not enough. Every one of those five transfers was a byte stream, and a
byte stream is not how Files-11 stores a library. See the correction
under "The isolation" and the fix under "The transfer route that
works".

### Results

#### Native LBR will not insert our object modules

```
LBR> LBR11REF/CR::64:64:OBJ=LEAD.OBJ,TRAIL.OBJ,DATA.OBJ
LBR --*FATAL*-Invalid format, input file LEAD.OBJ;1
```

`LBR11REF.OLB` was created and is a valid empty library; the inserts all
failed. So the reference library Phase C wanted -- a native library built
from the same modules -- could not be made this way.

This is the handoff's section 5 warning arriving: a host formatted-binary
`.OBJ` and a DEC-native one are not the same thing at file level, and the
library body records are carried as RMS variable-length records with
their own framing. The object *records* inside are fine -- 44 of them
round-tripped through `CRYPTO.OLB` -- so what is missing is the file
encapsulation, not the module content.

#### Native LBR rejects the host object library

```
LBR> LBR SYN.OLB/LI
LBR --*FATAL*-Bad library header
```

`SYN.OLB` is the post-Phase-B writer's output: `L$ES` 8, `L$NX` (4,368),
both of which the previous writer left at zero. The fix is in, and it is
not sufficient.

**It is sufficient.** This rejection is an artifact of the transfer mode
and does not reproduce; the same bytes listed cleanly once FTP was told
to use block structure.

### Header comparison

`LBR11REF.OLB` is native, created by this V4.6 with the same `/CR`
parameters (64 EPT, 64 MNT, OBJ), empty. `SYN.OLB` is the host writer.

| Field | Native LBR11REF | Host SYN.OLB | |
|---|---:|---:|---|
| L$TYP | 0 | 0 | |
| L$ID | 2 | 2 | |
| L$VER | c18c/c030 | c13c/c030 | differs |
| L$DAT | 7e 00 0c 00 14 ... | all zero | differs |
| L$ES | 8 | 8 | fixed |
| L$ET | 2 | 2 | |
| L$EI | 64 | 64 | |
| L$EA | 64 | 64 | |
| L$MS | 8 | 8 | |
| L$MT | 3 | 3 | |
| L$MI | 64 | 64 | |
| L$MA | 64 | 61 | correct: 64 minus 3 modules |
| L$LD | 0/0 | 0/0 | |
| L$LA | 0/**49664** | 0/0 | differs |
| L$NX | 4/0 | 4/368 | both correct for their content |
| L$UEX | 0 | 0 | |

The layout the writer assumes is right: L$ET 2, 64 EPT slots is one
block, so the MNT is at block 3 and the modules start at block 4, and
native LBR agrees on all three.

#### L$VER

`c18c` from this V4.6, `c13c` from the host. `c13c` is what the older
samples carry, including the native macro library `DEUNA.MLB` fetched for
this comparison, so it is not wrong so much as old. Probably not the
cause, but untested.

#### L$DAT

Twelve bytes of last-insertion time, zero in the host writer. The handoff
already notes the date encoder is not recovered. Plausible cause; also
untested.

#### L$LA -- the handoff's offset is wrong

The audit in `lbr-py-handoff.md` section 5 puts L$LA at 38, size 4. Every
native library examined carries its value in the word at **40**, with 38
always zero:

| Library | L$LA at 38/40 |
|---|---|
| LBR11REF.OLB (native, this run) | 0 / 49664 |
| DEUNA.MLB (native) | 0 / 492 |
| SYSLIB.OLB (native) | 0 / 8810 |
| bqtmac.mlb (native) | 0 / 70 |

And for LBR11REF, 49664 is exactly twice the "File space available:
24832 words" that `LBR .../LI` printed. So L$LA is available *bytes*, and
it lives one word later than the audit says. L$LD at 34 is zero in every
library seen, so its placement is unconfirmed by anything but the audit.

The host writers leave both at zero. That is the most likely remaining
cause of "Bad library header", and it is the next thing to try.

#### L$NX

Native (4,0) against the host's (4,368). Both are right: the native
library has no modules, so the next one goes at the first position after
the MNT; the host's three modules end at byte 368 of block 4. This is
not a difference in kind.

### What the native macro library confirms

`DEUNA.MLB`, fetched from `LB:[1,1]`: `L$TYP` 1, `L$ES` **0**, `L$EI` 0,
`L$EA` 0, `L$MS` 8, `L$MT` 2, `L$MI` 64, `L$MA` 60, `L$NX` 18/20 which is
exactly its 9216-byte length.

That is a second, independent confirmation of the Phase B finding that a
macro library declares `L$ES` 0 while an object library declares 8 -- and
of the free-slot convention `L$MA = L$MI - modules`, which the host macro
writer already follows.

### The isolation: it is the file, not the header

The L$LA/L$DAT experiment came back with a result that makes both
irrelevant for now.

`LBR11REF.OLB` was created by native LBR and listed successfully. A
byte-for-byte copy of it was uploaded under a new name and listed again:

```
LBR> LBR LBR11REF/LI          -> lists fine
LBR> LBR LBR11RT/LI           -> LBR --*FATAL*-Bad library header
LBR> LBR SYN/LI               -> LBR --*FATAL*-Bad library header
LBR> LBR SYN2/LI              -> LBR --*FATAL*-Bad library header
```

`LBR11RT.OLB` is `LBR11REF.OLB`. Same bytes, different creator. Native
LBR will not open it. `SYN2.OLB` is `SYN.OLB` padded to a whole number of
512-byte records, in case the short tail mattered; it does not.

So **the header fix is not the blocker**, and no amount of correcting
the header will change that. What follows is the wrong inference drawn
from it, and the right one.

The wrong inference, which is what this section originally concluded:
that FTP STOR is the blocker and a library can only be put on the target
through the SMB share. STOR is not the blocker. STOR in **block mode**
works. The blocker was that STOR had been running in byte-stream mode.

The download direction looked fine for a different reason: `DEUNA.MLB`
reads cleanly through this tool's own reader because a reader does not
care whether the bytes it was handed arrived as a Files-11 block file or
a stream. The bytes were still wrong for anything that opens the file
through RMS.

#### What actually differs: block structure, not bytes

RSX FTP moves a file either as a byte stream or preserving Files-11
**block structure**. A library is the second kind. `TYPE I` sets the
data representation and says nothing about structure; `BLOCK` is the
server's own command for the structure, and it answers

```
BLOCK -> 200 BLOCK structured files enabled.
```

`STRU`, by contrast, is a decoy here: the server replies `200 STRU F ok.`
to both `STRU F` and `STRU R`, so it is accepted and ignored. The only
working switch is `BLOCK`, and it has to be sent after `TYPE`, because
the server reads the next token as the type.

The same file, both ways:

| `LB:[SCRATCH]LBR11REF.OLB` | bytes | |
|---|---:|---|
| FTP, `TYPE I` (stream) | 2048 | tail is `0xFF` padding |
| FTP, `TYPE I` + `BLOCK` | 1554 | matches the SMB share exactly |
| SMB share | 1554 | |

The SMB mount always uses block structure for non-text files, which is
why the share has been the one route that worked.

#### What LBR does with the header on read

`LBRRLH.MAC;1` raises E$R09 "Bad library header" from exactly two
checks, and they are the first two bytes:

```
	CMPB	#TY$,(R1)+	;VALIDATE HEADER RECORD.		;**-2
	BLO	10$		;BRANCH IF BAD TYPE CODE
	CMPB	#ID$,(R1)+	;ID BYTE OK?
	BNE	10$		;BRANCH IF NOT O.K.
```

Both of ours are right (type 0, ID 2). So the bytes LBR is being handed
are not the bytes we wrote — which is consistent with `$RDLHD` reading a
512-byte record through an FCS whose file organisation FTP did not set up
the way LBR's does. That is what turned out to be true, and the fix is
`BLOCK`.

### L$LA is now fully explained, and the handoff was half right

`LBRFLA.MAC;1` `$FIXLA` computes it:

```
	MOV	F.HIBK+2(R0),R5	;GET FILE SIZE IN BLOCKS
	SUB	L$NX,R5		;GET FREE BLOCKS
	INC	R5		;FUDGE FOR LAST BLOCK
	...		;shift left nine, i.e. times 512
	SUB	L$NX+2,R5	;COMPUTE FREE BYTES IN LAST BLOCK
	SBC	R4
	MOV	R4,L$LA		;AND STORE VALUE
	MOV	R5,L$LA+2	;DOUBLE PRECISION
```

so `L$LA = (allocated_blocks - L$NX_vbn + 1) * 512 - L$NX_byte`.

The word order is the part the audit gets wrong. `$FIXLA` builds a
32-bit result across R4:R5 with R4 high and R5 low, then stores **R4 at
L$LA and R5 at L$LA+2** — high word first. That is the reverse of L$NX,
which stores VBN first. Every native library shows it:

| Library | hi at 38 | lo at 40 | formula predicts | |
|---|---:|---:|---:|---|
| DEUNA.MLB | 0 | 492 | (18-18+1)·512 − 20 = 492 | match |
| LBR11REF.OLB | 0 | 49664 | (100-4+1)·512 − 0 = 49664 | match |

LBR11REF's 49664 also settles the allocation question: `/CR` with the
size parameter left empty allocates the manual's default 100 blocks, so
the file is 51200 bytes allocated and FTP's SIZE of 2048 is the used
length, not the allocation. `LBR /LI` printed "File space available:
24832 words", which is the same 49664 bytes.

So: audit offset 38 size 4 is correct; the *order within it* is what the
audit does not say, and a writer that follows L$NX's convention will put
the value in the wrong half.

### The transfer route that works

**Block-mode FTP.** `TYPE I` followed by `BLOCK`, then the transfer.
Both directions, both kinds of library:

```
LBR> LBR SYNBL/LI        -> Directory of file SYNBL.OLB;1
                            Object module library created by:  LBR V06.00
                            Last insert occurred 0--00 at 00:00:00
                            MNT entries allocated: 64; Available: 61
                            EPT entries allocated: 64; Available: 64
                            File space available: 00000 words

                            LBR11A
                            LBR11B
                            LBR11C

LBR> LBR LBR11FB/LI      -> Directory of file LBR11FB.OLB;1
                            Object module library created by:  LBR V08.00
                            Last insert occurred 20-DEC-26 at 00:25:34
                            MNT entries allocated: 64; Available: 64
                            EPT entries allocated: 64; Available: 64
                            File space available: 24832 words
```

`SYNBL.OLB` (1904 bytes) is this tool's own writer's output. `LBR11FB.OLB`
is a copy of a native library that had been downloaded in stream mode.
Neither is special; the upload mode was the only variable, and it
accounts for every failure recorded above.

This is the route to use. It is also the route the extension already
takes for the one binary transfer it does — see the note below.

#### The SMB share, as a second route

`//system@target.example/lb` is mounted at `~/net/target.lb`, and
`~/net/target.lb/scratch` is the target's `LB:[SCRATCH]`. Writing a file
there with `dd` and opening it with native LBR works too:

```
LBR> LBR LBR11SM/LI      -> lists fine          (a copy of the native library)
LBR> LBR SYNSM/LI        -> lists LBR11A/LBR11B/LBR11C
```

Two ways to move a library, agreeing on the result, is worth more than
either alone. The share is the slower and fussier one (see the notes at
the end), but it does not depend on remembering to send `BLOCK`.

#### What this changes for the extension

`src/core/macroHarvest.ts` already sends `TYPE I` and then `BLOCK`, so
the harvest path was correct all along. Confirmed against the target:

| `LB:[1,1]RSXMAC.SML` | bytes | SHA-256 |
|---|---:|---|
| FTP, block mode | 156516 | `2f87af09...` |
| `~/Source/rsx11m-tools/mlb/rsxmac.sml` | 156516 | `2f87af09...` |
| FTP, stream mode | 156672 | `17b14e2b...` |

The stored copy is the block-mode one, byte for byte, and decodes as a
valid macro library (`L$TYP` 1, `L$ID` 2, `L$ES` 0, `L$MS` 8, 512
modules). It is not corrupted, and the note in memory that says so was
wrong.

The reason it looked corrupted is that the harvest had been re-run.
Ten copies of this one file are on this machine and they do not agree:

| SHA-256 (first 8) | bytes | where | |
|---|---:|---|---|
| `2f87af09` | 156516 | macro11 test libraries ×2, two project libraries | correct |
| `17b14e2b` | 156672 | rsx11m-ftp, vscode-rsx11m/DEC/MLB | stream mode, padded |
| `fc8bbe58` | 140945 | four project libraries | unidentified damage |

The split follows the fix: `b407f3c`, which added `TYPE I` + `BLOCK` to
`macroHarvest.ts`, is dated 2026-12-19, and the only two harvests dated
after it are the correct ones. The four `fc8bbe58` copies are from
October. Their exact damage is not identified -- it is not CRLF collapse
(the file contains no CRLF at all) and not NUL removal -- and it does
not need to be, because they are simply stale. Re-harvesting overwrites
them.

`src/remotes/transfer.ts` sends `TYPE A` and never `BLOCK`, but every
call site through it is a text artifact — `.MAC` sources, `.LST`
listings, `.MAK` files. No binary goes down that path today. It is
worth a comment saying so, because the next binary that does will fail
in a way that looks like a server fault.

#### Every header field I blamed is innocent

Native LBR accepted all three and simply printed them:

| Field | Host value | What `LBR /LI` printed |
|---|---|---|
| L$VER | c13c | `created by: LBR V06.00` (native prints V08.00) |
| L$DAT | zero | `Last insert occurred 0--00 at 00:00:00` |
| L$LA | zero | `File space available: 00000 words` |

Ugly, but not fatal. The version string is worth decoding at some point —
c13c reads as V06.00 and c18c as V08.00, and LBRDF calls it
"CREATED BY LBR VERSION V-RRRRRR" — but nothing rejects it.

#### Native extraction is exact

```
LBR> LBR EXA.TXT=SYNSM.OLB/EX:LBR11A
```

for each of the three modules, then rebuilt with this tool's own
`library_module_to_object`:

| Module | native /EX | rebuilt | original .OBJ | |
|---|---:|---:|---:|---|
| LBR11A | 110 | 131 | 131 | identical |
| LBR11B | 126 | 150 | 150 | identical |
| LBR11C | 78 | 93 | 93 | identical |

`/EX` writes the library's own record form, `[2-byte length][payload]`,
not the formatted-binary framing, which is why the raw lengths differ by
3 bytes per record. Rebuilt, they are the originals.

### Two operational notes about the share

- `ditto` is refused on it (`Permission denied`) because it sets
  attributes the server will not take. Plain shell writes and `dd` work.
- `dd conv=sync` pads every input block out to `bs`, which silently grew
  a 1554-byte library to 2048. Do not use it here.

One further note about FTP, now that the mode is right: **SIZE still
over-reports.** A 1904-byte block-mode upload shows as 2048 on the
target. That is the padded extent, not the length, and LBR opens the
file correctly regardless — but do not use SIZE to decide whether a
transfer arrived whole.

### Next

Phase C's list and extract items are done, and the transfer question
that blocked them is closed. What is left is the rest of the handoff's
Phase C:

1. **Native TKB linking** against the host-created OLB, by symbol search
   and by explicit `/LB:MOD`, and at least one crypto KAT through it.
   This is now unblocked: the library reaches the target and native LBR
   reads it.
2. **Native mutation** — insert, replace, delete, compress — on a
   scratch copy, which is the only way L$NX and the free-space counters
   get exercised by anything but a read-only path.
3. ~~L$LA in both writers~~ **done, and confirmed against the target.**
   `la_of()` returns the unused tail of the last block as a
   `(high, low)` pair; both writers store it at 38 and 40. Native LBR
   reads it back:

   ```
   LBR> LBR SYNLA/LI      -> File space available: 00072 words
   ```

   1904 bytes is three full blocks and 368, so the fourth block has 144
   bytes unused, which is 72 words. That is the value written. The
   formula and the word order are both right, and the mutation tests in
   (2) now have something honest to run against.
4. **The `.OBJ` input format**, if building libraries on the target is
   still wanted. Least urgent of the four: a finished library can be
   pushed through block-mode FTP or the share.

## References

- RSX-11M-PLUS Utilities Manual, chapter 10, Librarian Utility Program (LBR): figures 10-1 to 10-6 (library header, entry point table, module name table, module header).
- The macro library reader of MACRO-11 (`src/mlb.c`, `src/rad50.c`), from [j-hoppe/MACRO11](https://github.com/j-hoppe/MACRO11) and its ancestors ([shattered/macro11](https://github.com/shattered/macro11), [simh/simtools macro11](https://github.com/simh/simtools/tree/master/crossassemblers/macro11)).
- RSX-11M-PLUS Task Builder Manual (library search by the task builder).
