# Crash Dump Analyzer (CDA): design and as-built

Analyze RSX-11M-PLUS crash dumps (`crash.dsk`) from the development host, without
booting the crashed system or running DEC's `CDA.TSK`. The work is staged:

1. **`tools/cda.py`** — a standalone Python library/CLI that reads a crash dump
   disk image, locates the Executive's low-core state, and gives structured
   access to kernel data structures.
2. **Analysis workflow** — a repeatable procedure (candidate for a Claude skill)
   built on `cda.py`: find the running task, recover its register state and
   mapped regions, and interpret the kernel stack.
3. **Front-end integration** — expose crash analysis to debugger front ends and
   agents as tools backed by `cda.py`, optionally a post-mortem mode for an
   ODT debug adapter, and (further out) an XDT mode of the same adapter for
   *live* kernel debugging (§4.4).

<!-- toc -->

- [1. How the crash dump gets onto disk](#1-how-the-crash-dump-gets-onto-disk)
- [2. Stage 1 — tools/cda.py](#2-stage-1--toolscdapy)
  - [2.1 Layered architecture](#21-layered-architecture)
  - [2.2 CLI sketch](#22-cli-sketch)
  - [2.3 Validation heuristics on open](#23-validation-heuristics-on-open)
  - [2.4 Test strategy](#24-test-strategy)
  - [2.5 First real dump — validated findings](#25-first-real-dump--validated-findings)
  - [2.6 tools/cda.py — implemented seed + registers/backtrace](#26-toolscdapy--implemented-seed--registersbacktrace)
  - [2.7 Worked root-cause: the OD:120510 fault (fully identified)](#27-worked-root-cause-the-od120510-fault-fully-identified)
  - [2.8 A PDP-11 disassembler + automatic fault analysis](#28-a-pdp-11-disassembler--automatic-fault-analysis)
  - [2.9 Crash taxonomy + pool validation (internals.txt Ch.10)](#29-crash-taxonomy--pool-validation-internalstxt-ch10)
  - [2.10 Task virtual-space read — the CDA /TASK=name:a[:n] switch](#210-task-virtual-space-read--the-cda-tasknamean-switch)
  - [2.11 Stale-pointer check: tcb --addr (and the task-list bound)](#211-stale-pointer-check-tcb---addr-and-the-task-list-bound)
- [3. Stage 2 — crash analysis workflow (skill candidate)](#3-stage-2--crash-analysis-workflow-skill-candidate)
  - [3.1 Worked skill run — CRASH2.dsk (ABO SMBACP)](#31-worked-skill-run--crash2dsk-abo-smbacp)
  - [3.2 Worked skill run — CRASH3.dsk / CRASH4.dsk (corrupted kernel code, root-caused)](#32-worked-skill-run--crash3dsk--crash4dsk-corrupted-kernel-code-root-caused)
  - [3.3 When the dump is exhausted — driving XDT live](#33-when-the-dump-is-exhausted--driving-xdt-live)
  - [3.4 Requirement — an XDT ("XDB") automation layer](#34-requirement--an-xdt-xdb-automation-layer)
- [4. Stage 3 — front-end integration](#4-stage-3--front-end-integration)
  - [4.1 Approach: cda.py as the engine](#41-approach-cdapy-as-the-engine)
  - [4.2 New tools](#42-new-tools)
  - [4.3 Debug adapter: post-mortem ODT mode (optional, last)](#43-debug-adapter-post-mortem-odt-mode-optional-last)
  - [4.4 XDT mode: live kernel debugging (future)](#44-xdt-mode-live-kernel-debugging-future)
- [5. Open questions / risks](#5-open-questions--risks)

<!-- /toc -->

Task-level (rather than whole-system) post-mortems are covered by the
sibling design `doc/pmd.md` (`tools/pmd.py`, `rsx11m_pmd_*`
tools); together they complete the live/post-mortem × task/system matrix.

References (the DEC RSX11M manuals):

- `RSX11M-Plus/cda.txt` — *RSX-11M-PLUS and Micro/RSX Crash Dump Analyzer
  Reference Manual* (AA-JS13A-TC, V4.0). Appendix B is the low-core source
  listing; Appendix C is the full set of system data structure macros
  (`TCBDF$`, `PCBDF$`, `HDRDF$`, …).
- `RSX11M-Plus/ODT.txt` — ODT-11 manual. XDT (the Executive Debugging Tool)
  uses the same command language; XDT's `X` command is what hands control to
  the crash dump driver after a fault.
- `RSX11M-Plus/xdt.txt` — *RSX-11M-PLUS and Micro/RSX XDT Reference Manual*
  (AA-JT78A-TC, V4.0). Trap entry codes, bugcheck facility/error code tables,
  the exact XDT command surface (an ODT subset plus kernel I/D-space and
  Executive-symbol commands), and the Executive symbols loadable XDT resolves.
- `RSX11M-Plus/TKB.txt` Appendix A — object module format, used to parse the
  Executive symbol table file (`RSX11M.STB`).
- `RSX11M-Plus/RSX11-M_Executive_Reference.txt` — semantics of the Executive
  data structures.

---

## 1. How the crash dump gets onto disk

Understanding the producer fixes the on-disk format:

- When the system faults (trap through 40, XDT `X` command, or manual restart
  at 40), control reaches the **crash dump driver** built into or loaded with
  the Executive.
- The driver prints `CRASH -- CONT WITH SCRATCH MEDIA ON ddnn:` on the crash
  notification device and HALTs. When the operator continues, it first **saves
  the volatile machine state into low core** (the "crash stack", see §2.3),
  then **writes all of physical memory, in ascending order, to consecutive
  blocks of the crash device**, and HALTs again.
- The dump is a *raw physical memory image*. There is no header, directory, or
  file system on the crash volume — CDA reads it with the device mounted
  foreign. All structure comes from knowing (a) where the dump starts on the
  device and (b) what the Executive keeps at fixed/symboled low-core addresses.

Consequences for us:

- `crash.dsk` (a SIMH disk image attached as the crash device, e.g. an RL02 on
  `DL:`) is a flat array of 512-byte logical blocks. The dump occupies blocks
  `BL .. BL + ceil(memsize/512) - 1`. CDA's `/BL:n` switch defaults to **n=1**,
  i.e. block 0 (the boot block) is skipped; `cda.py` adopts the same default
  and makes it overridable.
- Physical address → image offset is linear:

  ```
  file_offset(pa) = (start_block * 512) + pa
  ```

- Memory size can be inferred from the image (file size minus start offset,
  capped at 4 MB / 22-bit) and cross-checked against `$SYSIZ` in system common
  (units of 32-word blocks; e.g. `$SYSIZ = 100000₈` = 32768. blocks = 1024K
  words = 2 MB).
- Magtape dumps (MS:/MM:/MU:) are sequential records rather than blocks. Out of
  scope initially; the container abstraction below leaves room for them.

---

## 2. Stage 1 — `tools/cda.py`

A dependency-free Python 3 module + CLI, in the style of the existing
`tools/lint11.py` / `tools/mkegen.py`. Importable as a library (stage 3 runs it
as a subprocess with `--json`).

### 2.1 Layered architecture

```
┌──────────────────────────────────────────────────────────┐
│  CLI / --json output                                     │
├──────────────────────────────────────────────────────────┤
│  Analyzers: summary, tasks, kernel stack, pool, devices  │   (stage 2)
├──────────────────────────────────────────────────────────┤
│  Structures: TCB / PCB / task header / DCB-UCB views     │
├──────────────────────────────────────────────────────────┤
│  KernelSpace: kernel VA→PA translation (I/D, saved PARs) │
├──────────────────────────────────────────────────────────┤
│  SymbolTable: RSX11M.STB (GSD) parser                    │
├──────────────────────────────────────────────────────────┤
│  DumpImage: block container + physical memory reader     │
└──────────────────────────────────────────────────────────┘
```

#### `DumpImage` — the crash.dsk parser

```python
class DumpImage:
    def __init__(self, path, start_block=1, memsize=None): ...
    def read(self, pa, nbytes) -> bytes       # raises if beyond dump
    def word(self, pa) -> int                 # little-endian 16-bit
    def byte(self, pa) -> int
    @property
    def memsize(self) -> int                  # bytes of memory in dump
```

- Opens the image, computes `memsize` = `min(filesize - start_block*512, 4 MB)`
  unless given explicitly (CDA's `/MEMSIZ` equivalent).
- All higher layers read *physical* addresses through it; nothing else touches
  the file. A future `TapeImage` with the same interface covers magtape dumps.
- Accepts both a bare region (`crash.dsk` written by the crash driver) and a
  `*.CDA` binary file produced by CDA's binary-output option (same content,
  start block 0 — just a different `start_block`).

#### `SymbolTable` — RSX11M.STB

Structure addresses are found via the Executive symbol table, exactly as
`CDA /STB` does. `RSX11M.STB` is an object module: a sequence of
formatted-binary records (2-byte length prefix, even padding), where GSD
records (type 1) carry 4-word entries — RAD50 name (2 words), flags/type
byte pair, value word. We take entry type 4 (global symbol definition).

- Input: the `.STB` transferred in binary/image mode from the target (any FTP client can fetch it). See "Harvesting the STB" below for how the workspace gets a
  copy automatically.
- On-disk framing (validated against the `RSX11M.STB` copies on the fixture
  disk): variable-length records, 2-byte byte count then data, padded to an
  even boundary; records do not span 512-byte blocks — the remainder of a
  block is filled with `0xFFFF`, which the parser must skip. This is the
  native FCS structure of the Files-11 file and must be preserved verbatim by
  whatever transfers or archives the STB — `cda.py` deframes it itself.
- Reference implementation: `stb_decode.py` (a helper script) decodes STBs
  extracted by `ods1_reader.py` (which preserves the record
  framing for non-carriage-control files). Verified against all three
  `RSX11M.STB` copies on the fixture volume: each decodes to module `LOWCR`
  with ~2,000–2,300 global symbols, and the `$CRMS0` values match the
  addresses observed in the corresponding system images. `cda.py`'s
  `SymbolTable` ports this decoder.
- Output: `dict name → value`. Required symbols (fail fast, like CDA does):
  `$TKTCB $STKDP $HEADR $SAHDB $SYSIZ $CRSBF $CRUPC $CRUST $CRDMP $CRSBN
  $CRSCS $SCMOF $COMEF $FMASK $HFMSK $STACK` (final list settled during
  implementation).
- Fallback: `--symbols file.json` for systems whose STB is unavailable.

#### Harvesting the STB into the workspace

The workspace tooling already harvests macro libraries from the target:
with `downloadSystemLibs` enabled it extracts every `LB:[1,1]*.MLB` on-target
with `lbr /ex` and downloads the text in FTP ASCII mode, feeding the workspace
macro index.

Extend the same harvest to pull the Executive symbol table:

- Locate `RSX11M.STB` on the target (configured system UIC, default
  `LB:[1,54]`; the CDA manual's own default is `[current UIC]RSX11M.STB`).
- Fetch it in **block mode** so the FCS variable-record framing (the 2-byte
  record-length words the GSD parser needs) survives. This is *not* the
  `TYPE A` path used for `.SML` text — ASCII mode reflows records into lines
  and strips the length words, and the GSD then won't parse (we hit exactly
  this: the file came over as concatenated record bodies, 0 symbols, until
  re-fetched in block mode). The `binary`/`TYPE I` type alone is not enough on
  the RSX FTP server; the key is the server-side **`block`** record mode.

  Manual recipe (verified against the running system):

  ```
  ftp> cd [1,54]        ; the system UIC where RSX11M.STB lives
  ftp> bin              ; image type (no CR/LF translation)
  ftp> quote block      ; RSX FTP block record mode — preserves FCS framing
  ftp> pas              ; passive data connection
  ftp> get rsx11m.stb
  ```

  The harvest must issue the same `quote block` (FTP `MODE B`)
  before the `RETR`; a plain binary `get` is insufficient.
- Store it unmodified next to the other harvested target artifacts
  (`rsx11m.stb` in the target directory), and make that the default for
  the `crashStb` setting (§4.1). Re-harvest whenever the system image on the
  target changes — a stale STB against a newer Executive is the classic CDA
  failure mode ("this file must correspond to the failed system").

  Validation on load: `cda.py`'s `SymbolTable` errors with a block-mode hint if
  it parses 0 GSD symbols, so a mis-transferred STB fails fast rather than
  silently mis-resolving.

#### Bootstrap: low core is identity-mapped, but **system common is not**

Executive low core is physically at 0 and kernel **I-space** APR0–APR4
identity-map VA 0–117777, so for the low-core (`LOWCR`) cells,
**symbol value = physical address** and a direct `DumpImage` read works.

**Correction from the first real dump (§2.5): on a kernel-data-space system,
system common and pool are *not* directly readable.** The `[1,54]` 06.10
Executive we validated has separate kernel I/D space, and only **D-space
APR0** (VA 0–017777, the `LOWCR` cells) is identity-mapped. D-space APR1
onward is *relocated*: the saved kernel D PARs were
`0, 001015, 001215, 001415, 001615, 012164, 044523, 177600`. So:

- `LOWCR` symbols (`$TKTCB`, `$STKDP`, `$CRUPC`, the crash stack, …) — D-space
  APR0, identity → read raw. These all validated.
- `SYSCM` symbols (`$SYSIZ`, `$SYUIC`, `$EXSIZ`, `$COMEF`, `$ACTHD`, …) — D-space
  APR1+, **relocated** → must translate through the kernel D PARs. Read raw,
  `$SYUIC` gave garbage `172516`; translated through D-PAR1 it gave `000454` =
  **[1,54]**, the correct system UIC, and `$EXSIZ` gave `120000`.
- **Pool structures (TCB, PCB, …) are D-space too.** `$TKTCB` (a `LOWCR` cell)
  read raw = `057314`, but that value is a *D-space* pointer in APR2. Reading
  the TCB's `T.NAM` raw gave the plausible-looking garbage `'QNP  N'`;
  translated through D-PAR2 it gave `'TT0   '` — the real current task — and
  `T.PCB` → partition `'GEN   '`. **Plausible garbage is the trap here**: raw
  reads of pool don't error, they just lie.

Invariant worth exploiting: `$SCMOF` (low-core "offset to data space") equalled
kernel **D-PAR1** exactly (`001015`), so a dump with `$SCMOF ≠ 0` signals a
kernel-D-space system and hands you the APR1 base directly.

Consequence for `cda.py`: `KernelSpace` must be split into **I-space and
D-space** translators seeded from the *saved kernel PARs in the crash stack*,
and every structure access must pick the right one (instructions/PC → I-space;
TCB/PCB/SYSCM/pool → D-space). The earlier "no MMU state needed until above
APR4" assumption holds only for non-D-space (`K$$DAS` off) systems.

#### Saved machine state (the "crash stack")

From the low-core listing (cda.txt Appendix B):

| Symbol   | Contents |
|----------|----------|
| `$CRUPC` | PC at the time of the crash (also labeled `$BCPC`) |
| `$CRUST` | PSW at the time of the crash |
| `$CRDMP` | flag byte: nonzero ⇒ registers were saved |
| `$CRSBF` | base of a 177.-word save area ("crash stack"); `$CRSST = end` |
| `$CRSBN` | 2 words: starting device block the driver dumps to |
| `$CRSCS` | checksum (sum of the two `$CRSBN` words) |

The crash driver pushes the full volatile state into `$CRSBF..$CRSST`. The
exact layout is defined in `CRASH.MAC` (recovered from the BL87 system disk in
`crash.dsk.gz` — `[9,8]CRASH.MAC;2`; the save-sequence source
comment is authoritative). All offsets are bytes below `$CRSST`, pushed in
this order:

| Offset (octal)      | Contents |
|---------------------|----------|
| `$CRSST-000`        | PS after crash |
| `$CRSST-002`        | SP at time of crash (kernel) |
| `$CRSST-004`        | PC prior to crash (copy of `$CRUPC`) |
| `$CRSST-006`        | PS prior to crash (copy of `$CRUST`) |
| `$CRSST-010`        | user SP |
| `$CRSST-012`        | supervisor SP |
| `$CRSST-014`        | CPU error register (177766) |
| `$CRSST-016`        | memory system error register (177744) |
| `$CRSST-020`        | memory control register (177746) |
| `$CRSST-022..034`   | user R0..R5 (R0 highest address) |
| `$CRSST-036..044`   | MMR0, MMR1, MMR2, MMR3 |
| `$CRSST-046..104`   | user I PDR0-7, user D PDR0-7 |
| `$CRSST-106..144`   | user I PAR0-7, user D PAR0-7 |
| `$CRSST-146..204`   | super I PDR0-7, super D PDR0-7 |
| `$CRSST-206..244`   | super I PAR0-7, super D PAR0-7 |
| `$CRSST-246..304`   | kernel I PDR0-7, kernel D PDR0-7 |
| `$CRSST-306..344`   | kernel I PAR0-7, kernel D PAR0-7 |
| `$CRSST-346..540`   | UNIBUS map registers 1–31 (low, high per pair) |

(Within each APR group the register-7 slot is nearest `$CRSST`; the driver
saves the 32-word user APR file first, then the 64-word super+kernel file,
then 62 UMR words. `$CRDMP` is incremented once the save completes, so a
zero `$CRDMP` means the save area contents are garbage/virgin.)

`$CRUPC`/`$CRUST` give PC/PSW without needing this table; kernel PARs can
still fall back to standard mapping (the `/KMR` escape hatch CDA itself
provides) if `$CRDMP` is clear or the saved PARs are implausible.

#### `KernelSpace` — kernel VA → PA

PDP-11 MMU translation, needed as soon as we follow pointers into the
Executive above APR4 (pool, loaded drivers, directive common):

```
apr  = va >> 13
phys = PAR[apr] * 64 + (va & 0o17777)
```

- Kernel I- vs D-space selected per MMR3 (`$FMASK` DAS bit / `$SCMOF`
  nonzero ⇒ kernel data space system; data references use the D PARs).
- Source of PAR values, in order: saved set from the crash stack (once the
  layout is known) → `--kmr` standard mapping (APR0–4 identity, APR7 =
  `177600` I/O page) with APR5/APR6 unresolvable → user-supplied values.
- VA 160000–177777 (APR7) maps the I/O page, which is *not* memory and is not
  in the dump; reads there raise `IOPageError` rather than returning bytes.
- Sanity check mirrored from CDA: if the saved kernel PARs are implausible
  (PAR0 ≠ 0, non-monotonic identity region), report "kernel PARs clobbered"
  and require `--kmr`.

#### `Structures` — offset tables

Structure offsets (`T.*`, `P.*`, `H.*`, `D.*`, `U.*`, …) are assembly-time
constants defined by the executive structure macros (`TCBDF$`, `PCBDF$`,
`HDRDF$`, `DCBDF$`, `UCBDF$`, `SCBDF$`, `KRBDF$`, `PKTDF$`, `CLKDF$`,
`HWDDF$`, …) in `LB:[1,1]EXEMC.MLB`.

**Primary source: the STB itself.** Verified against the fixture's
`[1,54]RSX11M.STB;10`: the Executive symbol table carries the offset symbols
as global absolute definitions — 43 `T.*`, 37 `P.*`, 56 `U.*`, 55 `D.*`,
plus `S.*`/`K.*`/`A.*`/`L.*` families — with values matching Appendix C
(`T.NAM=6`, `T.STAT=032`, `T.PCB=046`, `T.ACTL=052`). These are per-build
correct by construction (assembled under that system's sysgen conditionals),
so `cda.py` uses them directly whenever present. This mirrors loadable XDT,
whose `#symbol` command resolves exactly these families from the Executive
map (xdt.txt Appendix B). Not everything is covered — the task-header `H.*`
offsets are sparse in the STB — which is where the macro derivation below
takes over.

**Secondary source: the workspace macro harvest.** The macro-library sync
(`rsx11m.syncMacroLibraries` with `downloadSystemLibs`) already downloads
every `LB:[1,1]*.MLB` — EXEMC.MLB included — and the workspace macro index
(`macro-libs.json`) stores each macro with its
full source text. Verified against the fixture disk: `[1,1]EXEMC.MLB;4`
carries all 56 executive definition macros, every structure `cda.py` needs.
So `cda.py` takes `--macro-libs macro-libs.json` (or a raw EXEMC extract) and
*derives* the offset tables by walking each `xxxDF$` macro body — summing
`.BLKW`/`.BLKB` allocations and evaluating the `.IF DF` conditionals — instead
of trusting a hand-transcribed table:

```python
TCB = OffsetsFromMacro(maclibs["TCBDF$"], features)   # T.LNK, T.PRI, T.NAM, ...
```

Two wrinkles the design must absorb:

- **Feature-conditional layout.** The macros conditionalize fields on sysgen
  options (`P$$LAS`, `M$$PRO`, `A$$CNT`, `U$$DAS`, …). The system feature mask
  words in system common record which options the crashed system had, so the
  offset tables are built per-dump from the feature mask, mirroring the
  `.IF DF` structure of the macros. RSX-11M-PLUS full-featured layout is the
  tested baseline.
- **No harvest available.** Ship a fallback table transcribed from Appendix C
  of cda.txt (OCR — every offset must be validated per §2.4 before being
  trusted) for workspaces that have never synced from a target.

`--offsets file.json` overrides for odd systems.

### 2.2 CLI sketch

```
python3 tools/cda.py crash.dsk[.gz] CMD --stb rsx11m.stb [--map rsx11m.map]
                     [--block 1] [--json]
                                        # implemented commands marked [x]
  info    [x]           reason + validation + registers + task + backtrace
  regs    [x]           volatile registers (PC, PS, R0-R5, SPs, MMRs, PARs)
  stack   [x]           kernel stack dump (SP(K)..$STACK)
  task    [x]           current task: name, partition, priority, ACP, attrs
  tasks   [x]           walk the active/resident task list ($ACTHD→T.ACTL)
  backtrace [x]         kernel-stack scan → find_pc handoff (+ exec-map symbols)
  userbt  [x]           current task user stack (via saved user PARs) → find_pc
  fault   [x]           automatic OD/NXM root cause (disasm + EA + provenance)
  pool    [x]           walk & validate the pool free list ($CRAVL) — a broken
                        link is the classic 'Pool link error' crash (§2.9)
  tcb --addr OCTAL [x]  is a saved pointer a live TCB? Checks the system task
                        list ($TSKHD→T.TCBL) and the active list; a TCB on
                        neither is a use-after-free (§2.11)
  --task NAME:A[:N] [x]  CDA /TASK= analog: dump a resident task's virtual space
                        at octal 16-bit address A for N bytes (default 64, §2.10)
  read ADDR [N] [-k|-p]  read N words at kernel-virtual or physical ADDR (todo)
  sym NAME               resolve a symbol (todo)
```

Every command has `--json` output (stable schema) for stage 3.

### 2.3 Validation heuristics on open

Cheap invariants, checked when a dump is opened, reported by `info`:

1. `$CRDMP` flag byte nonzero (registers were saved — dump is post-crash).
2. `$CRSCS == ($CRSBN[0] + $CRSBN[1]) & 0xFFFF`, and `$CRSBN` consistent with
   `--block` (catches a wrong start-block guess).
3. `$SYSIZ * 64 <= memsize` available in the image (else warn: truncated dump,
   CDA's "binary file does not contain all of memory" case). Read `$SYSIZ`
   via D-space translation on `K$$DAS` systems (§2.5) — the raw value is
   meaningless there.
4. `$TKTCB` and `$HEADR` translate to addresses inside the dump.
5. Feature mask words readable and self-consistent with `$SCMOF` (D-space).

### 2.4 Test strategy

- **Real dump fixture (current).** `crash.dsk.gz` is now a
  genuine RL02 crash dump (§2.5), with the matching `rsx11m.stb`
  (the `[1,54]` 06.10 Executive symbol table). This is the golden fixture for
  `cda.py`.
- **Producing more dumps under SIMH** (documented in
  `doc/rsx11m-debugging-playbook.md`): attach a scratch RL02 as the crash
  device (`set rl3 rl02` / `attach rl3 CRASH.dsk`), `SET /CRASHDEV=DL3:`,
  trigger via XDT `X`, then — the step that bites — **`continue` past the
  driver's first HALT** so the dump actually writes (a non-interactive
  SIMH .ini needs a scripted `continue` after `boot`). Capture the matching
  `RSX11M.STB` **in FTP block/image mode** — ASCII/record mode strips the FCS
  2-byte record-length words and the GSD won't parse (we hit exactly this).
- **The `RSX11MPBL87` system-disk image** (previously the fixture) remains the
  source for `[9,8]CRASH.MAC`, `EXEMC.MLB`, `XDT.STB`, and the three
  `RSX11M.STB` builds — extracted from the RSX11M system files.
- Unit tests assert `cda.py` reproduces the values validated in §2.5: volatile
  registers, `$STKDP`, current task name/TCB, D-space-translated system common,
  etc. This is also how each Appendix C offset gets verified against reality.
- Synthetic images (built in-test) for the container math: start-block offsets,
  truncated dumps, checksum mismatches.

### 2.5 First real dump — validated findings

A live RL02 dump (`crash.dsk.gz`, 20,480 blocks, ~986 KB of
memory) + its matching STB were validated end-to-end with
`verify_dump.py` (a helper script). Everything the design predicted holds, with
one substantive correction (kernel D-space, folded into the bootstrap section
above):

- **Geometry:** memory image starts at **image block 1** (block 0 skipped, =
  CDA `/BL:1` default). Block 2 gives garbage — confirmed by cross-checks.
- **Validity:** `$CRDMP=1`; `$CRSBN=000000 000002` with `$CRSCS=000002`
  checksum **OK**; `$CRUPC=120510` / `$CRUST=030002` (kernel mode, prev user,
  PRI 0); `$STKDP=0` → **system state** at the crash.
- **Cross-check that nails the offset:** R5 (from the crash stack) = `057314`
  = `$TKTCB` read independently — the exec keeps the current TCB in R5.
- **Kernel D-space** (the correction): `$SCMOF=001015`=D-PAR1; SYSCM and pool
  need D-space translation. Translated: `$SYUIC`=[1,54], `$EXSIZ`=120000,
  current task `T.NAM='TT0   '` (raw read lied: `'QNP  N'`), `T.PRI`=50.,
  `T.PCB`→partition `'GEN   '`.
- **Build identification:** the matching STB is byte-identical to the disk's
  `[1,54]RSX11M.STB;10` (2,315 symbols, module `LOWCR` v06.10) — so the
  running Executive is that build; the 06.00 STB mismatches on low core.

Net: a system-state crash of task **TT0** in partition **GEN**, forced via
`XDT>x`. `verify_dump.py` (a helper script) was the preflight check;
**`tools/cda.py` now supersedes it** (§2.6).

### 2.6 `tools/cda.py` — implemented seed + registers/backtrace

`tools/cda.py` (tests: `npm run test:cda`, 14 cases over both fixtures)
implements the validated layers and these reports:

```
python3 tools/cda.py DUMP.dsk[.gz] {info|regs|task|stack|backtrace} --stb STB
```

- `regs` — volatile registers from the crash stack: R0–R5, SP(K/S/U), PC/PS
  (decoded to mode/priority/T-bit), MMR0/3, `$STKDP` state, and the saved
  kernel I- and D-space PARs. These are the register set in use at the crash
  (the Executive running on behalf of the current task).
- `stack` — the kernel stack, `SP(K)`..`$STACK`, raw words (low core, D-space
  APR0 identity).
- `backtrace` — **the current-task traceback**: frame #0 is the fault PC
  (`$CRUPC`), followed by code-looking words scanned off the kernel stack.
  Output includes a flat `pc_addresses` list (octal, innermost first) — **the
  input to `rsx11m_find_pc`** for authoritative
  symbolication against the task/exec MAP. cda.py also prints a *best-effort*
  nearest-STB-symbol per frame (e.g. fault PC `120510` → `DCBTA.+42`), flagged
  heuristic because the STB carries no psect/kind (a constant like `IO.ATT`
  can shadow a code label; the `X.YYY` offset/IO-code family is filtered out).

Division of labour (as the user framed it): **cda.py identifies the task and
extracts registers + stack addresses; `rsx11m_find_pc` symbolicates them.**
For a task-level user-space fault the addresses resolve against that task's
`symbol-table.json`; for the Executive stack they resolve against an exec
symbol table built from `RSX11M.MAP` (not yet harvested — see below).

`info` (the default) also prints the **crash reason**: for a bugcheck it
decodes `$BCFAC`/`$BCERR` via the `BF_FACILITY`/`BE_ERROR` tables (xdt.txt
Tables 2-1/2-2) and shows the `$BCPC` site; for our fixtures `$BCFAC/$BCERR`
are 0, so it reports "no bugcheck — forced crash (XDT X)".

**Exec-map symbolication (done — the `--map` option / `MapSymbols`).**
`tools/cda.py … --map RSX11M.MAP` resolves kernel addresses to Executive
`module+offset` authoritatively. Validated against `[1,24]RSX11M.MAP;10` (the
map for our exact build; `rsx11m.map`): the in-image kernel-
stack frames resolve to real modules — `DRSUB+3162`, `MDSUB+1132`,
`REQSB+4656`, `SYSXT+24`, `EXDBT+3226`, `PARTY+26`, `LOWCR+1400`. Frames
above the exec image top (`101464`) — e.g. the fault PC `120510`, a loaded-
driver PC in kernel APR5/6 — return None from the map and fall back to the
heuristic STB (marked with `?` / `sym_source: "stb-heuristic"`); resolving
those needs the relevant driver's map.

`MapSymbols` parses the TKB `.MAP` per-module rows directly (the same format the symbol-table builder consumes). `find_pc` already resolves any
`<name>.symbol-table.json` in the debug dirs by name — so wiring the exec
table into `find_pc` is just: harvest `RSX11M.MAP` (+ optional `.LST`s for
line numbers) next to the STB, build `RSX11M.symbol-table.json` via the
existing builder, and `find_pc RSX11M <addr>` resolves exec frames (with
source lines where LSTs exist). cda.py's `pc_addresses` handoff feeds it.

The fault was a real **odd-address / non-existent-memory trap** that landed
in XDT as `OD:120510`, then was saved with `X`. cda.py reconstructs that
without being told: `$BCFAC/$BCERR` are 0 (no bugcheck), but the saved **CPU
error register `= 000100` = bit 6 = "odd address"**, so `crash_reason`
reports *"CPU abort: odd address at 120510"* — matching XDT's `OD:120510`
exactly. (Bugcheck crashes instead decode `$BCFAC`/`$BCERR`.)

**Task backtraces via the PMD method (b).** The same stack-scan PMD uses on a
task dump works on a crash dump's *task* stacks — the only extra step is
reaching each task's memory:

- `active_tasks` walks `$ACTHD → T.ACTL` and lists every resident task (18 in
  the fixture: `...LDR`, `F11ACP`, `TELNET`, `SSHD`, `MCR`, … `TT0`), with
  partition/priority and the current-task flag. The walk terminates at the
  listhead (no spurious tail).
- `current_task_stack` reconstructs the **current task's user stack** by
  reading it through the **user-mode PARs saved in the crash stack**
  (`$CRSST-106..-144`), then scans it for even, task-I-space-mapped,
  `≥ 001000` words → `pc_addresses` for `rsx11m_find_pc` against *that task's*
  `symbol-table.json` (the exec STB can't name task code). For the idle CLI
  task `TT0` the stack is nearly empty (candidates `050454 050460 001402`) —
  a genuine app fault gives a fuller chain.
- **Other resident tasks** are reconstructable the same way, reading each
  task's saved SP and window mapping from its **header** (`H.*`/window blocks,
  `HDRDF$` in `EXEMC.MLB`) instead of the crash-stack user PARs — deferred
  until a multi-task fault fixture exists to validate against. Checkpointed
  tasks' images are on disk, not in the dump, so only resident tasks qualify.

**Driver / privileged-task frames.** Frames above the exec image (kernel
APR5/6 — e.g. the fault PC `120510`) aren't in `RSX11M.MAP`. In the workspace, the **driver and privileged-task `.MAP`/`symbol-table.json` live in
the target debug directory**, and `find_pc` already scans *all* of them by
name — so cda.py's `pc_addresses` handoff resolves exec, driver, and
priv-task frames across the whole debug dir without cda.py needing every map.

Caveat: the two dumps are one *specific* fault, so the kernel stack scan is a
heuristic starting point; frame-structure interpretation (cda.txt §4.1.2: SST
vs interrupt vs `$INTSV` frames) is the eventual refinement (§3.x).

### 2.7 Worked root-cause: the `OD:120510` fault (fully identified)

Starting from just the XDT entry `OD:120510` (odd-address trap), the dump was
walked to a complete, byte-verified root cause — the template for the
`fault` analysis below.

1. **Locate the code.** PC `120510` is kernel I-space APR5 (PAR=012164),
   *above* the exec image → a loadable region. Walking the partition list
   (`$PARHD → P.LNK`, `P.REL/P.SIZE`) puts it in **SYSPAR**, subpartition
   **DIR11M** — the loadable **directive partition**.
2. **Disambiguate the window (the crucial step).** Directive images all build
   at virtual `120000`, so an address alone is ambiguous — `120502` resolves
   to `DRQIO`, `DRMAP`, *or* `DRPFN` in DR2/DR3/DR411M respectively. The saved
   **APR5 PAR fixes it**: `DIR11M_base(012015) + DIR11M_size(0o147) = 012164`
   = the PAR, so the mapped image is **DR211M**. Confirmed byte-exact: the
   crash-dump code equals `DR211M.TSK` (and matches no other directive image).
3. **Name it:** DR211M's map → **`DRQIO`** (the QIO directive processor);
   `120502 = DRQIO+256`, `120466 = DRQIO+242`.
4. **The faulting instruction** (disassembled): `DRQIO+256 = CMP 6(SP),4(R1)`.
   With **R1=000001**, `4(R1)` → EA `000005` (odd) → odd-address trap. PC
   advanced past the 3-word CMP to `120510` — exactly the reported PC.
5. **Provenance of the bad register:** four instructions earlier,
   `DRQIO+242 = MOV 40(R1),R1` loaded R1 from a **link field at offset 40**
   that held `000001` (not an even pointer, not 0). **Root cause: a corrupted
   pointer** in QIO processing — a UCB/LUN/packet link clobbered to `1`.

Answer to "driver or privileged task?": **neither — Executive directive code
(`DRQIO`)**. So a crash in system state on behalf of a task is very often in a
*directive* or *driver* image windowed into APR5/6, not the base exec.

**The corrupted structure, identified (independently confirmed).** Continuing
the walk: the faulting instruction's base `6(SP)` is a **UCB** pointer =
`057624`; its `U.DCB → DCB → D.NAM` = **`SM0:`** (the shared-memory / SMB
device), and `U.FCDE` (+42) = `060200` = **SMBACP's TCB**. The field `DRQIO`
followed, **`U.PTCB` (offset 40) = `000001`** — a pointer slot holding `1`, the
corruption. This matches an independently-isolated bug: **SMDRV/SMBACP** QIO
processing, where handling a *first* QIO left `U.PTCB` in the SM0: UCB
corrupted, so a *second* QIO's `DRQIO` validation dereferenced it and trapped.
(`U.BPKT` at +50 is also `1`, hinting the driver conflates a packet/buffer
count with the TCB pointer.) This is the toolchain's first real bug-hunt
result — from `OD:120510` alone to *"SM0: UCB `U.PTCB` clobbered to 1 by
SMDRV/SMBACP first-QIO handling."*

Methodological note: the UCB pointer `057624` appeared in the *heuristic*
kernel-stack backtrace as a bogus frame (`REQSB+4656`) — it is data (a stack
argument), not a return address. A live reminder that the heuristic scan needs
the real frame-structure walk, and that data-vs-code discrimination matters.

**Design consequence — symbolicating kernel APR5/6 frames requires the mapped
region, not just the address.** `cda.py` must, for each frame above the exec
image top, read the corresponding saved kernel PAR, find the partition/driver/
directive occupying that physical block (partition + loaded-driver walk), and
resolve against *that* region's map. Only then is the `find_pc` handoff
unambiguous (otherwise the several directive maps all "resolve" `120502` to
different, mostly-wrong modules). This is the next `cda.py` refinement; the
partition/driver walks are already prototyped (they produced this analysis).

### 2.8 A PDP-11 disassembler + automatic `fault` analysis

The debug adapter already ships a PDP-11 disassembler (`disassembleWords(words, base)`). Both additions
below are **implemented**:

- **`rsx11m_disassemble` tool** — wraps
  `disassembleWords`: give it the raw words (octal) + a base address, get one
  line per instruction. Memory-source-agnostic — feed it words from a crash
  image (`cda.py`), a live ODT read, or a task/exec image. Pairs with
  `rsx11m_find_pc` to name the address.
- **Automatic `fault` analysis** — `cda.py fault` (and the future
  `rsx11m_crash_fault` tool) mechanizes §2.7 steps 4–5 for OD/NXM crashes.
  It carries its own compact PDP-11 decoder with **effective-address
  computation** (`decode_insn`, `Operand.effective_address`): translate
  `$CRUPC`, find the instruction ending at it (forward-align to dodge
  backward-decode ambiguity), compute each operand's EA from the saved
  registers, flag the odd/NXM one, and trace the offending register's
  provenance by a forward-aligned scan for its last writer. On our fixtures it
  emits exactly the hand analysis:

  ```
  crash reason : CPU abort: odd address at 120510 …
  faulting insn: 120502  CMP 000006(SP),000004(R1)
  odd reference: 000004(R1) with R1=000001 -> EA 000005 (odd)
  reg loaded at: 120466  MOV 000040(R1),R1   (corrupt pointer/link)
  ```

  (38 tests total, incl. the fault chain, the EA computation, §2.9, the §2.10
  task-space read, and the CRASH2 EMT software-trap crash.) Symbolication
  of the frames is the `find_pc` handoff — here they'd resolve to `DRQIO+256`/
  `DRQIO+242` against the DR211M map (§2.7).

### 2.9 Crash taxonomy + pool validation (internals.txt Ch.10)

The RSX-11M internals course notes, Chapter 10 "System Crashes", give the
authoritative crash-processing model. Two pieces are now folded into `cda.py`:

- **Crash sequence + SST fault code.** Only certain SSTs are legal in system
  state; any other software fault recognised there signals a crash through the
  processor trap mechanism, in one of three sequences:
  1. **IOT** — the Executive detected an inconsistent system state and executed
     `IOT` (only in `DRDSP`/`SSTSR`); just PC and PS are pushed, R0–R5 are *not*
     saved. This is the bugcheck / consistency-check crash (e.g. a pool link
     error).
  2. **EMT/TRAP** in system state — a directive-save runs, then the Executive
     issues `IOT` and continues as for IOT.
  3. **SST** — any other trap (odd address, illegal instruction, memory-
     management fault, floating-point) vectors to `SSTSR`, which pushes a
     fault-code frame (byte-count, fault-code, trap-specific data, then the
     saved context) and jumps to `$CRASH`.

  (Powerfail and parity traps do *not* crash.) `crash_reason()` now labels the
  sequence and, for a processor abort, maps it to the **SST fault code** table
  (Table 18-2): `0` trap-through-vector-4 (odd address / NXM / bus timeout),
  `2` segment fault, `4` T-bit/BPT, `6` IOT, `10` illegal instruction, `12`
  non-RSX EMT, `16` floating-point. On the `crash.dsk` fixture: `crash_sequence
  = "SST (trap in system state)"`, `sst_fault_code = 0`, corroborating the
  CPUERR odd-address reading.

  **Software-trap crashes (`CRASH2.dsk` — a different crash).** An EMT / TRAP /
  IOT / BPT taken in system state also crashes, but sets *neither* the `$BCFAC/
  $BCERR` bugcheck cells *nor* a CPUERR bit — so the first cut called `CRASH2` a
  "forced crash." It is not: XDT reported `EM:053122`. `crash_reason()` now, when
  there is no `$BCFAC` bugcheck and no CPU abort, disassembles the instruction
  just before the saved PC (these traps are one word, so PC-2 *is* the
  instruction) and classifies it (`EMT`/`TRAP`/`IOT`/`BPT`), with the internals
  Ch.10 crash sequence and SST fault code.

  **`EMT 374` is special — it is the RSX bugcheck trap** (the `BGCK$` macro).
  Its facility and error codes follow it **inline** (the trap reached XDT before
  the bugcheck handler could fill `$BCFAC/$BCERR`), so `crash_reason()` reads the
  two words after the EMT and decodes them against the same `BF_FACILITY/
  BE_ERROR` tables. On `CRASH2` that yields the true reason — a *deliberate*
  bugcheck: `BUGCHECK task exit/abort: ACP aborted` (`facility 311` = `BF.XIT`,
  `error 207` = `BE.ACP`). This was confirmed against the Executive source
  (`REQSB.LST`): `$ABTSK+146` is literally `BGCK$A BF.XIT,BE.ACP,FATAL ;CRASH
  SYSTEM ON ACP ABORTS` — RSX-11M-PLUS intentionally crashes when an ACP is
  aborted, and the user hit it with `ABO SMBACP` (the SMB ACP from §2.7). The
  secondary signal that this is *not* task context — `R5 ≠ $TKTCB` — is a
  consequence of the bugcheck firing deep inside abort processing, not a
  corruption. Supporting changes: the disassembler now decodes
  `EMT/TRAP/IOT/BPT/HALT/RTI…` (not a bare `.WORD`), and `fault` (an
  odd-address/NXM tool) defers to `crash_reason` on a software-trap or bugcheck
  crash. See §3 for this worked example as a skill run.

- **Pool free-list validation — `cda.py pool`.** Chapter 10's worked example is
  a *pool link error*: a task allocated an 84-byte block, then a `MOV` that
  should have been `MOVB` overran it into the adjacent free block's link words;
  the next pool operation followed the smashed link and the Executive
  IOT-crashed. CDA reported `Pool link error at nnnnnn -- FWD ptr = nnnnnn,
  Size = nnnnnn`, and — crucially — the *current task was not the culprit*.
  `pool_check()` walks the free list from `$CRAVL` (`[link, size]`,
  address-ordered) and validates every link; a broken one is reported in that
  exact CDA wording. On our dump the list is intact (21 blocks, our corruption
  was in an *allocated* UCB, not a free block) — but this is the canonical
  system-crash class and the direct generalisation of the §2.7 UCB-overrun bug
  to the free list. (Verified both ways: intact on the fixture; an injected
  broken link is reported.)

---

### 2.10 Task virtual-space read — the CDA `/TASK=name:a[:n]` switch

`cda.py --task NAME:A[:N]` dumps a **resident** task's virtual space, the analog
of CDA's `/TASK=name:a:n` (A octal 16-bit VA, N bytes, default 64). It builds on
the ATL (`tasks`), which now decodes each task's `T.STAT`/`T.ST2` into state
mnemonics (`TS.*`/`T2.*`, harvested from the on-disk `DR*.LST` symbol tables)
and a checkpoint-in-progress flag.

**The translation.** A task's own partition is mapped **contiguously** from its
physical base `P.REL + T.OFF` — verified two ways: that sum equals the task's
saved D-space APR0 in the crash stack, and `LOADR.MAC` loads exactly
`P.REL(pcb) + T.OFF(tcb)` into a kernel APR to reach a task's space. So APR *i*
of the task maps physical block `base + i·0200`, and

```
PA(22-bit) = ((P.REL + T.OFF) + (VA>>13)·0200) << 6  +  (VA & 017777)
```

valid while that PAR stays inside the partition `[P.REL, P.REL+P.SIZE)`. A VA
past that boundary lives in an **attached region** (resident library / common —
typically the high APRs, which read identically in I- and D-space) and needs
window-block resolution; those words are flagged `~attach`, never silently
mis-read. Residency is gated on a valid `P.REL` whose base falls within the
dumped memory, and a `TS.CIP` (checkpoint-in-progress) task is warned about
since its pages may be moving.

This is the same math cda.py already uses for the *current* task via the
crash-stack user D-PARs — the only difference for an arbitrary resident task is
sourcing the base from `P.REL + T.OFF` instead of the saved APRs. Example:

```
$ cda.py crash.dsk --stb rsx11m.stb --task F11ACP:1000:40
TASK: F11ACP  TCB 113054  partition 'GEN'  state CHK STP
  PCB 030304  P.REL 021324  T.OFF 000011  resident True
  D-space virtual dump from 001000 for 32. bytes:
   001000  000000 000000 000000 000000      ........
   ...
```

Limitation (documented): only the task's own partition is mapped; full
attached-region / mapped-array support means walking the header window blocks
(`W.B*`), a later enhancement.

### 2.11 Stale-pointer check: `tcb --addr` (and the task-list bound)

Several crashes have the same shape: a driver or common keeps a TCB (or UCB)
pointer in its own table, the owner exits, the block returns to pool, and a
later callback writes through the pointer into whatever the block now holds.
The visible failure is far from the cause, e.g. an odd-address trap in the
SYSXT scheduler scan (`$SPH71`, `MOV T.ST2(R5),R3` with garbage in R5) after
`$SETF` was called with the TCB of an exited task.

`cda.py … --addr OCTAL tcb` answers the one question that settles it: *is this
address a TCB the Executive still knows?* It walks both lists and reports the
task name when it is on them, otherwise "on neither list: freed or never a TCB"
together with the first raw words (a recognisable pool header or another
structure means the block was reused). Find the saved pointer first (a slot
table can be located in the dump by a signature of its constant words), then
test it:

```
python3 tools/cda.py CRASH.dsk --stb rsx11m.stb --addr 62440 tcb
062440: on neither list: freed or never a TCB (use-after-free if a structure
        still points here)
```

`--json` gives `live`, `on_task_list`, `on_active_list`, `name`, the list
sizes and `raw_words`.

Also fixed here: `tasks` (and `tcb`) stopped the active-list walk after 64
entries, so on a busy system the listing was silently truncated. The bound is
now 2048 (only a guard against a looping list), and a list that ends at its
own head is handled.

`pmd.py` imports `cda.py` from its own directory, so it now runs from any
working directory and under `python3 -I` (it previously failed with
`No module named 'cda'` there).

## 3. Stage 2 — crash analysis workflow (skill candidate)

The procedure a human (or agent) follows with `cda.py`, mirroring cda.txt
Chapter 4:

1. **Open & validate**: `cda.py info` — confirms it is a crash dump, prints
   crash time, system name, sizes.
2. **What faulted**: `regs` — PC/PSW before the crash (`$CRUPC`/`$CRUST`),
   CPU error register. Map PC to a module via the Executive map/STB or, for a
   driver/task, via the kernel APR5/6 PAR values (cda.txt §4.1.1: PAR slots 5–6
   name the physical base of whatever was mapped; correlate with partition
   info). This mirrors loadable XDT's `/FLAGS=1` extended entry display
   (registers, kernel stack, kernel APR5/6), which is the precedent for what
   this output should contain.
3. **Decode the bugcheck** (if the crash came through the Bugcheck facility /
   XDT `BC:` entry): low core holds `$BCPC` (bugcheck PC), `$BCFAC` (facility
   code), and `$BCERR` (error code). `cda.py` ships the code tables from
   xdt.txt Tables 2-1/2-2 (= cda.txt Appendix D) and prints symbolic names:
   - Facility (`BF.*`): 200 terminal driver; 300 Exec general; 301 XDT;
     302 multiprocessing; 303 pool/CORAL; 304 error logging; 305 consistency
     check; 306 INITL; 307 DVINT; 310 parity; 311 exit/abort; 312 QIO;
     313 seek optimization; 314 accounting; 315 kernel AST; 316 directives;
     317 sanity timer.
   - Error (`BE.*`): 001xx SST-type (100 odd address, 102 segment fault,
     104 BPT, 106 IOT, 110 illegal instruction, 112 EMT, 114 TRAP, 116 stack
     overflow); 002xx internal inconsistency (202 double fork, 203 ISR
     clobbered R0–R3, 206 database consistency, 211 no current task, …);
     003xx pool (300 no pool, 301 double deallocation, 302 bad block size,
     303 below pool, 304 past end of pool, 305 bad fragment); 0004xx group
     global event flags; 1001xx–1013xx multiprocessor-specific.
   The trap-entry taxonomy (xdt.txt Table 1-1) also labels non-bugcheck
   crashes by vector: OD/SO (vector 4), IL (10), BE/TE (14), IO (20),
   EM/BC (30), MP (250).
4. **System state**: `$STKDP` — +1 user state, 0 system state, negative
   interrupt state (each nested interrupt decrements it; xdt.txt §1.4.1) —
   selects how to read the kernel stack. `$FORK` heads the queue of suspended
   driver fork processes awaiting system state.
5. **Kernel stack walk**: `stack` — between `V$$CTR`/`$STACK` and SP(K);
   annotate SST frames (PSW, PC, DIRSV return, SST info, R5..R0) and
   interrupt/`$INTSV` frames (PSW, PC, `$INTSV` return, R5, R4) per §4.1.2.
6. **Current task**: `task` — `$TKTCB` → TCB: name (RAD50 `T.NAM`), status
   words (`T.STAT/T.ST2/T.ST3` decoded to the TS./T2./T3. bits), partition
   (`T.PCB` → PCB: base, size, attachments), header (`$HEADR`/`$SAHDB`) with
   the task's saved user registers and window blocks → **mapped regions**.
7. **Wider sweeps** as needed: `tasks` (active list via `T.ACTL`), pool
   statistics, device/UCB state, clock queue.

**The canonical interpretation procedure** (internals.txt Ch.10, "Finding the
Cause of a System Crash") — the backbone of the skill:

1. Get the KERNEL stack pointer.
2. Examine the KERNEL stack and `$STKDP` for the *sequence of events* (the
   traps and interrupts that nested before the crash). Contents partition by
   the saved PS words: the next PS is 9 words on for a trap/fork, 5 words on
   for an interrupt; an SST context (11 words + trap-specific) is always the
   *last* one pushed.
3. Find the PC and PS at the trap (from the kernel stack).
4. Determine the APRs in use and which APR mapped the faulting instruction.
5. Use the memory map to locate the partition/region.
6. Use the listing + map of the code in that region to locate the instruction.

**Two caveats the skill must state up front** (Ch.10, and borne out by our own
`OD:120510` case):

- **The current task may not be the culprit.** The crashing sequence runs in
  whatever task held the CPU; the *cause* is often another, recently-active
  privileged task or driver. Report `current_task` as context, not blame.
- **The database may have been corrupted long before the crash.** A smashed
  pool/UCB link sits quietly until the next allocation or dereference trips
  over it (exactly our SM-driver bug). So `fault` provenance and `pool` state
  matter more than "who was running."

Deliverable — **implemented** at `skills/rsx11m-crash-analysis/SKILL.md`. It
wraps this recipe with interpretation guidance and, front and centre, the
**deliberate-crash signatures** (ACP-abort bugcheck, other `BGCK$`/EMT-374
bugchecks, IOT consistency checks) so the analyst rules out a policy crash
before hunting a corruption bug — plus the genuine-fault signatures
(odd-address `fault`, `pool` free-list corruption, wild branch) and the two
caveats. The skill runs `cda.py` directly and calls the stage 3 tools when
available.

### 3.1 Worked skill run — `CRASH2.dsk` (`ABO SMBACP`)

A full pass of the procedure on the second fixture, showing how a *deliberate*
bugcheck is told apart from a fault, and how the source disk closes the case.

1. **`info` / `regs`.** PC/PS `053122 / 030005` (kernel, prev user), **CPUERR
   clear, `$BCFAC/$BCERR` = 0.** The first read is "forced crash" — but XDT had
   said `EM:053122`, so *don't trust the fallback*: an EMT crash sets none of
   those cells. `crash_reason` now inspects PC-2.
2. **The trap.** PC-2 (`053120`) = `104374` = `EMT 374` — the `BGCK$` bugcheck
   trap. Its inline codes (words at PC, PC+2) decode to **facility 311 =
   task exit/abort, error 207 = ACP aborted** →
   `BUGCHECK task exit/abort: ACP aborted`.
3. **APR / region.** `053120 >> 13 = 2` → kernel I-space APR2, the Executive
   image. The exec `.MAP` resolves it to **`REQSB+152`** (the STB heuristic said
   `$ABTSK+146`; both agree — `$ABTSK` is at `REQSB+4`).
4. **Source confirmation (the disk).** `REQSB.LST` at offset `000152` is
   literally `BGCK$A BF.XIT,BE.ACP,FATAL ;CRASH SYSTEM ON ACP ABORTS`. So the
   `EMT 374` is *intended* code, not corruption — RSX-11M-PLUS crashes on
   purpose when an ACP is aborted without PMD (`$ABTSK`: check `T3.ACP` → check
   `T3.PMD` → `BGCK$A`).
5. **Who / why.** Current task is `MCR...` (the `ABO` command), and the target
   is the **SMB ACP** — `ABO SMBACP`. `R5 ≠ $TKTCB` is expected here (the
   bugcheck fires deep in abort processing, not in task context), *not* a
   corruption signal — the §3 "current task may not be the culprit" caveat in
   reverse: here the crash is neither the current task's nor a corruption's
   fault, it is policy.

Lesson folded back into the tool: a "no `$BCFAC` bugcheck / no CPUERR" result is
**not** automatically a forced crash — check PC-2 for a trap, and treat
`EMT 374` as a bugcheck with inline codes. This is exactly the kind of
"deliberate crash" signature the skill must recognize so it doesn't send the
user hunting for a memory-corruption bug that isn't there.

**And the fix is in the ACP, not a reboot.** `$ABTSK` reaches the ACP bugcheck
(`7$`) only when *no* Requested Exit AST is declared: on an `ABO` it first calls
`$DASTT` for the abort AST (`AS.REA`) and, if one is set up, *returns* (`5$`)
instead of crashing — the AST then fires in the ACP's context. So an ACP that
declares a Requested Exit AST (`SREA$`, or extended `SREX$` — *not* `SPRA$`,
which is power-recovery) turns `ABO <acp>` into a graceful, self-controlled
`EXIT$S`; the exit path (`$DREXT`, module DREIF) has no bugcheck for ACPs. The
supported shutdown remains `DMO` (dismount) → the ACP drains (`US.MOU`, VCB
transaction count → 0) and exits. Confirmed against the Executive source and
`up_your_acp.txt` §3.6/§3.8. A survey of the shipped sources found **no ACP**
(F11ACP/FCP, RMTACP, RMHACP, QDACP) using an abort AST — only system *tasks* do
(e.g. `SHUTUP`: `SREA$S #EXIT ;IF ABORTED..CLEAN UP`) — so for an ACP this is an
unconventional but valid hardening; the conventional shutdown is dismount.

### 3.2 Worked skill run — `CRASH3.dsk` / `CRASH4.dsk` (corrupted kernel *code*, root-caused)

The third distinct root-cause class, and the one most easily misread: not a
corrupt *data* pointer (§2.7) and not a deliberate bugcheck (§3.1), but
**overwritten executable code**. Two fixtures capture the *same* wild write in
two different Executive builds, and together they pin the source defect.

1. **`info` / `fault`.** Odd-address abort at PC `127302`; current task
   `INST31` (an ordinary privileged task). `fault` → faulting instruction
   `127274 MOV #1,@072042(R1)` with `R1=060276` → EA `016467` (odd). The tell is
   the operand: an index of `072042` is far too large for any real structure
   reference — first red flag that this is not normal code.
2. **Symbolicate.** `127302 >> 13 = 5` → kernel APR5, the *windowed directive
   partition*; the region map resolves it to `DRSPW` in the **DR211M** directive
   image. So a Spawn/`RPOI$` directive entered `DRSPW`.
3. **Diff against the pristine source (the payoff).** `DRSPW.LST` at this point is
   the `RPOI$` exit-flag sequence `MOVB 13(R3),R2 / MOV #1,$TEMP3`
   (`116302 … 012767 000001 000000G`). DR211M is a *resident* partition, so read
   it at its **fixed physical base `1220400`** (from the `$PARHD`/region walk —
   *not* the crashing task's saved I-PAR5, which in a forced capture maps
   something else) and diff the whole 8 KB window against the pristine module:
   - **`CRASH3`** (Exec build A): the two **opcode** words are each `+2` —
     `116302 → 116304`, `012767 → 012771` — turning `MOV #1,$TEMP3` into a store
     *through R1* at an odd address (the fault above). The immediate `#1` is intact.
   - **`CRASH4`** (Exec build B, the *matching* build for the shipped
     `SMDRV V03.17` sources): the opcode words are **pristine**, but the immediate
     operand is `+2` — `MOV #1,$TEMP3 → MOV #3,$TEMP3` (`000001 → 000003`).

   In *both* dumps the corruption is a **`+2` read-modify increment** that **roves
   within a 4-word window** of the same `DRSPW` routine; **only those words differ**
   across the entire 8 KB directive image (7 words total, and the other few are
   volatile stack scratch at the partition top). 14+/16 surrounding opcode words
   are byte-identical — rules out version skew, proves the *code* was overwritten.
4. **Characterize the write — it is a byte-level `+2`, not a copy.** Take the low
   byte of each corrupt word: `302→304`, `67→71`, `01→03` — every delta is `+2`
   **in the low byte only, no carry**. So this is a **byte read-modify (INCB
   class)**, not a word store and not a buffer copy. That rules the copy paths
   *out*: a `MOVB` loop (`SMCPIN`/`SMCPOU`) deposits buffer *bytes*, and the
   probe's canary (512 × `A`, 1 × `B`, 511 × `Z`) appears **once** in memory (the
   ACP's received copy at phys `1766376`), never inside kernel code. A stray
   *increment* of a byte counter through a bad pointer fits; a copy does not.

   > **Increment vs. constant deposit — verified, not assumed.** The three
   > corrupted words hold three *different* values (`116304`, `012771`, `000003`),
   > yet each equals **its own** pristine value `+2`. A `MOV #const` store can't
   > produce that — it doesn't read the cell, so it can't land on "whatever was
   > there, plus 2" across three different starting values. `BIS`/OR is out too
   > (the XOR deltas differ: `06`/`016`/`02`, and it clears low bits). So it is
   > genuinely a read-modify `+2`, which keeps the search on the *rare* increment
   > instructions and off the far more numerous `MOV #const`/copy stores. (The
   > pristine reference, `DRSPW.LST`, is extracted RSX-11M source from the dump
   > disk — same build — not SM/SMB code, so the `+2` is not a version artifact.)
5. **What is NOT the cause (ruled out).** Two tempting explanations do *not* hold:
   - **A `MOVB` copy with a bad relocation bias** (`SMCPIN` under `SWSTK$`) — ruled
     out by (4): a copy deposits data bytes, not a `+2`.
   - **An undersized SM UCB.** An earlier source revision reserved the eight
     Executive-owned cells `U.PTCB..U.PART` (offsets `040..056`, 16 bytes) with
     `.WORD 8.` — a single 2-byte word — which, against `smpre.mac`'s
     `UXBAS == U.PART+2`, is a 14-byte shortfall that would land the driver's
     `UX*` counter `INC`s outside the object. **But the shipped/matching build
     does not have this bug:** `smdat.mac` V02.11 uses `.BLKW 8.` (the full 16
     bytes; `UXSIZ` and every `UX*` offset check out), so with `R5` = the
     correctly-built SM UCB none of `INC UXTRN/UXFWD/UXERR/UXMNT/UXDSM/UXCMP(R5)`
     can reach the directive partition. (The `.WORD 8.` variant was a real defect
     — it was the original MACRO-11 **Phase error** — but it was fixed before this
     build and is not CRASH4's cause.)

   The vectored-driver bootstrap `SMPWF`/`EXEVEC` is a legitimate no-sysgen
   pattern, also *not* the bug. `INST31`/`BRKT0` are innocent victims that merely
   *ran* the corrupted `DRSPW`.
6. **The structural key — the corrupt code windows into APR6, aliasing the
   driver's relocated buffers.** `DIR11M` is a **38 KB windowed** directive
   partition (`P.REL=12015`, phys base `1201500`). The corrupt byte at phys
   `1225676` is at partition offset `024176` — i.e. it lands in the partition's
   **APR6** window, kernel VA `144176` (`140000–157777`), *not* APR5. That is the
   same virtual range the SM driver's `$RELOC` hands back as "APR6-normal"
   addresses (`140000–157777`) for every relocated caller buffer. So corrupt
   directive code and relocated buffer addresses occupy **one virtual window**,
   distinguished only by which physical page `KDSAR6` maps — and during the
   driver's own directive-context execution `KDSAR6` maps the directive partition.
   A relocated-buffer write issued while `KDSAR6` still frames the directive
   partition therefore lands in `DRSPW`, and the target *roves* as the relocation
   offset shifts run to run. This reframes the class from "arithmetic" to a
   **mapping/timing alias**.
7. **Candidates ruled out on the `IO.WVB` path (from the current sources).**
   - `INCB A.IOC`/`INCB P.IOC` (smdrv) — gated to `IO.CTL`; `SMRPROBE` issues no
     `IO.CTL`, so never reached.
   - `SMPLU2`'s `MOV R4,@I.LN2` — `ACPCMP` calls it only for
     `AC.ACR/AC.DAC/AC.AER/AC.DER`; the `IO.WVB` completion action is `IW.NON`(0)
     or `AC.ERR`(−1), so it is skipped.
   - `SMCPIN`/`SMCPOU`/`SMIN` copy loops — write the **ACP** work buffer via a
     `KDSAR6` the ACP sets explicitly; and a copy deposits data bytes, not a `+2`.
   - `UX*` counters — fixed offsets in a correctly-sized UCB (verified intact live:
     `UXFWD=8`, `UXCMP=8`, `UXTRN=0`, `UXERR=0`).
8. **The byte read-modify — `W.IOC`, shared between the ACP and the Executive.**
   The one byte read-modify near this data is **`INCB W.IOC(R0)`** in `IOACR` (the
   `IO.ACR`/`IO.ACW`/`IO.ACE` access handler), with its peer `DECB W.IOC(R0)` in
   the deaccess path. `W.IOC` is the FILES-11 window block's **I/O-count byte**
   (window offset 2); the source annotates it `"Executive window I/O count;
   $IOFIN owns it"` and `"balanced by virtual $IOFIN"`. **IOACR's own `INCB` is
   *not* the corrupter:** it runs in ACP **task state** on a freshly-allocated
   ACP-pool window (`C.LUT2=0` for the probe's first `IO.ACW` → allocate → `INCB`
   → publish), correctly mapped in the ACP's own context. (The nearby
   `UX*`/`C.ERR`/`DBG*` churn is **breadcrumb tracing**, not functional — do not
   chase it.)
9. **Leading mechanism (code-grounded) — IOACR sets the trap, `$IOFIN` springs
   it.** `IOACR` publishes the ACP's window-block address into the **caller's
   LUT2** (via `SMPLU2`, `MOV R4,@I.LN2` through `KDSAR6=P.REL(header)`), which
   marks the SM "file" as *open* to the Executive. `SMDRV` explicitly warns this
   is dangerous: *"LUT2 contains an ACP-task address which `$IOFIN` must not
   dereference as an F11ACP window"* (smdrv.mac 202–203). If that suppression is
   incomplete, the Executive's virtual-I/O path treats the `IO.WVB` as a Files-11
   transfer, **dereferences the LUT2 as an F11 window, and does `INCB`/`DECB
   W.IOC` through it in kernel/system state** — but the LUT2 holds an *ACP-task
   D-space* address, interpreted under **kernel APR6**, which is the window the
   38 KB directive partition occupies (step 6). That `$IOFIN` `INCB` lands in
   `DRSPW`. This fits the observables — corrupt *code* in the APR6-aliased
   directive partition, a target that *roves* with the per-run window address, and
   the driver's own stated hazard. The user's parallel observation — **`SMBWRT` is
   meant to run only in the ACP's *user* context; if the Executive drives this
   path in *kernel* context, its `MOVB` request-build copies scribble under kernel
   mapping too** — is the same defect class: an ACP-user-space window/pointer
   operated on by Executive/kernel-context code. **This is now experimentally
   confirmed** — see 9a/9b: a PEEK harness shows the `+1` landing on the
   non-transfer window ops (`IO.WAT`, `IO.DAC`) while the transfer (`IO.WVB`) nets
   zero, exactly the paired-`W.IOC`-bookkeeping signature, and the trigger is a
   write-support change that gave the SM window an F11-standard `W.IOC` byte.
9a. **Experimental confirmation — a PEEK harness pins it to `$IOFIN` window
   bookkeeping.** A probe that reads the three target words after each QIO gives
   the decisive pattern:

   | op | Δ target | reading |
   |----|----------|---------|
   | `IO.CRE`/`IO.ENA`/`IO.ACW` | `0` | window created + LUT2 published; not yet *used* |
   | `IO.WAT` | **`+1`** | `$IOFIN` `INCB W.IOC` through the LUT2, unbalanced |
   | `IO.WVB` | **`0`** | transfer: `$IOFIN` `INCB`+`DECB` **balance** on the phantom |
   | `IO.DAC` | **`+1`** | `$IOFIN` `INCB`; ACP clears LUT2 / `DECB`s the *real* window, so the balancing `DECB` never lands on the phantom |

   `IO.WVB` netting **zero** is the confirmation: a *transfer* brackets `W.IOC`
   symmetrically (the phantom `INCB`/`DECB` cancel), while the non-transfer window
   ops (`WAT`, `DAC`) leave an unbalanced `+1` — a signature only paired window
   bookkeeping produces, not a copy or a constant-store. The two `+1`s (`WAT` +
   `DAC`) are the CRASH4 dump's `+2`.
9b. **The regression and the fix.** `IODAC`→`WNFREE` runs in ACP *task* state on
   the **real** window (`DECB W.IOC`, zero the slot) — not the corrupter; its own
   comment `DECB W.IOC(R0) ; $IOFIN sees cleared LUT2` documents the intended
   invariant: **clear the caller LUT2 before completion so `$IOFIN` does *not* also
   manage `W.IOC`.** The corruption is `$IOFIN` doing that management anyway,
   through a caller LUT2 that holds the ACP's **APR6-range window VA**, under
   **kernel** APR6 = the windowed directive partition. What invited `$IOFIN` in is
   a *write-support* change: the SM window deliberately places its I/O-count byte
   at the F11-standard offset (`WA.IOC == W.IOC`, asserted by `.IIF`), giving the
   window an F11 shape the Executive now bookkeeps. Before write support there was
   no `W.IOC` field, so the read path's `IO.DAC` was clean — which is why **`IO.DAC`
   (shared by read and write) is the smallest reproducer to diagnose first.**
   Decisive experiment: run a read-only probe (`IO.ACR`→`IO.RVB`→`IO.DAC`) under
   the PEEK harness — if read-`IO.DAC` now corrupts, the bug is in the shared
   window/LUT2/`$IOFIN` machinery; if it stays clean, the write ops (`WAT`/`WVB`)
   leave the state that makes the shared `IO.DAC` corrupt. **Fix:** honor the
   `$IOFIN sees cleared LUT2` invariant on *every* path (the write path violates
   it), or don't present an F11-window-shaped ACP pointer in the caller LUT2 that
   `$IOFIN` will dereference under kernel mapping at all. (The earlier
   read-specificity worry in prior revisions was aimed at the transfer `IO.WVB`;
   the true trigger is `IO.WAT`/`IO.DAC`, which reads either don't issue or issued
   before the F11-`W.IOC` field existed.)
10. **Closing it live (XDT has no watchpoints).** The corruption is at a *fixed*
    location (`DRSPW+304`, phys `1225676`; flips `000001→000003`). XDT examines any
    physical location by loading a kernel-APR bias and reading `120000+displacement`
    (XDT manual §2.1.4). For phys `1225676`: bias `012256`, displacement `076`, so
    the **examine recipe** is:
    ```
    XDT>172372/ nnnnnn 12256     ; kernel D-APR5 <- DRSPW page (save old nnnnnn)
    XDT>120076/ 000001            ; clean == 000001 ; corrupt == 000003
    XDT>172372/ 12256 nnnnnn      ; restore APR5
    ```
    **Bisect by QIO:** the driver `SMINI` runs in system state for every QIO, so
    set an XDT breakpoint there (`OPEN <SMINI>/DRV=SM0:`, driver offset `000040`,
    or the §2.1.3 map-and-deposit-`BPT`). At each `BE:` trap, read `R1`=packet →
    `I.FCN` to identify the QIO (`IO.CRE/ENA/ACW/WAT/WVB/DAC`), run the examine
    recipe, and `P`. The QIO across which `120076` flips names the culprit (allow
    for ACP asynchrony — the flip may show at the *next* driver entry after the
    culprit's ACP completion). Per step 9, watch **`IO.ACW`** (phase 3, where
    `IOACR` does `INCB W.IOC` and `SMPLU2` publishes the LUT2) and **`IO.WVB`**
    (phase 5, where `$IOFIN` may treat it as virtual I/O and touch `W.IOC`).
    Breakpoint `IOACR`'s `INCB W.IOC(R0)` to record the *published* window address
    (`R0`); the decisive check is then whether `$IOFIN` **re-touches `W.IOC`** at
    `IO.WVB` completion — confirm it sees the SM `IO.WVB` as virtual I/O (LUT2
    non-zero) and, if so, whether its `INCB`/`DECB` effective address maps to phys
    `1225676` under kernel APR6. Recording this limit
    *is* the skill lesson — a forced capture proves a corruption exists and its
    shape, but a transient wild write is pinned at the scene, not in the morgue.

**Signature — corrupt code.** The fault instruction decodes with an implausible
operand (a huge index, a nonsense register reference), the current task is
innocent, and **diffing the in-memory module (exec `.MAP` → module → the source
disk `.LST`) shows a few opcode/operand words differing from the pristine image**.
**Read the delta to classify the writer:** a run of buffer/ASCII bytes ⇒ a stray
*copy*; a small **byte-level `+N` read-modify** at a target that **roves between
reboots** ⇒ a stray *increment* through a bad pointer. The fix is upstream — a
victim module never needs debugging — but naming the exact writer requires
tracing the corrupt pointer, not guessing from the symptom. This is the
counterpart to §2.7 (corrupt *data*, real code) and §3.1 (deliberate bugcheck):
three fixtures, three root-cause classes.

### 3.3 When the dump is exhausted — driving XDT live

A forced or post-mortem crash dump proves a corruption **exists** and its
**shape** (what changed, where, by how much), but it cannot name a *transient*
wild write: the write-time registers and APR mapping are already gone (§3.2
step 10). When `cda.py` has taken you as far as "a byte `+N` read-modify roving
in module *M*, agent unknown," the next move is to catch the write **at the
scene** with **XDT** (the Executive Debugging Tool) on a reproducer. XDT debugs
**system-state** code only; user-task faults go to ODT, so breakpoint the
Executive/driver/ACP, not the test program.

**Examine a fixed physical location (XDT manual §2.1.4).** XDT has *no
watchpoints*, so you poll the corruption site by hand. Split the physical
address into a bias (`addr >> 6`) and displacement (`addr & 77`), load the bias
into a kernel APR, and read `120000+displacement` (APR5) or `140000+displacement`
(APR6). For the §3.2 site `1225676`:

```
XDT>172372/ nnnnnn 12256     ; kernel D-APR5 <- page  (save old nnnnnn)
XDT>120076/ 000001            ; the watched word (clean vs corrupt)
XDT>172372/ 12256 nnnnnn      ; restore APR5
```

**Bisect to the culprit operation** without a watchpoint: breakpoint a
system-state routine that runs once per step of the reproducer (e.g. the
driver's `SMINI`, via `OPEN <addr>/DRV=dd:` or the map-APR-and-deposit-`BPT`
method of §2.1.3), examine the watched word at each `BE:` trap, and note the
step across which it changes. Then breakpoint the suspect store inside that
operation and read the pointer register + `KDSAR5/6` to see which effective
address resolves to the corrupt page. Forcing a crash dump from XDT (`X`) at any
point hands the captured state back to `cda.py`.

Key APR register addresses (kernel): I-space APR5 `172352`, APR6 `172354`;
D-space APR5 `172372`, APR6 `172374`. On entry XDT's extended display already
gives the Executive registers, the kernel stack, and the saved APR5/APR6 biases.

### 3.4 Requirement — an XDT ("XDB") automation layer

Everything in §3.3 is manual octal bookkeeping: split a physical address, pick a
free kernel APR, deposit the bias, translate the displacement, remember to
restore it, decode a TCB/UCB/window by hand-walking offsets. That is exactly the
kind of multi-lookup drudgery `cda.py` already removed for *dumps* — and it is a
**stated requirement** that the crash-analysis tooling grow a companion **XDT
automation layer** (an "XDB" layer) so the same conveniences apply to a
*live* system. Concretely it should:

- **Examine by physical or symbolic address** — take `1225676` or
  `DRSPW+304` (resolved through the same `.MAP`/`.STB`/region machinery `cda.py`
  uses) and emit the exact `APRreg/ bias` + `1x00yy/` examine-and-restore
  sequence, instead of the operator computing bias/displacement by hand.
- **Set breakpoints symbolically** — `SMINI`, `IOACR+INCB`, a driver offset — and
  emit the correct `OPEN …/DRV=`, task, or map-and-deposit-`BPT` recipe, including
  the PC-decrement/instruction-restore bookkeeping.
- **Decode structures live** — given a TCB/UCB/window/packet address, walk and
  label its fields (the same decoders `cda.py` has for dumps) rather than making
  the operator open raw offsets.
- **Translate addresses** — task VA ⇆ physical ⇆ kernel-APR-window, and identify
  which partition/region owns a physical page (the `$PARHD` walk of §2.7/§3.2).
- **Scripted poll/bisect** — drive an examine-at-each-breakpoint bisection like
  §3.3 and report which step changed a watched location, approximating the
  watchpoint XDT lacks.

The corrupt-code investigation of §3.2 is the motivating use case: with such a layer, "watch `DRSPW+304` while bisecting the SMRPROBE QIOs" is one command,
not a page of APR arithmetic.

---

## 4. Stage 3 — front-end integration

### 4.1 Approach: `cda.py` as the engine

Front ends shell out to `python3 tools/cda.py --json`. Rationale: single
implementation, testable against fixtures without any editor, and the analysis
logic stays useful outside a front end. A port to another language is
deliberately *not* planned unless the subprocess model proves painful.

Configuration: `crashImage`,
`crashStartBlock`, `crashStb` (default: the harvested `rsx11m.stb` in the target directory, see §2.1), `pythonPath`. The
macro index (`macro-libs.json`) is picked up from the workspace root
automatically, matching the language provider's behavior.

### 4.2 New tools

Named alongside the existing `rsx11m_odt_*` family:

| Tool | Maps to |
|------|---------|
| `rsx11m_crash_open` | open image + STB, run validation, return `info` |
| `rsx11m_crash_registers` | `regs` |
| `rsx11m_crash_stack` | `stack` (annotated frames) |
| `rsx11m_crash_current_task` | `task` |
| `rsx11m_crash_tasks` | `tasks` (active/resident task list) |
| `rsx11m_crash_backtrace` | `backtrace` + `userbt` (frames → `find_pc` handoff) |
| `rsx11m_crash_fault` | automatic OD/NXM root-cause (§2.8) |
| `rsx11m_crash_read_memory` | `read` (kernel-virtual or physical) |
| `rsx11m_crash_symbol` | `sym` |
| `rsx11m_disassemble` | PDP-11 disassembly over any memory source (§2.8) |

These make the stage 2 skill executable by an agent end-to-end: fetch
`crash.dsk` from the SIMH host (existing `rsx11m_ftp_download` if the image
lives on the target side, or plain filesystem if local), open, analyze.

### 4.3 Debug adapter: post-mortem ODT mode (optional, last)

The DAP adapter currently drives live ODT over telnet. A `"request": "attachCrash"` launch mode would swap the
`OdtTelnetClient` for a `CrashDumpClient` implementing the same narrow surface
the adapter uses (read registers, read memory, report stopped state) but
backed by `cda.py` subprocess calls:

- Everything is read-only; step/continue/breakpoint requests return "not
  available post-mortem".
- Registers view = crash volatile registers; memory view = kernel VA reads;
  the existing PC→source resolution (`rsx11m_find_pc` machinery) locates the crash PC in Executive or driver listings, giving source-level display of the crash site.

This is the highest-effort, lowest-necessity piece; the tools plus the
skill deliver most of the value, so 4.3 ships only after 4.1/4.2 stabilize.

### 4.4 XDT mode: live kernel debugging (future)

The counterpart to post-mortem analysis: drive **XDT** with the same debug
adapter so the Executive, drivers, and privileged tasks can be debugged
live. XDT's command language is an ODT subset (xdt.txt Table 2-4), so
`OdtTelnetClient`'s open/deposit/step machinery largely carries over, with
these deltas:

- **Transport is the console, not the network.** XDT runs at PR7 with the
  whole system frozen — the RSX telnet daemon (the normal ODT transport) is
  dead while XDT has control. The adapter therefore attaches to the target's
  *console* via a new `xdtConsolePort` setting, resolved through the existing
  proxy-telnet mechanism (which accepts either a plain port or a `"host:port"` jump-host form). This covers both target classes with no new
  transport code:
  - SIMH: the simulator's console telnet port
    (`set console telnet=<port>`), e.g. `xdtConsolePort: 10000`.
  - Real hardware: a proxy host that forwards a TCP port to the machine's
    physical console line, e.g. `xdtConsolePort: "target.example:10000"`
    where target.example proxies that port to the target.example console.
- **Prompt and entry parsing.** Prompt is `XDT>`; input errors answer `?`.
  Entry lines are `xx:address` (trap entry code + PC), or for loadable XDT
  bugchecks `BC:address facility error F/N` — parse these into a DAP
  "stopped" event with reason (Table 1-1 codes: OD, SO, IL, BE, TE, IO, EM,
  BC, MP, `nB` for our own breakpoints) and decode facility/error via the
  §3 stage-2 tables. `N` (nonfatal) means Proceed is allowed.
- **Command mapping.** Breakpoints: `a;nB` set / `nB` clear / `B` clear-all
  (8 slots, `$0B–$7B`); step `S`/`nS`; continue `P` (from breakpoint) or `G`;
  registers `$0–$7` + `$S` (PSW); memory examine/deposit `a/` and `k<CR>` as
  in ODT. Kernel **I/D-space** selection via the `I` and `D` commands (a
  concept plain ODT lacks — surface it as two memory containers in the DAP).
  Relocation registers (`a;nR`, `K` offset calc) map driver/module bases for
  source-level correlation, feeding the same PC→listing resolution used by
  `rsx11m_find_pc`.
- **Symbols.** Loadable XDT resolves `#symbol` for the families in xdt.txt
  Appendix B; resident XDT does not. Don't depend on it: the adapter resolves
  symbols locally from the harvested STB (§2.1) and sends plain octal
  addresses.
- **Entering XDT deliberately.** From a healthy system: MCR `BRK` (issued
  over the normal telnet session; the session then freezes and interaction
  moves to the console transport), or `OPEN addr/KNL|/DRV=dd:` to plant a
  BPT, or a BPT assembled into the code under test. From a hung system:
  deposit an odd address into the clock interrupt vector (location 100) —
  on SIMH, `deposit 100 101` from the sim command console, which a front end can automate; on real hardware this is a front-panel/console-ODT
  operation done by hand.
- **Exit paths.** `P`/`G` resume the system (adapter returns to normal
  operation); `X` transfers to the crash dump driver — at which point the
  §2 pipeline picks up the resulting dump. XDT→`X`→`cda.py` is the complete
  kernel-debugging loop: live inspection first, full post-mortem when needed.

Constraints to respect in the UI: while XDT has control, *nothing else runs*
(only the clock ticks) — no FTP, no telnet, no build tools; the adapter must
gate its other features. ODT-only commands (`$M/$X/$V/$D/$E/$W`
registers, `E`/`F`/`N`/`V`/`W` search/fill) must not be sent to XDT.

---

## 5. Open questions / risks

1. ~~**Crash-stack layout** (`$CRSBF` area) is defined in `CRASH.MAC`, which
   we don't have.~~ **Resolved**: `[9,8]CRASH.MAC` was recovered from the
   `crash.dsk.gz` volume; the layout table in §2.1 is taken
   from its save-sequence comment. Golden dumps (§2.4) still serve as the
   cross-check.
2. **OCR errors** in Appendix B/C offsets — now confined to the *fallback*
   table, since harvested `EXEMC.MLB` macros are the primary offset source
   (§2.1; `[1,1]EXEMC.MLB` on the fixture disk carries all 56 definition
   macros). Mitigation for the fallback: golden-dump assertions, plus the
   exec sources present on the fixture disk (`[1,1]LOWCR.MAC`, `[9,20]`
   listings).
3. **Multiprocessor dumps** (`M$$PRO`): per-CPU register saves and
   `$CRMS1/$CRMS2` flows differ. Defer; single-CPU first.
4. ~~**STB record framing**~~ **Validated**: the 2-byte-count formatted-binary
   parser was exercised against `[1,20]RSX11M.STB` extracted raw from the
   fixture disk — 160 records, 2,315 global symbols, and `$CRMS0` resolved to
   the exact address found empirically in the matching system image. The
   `0xFFFF` end-of-block filler must be skipped (records do not span blocks).
5. **Kernel D-space systems**: pointer chases must consistently use D PARs;
   easy to get subtly wrong. Golden dump should be a D-space system since
   that's the common M-PLUS configuration.
6. **Where does `crash.dsk` live?** For SIMH-hosted targets the image is a
   host-side file (ideal). For real hardware, the dump must be copied off the
   crash volume first; document `dd`-style extraction once, in the skill.
