# link11 design

link11 is a host-native linker: the RT-11 LINK of its origin and, on top of it, a cross task builder for RSX-11M-PLUS V4.6 that reads MACRO-11
objects and native object libraries and writes installable task images, memory maps and symbol files, including overlaid and I/D-space tasks.
This document is how it is built: the ground rules, the architecture and source layout, what is known about the task image and map formats,
the overlay builder, the plan and the tests.  How to use it is in [link11-user-guide.md](link11-user-guide.md); the options are in the manual
page [link11.1](link11.1).

<!-- toc -->

- [1. Ground rules](#1-ground-rules)
- [2. Architecture and source layout](#2-architecture-and-source-layout)
  - [Task builder architecture](#task-builder-architecture)
  - [Source layout](#source-layout)
- [3. Implementation notes by area](#3-implementation-notes-by-area)
  - [Native object libraries (OLB reader)](#native-object-libraries-olb-reader)
  - [Relocation (TKB P5ELM)](#relocation-tkb-p5elm)
  - [Object files in record form](#object-files-in-record-form)
  - [ID tasks, library search order](#id-tasks-library-search-order)
  - [TKB map and /DA](#tkb-map-and-da)
  - [TSK label and header](#tsk-label-and-header)
  - [Symbol files, .STB](#symbol-files-stb)
  - [RESSUP and /CR](#ressup-and-cr)
  - [Default library, supervisor-library APRs and the D header](#default-library-supervisor-library-aprs-and-the-d-header)
  - [TKB command files and drivers](#tkb-command-files-and-drivers)
  - [ssh and sshd command files](#ssh-and-sshd-command-files)
- [4. Overlays](#4-overlays)
  - [Segment tree (oracle MLSG2, SEGDF)](#segment-tree-oracle-mlsg2-segdf)
  - [Symbol scope (manual 4.2.2, 4.2.3)](#symbol-scope-manual-422-423)
  - [Allocation (oracle SGALO, manual 4.2.4)](#allocation-oracle-sgalo-manual-424)
  - [Run-time data the task builder makes (oracle MLSG1/MLSG2, P6STB)](#run-time-data-the-task-builder-makes-oracle-mlsg1mlsg2-p6stb)
  - [More test cases (after the MVP passes the models above)](#more-test-cases-after-the-mvp-passes-the-models-above)
  - [Survey of the oracle ODLs](#survey-of-the-oracle-odls)
  - [The https set against its natives](#the-https-set-against-its-natives)
  - [What the overlay builder does, and how it was checked](#what-the-overlay-builder-does-and-how-it-was-checked)
  - [Full SMSRES check](#full-smsres-check)
  - [Task image verification](#task-image-verification)
  - [Overlay symbol scope](#overlay-symbol-scope)
  - [HTTPS model check](#https-model-check)
- [5. Plan: the phases](#5-plan-the-phases)
- [6. Testing](#6-testing)
  - [Test collateral](#test-collateral)
- [References](#references)

<!-- /toc -->

Contents: 1 ground rules, 2 architecture and source layout, 3 implementation notes by area (libraries, symbol files, map, task label and header,
supervisor libraries, command files), 4 overlays, 5 the plan, 6 testing, references.

## 1. Ground rules
- RT-11 behaviour stays behind its own backend; existing `tests/` and `unittests/` must keep passing.
- RSX code goes in new files where possible, to keep merges from `upstream` easy.
- DEC TKB sources are behavioural references only; write original code. Keep LGPL-3.0 and credit upstream.
- Native TKB on a disposable RSX-11M-PLUS system is the final oracle. Never overwrite installed tasks.
- Unsupported switches must give clear errors, never be silently ignored.

## 2. Architecture and source layout
Object reader, LBR reader, module selector, link model, allocation passes, target writers (RT-11, RSX).
Map and STB writers read the finished model and never mutate linker state. Use wide host arithmetic,
separate virtual/physical addresses, and track address space per symbol.
Start in `pass1.cpp` and `rld.cpp` (formerly `process.cpp`): `process_pass1_gsd_item_psecnm`, `process_pass2_rld`, `process_pass2_rld_complex`,
`process_pass_map_output`.

### Task builder architecture

Preserve RT-11 behavior behind its own backend and regression suite.
Separate these responsibilities:

1. Validated DEC object-record reader (formatted binary host streams and any
   required native RSX record representation), plus module definitions and relocations.
2. Native LBR reader, independent of a newly generated library's self-check.
3. Module-selection engine (explicit and demand-driven, defaults, weak refs,
   segment context, missing/duplicate symbols).
4. Link model: module, section contribution, section, symbol, relocation,
   overlay segment, region, address space and physical output offset.
5. Target-specific allocation passes: resolve all sizes, map virtual addresses,
   apply relocation, emit a finalized image, then generate map/STB from that model.
6. Target writers: existing RT-11 SAV/BIN/LDA and new RSX image/map/STB.

Avoid having a map writer mutate linker state or perform essential allocation.
Use wider host arithmetic for byte offsets, separate virtual/physical addresses,
and per-space/per-segment ranges. PDP-11 words are 16-bit, little-endian on disk;
some RSX longword formats are middle-endian. Numeric command arguments are
octal by default as TKB specifies, decimal with period where supported.
Never assume that an address value alone identifies a symbol's address space.

#### RSX TSK output

Implement the documented and observed label block group (task/region metadata,
task name, partition, task flags, PC, size/limits, LUN assignments, optional
load list), optional checkpoint storage, fixed/variable task header, stack,
root sections, and optional overlay/descriptors. Use LBLDF/HDRDF and modern
INSTALL as the wire-format ABI. Determine which fields TKB sets versus INSTALL
initializes. Verify block rounding, initial PC/SP, task-region/page lengths,
header size, memory growth and any overlay physical block locations against
reference tasks. Do not bolt a label block onto an RT-11 SAV; section allocation
itself differs. Handle contiguous Files-11 executable-file allocation during
deployment (not in the host image writer).

#### I/D-space and overlays

I- and D-space can use separate 16-bit virtual address values; map I/D PSECTs,
header/stack, APRs/windows, region sizes, image ordering and cross-space relocations.
A larger flat buffer is insufficient. Classify RO/RW separately from I/D. For
non-overlaid and later overlaid I/D tasks, compare actual native task images.
Implement ODL (.ROOT, .FCTR, .NAME, .PSECT, .END, tree operators and indirect files)
and segment-scoped symbol lookup before creating autoload vectors/segment descriptors.
Reuse the target's established overlay runtime/linkage conventions; test nesting,
sibling reuse, callbacks and data placement rather than merely comparing total sizes.

### Source layout

`src/process.cpp` (4,131 lines) was split by pass, with no change in behaviour (task images are byte-identical, 102/102 tests):

| File | Contents |
|---|---|
| `process_internal.h` | the includes and the declarations the pass files share |
| `objformat.h/.cpp` | object-format constants (GSD, RLD, complex relocation), item names, section-name strings |
| `passstate.cpp` | state shared by the passes (current module, overlay definition and reference maps) and the overlay-path helpers |
| `pass1.cpp` | pass 1: GSD items, symbols, PSECTs, transfer address, end of pass 1 |
| `pass15.cpp` | pass 1.5: library processing (`.OLB` and RT-11 libraries), library module list |
| `olbsearch.cpp` | native `.OLB` search: which module a library supplies for an undefined global |
| `stbimport.cpp` | `.STB` symbol-file import and supervisor-mode library vectors |
| `passmap.cpp` | map pass helpers: section and symbol bookkeeping, map headers |
| `alloc.cpp` | memory allocation (`process_pass_map_output`), overlay table sections |
| `rld.cpp` | pass 2 relocation (RLD, complex relocation) |
| `pass2.cpp` | pass 2: TEXT, GSD, library pass 2, initialisation |
| `pass2done.cpp` | LDA output and the end of pass 2 |

The other files are unchanged: `main.cpp` (options), `tables.cpp` (symbol table), `tkbmap.cpp`, `tsk.cpp`, `tkbcmd.cpp`, `odl.cpp`, `ovl.cpp`,
`ovltab.cpp`, `olb.cpp`, `stb.cpp`, `filespec.cpp`, `tkberror.cpp`, `util.cpp`. The next step of the refactor is to give each file a class (state
plus methods) instead of free functions over globals; start with `passstate.cpp` and `olbsearch.cpp`, which own the most private state.
`pclink11.vcxproj` and its `.filters` list every source file now but have not been built with MSVC.

## 3. Implementation notes by area

What was established while building each part, with the oracle source or manual rule it follows.  Dates are the days the measurement was made.

### Native object libraries (OLB reader)

- `src/olb.{h,cpp}` reads native object libraries the way MACRO11's `mlb.c` reads macro libraries:
  header, MNT and EPT tables, module extraction (18 byte module header, length-prefixed records
  rebuilt as formatted binary). Damaged libraries are rejected with a message.
- Linking: after pass 1, undefined globals are looked up in each native library's EPT and the module
  is appended as an input entry named `LIB(MODULE)`, until nothing more is found (TKB behaviour).
  Weak and duplicate-allowed symbols do not pull modules.
- Check: `fixture_dnsupd_libraries` links DNSUPD with the native SYSLIB, IPLIB and BQTLIB and compares
  the modules pulled with the native map (65 modules; link11 also reads six absolute-symbol-only
  modules the native map does not list; `.ODCVT` is the `/DA` backlog).
- Not yet: `/LB:` module selection, `/SS`, `/FU`, library search order beyond command-line order.

### Relocation (TKB P5ELM)

- Byte RLDs (command bit 0200) now store one byte and warn on truncation (E$R27).
- LOCDEF/LOCMOD inside an RLD block now move the address for the entries that follow (CRADR in P5ELM);
  the target may be in the pending text block or already in the image. Test: `locdef.obj`,
  made by `link11/tools/make_locdef_obj.py` (macro11 does not emit this form).
- Complex relocation now follows P5ELM: DIV signed and truncating toward zero, divide by zero a warning
  and 0 (E$R72), stack underflow and a store with other than one item an illegal format, 24 stack items,
  opcode 021 and RLD type 020 (resident library bias, 0: no resident libraries). Test objects from
  `link11/tools/make_complex_obj.py` (macro11 cannot make the edge cases).

### Object files in record form

- The block copies in the RSX11M system files (`EXTERNAL_TEST_FIXTURES`) are the true record form. `link11` now reads such
  object files (`olb_record_file_to_object`): all 33 `.obj` there convert to well-formed formatted binary.
- All 168 native `.olb` files there open and every module and entry point resolves (swept once; the
  five fixture libraries are in the unit tests).
- DNSUPD linked with the oracle `odtid.obj` pulls exactly the library modules of the native map
  (plus six absolute-symbol-only modules the map does not list).
- Blocked on smbd bug 4 (a bug in the SMB server): objects read from the mount are still
  concatenated; the oracle copies stand in for them.

### ID tasks, library search order

- `--id` (TKB `/ID`) allocates instruction and data sections in two address spaces. The ASECT and the
  bottom address (`-b`) are common; the D space starts with a 512-word stack; each space's sections
  follow in order. The output file is the I image followed by the D image, in whole blocks (the native
  task is the same behind its 2-block header). Text of an absolute section goes to both images.
- With `--target=rsx11m`, PSECTs are allocated in RAD50 order of their names (the blank one first), as TKB
  does, instead of the order of first appearance.
- Section length rounding follows TKB (PRCLM, SCTNME): instruction sections are rounded to a word; data
  sections of an ID task are not; a task without `--id` has no data space, so all its sections are
  rounded. (This explains `DATA` rounded in `testmd5` and `TEXT` not rounded in `dnsupd`.)
- Native library search order (P3LBS; reproduced from the DNSUPD map with 0 order violations): for
  each library in command line order the reference list is the undefined globals in RAD50 order;
  a module found is taken at once and the globals it leaves undefined are appended to the list in
  the order of its GSD.
- `fixture_dnsupd_image` links DNSUPD (13 modules, the native ODT, IPLIB, BQTLIB, SYSLIB) and compares
  I (12578 words) and D (4837 words) with the native task: all equal, apart from TKB-created words
  (task label in low memory, initial stack words, two ODT words) and one constant from a different
  IPLIB version, which are listed as exclusions in `image-check.json`.
- Not done for ID tasks: the task header, the map (module lines, I/D limits), `/DA` debugging aid
  switch, LDA/BIN output.

### TKB map and /DA

- With `--target=rsx11m` and `--map`, `src/tkbmap.cpp` writes the task builder layout: 60-line pages with a 5-line
  heading, the task and stack limits, I/D limits and disk blocks, the memory allocation synopsis (sections in RAD50
  order with a line per contributing module: title, ident, file) and the global symbols in blocks of 7 columns.
  `fixture_dnsupd_image` compares our DNSUPD map with the native one line by line (page title, date, file versions
  and TKB's statistics are not compared): equal.
- Rules read from the oracle: task address limit = end rounded up to 4 bytes, -1; image size = end rounded up to
  64 bytes, in words; disk blocks start at 2 (2-block header). A task without `--id` has the 512-word stack
  below its first section (`-b 264` replaces the old `-b 1264`).
- `--da` (TKB `/DA`): BLDSG adds `LB:[1,1]ODT.OBJ` as the last element of the root with SW$DA; PRCLM XFRADR keeps
  its transfer address in `$ODTAD` instead of `$XFRAD`; HEADR starts the task at `$ODTAD` with R0 = program start
  and R1-R2 = task name; MPONE prints `ODT xfr address`; P4MAL makes `.ODTL1`/`.ODTL2`, the ODT LUNs. link11 does
  not add ODT.OBJ yet: name it on the command line (a module named ODT*) with `--da`.
- Symbols of the system library: an absolute symbol is listed only if a module other than the ODT refers to it
  (TKB: SW$MA in the default library switches, SY$EXC); the task header symbols are always listed.


### TSK label and header

`src/tsk.cpp` writes the RSX task file: a 2-block label (block 0 task data, block 1 the LUN table), then the I image
whose first bytes are the task header (at the base address, 0 unless /PR:n, /AC:n or PAR gives one), then the D image of an ID task.
Layout from `HEADR.MAC`, `TABLS.MAC` and Appendix B of the Task Builder manual; verified byte for byte on DNSUPD (ID, DA, UNITS=4) and,
apart from the stub modules, on TESTMD5.

* Header size = 076 + 4*NLUN + 16*windows + 20 (windows = task windows + library windows). The register save area is the last 14 bytes before the guard word.
  R3/R4 hold the ident words (the map's Identification); R0-R2 (name, program start) only with the debugging aid.
* ID tasks move the variable part of the label down by 0340 bytes and add the D space words.
* LUNs: defaults SY1-4, TI, CL up to UNITS (default 6); then automatic ones for symbols found in the task, in order:
  `.USLU2`=SY (IPLIB RESLUN word, "a LUN not otherwise used by the program" per tcpipdoc 13.2.3; seen only in DNSUPD), `.ODTL1`=TI, `.ODTL2`=CL
  (ODT manual: default LUNs 7 and 8), `.MOLUN`, `.TRLUN`. Each patches its LUN number into the word at the symbol.
* Label word 0404 (+0340 for ID) is `$APRMP`, the APR bitmap: one bit per 8 KB of the D space (I space if none).
* Still the default: UIC [1,1], partition GEN, `H$IPS` 0174017, label word 0774 = 0401.
* Not link11 differences (checked against HEADR and INSLB): a native task that has been installed or RUN differs from the fresh TKB
  image in the header only. HEADR writes `H$IPS` 0174017 and leaves the header LUN table (H$LUN) blank; ASG goes to the label
  block (L$BASG), which link11 fills the same way (checked for wrmd and the bp2c tasks: ti:13:15, sy:5..12, sy:3:4 ...).
  INSLB sets `H.IPS` to 0170017 (mapped system) and fills H.LUN from the UCBs, and writes the header back to the file.
  So 0170017 and the DU/TI names in the header of a native image on the target are install-time, not link-time.

Todo (TKB options not yet supported): `STACK`, `UIC`, `ASG`, `GBLXCL`, `GBLDEF`, `WNDWS`, `CMPRT`, `SUPLIB`, `RESSUP`, `LIBR`, `COMMON`, `RESLIB`
(resident libraries and commons: library request entries in the label, window blocks, supervisor-mode libraries with `/-HD/LI/PI/-CP`, `TS$SUP`),
`/FP`, `/-MM`, `/SS`, `/SV`, and the `.TKB` command-file syntax. Next samples: crpshd, crpsmb, crpssh, crptls and tstpsv.

Windows: the header holds `$MXWND` (library windows) + task windows blocks of 16 bytes and the count word; the label's `L$BWND`
low byte counts only the task's windows, each library having a 14-word request entry at `L$BLIB` (`TaskLibraries` in
`tsk.cpp`, not yet filled: needs RESSUP, SUPLIB, COMMON, LIBR). Checked on TSTPSV and TSTAEXSU (PM, RESSUP: header 0212, 2 windows).

### Symbol files, .STB

`src/stb.cpp` reads a task builder symbol file: a GSD-only module (MODNAME, IDENT, the psect, one type 4 definition per symbol, 0110 absolute or 0150
relocatable; `$CMPCS`-type items of supervisor libraries have type 8). The copy through the SMB mount has the record counts removed (a type word, then 8-byte items); the
formatted binary form is accepted too. `--ss FILE` (TKB `/SS`) takes only symbols that are still undefined, in command order with the libraries; a plain `.STB` gives all
of its symbols. They become an absolute module (`FILE.STB(MODULE)`) so the symbol table, the map and the image work unchanged. Test: `stb_symbols` with the RNDRV STB.
Not yet: relocatable symbols of a resident library STB as such (they are taken as absolute values), writing an STB in this format (`--symbol-table` still writes the RT-11 form),
`RSXVEC.STB` itself (not found in the sample trees).

Resident libraries and commons (user note): a task that references a common or a supervisor-mode library takes the library's symbols from its
STB file, and the library request entry from its TSK label, both found by the name given to `RESSUP=`, `SUPLIB=`, `COMMON=` or `LIBR=` (`CRPSMB/SV` is CRPSMB.TSK and CRPSMB.STB).

### RESSUP and /CR

`--ressup`/`--suplib`: the vectors, the label request entry (a copy of the library label with flags 014, the date and the window word) and the default
APR allocation are verified against tstcmk (7 vectors, `$$SLVC` 000070, entry identical) and the label of tstsesu (two libraries, APR 3 and 2).
A task that only refers to a supervisor library does not get flag 010 (that is the flag of the library itself). Not done: the `SYSLIB` psect line
of the library in the map, the `$$RESL` modules (they come from SYSLIB), the order of the vectors (native is not the STB order), `RESLIB`/`RESCOM`/`COMMON`.
`--cross-reference`: layout checked against the native CRF listings of the crypto tasks (`.vscode/rsx11m/targets/<host>/debug/*.MAP`), 52 symbols a page.

### Default library, supervisor-library APRs and the D header

Checked against the TKB sources (P2POP APRAL, P2OPT RESSUP, IODAT) and the native tstcmk and tstaexsu tasks.

- Default library: when `LB` is set (or `--dl FILE`), `LB:[1,1]SYSLIB.OLB` is searched last for undefined symbols. Modules it
  pulls are hidden from the map unless `--map-all` (SW$MA).
- A task with a supervisor library has $SYSTM 4 and the extended label, like an ID task. A non-ID task also gets `$APRSP`
  (the byte after `$APRMP`): the APRs from the library's SA to its top address.
- The D image of an ID task starts with a copy of the header. The words ident2 and 2 are at the top of the stack.
- `$$SLVC` vectors are in the order the modules reference the symbols.
- tstcmk (ID, RESSUP) now matches the native TSK except the date words (2 words in the label); tstaexsu (PM, RESSUP) matches
  except the date. The word at 0360 was the RT-11 core bitmap (SysCom 0360) written into the task image; it is now RT-11 only,
  and the testmd5 fixture no longer excludes 0360.

Checked against HDRDF/LBLDF, HEADR (register save area, stack words, label table), LOADR (H.IPS low byte 017, H.HDLN, H.WND
and H.GARD recomputed from H.NLUN) and $LDDRV (driver: no-header flag, base APR 5, load size = max size, text from L$BHRB).
Written since: ODTV=/TSKV= (H.ODVA/ODVL, H.TKVA/TKVL), UIC=, /SL, /CM, /-FP (`--odtv`, `--tskv`, `--uic`, `--slave`, `--compat`,
`--no-fp`; no native sample uses them, so they follow P2OPT/HEADR/LBLDF only). Not yet written: /EA, L$BROL, L$BSEG for overlays.

Oracle samples for the new header options (RSX-11M V4 images in the system files' extracted/003054, built by the .BLD files in 001020):
- `TSKV=sym:n`: n is decimal words and H.TKVL is 2n bytes (pat, crf, mou, ufd `:10` give 024; vfy, pip, dsc `:7` give 016).
- `/SL`: crf (`/-FP/CP/SL`) has label flags 04001, so TS$SLV is 04000.
- `UIC=[1,1]` (ufd) gives H.CUIC = H.DUIC = 0401. Without UIC= the header carries the UIC TKB ran under (0424 = [1,20] in
  most of the set); link11 defaults to [1,1].
- /-FP gives H.FPSA zero in these images. TKB.txt 6.1.10: the default is /-FP on RSX-11M and /FP on RSX-11M-PLUS; link11
  targets M+ V4.6, so /FP is the default (the native smb and crypto tasks all have H.FPSA set).
- No sample uses /CM or ODTV=; those two follow the manual and source only.

/PR:n, /AC:n and /-IP (checked against the native testentr, smbd and smbacp and P2POP):
- n is octal, 0, 4 or 5 (default 5; the first APR). n = 0: ordinary mapping from address 0, no exec APRs (smbd, /PR:0: APR map 037,
  label flags 02401). n >= 4: base address n*020000; the APR map is APRs 0..n plus 0200, the I/O page (testentr, /PR: 0277).
- 0200 is set for /PR and for /AC alike; /-IP leaves it out and sets label flag 020 (smbacp, /AC:5/-IP: 077, flags 020521).
  link11 used to set 0200 for /PR only, which gave the right smbacp map for the wrong reason.
- Still open for smbd and smbacp: the TKB command file (`.TKB`) is not read, so STACK=, WNDWS=, ASG=, GBLDEF=, GBLXCL= and the
  ODL overlay trees are not yet available; /SB is not implemented: it is TKB slow mode, not an image attribute (see "Native TKB switches link11 does not have" in
  CLI.md). Note for the rsx11m.build.json to makefile converter (vscode-rsx11m tools/mkcross.py, not changed here): drop `/SB`
  (and any other slow-mode or TKB-internal switch) when it builds the link11 command line.

### TKB command files and drivers

- Root-only ODL task `tstrsp` against the native task (objects read from the mount, built after the native task): the TSK differs in 7 words.
  Two are the date words; four are two swapped supervisor vector entries (HMACSF/HMACSI: the mount `SMBSIG.OBJ` of Dec 20 lists the
  references in the order SI, SF, SU, the native task of Dec 17 took SF, SI, SU); one is the word at `$$OVDT+12` (W$KLUN), which the native
  `SYSLIB.OLB;3` OVDAT has and the mount `;1` does not. The map has the same sections and addresses. The global symbol list has 26 more
  symbols (UX*, SM*, LD$SM), which the mount CN*.OBJ (Dec 18) define and the native map does not list; smdrv lists the same symbols.
  tstfctrt lists IO.WLB (referenced by TIQIO of BQTLIB, defined earlier by QIOSYM), native does not: the rule for a reference from a
  library module that is not the system library is not known.
- `--tkb FILE` (command file reader, `src/tkbcmd.cpp`) and `--odl FILE` (the ODL is parsed into a tree, `src/odl.cpp`; root-only trees are linked, overlay segments are fatal until the
  overlay builder). Verified on the
  native smb and crypto builds: tstrgn (TSK differs only in the date words), smdrv and rndrv (TSK differs in one date or time word;
  map identical except the file versions TKB takes from the disk and the statistics; STB the same 96 symbols and size).
- Fixed on the way: the first free address of a task is after its header and FP save area (`tsk_first_free`); an ASECT length of
  177776 is not an extent; an out of range text block is an error (it overran a buffer); a LOCDEF/LOCMOD RLD no longer reads the
  text buffer; the map prints the partition, the base and sizes from the base, and omits the stack, xfr line and a blank for `-HD`;
  `EXELIB` absolute symbols are listed only if referenced, like `SYSLIB`; the symbols of a `/SS` symbol file are listed.
- Open: tstrgn's `IO.RAD`/`IO.STP` (the later definition, from IPLIB, is the one native TKB lists); STB order of relocatable
  symbols; `LIBR`/`COMMON`/...; the overlay description. mkcross.py (vscode-rsx11m) is not changed yet: it should write `link11 --tkb`
  lines, drop native-only switches such as `/SB`, and map `.cmd` and `.tkb` alike.
- `SUPLIB=name:[-]SV[:apr]` (colon form) is read; a bare name is in `LB:[1,1]`. The supervisor libraries are put before the first `/LB`
  input and searched again after each library, so entry points a later library module needs (`$EDMSG` from `FMT`) come from the
  supervisor library, not from SYSLIB. `/DA` takes `LB:[1,1]ODT.OBJ` (`ODTID.OBJ` for an ID task) when no ODT module is an input.
  The `Disk blk limits` line has a blank line before it only for an ID task.
- The FSREXT riddle is solved. The FCSFSL library is built with `GBLINC=.FSRCA` (oracle: `fcsfs0bld.bld`, the TKB option help
  `tkbopt.hlp`): the symbol goes into the library's STB as a global *reference* (flags 0100, no definition bit) after the
  definitions. A task that takes symbols from the STB gets that undefined reference, and SYSLIB satisfies it with `FSREXT` (its
  source says it is "pulled in by a reference to FCSRES which includes a reference to .FSRCA"; it defines `.FSRCA` and enlarges
  `$$FSR2` by 0400 bytes). The STB reader keeps such references (`Stb.references`) and the module made from the STB declares them, once.
  tstlfile and tstfctrt now match native: the image limits, ODT address and symbols are the same; the TSK differs in the date
  words and, because the mount's `tstlfile.obj` is not the object native TKB read (its TEXT is one byte different), in a few bytes.

### ssh and sshd command files

Sources: the ssh sources and `LB:[ssh]`, `LB:[sshd]` on the mount (12 + 6 command files). Compared with the smb set they add: the `VSECT`
option, `RESCOM=name/RW`, a `/RW` access switch, an overlay description (`sshd.odl`, last), `/MU` with a read-only disk region, `/IP`,
and an `/LI` library with `/SS` symbol file inputs (`sshcom`). Correction: the smdrv label I called "date words only" also differed in
the size words 012-020, which native computes from the real image end, not from the PAR size.
- Fixed: label size words from the real image end; a library has no task name without `TASK=`; a position independent task adds its
  base APR to the APR bitmap; the STB of a library has its own psect item (name of the module, flags 0162, size), the completion
  routine item (type 8) if `CMPRT=`, offsets from the library base (flags 0150), relocatable symbols sorted before absolute ones.
  `sshcom` TSK, STB and map now match native (date word, file version aside).
- Done (commit 215a3fc): `VSECT` (virtual section, mapped array area, L$BOFF, "Mapped array area"/"Total task size"/"Task extension" map
  lines); supervisor library APRs (RESSUP before SUPLIB from the top, explicit `:apr`); one vector module for all supervisor libraries,
  the vectors numbered by the first reference across the libraries; the `/MA` map lists every library symbol; the set-limits RLD
  (INIDM `$FRHD`) is the task end (D space for ID) rounded to 4. sshitest, tstfctrt, testmap match native except the date words
  (testmap also one word: module name in the mount object).
- To do: `RESCOM/RESLIB` with `/RW`, `/IP`, `/MU` and multi-segment overlays (sshd.odl).
- `/MU` (TKB.txt 3.2 "Example 5", checked on the native `ssh`): done. The read-only sections (RO psects) are allocated apart, per space, at the top
  APRs: the region is the sum of the sections rounded up to 512 bytes, based at `0200000 - APRs * 020000` (ssh: I 100000-167777, D
  160000-172777, PRG xfr 100000); the read/write sections are allocated as for any task from the header. The disk image is label, RW I, RW D,
  then RO I, RO D. Map: `R-O disk blk limits`, `R-O mem  limits`, 2 windows a space, `Task Address limits` of the I space with the read-only
  region. Label: two blank request entries first (the I and D regions), L$BMXV with the region, L$BROB, L$BROL (0366+shift) and the D size at 0730,
  `$APRMP` with the APR of the D region. Header (D copy of an ID task): PS 0170017, the LUN table, the task name in R2/R1, R5 0.
  `ROPAR=` is not stored in the image (not read yet). Not reproduced: the window block words in the header (TKB internal pointers; INSTALL
  sets them) and one word before the register save area. `/IP` is the default (`--io-page` undoes `--no-io-page`). ssh.tsk: same size, the
  date words and the window blocks differ.
- Same-named library psects (both supervisor libraries are `SYSLIB`) are one line of the map, the bigger one; library searches take the
  supervisor libraries first for the references of every module just pulled in (`.GCML` of SYSLIB needs `.CSI1` of FCSRES).

## 4. Overlays

Sources of truth: TKB manual (`TKB.txt` chapters 4 and 5, the map format of chapter 7) and the oracle (RSX-11M-PLUS TKB sources,
`catalog/extracted.rsxv32/031010`). Nothing here is invented; each rule names where it comes from.

### Segment tree (oracle MLSG2, SEGDF)

- Descriptor links: `S$GDWN` parent, `S$GUP` first child, `S$GNXT`/`S$GPRV` siblings (circular list). `PCTRL` walks the tree in
  pre-order (a segment, then its children, then its next sibling): the order of allocation, of disk blocks and of the map.
- `,` inside parentheses makes siblings (an overlaid group); `-` concatenates: the right operand becomes the *child* of the left
  (`GNDASH` links the new descriptor up from the current one). A name or the first file name names a segment that has none (`GNFILE`,
  `GNSEGN`); `.NAME` flags `SG$GBL`, `SG$DSK`.
- `*` sets the autoload bit of the segment (`S$GSTS+1`), of a section (`CS$ATL`) or of a file (`SW$AL`); `!` makes it resident
  (`SG$RES`, a window descriptor is allocated, `$TSKWD`). Co-trees: the top-level commas of `.ROOT` (`GNCOMA`).
- `$NUMSG > 1`: the path list and the segment list are allocated. The undefined symbols `.NOVLY` (always) and `$AUTO` (if any autoload)
  are entered in the root (`MLSG2` label 22).

### Symbol scope (manual 4.2.2, 4.2.3)

- A module may refer to a global defined on a path through its segment: its own segment, the segments toward the root, and those
  away from the root; co-trees last. Same name on separate paths: allowed unless referenced from a common segment (ambiguous);
  twice on one path: multiply defined. Segments are processed farthest from the root first.
- Default library (second pass): the search is restricted to the segment, the segments on a path through it, and the root; from the
  main root all segments. `/FU` removes the restriction.

### Allocation (oracle SGALO, manual 4.2.4)

- Root: header + stack, then its sections. Every other segment: load address = `S$GVAD(parent) + 1`, the virtual top of its parent
  (`S$GVAD` = rounded top bound, 4 byte boundary); top = load address + the segment's own length; a co-tree root gets a free APR.
- Disk: `BLKAL` hands out blocks in `PCTRL` order from `$RLBLK`; the root comes first. `S$GLNG` is the length read from disk.
- Local program sections are allocated in the segment that declares them; a global one in the segment nearest the root on a common
  path (`CSREL` relocates the sections of the segment).
- Windows: `$NUMWN` + library windows at most 8 (16 on M+), else error 86 (emitted by `tsk.cpp`).

### Run-time data the task builder makes (oracle MLSG1/MLSG2, P6STB)

`$$ALVC` autoload vectors (`$$ALVI`/`$$ALVD` for an ID task), `$$SGD0/1/2` segment descriptors, `$$RGDS` region descriptors, `$$WNDS`
window descriptors, `$$OVRS`, `$$RTS/$$RTQ/$$RTR`, with the run-time modules OVFIDL, OVDAT, OVRES, AUTO taken from SYSLIB.
The templates are in `P6STB.MAC`.

#### Status

| Step | State |
|---|---|
| ODL reader and tree (`odl.cpp`) | done |
| Root-only ODL tasks (`.NOVLY`/`$AUTO` references, `$$OVRS` absolute section) | done |
| Per-file segment number in the core (`Globals.SEGNUM`) | explicit library modules use the input segment. Demand searches, including implicit SYSLIB, run in the requesting segment. |
| Autoload vectors (definitions/references tracked, `ovl.cpp`; defining segment and GSD order) | matches SMSRES and testvmem with its native CNVDC version |
| Per-segment symbol scope and visibility errors (E20 etc.) | disk-tree definitions and references work for SMSRES, SMBCLI and ZAPRES. More checks needed for co-tree attributes, global PSECT allocation and /FU. |
| Segment allocation: each segment above the top of its parent (4 byte boundary), local sections per segment | Disk layout done (root I, root D, then each segment I, D in tree order). Shared global PSECTs with a declaring ancestor allocate there. The map shows each contribution in its declaring segment. |
| `$$ALVI/$$ALVD/$$ALVC`, `$$SGD*`, `$$RGDS`, `$$WNDS` sections and their contents | Disk descriptors match native testvmem, nested SMSRES and ZAPRES. SMBCLI also matches native with DAPRES's resident STB records, including the I/D autoload vectors, region, segment and window descriptors. Building resident overlay libraries remains open. |
| Overlay map (overlay description, `*** Segment:`) | done (matches native format) |
| `!` resident overlays, `.PSECT`, `.NAME` attributes, co-trees | to do |

Verification order: testvmem (one autoload segment), then smbcli/smbacp/smsres/smbd, sshd, rmd (`rmdbld.odl`, co-trees and
null segments), httpd (`acme.odl`: `@file`, nested factors) and rsxterm (`rsxterm.odl`).

### More test cases (after the MVP passes the models above)

ODLs with a `.ROOT` directive in the oracle tree (the RSX11M system files): about 28 files in `extracted/001024` (the same set in
`extracted.pidp/001024`), 5 in `extracted/005024`, and single ones in `extracted/131024`, `200200`, `005054`, `httpd`, `telnetd`, `maild`,
`ircbot`, `irc`, `iprmd`, plus the `RSX11M-Plus` examples (the manual's TK1 and OVR/RESOVR). The `.bld` files in `extracted.pidp/001020`
hold the matching TKB command lines. Where a native `.TSK`/`.MAP` exists next to the ODL, it is a byte-level target like the models.

### Survey of the oracle ODLs

All 58 `.odl` files of the oracle tree and the ODLs that the `.bld` and `.cmd` files write with `.DATA` lines (the extension is not always
`.ODL`: `brubld.bld`, `hftresodl.bld`, `slqbld.cmd`, `cedgen.cmd`, `unsgen.cmd` hold ODL text; `.b2s` files only mention it in comments) go
through the reader. Found and fixed:

- a `.FCTR` whose text has a comma outside parentheses is a text substitution: its name is replaced by the text wherever it stands
  (`FILSUB`, `ZEROS`, `FCS`), so the comma separates alternatives of the group or the trees of `.ROOT` that hold the name;
- a line that ends in a hyphen after a comma or an opening parenthesis goes on in the next line (`rmdbld.odl`);
- an `@file` that cannot be opened is E11 (OPEN FAILURE ON FILE), as in MLSG0, not an illegal directive.

Files with no `.ROOT` (`rmsodl.odl`, `ipbp2.odl`, `dapslx.odl`, ...) are fragments for `@` and give E40 when read alone. The `.bld` extraction
takes both branches of each `.IFT`/`.IFF`, so a few give multiply-defined labels: that is the extraction, not the reader. The reader
accepts every ODL of the survey; linking them needs the objects of those products, which only the https set (below) has with natives.

### The https set against its natives

`link11/tools/reframe_obj.py` rebuilds the formatted-binary records of an object read over the SMB mount, where the R.VAR counts are gone: from
count words if they are still there, from the CR LF separators of BASIC-PLUS-2 objects, or from the module structure (GSD, ENDGSD, TXT/RLD,
ENDMOD; an RLD must not reach past the preceding TXT). All 162 objects of `https/` reframe. Each of the 42 `.tkb` command files links with the
mounted `.odl`, `BP2IC1`/`RMSSLX`/`IPBP2` and the libraries (`LB`, `SY`, `CRYPTO$LIB` as environment variables).

- 33 tasks match the native task word for word except the date word, among them the ID tasks with overlays `acme`, `acmedl`, `tstrest`,
  `wwsd`, `wwsres`, `curl` and `tlsini` that the map comparison covers module by module.
- `acme`, `acmedl`, `tstrest`: one module (`TLSCHS`) is 0o62 bytes longer than in the native map, and `wwsd` has a renamed module (`GEP`/`SOCKET`
  against `TCP`) and a different `WWW`. The sources on the mount are newer than the natives.
- `www`, `wwwd`, `wwwres` (undefined `TLSSHK`, `TLSCLN`) and `tstacme` (`ALIFE$`): the native maps do not contain these symbols at all, so the
  natives were built from older objects. No linker difference is left unexplained.

### What the overlay builder does, and how it was checked

Most of the plan below this line is done; the "Done" list is in commit order. Later sections ("Full SMSRES check", "Task image
verification", "Overlay symbol scope", "HTTPS model check") carry the measured results of each step.

Done:
- `src/odl.*` ODL reader (`.ROOT`, `.FCTR`, `.NAME`, `.PSECT`, `@file`, `- , ( ) * !`); `src/ovl.*` segment numbering in PCTRL order,
  segment tagging of files and library modules (commits 07722b1 .. 17c5cc0).
- Per-segment allocation (child base = parent top rounded to 4), per-segment sections, disk layout (root I, root D, then each segment
  I, D in tree order); disk-overlay and `/MU` shared-region rules from TKB.txt 3.2 and SGALO (2eedfbc).
- Autoload vectors (`ovl.cpp`): numbered by defining segment and GSD definition order (PRCLM `LNKATL`, native SMSRES); supervisor
  vectors placed after all library references are known.
- `$$ALVI/$$ALVD/$$ALVC`, `$$SGD0/1/2`, `$$RGDS`, `$$WNDS` and the segment descriptors (`ovltab.cpp`); descriptors match native
  byte for byte for SMSRES (10 descriptors) and testvmem with `CNVDC.OBJ;375` (6a5c951).
- Symbol scope on overlay paths: a global may be defined in sibling overlays, pass 2 picks the definition on the reference's path,
  pass 1 reports E20 (ambiguous parent reference) and E28 (unresolved across disjoint siblings); library searches run in the
  requesting segment (312b935).
- Resident overlays, resident commons and libraries, supervisor-mode APR allocation, `OVFCTL`/`OVFIDL`/`OVFIDR`/`OVIDL` runtime
  selection (589b351, 0a82244, 3d5d188). SMBCLI and ZAPRES link; all 57 HTTPS command sets (41 targets) link.
- Overlay map (overlay description, `*** Segment:` parts) and the TSK label/header for overlays (`tkbmap.cpp`, `tsk.cpp`).
- Not overlay work, same period: `--da` without an ODT module in `LB` starts the task at the program address and warns (7529086);
  `-v`/`--verbose` gates the trace output that used to print on every link (5996fff). The two checks that read the trace
  (`link11/tools/check_tkb_command.py`, `link11/tools/check_olb_link.py`) run link11 with `-v`.

Measured against native (see the later sections for detail): SMSRES differs in 40 installed-header words and 3 label date words;
SMBCLI in 2 label date words and 51 installed-header words; ZAPRES only in label dates and the installed header; WWSCOM only in
its date; testvmem in 359 words (inputs: the mounted `CNVDC.OBJ` is newer than the one native used).
The installed-header words (INSHD/INSLB: resolved overlay-device pointer, window blocks, initial PS, LUN assignments) are written by
the installer, not TKB; the host keeps its pre-install values on purpose.

### Full SMSRES check

Use the mounted `smsres.tkb` and `smsres.odl` in a separate host directory with the same `SY`, `LB`, and `CRYPTO$LIB` as above.
The complete tree links with exit 0 and no undefined globals. The archived single-child `smt6` map itself lists 27 undefined
references. The current inputs add `TXFILL` to that list in the reduced tree, since its definition is in the omitted READ branch.
The full native reference is `ov/smsres.map` and `ov/smsres.tsk`.

The full host link matches native D-space segment bases and lengths, shared D size, D label words 0730–0742, I/D image sizes,
and the 186-block file length. TKB measures the mapped image from the highest segment in each space because siblings reuse
addresses. Its disk layout still includes all segments. See P5ELM `LIMIT` for the analogous high-address relocation rule.
The checked-in SYSLIB regression verifies selection of OVFIDL through its `$MAFDS` entry and the H49 default `/-FO`
behavior (TKB help, `/FO`). Full image bytes still differ in the task header, relocation contents and some segment descriptor fields.
The historical `smt6` root DATA contributions are 46 bytes smaller than those from the current objects, so use full SMSRES
for the D-space parity check.

`testvmem` also links with OVFIDL and exit 0. Its I/D image sizes now match native (12000 and 1920 words), and the TSK
comparison is down from 2718 to 372 differing words.

The SMSRES map comparison now agrees on the root IDENT, allocation for all 10 segments, 115 program sections and their
module contributions, 543 listed symbols, the global cross-reference entries, and the segment/module cross-reference.
Supervisor vectors are placed after all library references are known. SMSNEG owns its three HMAC vectors, and the
root keeps its own vectors in first-reference order. CREF still has host timestamps and the allocation map uses host
file versions, statistics and pagination. The SMSRES TSK still differs in 63 words.

For the single-child vector-order check, the native testvmem map names `CNVDC.OBJ;375`. That version puts CNPUBD
before CNPRTD in its GSD, and the host vectors match the native addresses with that input. The latest mounted
`CNVDC.OBJ` reverses those two GSD definitions.

### Task image verification

Disk-overlay descriptors now match native SMSRES (10 descriptors) and testvmem with CNVDC.OBJ;375 (2 descriptors)
byte for byte. The next links are circular, including between sibling overlays and between co-tree roots. The H49 I/D
word after those links points to the main root. The combined-space form uses six words, leaves the low bit of the load
address clear, and autoload vectors use `JSR PC,@disp(PC)` through `.NAUTO` (native PIP, DMP and BRU).

The host now initializes the OV LUN and the descriptor-format word in OVDAT (P4MAL), and writes real autoload targets
for short RAD50 names. These changes reduce SMSRES from 63 differing words to 40, all in the root D-space header.
The native header includes the resolved overlay-device pointer and populated window blocks. INSHD/INSLB write these
fields when installing the task. Keep the host file's pre-install values. The SMSRES label, overlay tables, and all bytes
outside the first D-space block match native. Testvmem has 359 differing words, including its date and code from
inputs for which the exact historical versions were unavailable on the mount.

SMBCLI gets through its explicit `/LB:EABUILD` input after matching native TKB's six-character module name `EABUIL`.
Its empty DUMCOT gets the rounded high address of the preceding tree. Native SMBCLI and a non-I/D ZAPRES build
from the DEC archive expose the remaining symbol-scope work. SMBCLI diagnoses LFILE's names in both GET and PUT,
and ZAPRES diagnoses BL$XIT. Full image parity for these tasks still needs segment-scoped definitions and library
search, as well as the resident/co-tree formats used by SMBCLI.

### Overlay symbol scope

SMBCLI and ZAPRES now link with exit 0. A relocatable global can be defined in sibling overlays. Pass 2 selects the
definition on the reference's path, and pass 1 diagnoses an ambiguous parent reference (E20) or an unresolved
reference across disjoint siblings (E28). CREF combines sibling definitions under one name. The named library
inputs run in ODL order within each segment, followed by the implicit library pass. ZAPRES uses ZIOSRV's BL$XIT,
and SMBCLI pulls R0FIND during the implicit SYSLIB search after reading R0GCML.
The I/D system-library lookup selects OVFIDR when the task needs $MARKR, matching native SMBCLI.

SMBCLI matches the native section allocation, listed symbols and task image from the first instruction block
onward, except for the installed D-space header. The remaining raw image differences are two label date words
and 51 installed-header words. The installation pass writes the initial PS, LUN assignments, window blocks
and startup registers. CREF now honors the OLB selective-search header flag, which lets TKB revisit
DIRSYM, FCSGBL and QIOSYM as more references appear. It uses the last segment's value for repeated
definitions and marks direct references away from the root. The two remaining global CREF omissions
are QIOSYM constants IE.UPN and IO.ULK. The staged inputs have definitions for both and no references
to either.

The DAPRES STB supplies five 18-byte resident descriptors and four 20-byte window descriptors. The task's
ten 26-byte descriptors follow the library records. The first $$ALVD entry points to the second DAPRES
descriptor and entry address 140000. The entire $$ALVI, $$ALVD, $$SGD1 and $$WNDS sections match native.
Supervisor-mode APRs are allocated independently of the task's APRs, through each library's maximum
extent. RMSRES starts at 140000, SMBRES at 120000, and the same-mode DAPRES independently starts at 140000.

SMSRES retains native section, symbol and CREF agreement, with 40 installed-header words and three label
date words different in this rebuild. ZAPRES uses the native combined-space label and FCSRES base.
The matching combined-space runtime is OVFCTL, selected through the $MAFKS entry in SYSLIB.
With the archived UIC [1,24], every ZAPRES task image byte outside the label dates and installation
header matches the native archive. The three segment descriptors agree byte for byte.

### HTTPS model check

All 57 generated TKB command sets across the 41 targets in the httpd build model link
successfully. The temporary staging run used the mounted `BP2IC1.ODL`, `RMSSLX.ODL` and `IPBP2.ODL`
with link11's existing indirect ODL support. The SMB representation of the BASIC-Plus-2 objects had
CRLF record separators. Temporary copies were reframed for link11, and the five server targets used
the `WWW.OBJ` versions named by their native maps.

`WWSCOM` links with `/CO`; only its date differs from the native image. The common-region request
name and flags in `TLSINI` and `WWSDMP` also match. The latter's image differs only by date and
`TLSINI` retains installed-header differences.

The native size-matched builds now agree on section flags, bases and sizes for all 41 targets.
The BASIC-Plus-2 tasks use SYSLIB's OVIDL and its named segment descriptors. P4MAL's task
parameter patch reserves and initializes `$$TSKP`. P2POP and SGALO reserve the same-mode
library APRs before choosing read-only root addresses, matching WWWRES. P2OPT rounds
`EXTTSK` up to a 32-word block. In the native size-matched comparison, payloads agree
outside the four installed D-space headers in WWWRES, WWSRES, TLSINI and CURL. Remaining
label differences are dates. The section comparison does not establish full map text parity.

## 5. Plan: the phases
| Phase | Work | Gate |
|---|---|---|
| 0 | Fork setup: remotes, baseline tag, README, docs | Baseline tests pass |
| 1 | Harden OBJ reader and relocation (byte/word, RLD 010/017, unresolved strong globals fail, remove fixed limits), table-driven record tests | RT-11 regression unchanged |
| 2 | Native RSX OLB reader; module selection (`/LB`, `/SS`, `/FU`) | Link against unmodified native SYSLIB |
| 3 | DEC STB reader/writer (RAD50, no FFFF extension); RSX MAP; load `RSXVEC.STB` | Values match native TKB |
| 4 | Minimal unprivileged, non-overlaid TSK (label block, header, stack, LUNs) | EXIT task runs under INS/RUN; terminal I/O; crypto KATs |
| 5 | TKB command files and options (TASK, PAR, STACK, UNITS, ASG, GBL*, ...) | Real project command files parse |
| 6 | Separate I/D space (`/ID`) | I/D KATs |
| 7 | Privileged/multiuser/shared regions, RESLIB, COMMON, RLD 020 / opcode 021 | Only after nonprivileged gates |
| 8 | ODL and overlays, autoload vectors, descriptors | Nested-overlay execution tests |
| 9 | I/D overlays, supervisor libraries, VSECT | Complex real tasks |
| 10 | Integrate with mkcross.py, vscode-rsx11m, CI; native TKB stays as fallback | |

## 6. Testing
Differential against native TKB (labels, headers, section bases, symbols, relocated bytes, map; ignore only
dates, pagination, padding). Score structural, INS, runtime KAT and RT-11 regression separately.
Real targets: crypto, smb, httpd, ssh, rmd.

#### RT-11 differential tests
Folder `tests` contains several dozens sub-folders with .OBJ files.

First, we use [RT-11 simulator](http://emulator.pdp-11.org.ru/RT-11/distr/) written by Dmitry Patronov to produce "etalon"/"original" output files, they renamed with `-11` suffix — see `!runtest11.cmd` command file.
Then, we run the `pclink11` with to produce "our" output files, they renamed with `-my` suffix — see `!runtestmy.cmd` command file and `testrunner` utility.
And finally, we compare "original" files with "our" files, line-to-line or byte-to-byte, using `testanalyzer` utility.

"Our" MAP files differs in the first line (program name, date/time, no page number), and there's no paging, so no page header lines.
SAV/SYS/REL and STB files are binary, compared byte-to-byte, should be no differences.
Log files are absolutely different, we're not comparing them, but in "our" log files we're looking for "SUCCESS"/"ERROR" and so on.

### Test collateral

| Collateral | Use for tkb-link11 |
|---|---|
| the crypto tasks' local build (macro11 OBJ, OLB) | **Primary input corpus.** Real RSX objects, shared PSECT conventions, SYSLIB/BQTLIB use. |
| the crypto tasks' native TKB output (MAP, symbol-table.json) | **Primary oracle.** 101 native `TKB H49.00` maps with matching sources. |
| `rsx11m.build.json` `tkb` blocks | **Requirements list** for the command-file/option phase. |
| `rsx11m-tools/olb` (26 native OLBs) | Library inputs for phase 2 (SYSLIB, BQTLIB, EXELIB, VMLIB, ...). |
| `lbr11` | Host OLB writer; needed only to trust generated OLBs. |
| pclink11 `unittests/` | Keep. Unix-option and `--lda` tests are RT-11 backend regression. |
| pclink11 `tests/` (115 dirs) | **RT-11 backend regression only.** Low value for RSX; see below. |

## References

- RSX-11M/M-PLUS Task Builder Manual (DEC AA-H266A-TC, 1979; AA-L680B-TC, 1983): command syntax, options, overlays, object and task image formats (appendices).
- RSX-11M-PLUS Utilities Manual (LBR) and the MACRO-11 Language Reference Manual (object module format).
- PDP-11 LINK-11 Linker and LIBR-11 Librarian manual (DEC-11-ZLDA-D): <https://archive.org/details/bitsavers_decpdp11do11LINK11LinkerandLIBR11LibrarianMay71_1259623>.
- [andpp/pclink11](https://github.com/andpp/pclink11): the RT-11 linker this is forked from, itself from [nzeemin/pclink11](https://github.com/nzeemin/pclink11) (RT-11 LINK V05.45 ported to C/C++), LGPL-3.0.
- [simh/simtools macro11](https://github.com/simh/simtools/tree/master/crossassemblers/macro11) and [j-hoppe/MACRO11](https://github.com/j-hoppe/MACRO11): the assembler that makes the objects.
