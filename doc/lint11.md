# lint11 — PDP-11 / Macro-11 Lint and Peephole Optimizer

<!-- toc -->

- [Status](#status)
  - [Listing-aware correctness for Macro-11 and overlays](#listing-aware-correctness-for-macro-11-and-overlays)
  - [Bounded condition-code liveness](#bounded-condition-code-liveness)
- [Architecture](#architecture)
  - [Pipeline](#pipeline)
  - [IR Design](#ir-design)
  - [Peephole Window](#peephole-window)
- [Peephole Optimization Rules](#peephole-optimization-rules)
  - [Group 1 — Constant Folding / Immediate Simplification](#group-1--constant-folding--immediate-simplification)
  - [Group 2 — Redundant Move Elimination](#group-2--redundant-move-elimination)
  - [Group 3 — Stack Cleanup Consolidation](#group-3--stack-cleanup-consolidation)
  - [Group 4 — PDP-11 Addressing Mode Exploitation](#group-4--pdp-11-addressing-mode-exploitation)
  - [Group 5 — Condition-Code Awareness](#group-5--condition-code-awareness)
  - [Group 6 — Branch Optimization](#group-6--branch-optimization)
  - [Group 7 — Byte vs Word Operations](#group-7--byte-vs-word-operations)
  - [Group 8 — Algebraic Identities](#group-8--algebraic-identities)
  - [Group 9 — EIS / Immediate Folding](#group-9--eis--immediate-folding)
- [ISA Compliance Flags](#isa-compliance-flags)
  - [--no-eis — EIS not available (PDP-11/05, /10, /20)](#--no-eis--eis-not-available-pdp-1105-10-20)
  - [--no-fpu — FPU not available (no FP-11 or FIS option)](#--no-fpu--fpu-not-available-no-fp-11-or-fis-option)
  - [Target-architecture quick reference](#target-architecture-quick-reference)
- [Register Allocation Analysis](#register-allocation-analysis)
  - [Goals](#goals)
  - [RSX-11M Save Conventions](#rsx-11m-save-conventions)
  - [Algorithm Sketch](#algorithm-sketch)
  - [Calling Convention Context](#calling-convention-context)
- [Stack Balance Analysis (ST01)](#stack-balance-analysis-st01)
- [Additional Optimization Opportunities](#additional-optimization-opportunities)
  - [Loop Optimizations](#loop-optimizations)
  - [Tail-Call Elimination](#tail-call-elimination)
  - [Multi-Instruction Patterns (window ≥ 3)](#multi-instruction-patterns-window--3)
  - [Instruction Selection](#instruction-selection)
- [Graph-Based Optimizations](#graph-based-optimizations)
  - [1. Control Flow Graph (CFG)](#1-control-flow-graph-cfg)
  - [2. Dominator Tree and Natural Loop Detection](#2-dominator-tree-and-natural-loop-detection)
  - [3. Register Interference Graph (RIG) — Graph-Coloring Allocation](#3-register-interference-graph-rig--graph-coloring-allocation)
  - [4. Data Dependence Graph (DDG)](#4-data-dependence-graph-ddg)
  - [5. Call Graph](#5-call-graph)
  - [6. Reaching Definitions and Sparse Constant Propagation](#6-reaching-definitions-and-sparse-constant-propagation)
  - [Graph Pass Ordering](#graph-pass-ordering)
- [CLI Contract](#cli-contract)
  - [There is no --fix](#there-is-no---fix)
- [MK: pre-assembly checks (formerly macck.py)](#mk-pre-assembly-checks-formerly-macckpy)
- [Reports for a project: make lint](#reports-for-a-project-make-lint)
  - [False positives removed](#false-positives-removed)
  - [Confirmed vs advisory findings](#confirmed-vs-advisory-findings)
  - [Using --map for cross-module confirmation](#using---map-for-cross-module-confirmation)
  - [Using --alloc / --free for memory lifetime analysis](#using---alloc----free-for-memory-lifetime-analysis)
  - [Running the test suite](#running-the-test-suite)
- [Memory Handle Lifetime Analysis (Phase 7)](#memory-handle-lifetime-analysis-phase-7)
  - [Handle states](#handle-states)
  - [Transfer rules](#transfer-rules)
  - [RSX-11M calling convention](#rsx-11m-calling-convention)
  - [Suppression rules](#suppression-rules)
- [Implementation Plan](#implementation-plan)
  - [Phase 1 — Parser ✅](#phase-1--parser-)
  - [Phase 2 — Rule Engine ✅](#phase-2--rule-engine-)
  - [Phase 3 — Peephole Rules ✅ (40 rules)](#phase-3--peephole-rules--40-rules)
  - [Phase 4 — Register Allocation Analysis ✅](#phase-4--register-allocation-analysis-)
  - [Phase 5 — CFG + Dead Block Detection ✅](#phase-5--cfg--dead-block-detection-)
  - [Phase 6 — Unreferenced Symbols ✅](#phase-6--unreferenced-symbols-)
  - [Phase 7 — Memory Lifetime + DB01 MAP Upgrade ✅](#phase-7--memory-lifetime--db01-map-upgrade-)
  - [Phase 8 — Buffer Size Inference ✅](#phase-8--buffer-size-inference-)
  - [Phase 9 — ISA Compliance + New Rules ✅](#phase-9--isa-compliance--new-rules-)
  - [Future — editor diagnostics integration](#future--editor-diagnostics-integration)
  - [Next Analysis Passes (from sca.md roadmap)](#next-analysis-passes-from-scamd-roadmap)
  - [Graph-Based Optimizations (longer-term)](#graph-based-optimizations-longer-term)

<!-- /toc -->
## Status

**Phases 1–9 implemented** (`tools/lint11.py`). Tested against three real
RSX-11M module corpora (ftp-sample: 21 LST files, smb-sample, krb-sample).

| Phase | What's in | Rules / passes |
|-------|-----------|----------------|
| 1 | Parser | `.MAC` + `.LST` → typed IR; address tracking from LST |
| 2 | Rule engine | Sliding window; label-guard; liveness look-ahead |
| 3 | Peephole rules | 40 rules: P01–PM1 (all groups 1–7 plus multi-insn) |
| 3.5 | Routine stack balance | per-routine SP tracking (no automatic source edits: `--fix` was removed, it is too dangerous) |
| 10 | Pre-assembly checks (MK) | merged from `macck.py`: branch range, line length, local labels, command file names, `BR .+n`; project report with `make lint` |
| 4 | Register alloc | SA02 over-save, SA03 $SAVAL→$SAVRG, SA04 missing save; recognizes `$SAVAL`/`$SAVRG` and explicit `PUSH <regs>` |
| 5 | CFG | Per-routine basic blocks; BFS reachability; DB01 dead block; ST01 CFG-based stack balance |
| 6 | Unreferenced symbols | UD01 unreferenced data; UC01 unreferenced global code label; `--map` cross-module confirmation |
| 7 | Memory lifetime | ML01 leak, ML02 double-free, ML03 free-of-unknown; `--alloc`/`--free`; DB01+MAP dead entry point |
| 8 | Buffer size inference | Infer sizes from `.BLKB`/`.BLKW`, `.EQU`, `SYM=N`; shown in UD01 findings; `; lint11: buf capacity=N` annotation override |
| 9 | ISA compliance + new rules | `--no-eis`/`--no-fpu` flags (EI01/FP01); P42 generalised; P43 extended; P46, P70, P71, P75, P76 |

A pytest suite (`tests/test_lint11.py`, **221 tests**) covers the parser, all
major rule classes, every analysis pass, the MK checks, `parse_map`, and
fixture-based regression.

### Listing-aware correctness for Macro-11 and overlays

When a `.LST` is supplied, lint11 uses assembled addresses for branch-range
and CFG analysis.  Numeric local symbols are qualified internally by each
`.ENABL LSB` block, so repeated `10$`/`90$` labels do not alias one another.
Location-counter branches such as `BNE .+6` and `BR .-10` are resolved through
their listing addresses.  Suggested source continues to show the original
numeric label rather than the internal qualification.

Operand side effects are part of peephole safety: an autoincrement or
autodecrement operand may not be deleted merely because its condition-code
effect appears redundant.  For example, `TST (SP)+` is a stack pop and P46
will not remove it.

P01 (`MOV #0,dst` to `CLR dst`) is advisory because PDP-11 `MOV` preserves C
while `CLR` clears C.  P20 is advisory and reports zero word savings for the
two-pop form: two one-word `TST (SP)+` instructions and `ADD #4,SP` both occupy
two words, and their condition-code results differ.  P53 tail calls account
for the one word removed with the trailing `RTS`/`RETURN`.

P02--P05 are likewise advisory where the shorter instruction does not
reproduce carry: `INC`/`DEC` preserve C while `ADD`/`SUB` set it, and `TST`
does not reproduce all `CMP` flags.  P51 is advisory even with a proven SOB
range because `SOB` does not reproduce the final `DEC` condition codes.
P10, P40, P50, P53, and P61 account for the eliminated assembled instruction
or immediate extension word in `saves_words`, rather than reporting only an
instruction-count reduction.

### Bounded condition-code liveness

Rules whose replacement changes only part of the PDP-11 PSW use a bounded
condition-code liveness query.  The query tracks the specific changed flags
for up to 12 following instructions in the same straight-line basic block.
A finding is confirmed only when every changed flag is overwritten before it
is read.  It remains advisory when a changed flag is consumed or analysis
reaches a label, branch, call, macro, exit, unknown opcode, or the lookahead
limit.

The model includes the flag inputs of all conditional branches plus
`ADC`/`SBC` and rotate-through-carry instructions, and the flag outputs of the
ordinary integer/EIS operations used by the optimizer.  It currently governs
P01--P05, P40, P42, P43, P46, P51, and P61.  This proves cases such as a P61
zero extension followed by `SWAB`, while rejecting `SUB #1,R0` to `DEC R0`
when a following `SBC` consumes the original subtraction carry.

With `--source`, `UD01` findings from listing lines that cannot be mapped to
the primary source are suppressed.  These normally come from expanded
structure-definition includes and do not represent storage owned by the
module being analyzed.

`UD01`'s raw-text fallback reference scan (needed for macro-argument
references that never become structured operands, e.g. `QIO$ READ,#BUF`)
strips trailing `; comment` text before matching identifiers.  A symbol
merely *mentioned* in a comment does not count as a reference — without this,
a heavily-commented module could silently suppress a genuine UD01 finding
just because the unreferenced label's name also appears in a nearby comment.

## Architecture

### Pipeline

```
Source (.MAC)  ─┐
Listing (.LST) ─┴─► Parser ─► IR ─► Rule Engine ─► Reporter / Rewriter
                              │          ▲
                              │     Rule Plugins
                              ▼
                      Control Flow Graph (optional)
```

The core is a **rule engine** that operates on a lightweight IR — a sequence of
`Instruction` objects carrying opcode, operands, addressing modes, and source
position. Each rule is an independent Python class that matches a pattern window
(typically 1–4 instructions) and emits a `Suggestion` with the replacement and
rationale.

Rules are discovered by convention (`class Rule_<Name>(PeepholeRule)`) so new
rules can be added without touching the engine.

### IR Design

```python
@dataclass
class Operand:
    mode:     int       # 0-7 (PDP-11 addressing mode index)
    reg:      str       # R0-R5, SP, PC
    index:    int|None  # displacement for mode 6/7
    indirect: bool      # '@' prefix — deferred (modes 1, 3, 5, 7)
    imm:      int|None  # immediate value for mode 2 (#literal)
    sym:      str|None  # symbolic label for PC-relative operands

@dataclass
class Instruction:
    label:  str|None
    opcode: str
    src:    Operand|None
    dst:    Operand|None
    line:   int
    raw:    str
```

#### PDP-11 Addressing Modes

| Mode | Syntax | Description |
|------|--------|-------------|
| 0 | `Rn` | Register — operand is the register |
| 1 | `(Rn)` | Register deferred (indirect) |
| 2 | `(Rn)+` | Autoincrement; via PC = `#n` (immediate) |
| 3 | `@(Rn)+` | Autoincrement deferred; via PC = `@#addr` (absolute) |
| 4 | `-(Rn)` | Autodecrement |
| 5 | `@-(Rn)` | Autodecrement deferred |
| 6 | `X(Rn)` | Index; via PC = `addr` (relative) |
| 7 | `@X(Rn)` | Index deferred; via PC = `@addr` (relative deferred) |

### Peephole Window

The engine slides a window of N instructions over the IR. Each rule declares its
`window_size` (default 2). Rules are tried in priority order; a match consumes
the matched instructions and restarts the window at the replacement point.

---

## Peephole Optimization Rules

### Group 1 — Constant Folding / Immediate Simplification

| ID | Pattern | Replacement | Saves |
|----|---------|-------------|-------|
| P01 | `MOV #0, dst` | `CLR dst` | 1 word; advisory because C differs |
| P02 | `ADD #1, dst` | `INC dst` | 1 word |
| P03 | `SUB #1, dst` | `DEC dst` | 1 word |
| P04 | `ADD #-1, dst` | `DEC dst` | 1 word |
| P05 | `CMP Rn, #0` | `TST Rn` | 1 word |
| P06 | `CMP #0, Rn` | `TST Rn` *(reverse CC)* | 1 word |
| P07 | `NEG dst` + `SUB src, dst` sequence | `NEG dst` standalone analysis | context |
| P08 | Multiple `ADD #2, SP` ops | Fold into single `ADD #n, SP` | N−1 insns |

### Group 2 — Redundant Move Elimination

| ID | Pattern | Replacement | Saves |
|----|---------|-------------|-------|
| P10 | `MOV A, Rn` / `MOV Rn, B` (Rn dead after) | `MOV A, B` | 1 insn |
| P11 | `MOV Rn, Rn` | `TST Rn` | style / 0 words |
| P12 | `MOV Rn, Rm` / `MOV Rm, Rn` | `MOV Rn, Rm` | 1 insn |
| P13 | `CLR Rn` / `MOV Rn, mem` | `CLR mem` | 1 insn |
| P14 | `MOV src, Rn` / overwrite of Rn before any read | remove first MOV | 1 insn |

**P10 uses the PDP-11's orthogonal two-operand ISA**: both src and dst can be any
addressing mode, so `MOV mem, mem` is legal and saves one register round-trip.

### Group 3 — Stack Cleanup Consolidation

| ID | Pattern | Replacement | Saves |
|----|---------|-------------|-------|
| P20 | N × `TST (SP)+` | `ADD #2N, SP` | N−2 words (only positive for N ≥ 3); advisory because CC differs |
| P21 | `MOV Rn, -(SP)` / … / `MOV (SP)+, Rn` (Rn unmodified between) | eliminate pair | 2 insns |
| P22 | `MOV Rn, -(SP)` / `MOV (SP)+, Rm` (no other stack ops between) | `MOV Rn, Rm` | 1 insn |
| P23 | `PUSH` / `POP` pair with no intervening stack references | eliminate pair | 2 insns |

### Group 4 — PDP-11 Addressing Mode Exploitation

Compiler-generated sequences often load an address into a register when a richer
addressing mode would eliminate the intermediate step entirely.

| ID | Pattern | Replacement | Notes |
|----|---------|-------------|-------|
| P30 | `MOV (Rn), Rm` / `ADD #2, Rn` | `MOV (Rn)+, Rm` | Autoincrement |
| P31 | `SUB #2, Rn` / `MOV Rm, (Rn)` | `MOV Rm, -(Rn)` | Autodecrement push |
| P32 | `MOV Rp, Rn` / `MOV (Rn), Rm` (Rn dead after) | `MOV (Rp), Rm` | Eliminate temp register |
| P33 | `MOV Rp, Rn` / `opcode (Rn), …` (Rn dead after) | `opcode (Rp), …` | Propagate indirect |
| P34 | `MOV addr, Rn` / `MOV (Rn), Rm` | `MOV @addr, Rm` | Absolute indirect (mode 3→7) |
| P35 | `MOV #base, Rn` / `ADD #off, Rn` / `(Rn)` use | `off(Rn_original)` index mode | Immediate-base folding |
| P36 | `ADD #2, Rn` / `MOV (Rn), Rm` | `MOV 2(Rn), Rm` | Index instead of inc+deref |
| P37 | Pointer chain `MOV (R1), R2` / `MOV (R2), R3` | `MOV @(R1), R3` (when R2 unused after) | Double-indirect `@(Rn)` |

### Group 5 — Condition-Code Awareness

PDP-11 instructions set N, Z, V, C as a side effect. Many sequences add a `TST`
or `CMP` after an instruction that already set the codes identically.

| ID | Pattern | Replacement | Notes |
|----|---------|-------------|-------|
| P40 | `MOV src, dst` / `TST dst` | `MOV src, dst` (MOV sets N/Z on dst) | 1 insn |
| P41 | `CLR dst` / `TST dst` | `CLR dst` (CLR always sets Z) | 1 insn |
| P42 | *CC-setting op* `dst` / `TST dst` | remove `TST` | 1 insn [advisory] |
| P43 | *ALU op* `dst` / `CMP dst, #0` or `TST dst` | remove redundant CC test | 1 insn |
| P44 | `INC/DEC dst` / `CMP dst, #0` | `INC/DEC dst` (sets N/Z) | 1 insn |
| P45 | `BIT #mask, Rn` / `TST Rn` or `CMP Rn, #0` | remove TST/CMP — BIT sets CC | 1 insn |
| P46 | `MOV src, dst` / `TST src` | remove `TST` — MOV sets N/Z from *src* | 1 insn [advisory] |

**P42 CC-setting ops**: INC, INCB, DEC, DECB, NEG, NEGB, COM, COMB, ASL, ASLB,
ASR, ASRB, ROL, ROLB, ROR, RORB, SWAB, SXT, ADC, ADCB, SBC, SBCB.
Advisory because these ops may leave C/V in a different state than `TST` would.

**P43 ALU ops**: ADD, SUB, ADC, ADCB, SBC, SBCB, MUL, DIV, ASH, ASHC, XOR.
Matches both `CMP dst, #0` and `TST dst` as the redundant CC test.

**P46** is the companion to P40: MOV sets N/Z from the *source*, so a subsequent
`TST src` is redundant for N/Z. Advisory because C may differ.

The CC-awareness pass requires tracking which instruction last modified each
flag bit; a conservative model resets CC knowledge at any branch target.

### Group 6 — Branch Optimization

| ID | Pattern | Replacement | Saves |
|----|---------|-------------|-------|
| P50 | `Bcc L1` / `BR L2` / `L1:` | `B!cc L2` | 1 insn |
| P51 | `DEC Rn` / `BNE label` (target ≤ 63 words back) | `SOB Rn, label` (EIS required) | 1 word, 1 insn |
| P52 | `JMP addr` where displacement fits in signed 8-bit offset | `BR addr` | 1 word |
| P53 | `JSR PC, foo` / `RTS PC` immediately after | `JMP foo` (tail call) | 1 word + 1 stack frame |
| P54 | `CLC` / `POP <regs>` / `RETURN`<br>`90$: SEC` / `POP <regs>` / `RETURN` | `CLC` / `BR 99$`<br>`90$: SEC`<br>`99$: POP <regs>` / `RETURN` | $N$ words ($2N$ bytes) |

**P54 rationale**: RSX-11M functions commonly restore callee-saved registers on
both success (`CLC`) and error (`SEC`) exits. Since `MOV (SP)+, Rn` and `RETURN`
preserve condition codes ($C$ is unaffected), replacing duplicate pop epilogues
with a branch to a common exit label (e.g. `99$:`) saves $N$ words for an $N$-register
epilogue. Matches both `POP <regs>` macro invocations and discrete `MOV (SP)+, Rn`
sequences.

P51 generates an EIS instruction (`SOB`). It is automatically suppressed when
`--no-eis` is active.

**P50's confirmed/advisory split depends on verified address adjacency, not
just the source-level pattern.** `L1`'s label may be *forwarded* onto the
instruction the parser treats as "next" (`CfgPass`'s CFG pre-pass carries a
local label across intervening directive-only lines so branch targets inside
macro expansions still resolve), rather than sitting on that instruction
directly. That forwarding is safe for reachability analysis, but not for
this rewrite: a directive that is actually a code-generating macro call
(e.g. `55$: .MSG <...>`) assembles to real, executable instructions this
parser never looks inside of, so "the next real instruction after skipping
directives" can be many words away from where the label's address actually
is. Confirmed the hard way on a real file: forwarding `L1` across four
`.MSG` calls made P50 fold `BNE L1 / BR L2 / L1: .MSG "enabled"` into a bare
`BEQ L2`, which silently dropped the `BR`'s job of skipping the `.MSG`
block — two supposedly mutually-exclusive log messages ended up printing on
every run instead of exactly one of them, ever. Since `BR`/`Bcc` are always
exactly one word, `c.addr == b.addr + 2` proves true adjacency directly; P50
now requires that check (using `.LST`-derived addresses) before marking a
finding confirmed, and falls back to advisory — explicitly noting the
measured address gap when one exists — otherwise.

### Group 7 — Byte vs Word Operations

| ID | Pattern | Replacement | Notes |
|----|---------|-------------|-------|
| P61 | `MOVB src, Rn` / `BIC #177400, Rn` | `CLR Rn` / `BISB src, Rn` | Zero-extend without sign-ext residue |
| P62 | `SWAB Rn` / `SWAB Rn` | eliminate both | 2 insns |
| P63 | `MOV Rn, Rm` / `SWAB Rm` / use only low byte of Rm | `MOVB Rn, Rm` + `SWAB Rm` analysis | context |

**P61 rationale**: `MOVB src, Rn` sign-extends the byte into the high byte of `Rn`;
the following `BIC #177400, Rn` then masks it away. `CLR Rn` / `BISB src, Rn` expresses
the same zero-extension directly: `BISB` ORs the source byte into only the low byte of
the (already-zeroed) register so no high-byte residue is ever written.
Guard: `src` must not use `Rn` in its addressing mode (e.g. `(Rn)+`), since `CLR Rn`
would corrupt the address before `BISB` reads it.

### Group 8 — Algebraic Identities

| ID | Pattern | Replacement | Saves |
|----|---------|-------------|-------|
| P70 | `COM Rn` / `INC Rn` | `NEG Rn` (`~x+1 = −x`) | 1 insn |
| P71 | `NEG Rn` / `NEG Rn` | remove both (double negation = identity) | 2 insns |

Both rules also handle byte forms (`COMB`/`INCB`, `NEGB`/`NEGB`). P70 fires only
when both operands have the same operand-size suffix (word or byte); `COM R0` /
`INCB R0` does **not** fire.

### Group 9 — EIS / Immediate Folding

| ID | Pattern | Replacement | Saves | Notes |
|----|---------|-------------|-------|-------|
| P75 | `ASR Rn` × 3 (consecutive, same register) | `ASH #-3, Rn` | 1 word, 2 insns | Requires EIS; suppressed by `--no-eis` |
| P76 | `MOV #k, Rn` / `ADD #m, Rn` or `SUB #m, Rn` | `MOV #(k±m), Rn` | 1 insn | Constant-fold immediate arithmetic |

P75 uses window_size = 3 and fires at the start of any 3-consecutive-ASR run.
If 4 or more ASRs appear, apply once and re-run.

P76 folds a `MOV` + `ADD/SUB` of two immediate constants into a single `MOV`.
Example: `MOV #512., R0` / `ADD #16., R0` → `MOV #528., R0`. The 16-bit result
wraps modulo 65536. Advisory because ADD sets C/V while the replacement MOV does not.

---

## ISA Compliance Flags

The `--no-eis` and `--no-fpu` options enable **ISA compliance checking** for
targets that lack the Extended Instruction Set or a floating-point unit.

### `--no-eis` — EIS not available (PDP-11/05, /10, /20)

EIS instructions are available only on PDP-11/35, /40, and all later processors.
When `--no-eis` is set:

- All EIS instructions in the source are flagged as **EI01** (confirmed).
- Optimisation rules that would *introduce* EIS instructions are suppressed
  (P51 would generate `SOB`; P75 would generate `ASH`).

**EIS instruction set**: `MUL`, `DIV`, `ASH`, `ASHC`, `XOR`, `SOB`.

```
EI01  42  MUL R1,R0   ; MUL — EIS not available    'MUL' requires the Extended
                                                     Instruction Set (PDP-11/35, /40+).
```

### `--no-fpu` — FPU not available (no FP-11 or FIS option)

```
FP01  17  ADDF R0,AC0  ; ADDF — FPU not available   'ADDF' requires a floating-point
                                                      unit (FIS or FP-11).
```

**FIS instructions** (Floating Instruction Set, uses integer registers):
`FADD`, `FSUB`, `FMUL`, `FDIV`.

**FP-11 instructions** (full FPP with AC0–AC5):
`CLRF`/`CLRD`, `TSTF`/`TSTD`, `ABSF`/`ABSD`, `NEGF`/`NEGD`,
`ADDF`/`ADDD`, `SUBF`/`SUBD`, `MULF`/`MULD`, `DIVF`/`DIVD`,
`MODF`/`MODD`, `MOVF`/`MOVD`, `MOVIF`/`MOVID`, `MOVFI`/`MOVDI`,
`LDCIF`/`LDCID`/`LDCFD`/`LDCDF`, `STCFI`/`STCDI`/`STCFD`/`STCDF`,
`LDEXP`/`STEXP`/`LDEXD`/`STEXD`, `LDFPS`/`STFPS`, `STST`.

### Target-architecture quick reference

| Architecture | EIS | FIS | FP-11 | Suggested flags |
|---|---|---|---|---|
| PDP-11/05, /10, /20 | ✗ | ✗ | ✗ | `--no-eis --no-fpu` |
| PDP-11/35, /40 | ✓ | ✗ | ✗ | `--no-fpu` |
| PDP-11/40 + FIS option | ✓ | ✓ | ✗ | (default) |
| PDP-11/45, /70, /60 | ✓ | ✗ | ✓ | (default) |
| PDP-11/23, J-11 | ✓ | ✗ | optional | `--no-fpu` if no FPP |

---

## Register Allocation Analysis

The register allocator pass operates at **routine granularity**: one non-local
label to the next, via the shared `_routine_cuts()` slicer (not a linear
label-to-`RTS` scan — a routine commonly has more than one `RTS`/`RETURN`, and
scoping per exit instead of per routine would lose the save-macro context
established at routine entry for every exit after the first). It builds
def-use chains for each of R0–R5 across the whole routine body and compares
them against what the routine actually saves.

### Goals

1. Identify registers that are **written but never read** → remove the dead write.
2. Identify registers **saved but not modified** → remove save/restore pair.
3. Flag when `$SAVAL` / `$SAVRG` saves more than the actual live set requires.
4. Suggest replacing stack temporaries with a free register.

### RSX-11M Save Conventions

| Macro / form | Saves | Stack cost |
|-------|-------|-----------|
| `$SAVAL` | R0–R5 (6 words) | 12 bytes |
| `$SAVRG` | R3–R5 (3 words) | 6 bytes |
| `PUSH <regs>` | Exactly the listed registers | 2 bytes × N |
| Manual `MOV Rn, -(SP)` | One register | 2 bytes |

`PUSH <regs>` is this codebase's actual calling convention — `$SAVAL`/`$SAVRG`
are RSX-11M's own supervisor-mode save macros and are recognized for
portability to modules that use them, but a project using `PUSH`/`POP`
exclusively is not penalized for it: SA02/SA03/SA04 compare the routine's
modification set against exactly the register set the `PUSH` lists (not a
fixed R0–R5/R3–R5 range), so a `PUSH <R3,R4,R5>` that covers every
callee-saved register the routine writes produces no finding at all, while a
`PUSH` that misses one still correctly fires SA04 for just the uncovered
register(s).

The allocator matches the save set against the actual modification set:

```
if saved_set ⊃ modified_set:
    suggest downgrade: $SAVAL → $SAVRG, or $SAVRG → manual push of only modified registers
```

### Algorithm Sketch

```
for each routine (entry label → RTS/RTI):
    BB ← build basic blocks (split at branch targets and branch instructions)
    liveness ← backward dataflow over BB (standard gen/kill)
    modified ← set of registers written anywhere in routine

    compare modified against saved_set:
        flag over-save
        suggest minimal save sequence

    for each push/pop pair (Rn):
        if Rn not in modified between push and pop:
            suggest removing pair

    free_regs ← {R0..R5} − live_across_calls
    if any stack temporaries exist and |free_regs| > 0:
        suggest register reuse for temporaries
```

### Calling Convention Context

| Register | RSX-11M role |
|----------|-------------|
| R0 | Return value / first parameter / scratch |
| R1 | Second return value / parameter / scratch |
| R2 | Scratch (caller-saved) |
| R3–R5 | Callee-saved work registers ($SAVRG range) |
| SP (R6) | Stack pointer |
| PC (R7) | Program counter |

---

## Stack Balance Analysis (ST01)

`RoutineTracker` checks that a routine's SP depth returns to its entry value
(0) on every path that reaches `RTS`/`RTI`/`RETURN`. It is CFG-based: depth is
propagated along real control-flow edges per routine (reusing `_routine_cuts()`
for routine slicing and `build_cfg()` for the block graph, the same
infrastructure `CfgPass`/DB01 uses), not scanned linearly through the file.

**Why not a linear scan**: an earlier linear version reset a single running
depth counter to 0 at every `RTS`/`RTI`/`RETURN` and continued scanning past
it. For a routine with an early-exit fast path and a separate main-body exit
— a common shape in this codebase (e.g. `TKTDEC` in `tls/tlstkt.mac`: a shared
`SUB #N,SP` before a branch, then two independent paths that each do their own
matching `ADD #N,SP` before their own `RETURN`) — the first exit's reset wiped
out the depth contributed by the shared `SUB`, so the *second* exit's own,
independently-correct `ADD` was double-counted as an imbalance. Propagating
depth along actual CFG edges instead of resetting linearly eliminates this
class of false positive entirely: each block's incoming depth comes from its
real predecessors, not from whatever a textually-earlier return happened to
leave behind.

**What it flags**:
- A `RETURN`/`RTS`/`RTI` block whose propagated depth (routine entry + every
  `PUSH`/`POP`/`SUB #N,SP`/`ADD #N,SP`/discrete stack-touching `MOV` on the
  path reaching it) is nonzero.
- Two different paths reaching the same block with two different propagated
  depths (a genuine structural imbalance, e.g. one path pushes an odd number
  of registers relative to another before they merge).

Unreachable blocks (dead code, already `DB01`'s territory) are skipped rather
than double-reported. `.depth`/`depth_at_eof` in the text/JSON reporters is a
separate, simpler end-of-file bookkeeping value (nonzero only if the file has
trailing SP-touching code after its last `RTS`/`RTI`/`RETURN`) and is
unrelated to ST01's per-routine findings.

ST01 is always advisory: it has no `--map` cross-module confirmation path
(stack balance is purely intra-routine), so, as with any advisory finding,
spot-check the `.LST`'s actual branch structure before acting on it.

---

## Additional Optimization Opportunities

### Loop Optimizations

- **Loop invariant hoisting**: Instructions inside a loop whose operands are not
  modified in the loop body can be moved before the loop entry. Requires
  recognising `DEC Rn` / `BNE` or `SOB Rn, label` loop patterns.
- **Strength reduction**: `MUL #2^n` → N applications of `ASL Rn` (arithmetic
  shift left doubles the value).
- **SOB usage**: `DEC Rn` / `BNE label` → `SOB Rn, label` (saves 1 word, 1 cycle).
- **Loop counter in register**: Detect counter in memory incremented each
  iteration → suggest hoisting into a free register for the loop body.

### Tail-Call Elimination

`JSR PC, foo` as the last non-`RTS` instruction before `RTS PC` → replace with
`JMP foo`. This saves one return address push/pop and avoids a wasted stack
frame. Requires that no cleanup (stack adjustment, register restore) intervenes.

### Multi-Instruction Patterns (window ≥ 3)

- **Load–operate–store the same address**:
  `MOV X, Rn` / `opcode Rn` / `MOV Rn, X` → `opcode X` (if opcode supports
  memory destination, which most PDP-11 two-operand instructions do).
- **Register copy chain**:
  `MOV R0, R1` / `MOV R1, R2` / use of R2 only → `MOV R0, R2`.
- **Constant address computation**:
  `MOV #base, Rn` / `ADD #offset, Rn` → `MOV #base+offset, Rn` (constant folding
  at assemble time; flag for the programmer).

### Instruction Selection

- `SUB #n, SP` for local frame allocation should be a single instruction, not a
  loop of `DEC SP`.
- `NEG Rn` instead of `MOV #0, Rm` / `SUB Rn, Rm` / `MOV Rm, Rn`.
- `COM Rn` (one's complement) instead of `XOR #177777, Rn`.
- `MTPS` / `MFPS` for condition-code manipulation instead of explicit mask
  sequences (where available).

---

## Graph-Based Optimizations

Peephole rules and the liveness pass operate within a fixed window or a single
routine. The analyses below build explicit graph structures that enable
cross-block and whole-program optimizations that no sliding window can see.

---

### 1. Control Flow Graph (CFG)

**Nodes**: basic blocks — maximal straight-line sequences with no branches in
or out.  
**Edges**: possible control transfers (fall-through, conditional branch taken,
unconditional branch, `JSR`/`RTS` call edges if intra-module).

**Build rules for PDP-11**:

- A new basic block starts at: routine entry labels, any branch target, and the
  instruction following a branch.
- A basic block ends at: any branch (`BR`, `Bcc`, `SOB`, `JMP`, `JSR`),
  `RTS PC`, `RTI`, and `HALT`.
- `JMP (Rn)` is an **indirect branch** — successors are unknown at static
  analysis time; treat the block as an exit node (conservative).
- `SOB Rn, label` is a two-successor branch: taken edge to `label`, fall-through
  to next instruction.

**Optimizations enabled**:

| Optimization | How CFG enables it |
|---|---|
| Dead block elimination | Any block with no CFG predecessors (other than entry) is unreachable — remove it |
| Basic block merging | Block B has exactly one successor S, and S has exactly one predecessor → merge into one block |
| Branch threading | `BR L` where L immediately branches unconditionally elsewhere → retarget directly, eliminating the hop |
| Conditional inversion (P50) | Formal proof that the pattern holds across block boundaries |
| Fallthrough optimisation | If branch-not-taken falls through to the same target as branch-taken (after threading) → remove branch |

---

### 2. Dominator Tree and Natural Loop Detection

**Dominator**: block D *dominates* block B if every path from the entry to B
passes through D. The dominator tree is built by a standard iterative dataflow
or Lengauer-Tarjan pass over the CFG.

**Back edges**: an edge n → h where h dominates n. Each back edge defines a
**natural loop**: the loop body is the set of blocks that can reach n without
going through h, plus h itself. h is the **loop header**.

**Build algorithm sketch**:

```
dom[entry] = {entry}
dom[B]     = {B} ∪ ⋂ dom[P] for P in predecessors(B)   (iterate to fixed point)

back_edges = { (n,h) | h dominates n and (n→h) ∈ CFG_edges }

loop(n,h) = {h} ∪ { B | B can reach n without passing through h }
```

**Optimizations enabled**:

- **Loop-Invariant Code Motion (LICM)**: an instruction is loop-invariant if all
  its source operands have their only reaching definitions *outside* the loop, or
  are themselves loop-invariant. Hoist the instruction to the loop **preheader**
  (a block inserted on the single entry edge into h).

  PDP-11 example — address base loaded every iteration:
  ```
  LOOP: MOV #TABLE, R1   ; ← loop-invariant, can hoist
        ADD  offset, R1
        MOV  (R1), R0
        ...
        SOB  R2, LOOP
  ```
  Hoisted form puts `MOV #TABLE, R1` before `LOOP:`.

- **Loop strength reduction on SOB**: `DEC Rn` / `BNE label` (two words) → `SOB
  Rn, label` (one word, one cycle) whenever the decrement and branch can be
  identified as the sole loop-control sequence for Rn.

- **Loop unrolling hints**: small loops with constant trip counts (detectable
  when a `MOV #n, Rn` dominates the loop header and Rn is only used as the SOB
  counter) can be flagged as candidates for manual unrolling.

---

### 3. Register Interference Graph (RIG) — Graph-Coloring Allocation

This is the foundational algorithm for precise register allocation (Chaitin
1982, extended by Briggs 1992). It replaces the heuristic register-save analysis
with a mathematically exact model.

**Build**:

1. Compute **live ranges**: each register definition starts a live range that
   ends at its last use before the next definition (splitting at basic block
   boundaries via liveness analysis from the CFG).
2. Two live ranges **interfere** if they are simultaneously live at any program
   point.
3. Build the RIG: one node per live range, one undirected edge per interference.

**Color** the RIG with K = 6 colors (R0–R5). If the graph is K-colorable, the
coloring is a valid register assignment with no spills.

**Spilling**: if a node cannot be colored, its live range is spilled — split
into a store at each def and a reload at each use (push/pop on the PDP-11 stack
or a dedicated stack slot). Choose the spill candidate with the lowest
spill-cost estimate (uses inside loops count more heavily).

**Move coalescing**: if `MOV Rn, Rm` exists and the live range of Rn after the
move does not interfere with Rm's live range, merge the two nodes. The `MOV`
becomes a no-op and is eliminated. This is the graph-level generalisation of
rule P10.

**RSX-11M save convention output**: the RIG directly answers the `$SAVAL` /
`$SAVRG` question. After computing which live ranges cross a `JSR` call edge,
the only registers that need saving are those whose live range spans the call
*and* whose color (assigned register) is caller-saved. If no R3–R5 live range
spans any call in the routine, `$SAVRG` can be eliminated entirely.

**Algorithm sketch**:

```
live_ranges ← compute_live_ranges(cfg, liveness)
RIG         ← build_interference_graph(live_ranges)

# Simplification: iteratively remove nodes of degree < K
stack = []
while RIG not empty:
    pick node n with degree < K (or lowest spill cost if none)
    stack.push(n); RIG.remove(n)

# Select phase: assign colors
while stack not empty:
    n = stack.pop()
    used = colors of n's neighbours already colored
    if any color in {R0..R5} − used:
        assign that color to n
    else:
        mark n as spill; insert load/store in IR

# Coalescing pass: merge non-interfering MOV src,dst pairs
for each MOV(a, b) where a and b don't interfere:
    merge(a, b); remove the MOV
```

---

### 4. Data Dependence Graph (DDG)

Built within a single basic block, the DDG is a DAG where nodes are
instructions and directed edges are data dependencies.

**Edge types**:

| Type | Meaning | Example |
|------|---------|---------|
| RAW (true) | Read-After-Write: consumer reads a value produced by a prior instruction | `ADD R0,R1` → `MOV R1,R2` |
| WAR (anti) | Write-After-Read: instruction overwrites a value another still needs | `MOV R1,R2` → `CLR R1` |
| WAW (output) | Write-After-Write: two instructions write the same location, only last matters | `CLR R0` → `MOV #5,R0` |
| Control | Branch-dependent ordering: instructions after a conditional branch must not reorder above it | |

**PDP-11 aliasing caveat**: `(Rn)` and `X(Rn)` accesses whose base register
values are not statically known may alias any memory location. The conservative
rule: draw a RAW/WAR edge between any two memory-touching instructions when
aliasing cannot be disproved.

**Optimizations enabled**:

- **Common Subexpression Elimination (CSE)**: if two nodes have the same opcode
  and their source operands have the same value numbers (no intervening WAW/WAR
  edges on those operands), they compute the same value. The second can be
  replaced by a `MOV` from the result of the first.

  PDP-11 example:
  ```
  ADD R0, R2    ; result = R0+R2, assign VN#7
  ...
  ADD R0, R3    ; R0 and R3 same values → also VN#7
  ```
  If R0 unchanged between: replace second `ADD` with `MOV R2, R3`.

- **Dead store elimination (WAW)**: the first write in a WAW edge has no RAW
  consumers before the second write overwrites it → remove the first write.
  Generalises rule P14 to the entire basic block.

- **Value numbering**: assign a canonical number to each unique expression.
  Expressions with the same value number are equal; later computations are
  replaced by a copy of the earlier result.

- **Instruction scheduling** (secondary benefit): topological sort of the DDG
  respects all dependencies while finding an ordering that minimises register
  pressure. On the PDP-11 this is mainly useful for reducing peak live ranges
  before the RIG coloring pass.

---

### 5. Call Graph

**Nodes**: each identified routine (entry label → `RTS`/`RTI`).  
**Edges**: directed edge A → B for each `JSR` in routine A targeting routine B.

**Build**: scan each routine body for `JSR PC, label` (direct calls). `JSR PC,
(Rn)` and `JSR PC, @table(Rn)` are indirect calls — add a conservative edge to
an *unknown-callee* sentinel.

**Optimizations enabled**:

- **Leaf routine detection**: routines with no outgoing call edges never execute
  a `JSR`. They do not need to worry about callee clobbering registers, so
  `$SAVRG` / `$SAVAL` can often be eliminated entirely if their own RIG says
  they don't modify the relevant registers.

- **Interprocedural register clobber sets**: propagate each routine's
  `modified_regs` set up the call graph (bottom-up traversal). The effective
  clobber set of a call site is the union of all transitively reachable
  `modified_regs`. A caller can then save *only* the registers in
  `live_after_call ∩ effective_clobber` rather than the full convention set.

- **Inlining**: a leaf callee with ≤ N instructions (configurable, default 4)
  can be inlined at each call site. Benefit: eliminates `JSR` / `RTS` overhead
  (2 instructions + 2 memory cycles per call), exposes the callee's body to the
  caller's peephole and DDG passes.

- **Recursive cycle detection**: SCCs (strongly connected components via
  Tarjan's or Kosaraju's algorithm) identify mutually recursive routines.
  Inlining is suppressed for routines in non-trivial SCCs.

- **Unreachable routine detection**: routines not reachable from any external
  entry point (checked against exports / `.GLOBL` declarations) → flag as dead
  code.

**Algorithm sketch**:

```
call_graph ← build from JSR targets
topo_order ← reverse-post-order of call_graph (leaves first)

for each routine in topo_order:
    effective_clobber[routine] = own_modified[routine]
    for each callee of routine:
        effective_clobber[routine] |= effective_clobber[callee]

for each call site (caller, callee):
    needed_saves = live_after_call(caller) ∩ effective_clobber[callee]
    if needed_saves ⊂ current_saves:
        suggest removing saves for (current_saves − needed_saves)
```

---

### 6. Reaching Definitions and Sparse Constant Propagation

**Reaching definitions** is a forward dataflow problem: at each program point,
which definition of each register last wrote its value.

```
gen[B]  = definitions in B not subsequently redefined within B
kill[B] = definitions of the same register made earlier that B overwrites
in[B]   = ⋃ out[P] for P in predecessors(B)
out[B]  = gen[B] ∪ (in[B] − kill[B])
```

When only **one** definition reaches a use, and that definition is a constant
load (`MOV #n, Rn`, `CLR Rn`), the register holds a known constant at that use.

**Optimizations enabled**:

- **Constant propagation**: replace `Rn` in an instruction's operand with its
  known constant value. Enables downstream folding (e.g. an `ADD #k, Rn` where
  Rn is known → replace result with constant, emit `MOV #result, Rn`).

- **Copy propagation**: if the only reaching def is `MOV Rm, Rn` and Rm has not
  been redefined since → replace uses of `Rn` with `Rm`, potentially making the
  `MOV` dead.

- **Conditional branch folding**: if the operand of a `TST` / `CMP` has a known
  constant value, the branch condition is statically determined → replace the
  conditional branch with `BR` (always-taken) or remove it (never-taken), then
  re-run dead block elimination on the CFG.

- **Addressing mode constant folding**: if the base register in `X(Rn)` is known
  constant C, fold to `@#(C+X)` (absolute mode), saving the register entirely.

---

### Graph Pass Ordering

The passes compose: CFG is the foundation; dominator tree and DDG build on top
of it; RIG builds on liveness from the CFG; call graph is independent but feeds
the RIG clobber analysis.

```
Parse → IR
  │
  ├─► CFG construction
  │     ├─► Liveness analysis (backward dataflow)
  │     │     └─► RIG → graph-coloring register allocation
  │     ├─► Dominator tree → loop detection → LICM
  │     ├─► DDG per basic block → CSE, dead store, value numbering
  │     └─► Reaching definitions → constant / copy propagation
  │
  └─► Call graph (whole module)
        └─► Interprocedural clobber sets → inlining → re-run CFG passes
```

Each pass may create opportunities for the peephole rules (e.g. constant
propagation produces new `MOV #0` candidates for P01; inlining exposes new
window patterns). The full pipeline iterates peephole + graph passes to a
fixed point.

---

## CLI Contract

```
python tools/lint11.py [options] <file>
```

| Option | Description |
|--------|-------------|
| `<file>` | Path to `.MAC` or `.LST` file |
| `--macros <file>` | Path to macro-libs JSON (for `$SAVAL` / `$SAVRG` awareness) |
| `--map <file>` | TKB linker `.MAP` file; confirms or suppresses UD01/UC01/DB01 findings using GLOBAL CROSS REFERENCE data |
| `--alloc NAME` | Mark `NAME` as an allocator routine (returns handle in R0); repeatable |
| `--free NAME` | Mark `NAME` as a deallocator routine (takes handle in R0); repeatable |
| `--no-eis` | Target lacks EIS (PDP-11/05, /10, /20); flag MUL/DIV/ASH/ASHC/XOR/SOB as EI01; suppress P51/P75 |
| `--no-fpu` | Target lacks FPU; flag FIS and FP-11 floating-point instructions as FP01 |
| `--source <file.mac>` | With a `.LST`, report line numbers of this source and run the MK source checks on it |
| `--macro-lst <dir>` | Directory of listings from the last build; used to size macro calls in the MK source estimates (repeatable) |
| `--margin N` | MK02 threshold: warn when fewer than N words remain before a branch is out of range (default 16) |
| `--no-mk` | Skip the MK checks |
| `--advisory` | Also show advisory (unconfirmed) findings; implied by `--stats` |
| `--stats` | Summarise potential savings (words, instructions) |
| `--json` | Machine-readable JSON output |
| `--rules <ids>` | Comma-separated rule IDs to enable (default: all) |
| `--no-rules <ids>` | Comma-separated rule IDs to disable |
| `--list-rules` | Print all rule IDs with descriptions and exit |

### There is no `--fix`

lint11 never writes source. Earlier versions could emit a patched `.MAC`; the mechanism was removed because a finding that is
right can still produce an edit that is wrong (a two-line collapse that left the second line behind, a label re-derived from
the wrong line), and a silent miscompile is worse than a missed saving. Findings are reviewed and applied by hand.

## MK: pre-assembly checks (formerly `macck.py`)

Two ways to run lint11, and which to use:

* **From a build: the listing (`.LST`) and the link map (`.MAP`).** This is the accurate mode and what `make lint` does. Branch
  distances are the assembler's own addresses, macro expansions are real instructions, and the map lets UD01/UC01/DB01 judge
  exported symbols: `lint11.py X.lst --source X.mac --map TASK.MAP --advisory --json`.
* **Before a build: `--precheck FILE.mac ...`** (what `macck.py` was for). It reads only the sources, estimates the location counter,
  and reports out-of-range branches and the other MK errors in a second, before a build that takes 20 minutes and stops at the first
  module that fails. The estimate is better with listings from an earlier build (found under the project's build directories, or
  `--macro-lst DIR`); exit status is 1 when there is an error:

```
python3 tools/lint11.py --precheck src/acp/*.mac src/acp/*.cmd
```

These find what would cost a full build on the target to learn: a big ACP takes about 20 minutes and stops at the first module that
fails. They run on the `.MAC` source (`--source` with a listing).

| Rule | Check | Level |
|---|---|---|
| MK01 | branch (`Bxx`, `BR`) out of range (-128..+127 words), `SOB` more than 63 words back | error |
| MK02 | branch within `--margin` words of its limit | warning |
| MK03 | source line longer than 132 characters (MAC error L); a warning above 128 | error / warning |
| MK04 | invalid (`0$`, over `65535$`) or duplicate local label in one block | error |
| MK05 | branch to a local label the block does not define | error |
| MK06 | command file (`.cmd`) name longer than 9 characters (the target rejects it) | error |
| MK08 | branch or jump relative to the location counter (`BR .+6`, `BNE .-4`, `JMP .+6`) | error |

Distances: with a listing (`.LST`) MK01 and MK02 use the assembler's own addresses, so they are exact. From a bare source they are an
estimate: an instruction is one word plus one for each immediate, absolute, indexed, relative or relative-deferred operand; a macro call
has no size the source can tell, so it is taken from the listings of the last build (`--macro-lst`), the largest distance seen
between the macro's line and the next line with an address; a macro never seen counts as 12 words. In a module with conditional
assembly (`.IF`) the estimate cannot tell which arm is assembled, so it is only a warning and the duplicate/undefined local label
checks stay silent inside `.IF` blocks.

MK08: a `.+n` distance is a hand count of the code that follows. It breaks when anything in between changes size (a macro, an operand
form), and a `BR .+6` cannot be rewritten as `JMP .+6` because the `JMP` is a word longer, so the jump lands inside an instruction. Use a
label. Inside a `.MACRO` definition it is allowed, since the macro controls the size of what it skips.

## Reports for a project: `make lint`

`mkcross` writes a lint rule for every assembled module: `build/TARGET/lint/MODULE.json`, made from the module's listing and staged
source (and the task's link map once the task is linked). `make lint` builds, then merges everything with `tools/lintreport.py` into
`build/lint-report.md` (and `.json`):

```
errors             what MAC or TKB rejects, or what breaks at run time (MK01, MK03-MK06, MK08)
confirmed          findings the tool proved (P-series with liveness, SA02/SA03, UD01 with a map)
warnings           close to a limit (MK02)
advisory           worth a look, not proven
```

A module linked into several tasks is reported once, with the tasks it was seen in; an unreferenced-symbol finding (UD01/UC01) is
kept only when every task agrees. The report is the deliverable; nothing edits a source.

Silencing a finding that was reviewed and is intended:

* on the source line, or the line above when that line is only a comment: `; lint11: ignore P52,P53` (no list: every rule);
* for the project, in `lint11.ignore` (one entry per line, `RULE MODULE-GLOB [REGEX-ON-THE-SOURCE-LINE]  # why`).

### False positives removed

Reviewed against 399 listings of a crypto project: the macro11 listing format was not parsed at all before (no peephole rule had
ever run on a build listing); P33 reported "already optimal" and is gone; P10 is reported only when the register is proven dead (a
`JSR`, branch or jump counts as a read; R0/R1 reaching a `RETURN` is advisory only); SA04 no longer flags routines that save by hand
(`MOV Rn,-(SP)`) or private helpers (single-colon label); ST01 stays silent when SP is adjusted by a register (`ADD R2,SP`); UD01
and UC01 on exported symbols (`NAME::`, `.GLOBL`) need `--map`; MK01 and the local label checks no longer trip on `.IF` arms and
use real addresses.

### Confirmed vs advisory findings

Every `Suggestion` carries a `confirmed` flag.

- **Confirmed** — the lint tool is certain the pattern is safe to change or that
  the issue is genuine. These are shown by default.
- **Advisory** — the analysis is uncertain (e.g. a symbol might be referenced by
  another linked module, or a block might be an external entry point). Shown only
  with `--advisory`.

| Rule | Default | Condition for confirmed |
|------|---------|------------------------|
| P-series peephole (most) | confirmed | pattern unambiguously safe |
| P42, P43, P46 | advisory | CC-only changes; C flag may differ |
| P50 | advisory | no `.LST` address data, or `c.addr != b.addr+2` (label forwarded across real generated code) — see Group 6 notes above |
| P70, P71, P75, P76 | advisory | multi-line replacement; verify manually |
| EI01 | advisory | `--no-eis` set; instruction in `_EIS_OPS` |
| FP01 | advisory | `--no-fpu` set; instruction in `_FPU_OPS` |
| SA02 | confirmed | `$SAVAL`/`$SAVRG` present but no callee-saved regs written |
| SA03 | confirmed | `$SAVAL` when `$SAVRG` suffices |
| SA04 | advisory | may depend on calling context |
| DB01 | confirmed | unreachable block has no label and doesn't start with a macro call |
| DB01 | advisory | block starts with a macro call, or is a dead entry point via `--map` |
| ST01 | advisory | CFG-based stack depth check; always advisory (see below) |
| UD01 | advisory | without `--map`, or local `:` label not exported |
| UD01 | confirmed | symbol in MAP with zero cross-module references |
| UC01 | advisory | always — code labels may be resident library entry points |
| ML01 | advisory | always — handle may be freed interprocedurally |
| ML02 | advisory | always — double-free analysis is intra-routine only |
| ML03 | advisory | always — handle may be a parameter from the caller |

### Using `--map` for cross-module confirmation

The TKB linker can produce a `.MAP` file containing a GLOBAL CROSS REFERENCE
section that lists every global symbol, where it is defined (`#MODULE`), and
which other modules reference it. Supplying `--map <file.map>` enables three
additional checks:

```
python tools/lint11.py FILE.LST --advisory --map ftp.map
```

**UD01 (unreferenced data):**
- Symbol in MAP with zero references → **confirmed**
- Symbol in MAP referenced by other modules → **suppressed**
- Local `:` label (not in MAP) → remains advisory

**UC01 (unreferenced code label):**
- Symbol in MAP with any references (`@MODULE` runtime or plain link-time) → **suppressed**
- Symbol in MAP with zero references → still **advisory** (resident library concern)
- Symbol not in MAP → advisory

**DB01 (dead entry point — MAP upgrade):**
When a routine slice has a global `::` entry label that is never called within
the file AND has zero cross-module references in the MAP, lint11 emits an
advisory DB01 for the entire slice with its instruction count:

```
DB01  42  PROC::  MOV R0,R1  ; unreachable  Dead code: 'PROC' is a global
          entry point never called in this file or any linked module (8 instruction(s));
          may be a resident library entry — verify before removing.  [advisory]
```

**MAP symbol markers** (how lint11 reads the MAP):

| Marker | Meaning | Counted as reference? |
|--------|---------|----------------------|
| `#MODULE` | Link-time defining module | No (definition, not reference) |
| `*MODULE` | Resident library defining module | No |
| `@MODULE` | Runtime absolute reference | Yes |
| `MODULE` | Link-time reference | Yes |

UC01 findings are always advisory regardless of MAP data.  Even a global symbol
with zero MAP cross-references could be a resident library entry called at
runtime by another task via the ISD (Image Service Directory).  The MAP
represents only link-time and explicitly-tagged runtime (`@MODULE`) references;
implicit runtime calls via address resolution do not appear.

### Using `--alloc` / `--free` for memory lifetime analysis

Specify known allocator and deallocator routine names to enable ML01–ML03:

```
python tools/lint11.py FILE.MAC --advisory \
    --alloc GETBUF --alloc GETMEM \
    --free  RELBUF --free  RELMEM
```

Alternatively, annotate the routines inline — the annotation is picked up
automatically without CLI configuration:

```macro11
GETBUF::  ; lint11: allocator
    ...
    RTS PC

RELBUF::  ; lint11: deallocator
    ...
    RTS PC
```

The annotation must appear on the label line (or the first instruction of the
routine if the label is on a separate bare-label line).

### Running the test suite

```bash
python -m pytest tests/test_lint11.py -v
```

---

## Memory Handle Lifetime Analysis (Phase 7)

`MemLifetimePass` tracks allocator/deallocator call pairs within each routine
slice and reports handle lifecycle violations.

### Handle states

| State | Meaning |
|-------|---------|
| `CLEAN` | Not a tracked resource handle |
| `ALLOC` | Returned by an allocator; not yet freed |
| `FREED` | Successfully freed; a second free is a double-free |
| `ESCAPED` | Saved to memory or clobbered by a non-free call; tracking suspended |

### Transfer rules

| Event | Effect on R0 |
|-------|-------------|
| `CALL ALLOC` | → `ALLOC`; previous `ALLOC` without free → ML01 |
| `CALL FREE` with R0=`ALLOC` | → `FREED` + propagates to all aliases |
| `CALL FREE` with R0=`FREED` | ML02 (double free) |
| `CALL FREE` with R0=`CLEAN` | ML03 (free of unknown; may be a parameter) |
| `CALL OTHER` | R0, R1, R2 → `ESCAPED` (scratch registers clobbered) |
| `MOV R0, mem` | R0 → `ESCAPED` (handle saved to memory) |
| `MOV R0, Rn` | Rn inherits R0's state (alias); both track the same handle |
| End of slice with R0–R5=`ALLOC` | ML01, except R0 when the slice is itself an allocator |

### RSX-11M calling convention

```
R0        return value / first argument  ← the "handle register"
R0–R2     scratch — clobbered by any CALL
R3–R5     callee-saved — preserved across CALL
```

Because R3–R5 survive CALL, a routine can save the handle there before an
intervening call, then restore it to R0 for the free:

```macro11
        CALL ALLOC      ; R0 = handle
        MOV  R0, R5     ; R5 = handle (alias; callee-saved)
        CALL DOSOMETHING; R0-R2 clobbered; R5 preserved
        MOV  R5, R0     ; R0 = handle (restored)
        CALL FREE       ; freed — no ML01
        RTS  PC
```

When `CALL FREE` fires, lint11 clears `ALLOC` from R0 **and** from any other
register that holds the same handle (identity-matched via the original alloc
instruction), so R5 is also marked `FREED` and does not trigger ML01 at
routine exit.

### Suppression rules

- Handle in `ESCAPED` state: any ML01 for that handle is suppressed (the handle
  was saved to memory or passed to an unknown callee; may be freed elsewhere).
- Slice entry label is itself in `--alloc`: R0=`ALLOC` at exit is the intended
  return value, not a leak.
- ML03 is always advisory: the caller may have allocated the handle.

---

## Implementation Plan

### Phase 1 — Parser ✅

- [x] Robust Macro-11 tokenizer (labels, opcodes, operands, addressing modes)
- [x] `.LST` parser with address tracking (octal words from listing)
- [x] `Instruction` / `Operand` dataclasses; `label_global` field (`::` vs `:`)
- [x] `.MACRO` / `.ENDM` depth tracking; macro body identifier collection
- [x] `_attach_labels`: forwards standalone label lines onto the next instruction,
  including annotation comments (`; lint11: allocator` etc.)

### Phase 2 — Rule Engine ✅

- [x] `PeepholeRule` base class with `window_size`, `match()`
- [x] Label-guard: rules blocked when a label appears inside the window
- [x] Liveness look-ahead (`_reg_likely_dead`) for safe eliminations

### Phase 3 — Peephole Rules ✅ (40 rules)

- [x] Group 1: Constant folding / immediate simplification (P01–P08)
- [x] Group 2: Redundant move elimination (P10–P14)
- [x] Group 3: Stack cleanup consolidation (P20–P22)
- [x] Group 4: Addressing mode exploitation (P30–P37)
- [x] Group 5: Condition-code awareness (P40–P45)
- [x] Group 6: Branch optimization (P50–P54)
- [x] Group 7: Byte/word operations (P61–P62)
- [x] Multi-instruction pattern PM1 (load–operate–store)

### Phase 4 — Register Allocation Analysis ✅

- [x] Routine boundary detection via `_routine_cuts()` (one non-local label to
  the next; whole routine body analyzed once, not reset per `RTS`/`RTI`)
- [x] SA02: `$SAVAL`/`$SAVRG` present but no callee-saved regs written
- [x] SA03: `$SAVAL` when `$SAVRG` would suffice
- [x] SA04: writes callee-saved regs without any save macro
- [x] `PUSH <regs>` recognized as a save mechanism alongside `$SAVAL`/`$SAVRG`,
  matched against exactly the registers it lists
- [x] Routine display name resolved via `_boundary_labels()`/`_routine_name_at()`
  when the entry label lands on a directive-only line before the first real
  instruction (would otherwise misreport as `'<top>'`)

### Phase 5 — CFG + Dead Block Detection ✅

- [x] Per-routine basic block construction (branch/fall-through edges)
- [x] BFS reachability from entry + local subroutine (CALL/JSR) targets
- [x] `maybe_reachable` propagation from labeled blocks (external entry guard)
- [x] DB01: dead block — confirmed (no label, no macro) / advisory (macro start)
- [x] Indirect-branch predecessor guard (dispatch table suppression)
- [x] ST01: CFG-based per-basic-block stack depth propagation (see "Stack
  Balance Analysis (ST01)" above); replaces an earlier linear reset-at-RETURN
  model that double-counted independent, each-individually-balanced
  multi-exit routines

### Phase 6 — Unreferenced Symbols ✅

- [x] UD01: data label defined but never referenced within the file
- [x] Three-layer reference collection: structured operands + raw text + macro body refs
- [x] `parse_map()`: parse TKB `.MAP` GLOBAL CROSS REFERENCE; handles `#`/`*`/`@`
  markers and `\x0c` form-feed page breaks
- [x] `--map` option: confirm or suppress UD01 using cross-module reference data
- [x] UC01: global (`::`) code label defined but never called within the file
- [x] Raw scan limited to data-storage directives only (avoids false negatives from
  `.SBTTL`/`.TITLE` prose)
- [x] `--map` suppression for UC01: `@MODULE` runtime and plain link-time references
  both suppress; always advisory (resident library / ISD concern)

### Phase 7 — Memory Lifetime + DB01 MAP Upgrade ✅

- [x] `_routine_cuts()`: shared helper for routine-slice iteration (used by
  `CfgPass` and `MemLifetimePass`)
- [x] DB01+MAP: post-CFG pass identifies routine slices whose global `::` entry
  label is never called locally and has zero MAP cross-module references →
  advisory DB01 with instruction count
- [x] `MemLifetimePass`: intra-routine ALLOC/FREE state machine (ML01–ML03)
- [x] `--alloc NAME` / `--free NAME` CLI options (repeatable)
- [x] Inline `; lint11: allocator` / `; lint11: deallocator` annotation support
- [x] Handle aliasing via `MOV Rx, Ry` (propagates `ALLOC` state across registers)
- [x] Identity-based alias clearing on free (frees all registers holding the same handle)
- [x] Callee-saved register support (R3–R5 not clobbered by arbitrary CALLs)
- [x] Allocator-slice suppression (R0=`ALLOC` at exit of an `--alloc` routine is
  the return value, not a leak)

### Phase 8 — Buffer Size Inference ✅

- [x] `SYM=N` and `SYM==N` assignment lines captured as directive instructions
  (opcode `'='`, `is_directive=True`) for constant-table building
- [x] `_eval_const(ins)`: extracts integer value from `SYM=N` or `SYM: .EQU N`
- [x] `build_const_table(insns)`: symbol→integer dict from all `.EQU` and `=`
  instructions in the module
- [x] `_infer_buf_size(ins, consts)`: resolves byte size for all data directives:
  - `.BLKB N` / `.BLKW N` — literal (decimal or octal) or symbolic via `consts`
  - `.WORD v1,v2,...` — word count × 2
  - `.BYTE v1,v2,...` — element count × 1
  - `.ASCII /str/` — string length; `.ASCIZ /str/` — +1 for null; `.ASCIC` — +1 for count byte
  - `.FLT2 v,...` — element count × 4; `.FLT4 v,...` — element count × 8
- [x] `; lint11: buf capacity=N` annotation takes priority over all inference
- [x] `UnrefDataPass.buf_sizes: Dict[str, int]` — populated for all data labels
  (referenced or not) so downstream passes can use inferred sizes
- [x] UD01 findings include `(N bytes)` when size is known

### Phase 9 — ISA Compliance + New Rules ✅

- [x] `_EIS_OPS`: `{MUL, DIV, ASH, ASHC, XOR, SOB}` — requires PDP-11/35+
- [x] `_FIS_OPS`: `{FADD, FSUB, FMUL, FDIV}` — Floating Instruction Set option
- [x] `_FPP_OPS`: full FP-11 floating-point instruction set (CLRF/ADDF/MOVF etc.)
- [x] `_CC_ONE_OPS`: all single-operand CC-setting instructions (INC–SBCB)
- [x] `_CC_TWO_OPS`: all two-operand CC-setting instructions (ADD/SUB/MUL/etc.)
- [x] `ISACheckPass`: new pass; emits EI01 when `--no-eis` and FP01 when `--no-fpu`
- [x] `--no-eis` CLI flag: enables `ISACheckPass` EIS detection; suppresses P51, P75
- [x] `--no-fpu` CLI flag: enables `ISACheckPass` FPU detection
- [x] P42 generalised: `_CC_ONE_OPS` dst / `TST dst` → remove TST (was only INC/DEC)
- [x] P43 extended: ALU op dst / `CMP dst, #0` *or* `TST dst` → remove test;
  op set extended to include MUL/DIV/ASH/ASHC/XOR/ADC/SBC (was only ADD/SUB)
- [x] P46: `MOV src, dst` / `TST src` → remove TST (MOV sets N/Z from src) [advisory]
- [x] P70: `COM Rn` / `INC Rn` → `NEG Rn` (`~x+1 = −x`); byte form COMB/INCB too
- [x] P71: `NEG Rn` / `NEG Rn` → remove both (double negation = identity)
- [x] P75: `ASR Rn` × 3 → `ASH #-3, Rn` (EIS required; suppressed by `--no-eis`)
- [x] P76: `MOV #k, Rn` / `ADD/SUB #m, Rn` → `MOV #(k±m), Rn` (constant fold)

### Future — editor diagnostics integration

Surface lint11 findings as inline diagnostics in an editor through a language server or diagnostic provider:

- Run `lint11.py --json` as a subprocess on save / on open
- Parse the JSON output in a diagnostic provider
- Map `confirmed` findings to `DiagnosticSeverity.Warning`, advisory to `Information`
- Hook into the build pipeline: run lint11 after MAC assemble,
  display findings before invoking TKB

### Next Analysis Passes (from sca.md roadmap)

- [ ] RD01: Reaching definitions / use-before-init — forward dataflow flagging
  reads of registers with no reaching definition at the use point
- [x] ~~SB01~~ — implemented as **ST01**: CFG-based stack depth tracked per
  basic block (see "Stack Balance Analysis (ST01)" above); flags routines
  where SP at exit ≠ entry SP on any reachable path. Worst-case stack depth
  reporting (independent of balance) is not yet done.
- [ ] PD01: RSX-11M macro-pair state machine — QIO$/WTSE$, ALUN$/DEAS$,
  SPND$/RESU$, ASTX$S entry/exit pairing
- [ ] CP01-lite: Zero/constant propagation — single-bit lattice (zero vs non-zero)
  catches always-taken branches and immediate divide-by-zero
- [ ] CG01: Call graph + recursion detection — Tarjan SCC over JSR targets; flag
  recursive cycles (dangerous in RSX-11M fixed-stack tasks)
- [ ] `STRUSZ=.-STRUCT` location-counter delta — compute struct size from LST
  address fields; extend `build_const_table` for address-arithmetic expressions

### Graph-Based Optimizations (longer-term)

- [ ] Dominator tree (Lengauer-Tarjan) and natural loop detection
- [ ] Loop-invariant code motion (LICM) and `SOB` strength reduction
- [ ] DDG per basic block → CSE, dead store elimination, value numbering
- [ ] Reaching definitions (forward dataflow) → constant / copy propagation
- [ ] Register Interference Graph (RIG) → graph-coloring allocation
- [ ] Move coalescing to eliminate `MOV Rn, Rm` (generalises P10)
- [ ] Call graph + interprocedural clobber propagation
- [ ] Leaf routine detection; small-routine inlining
