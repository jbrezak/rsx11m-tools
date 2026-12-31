# Static Code Analysis — Landscape and Opportunities for lint11

Research conducted June 2026. Covers PREfast, Clang Static Analyzer, Coverity,
CodeSonar, binary analysis frameworks, and editor integration patterns, with a
mapping of each technique to potential new lint11 phases.

<!-- toc -->

- [1. What PREfast Actually Is (and Isn't)](#1-what-prefast-actually-is-and-isnt)
  - [SAL annotation taxonomy](#sal-annotation-taxonomy)
  - [Defect classes PREfast detects](#defect-classes-prefast-detects)
- [2. Clang Static Analyzer — Path-Sensitive Symbolic Execution](#2-clang-static-analyzer--path-sensitive-symbolic-execution)
- [3. Coverity and CodeSonar — Interprocedural at Scale](#3-coverity-and-codesonar--interprocedural-at-scale)
- [4. Binary Analysis Frameworks — Assembly as First-Class Input](#4-binary-analysis-frameworks--assembly-as-first-class-input)
- [5. Editor (LSP) Integration Patterns](#5-editor-lsp-integration-patterns)
- [6. Opportunities for lint11 — New Analysis Phases](#6-opportunities-for-lint11--new-analysis-phases)
  - [Phase 7 — Reaching Definitions / Use-Before-Init (RD01) ★★★★★](#phase-7--reaching-definitions--use-before-init-rd01-)
  - [Phase 8 — Stack Balance / Depth Analysis (SB01) ★★★★☆](#phase-8--stack-balance--depth-analysis-sb01-)
  - [Phase 9 — Zero / Constant Propagation (CP01-lite) ★★★★☆](#phase-9--zero--constant-propagation-cp01-lite-)
  - [Phase 10 — Call Graph and Recursion Detection (CG01) ★★★☆☆](#phase-10--call-graph-and-recursion-detection-cg01-)
  - [Phase 11 — RSX-11M Macro-Pairing State Machine (PD01) ★★★★☆](#phase-11--rsx-11m-macro-pairing-state-machine-pd01-)
  - [Phase 12 — Annotation / Contract Comments (SAL-for-Macro-11) ★★★☆☆](#phase-12--annotation--contract-comments-sal-for-macro-11-)
- [7. Priority Summary](#7-priority-summary)
- [Sources](#sources)

<!-- /toc -->

---

## 1. What PREfast Actually Is (and Isn't)

PREfast is Microsoft's **intraprocedural, flow-sensitive, path-limited** analysis
engine integrated into MSVC as the `/analyze` compiler switch. It is **not**
available outside Visual Studio; other editors use **clang-tidy** (via the clangd language server) instead.

Algorithmically, PREfast runs a **single forward data-flow pass** per function,
building a control-flow graph from the function body and propagating abstract
facts through it. Path exploration is capped at `/analyze:max_paths` (default
**256 paths per function**); beyond that limit the engine falls back to a
conservative data-flow merge, accepting loss of precision to maintain performance.

What makes PREfast powerful is **SAL (Source Annotation Language)** — a contract
system attached to function declarations that substitutes for the interprocedural
analysis PREfast cannot do on its own.

### SAL annotation taxonomy

| Annotation family | What it expresses | PREfast use |
|---|---|---|
| `_In_`, `_Out_`, `_Inout_` | Read / write / read-write parameter | Null-check at call sites |
| `_In_reads_(n)`, `_Out_writes_(n)` | Buffer capacity in elements | Buffer overrun detection |
| `_cap_(n)`, `_bytecap_(n)` | Writeable buffer size | Bounds checking |
| `_count_(n)`, `_bytecount_(n)` | Initialized element count | Safe-read bounds |
| `_Check_return_`, `_Must_inspect_result_` | Return value must be used | Ignored-return detection |
| `_Success_(cond)` | Post-condition on success | Conditional null-check suppression |
| `_Acquires_lock_`, `_Releases_lock_` | Lock ordering contracts | Double-lock / use-while-unlocked |
| `_Post_satisfies_` | Output invariant | Precondition propagation across calls |

SAL is essentially a **hand-written call-summary system**: instead of computing a
function's effects by analysis, the developer declares them. PREfast then checks
callers against those declarations — the bridge from intra- to interprocedural.

### Defect classes PREfast detects

| Class | Technique |
|---|---|
| Uninitialized reads | Forward reaching-definitions; flag use with no reachable def |
| Null dereference | Bitvector abstract value per pointer: `{null, non-null, maybe-null}` |
| Buffer overrun/underrun | Buffer-size lattice per pointer; enforced via SAL bounds annotations |
| Resource leaks | Handle state machine: `{open, closed, error}`; tracked through branches |
| Ignored return values | `_Check_return_` SAL tag; flagged at call site |
| Locking violations | Lock-depth counter per mutex; `_Acquires_lock_` / `_Releases_lock_` pairing |

---

## 2. Clang Static Analyzer — Path-Sensitive Symbolic Execution

CSA takes the opposite tradeoff from PREfast: **path-sensitive** analysis using
an **ExplodedGraph** of `(ProgramPoint, ProgramState)` nodes. At each branch it
forks the state (true path / false path) and prunes infeasible paths via a
constraint manager. This gives far fewer false positives but is ~10–100× more
expensive. Full Z3 SMT integration adds another ~15× overhead and is off by
default; the preferred mode is "bug refutation" (Z3 verifies candidate bugs
post-hoc, without driving the main analysis).

Checkers register callbacks against specific CFG/AST events (`checkPreStmt`,
`checkPostCall`, `checkEndFunction`), read/write named facts from `ProgramState`,
and emit diagnostics when invariants are violated. The architecture directly
parallels lint11's `Rule` and `Pass` classes.

**Editor integration:** clangd embeds clang-tidy and surfaces diagnostics via the LSP pull model (`textDocument/diagnostic` requests), not PREfast.

---

## 3. Coverity and CodeSonar — Interprocedural at Scale

Coverity computes **context-sensitive function summaries** (effects on inputs,
possible return values, lock deltas) and propagates them demand-driven across a
call graph. CodeSonar goes further: it is the only commercial tool with
**binary-level analysis** for x86 and ARM, able to track register and
stack-pointer state through compiled code where no source exists. AbsInt's
**StackAnalyzer** computes worst-case stack depth across call graphs for
safety-critical embedded systems (targets include 8086, i386, ARM).

Key algorithmic techniques:

- **IFDS / IDE frameworks** (Reps et al.): efficient interprocedural data-flow
  over a call graph using summaries; linear in program size for distributive
  problems
- **Abstract interpretation over call graphs**: each function gets a fixed-point
  summary; callers query summaries instead of re-analyzing callees
- **Taint propagation**: mark "source" values (user input, I/O buffers) and track
  them through registers/memory to "sinks" (control flow, output) without
  sanitization
- **False positive reduction (2025 state of art)**: LLM-based Chain-of-Thought
  filtering achieves ~10–20% FP rate vs 60–90% out-of-box for raw SAST

---

## 4. Binary Analysis Frameworks — Assembly as First-Class Input

Tools like **angr**, **BAP**, and **Ghidra** treat assembly/binary as their
native input by lifting it to an architecture-neutral IR, then applying standard
compiler analyses.

| Tool | IR | Key techniques |
|---|---|---|
| angr | VEX IR (Valgrind) | Reaching definitions, symbolic execution, VSA |
| BAP | BAP IR (SSA / Datalog) | Abstract interpretation, Datalog-based analyses |
| Ghidra | P-Code (varnodes) | Data-flow, constant propagation, alias analysis |
| Valgrind | VEX IR | Dynamic instrumentation; static analysis via angr fork |

Universal architecture: **lift → normalize to IR → analyze once**. Once in SSA /
reaching-definition form, standard compiler algorithms apply regardless of source
ISA.

**No existing static analyzer targets PDP-11 / Macro-11.** lint11 is novel in
this space.

---

## 5. Editor (LSP) Integration Patterns

The standard pattern for integrating an external
linter is:

```
           on-save event
editor ───────────────▶ client plug-in
                             │  spawn subprocess
                             ▼
                         lint11.py --json <file>
                             │  JSON lines → LSP Diagnostic objects
                             ▼
                         DiagnosticCollection.set(uri, diagnostics)
                             │
                             ▼
                         Problems panel + inline squiggles
                             │  CodeAction (suggestion only)
                             ▼
                         💡 light bulb → apply workspace edit
```

**Three integration levels:**

1. **Problem matcher** (zero code): add a `problemMatcher` regex in
      `rsx11m.build.json` tasks that parses lint11's existing text output. Works
   today with no changes to lint11.

2. **DiagnosticCollection provider** (low code): a client plug-in runs `lint11.py --json` on save, parses the structured output and publishes the diagnostics. Requires a `--json` output mode in lint11.

3. **LSP server** (high code): wrap lint11 in a Language Server responding to
   `textDocument/diagnostic` pull requests. Enables on-type diagnostics. Only
   worth it once lint11 runs in well under a second on typical files.

The P-series suggestions can be offered as a `CodeAction` with `kind = QuickFix` that the user applies explicitly; lint11 itself
never edits a source.

---

## 6. Opportunities for lint11 — New Analysis Phases

### Phase 7 — Reaching Definitions / Use-Before-Init (RD01) ★★★★★

**PREfast analogue:** Most-cited PREfast detection. Forward data-flow tracks
which registers have a reaching definition at each use point.

**PDP-11 model:**
- Registers R0–R5 are undefined at routine entry (caller values; no guarantee)
- R6 = SP and R7 = PC are always defined; PSW is implicitly defined by ALU ops
- Transfer function per block:
  `out(b) = (in(b) − kill(b)) ∪ gen(b)`
  where `gen(b)` = registers written before any read in `b`,
  `kill(b)` = registers read before any write in `b`
- Flag: any instruction that reads a register not in the `in` set for its block

```macro11
        MOV   #1,  R0
        TST   R1           ; RD01: R1 has no reaching definition
```

**Implementation cost:** Medium. The CFG is already built by `CfgPass`; this adds
a forward bitvector dataflow pass over it. `CALL`/`JSR` must conservatively mark
R0 as clobbered (return value convention).

---

### Phase 8 — Stack Balance / Depth Analysis (SB01) ★★★★☆

**Analogue:** CodeSonar binary stack analysis; AbsInt StackAnalyzer for 8086/ARM.

**PDP-11 model:** Track `sp_delta: int` through each CFG block (starts at 0):

| Instruction | sp_delta effect |
|---|---|
| `MOV -(SP), …` / `SUB #2,SP` | −2 |
| `MOV …, (SP)+` / `ADD #2,SP` | +2 |
| `CALL`/`JSR` | caller: −2 (return addr); callee sees +2 after entry |
| `RTS PC` | +2 (pop return addr) |

At each `RTS PC`: assert `sp_delta == 0` on all incoming paths (stack leak /
underflow). The peak negative delta = worst-case stack depth consumed by the
routine, useful for sizing RSX-11M task stacks.

**RSX-11M relevance:** Tasks have a fixed stack allocation. A routine that leaks
2 bytes per call silently overflows the stack. Currently SA0x only checks
SAVE/UNSAVE; SB01 would catch any SP arithmetic imbalance.

---

### Phase 9 — Zero / Constant Propagation (CP01-lite) ★★★★☆

**Analogue:** PREfast / CSA abstract interpretation of variable values.

**Lightweight lattice per register:** `{⊤=unknown, zero, nonzero, k=constant}`

| Instruction | Effect |
|---|---|
| `CLR Rn` | `Rn ← zero` |
| `MOV #k, Rn` | `Rn ← k` |
| `MOV Rx, Rn` | `Rn ← value(Rx)` |
| ALU ops on known values | fold if operands are constants |

Detectable patterns:
- `CLR R0; BEQ X` — always branches (Z=1 after CLR)
- `CLR R0; DIV R0,R1` — divide-by-zero (immediate)
- `MOV #0,R0; BNE X` — branch never taken
- Redundant `CMP` after `MOV` (flags already set by MOV)

Rule P12 already catches one instance; CP01 would generalise it systematically
across all registers and block boundaries.

---

### Phase 10 — Call Graph and Recursion Detection (CG01) ★★★☆☆

**Analogue:** Coverity / CSA interprocedural call graph; Tarjan SCC for cycles.

**PDP-11 model:**
- Parse all `JSR`/`CALL`/`JMP` instructions with symbolic (non-register) targets
- Build directed call graph; compute SCCs (Tarjan's algorithm)
- Flag any SCC of size > 1 as a **recursion cycle**

**RSX-11M relevance:** Recursion is dangerous in RSX-11M tasks because the stack
is fixed-size. Unbounded recursion will silently corrupt memory. The call graph
also enables:
- More precise UC01 reachability (dead routines not reachable from any entry point)
- Combining with `--map` cross-module edges for whole-program reachability

---

### Phase 11 — RSX-11M Macro-Pairing State Machine (PD01) ★★★★☆

**Analogue:** PREfast SAL `_Acquires_lock_` / `_Releases_lock_` pairing;
Coverity resource-leak checks.

RSX-11M OS macros come in open/close pairs. A state machine pass can track
"open" macro invocations and warn when they are never closed on some path.

| Pair | Resource guarded | Mismatch |
|---|---|---|
| `QIO$` / `WTSE$` or `WAIT$` | Async I/O request | I/O completion never awaited |
| `ALUN$` / `DEAS$` | Logical unit number | LUN never deassigned |
| `SPND$` / `RESU$` | Task suspend/resume | Task suspended, never resumed |
| `ASTX$S` entry / `ASTX$` exit | AST service routine | AST routine doesn't exit properly |
| `SAVE` / `UNSAVE` | Register save/restore | Already covered by SA02–SA04 |

Implementation: extend the sliding-window rule engine or add a dedicated
state-machine pass that tracks the "open" count per macro category.

---

### Phase 12 — Annotation / Contract Comments (SAL-for-Macro-11) ★★★☆☆

**Analogue:** SAL annotations; Coverity `__coverity_*` model functions.

Structured comment annotations allow developers to declare contracts that the
analysis engine can verify, without requiring full interprocedural analysis.

Proposed syntax (comment-based; assembler ignores it):

```macro11
; lint11: in: R0=ptr, R1=count
; lint11: preserves: R2-R5
; lint11: clobbers: R0,R1
MYFUNC::
        ...
        RTS PC
```

lint11 would parse these annotations and check that:
- Declared `preserves:` registers are saved/restored (SA0x extension)
- Declared `clobbers:` registers are not used by callers after the call (RD01 extension)

For buffer annotations:

```macro11
; lint11: buf capacity=BUF_SIZE
BUF::   .BLKW  BUF_SIZE
```

Useful only once RD01/SB01 are in place to consume the annotations.

---

## 7. Priority Summary

| Phase | Rule | Technique | Cost | Value |
|---|---|---|---|---|
| 7 | RD01 | Reaching definitions (forward DF) | Medium | ★★★★★ |
| 8 | SB01 | Stack-delta tracking over CFG | Medium | ★★★★☆ |
| 11 | PD01 | Macro-pair state machine | Low–Medium | ★★★★☆ |
| 9 | CP01 | Zero/constant propagation | Medium | ★★★★☆ |
| Editor | — | DiagnosticCollection + CodeAction | Low–Medium | ★★★★☆ |
| 10 | CG01 | Call graph + recursion detection | High | ★★★☆☆ |
| 12 | Annotations | SAL-style comment contracts | Low | ★★★☆☆ |

**Highest single-item leverage:** RD01. It is PREfast's canonical killer feature,
maps cleanly to PDP-11's finite named register set, the CFG infrastructure is
already in place from `CfgPass`, and it catches bugs that no sliding-window
peephole rule can see — because use-before-init only becomes visible across basic
block boundaries.

---

## Sources

- [Prefast and SAL Annotations — Microsoft C++ Team Blog](https://devblogs.microsoft.com/cppblog/prefast-and-sal-annotations/)
- [Annotating Locking Behavior — Microsoft Learn](https://learn.microsoft.com/en-us/cpp/code-quality/annotating-locking-behavior?view=msvc-170)
- [Code Analysis for Windows Drivers (PREfast for Drivers) — Microsoft Learn](https://learn.microsoft.com/en-us/windows-hardware/drivers/devtest/code-analysis-for-drivers)
- [Clang Static Analyzer — Checker Developer Manual](https://clang-analyzer.llvm.org/checker_dev_manual.html)
- [Clang SA + Z3 Constraint Solver](https://www.cambus.net/clang-static-analyzer-and-the-z3-constraint-solver/)
- [IPA (Interprocedural Analysis) — Clang SA Developer Docs](https://clang.llvm.org/docs/analyzer/developer-doc/IPA.html)
- [Coverity SAST — Gartner Reviews 2026](https://www.gartner.com/reviews/market/application-security-testing/vendor/black-duck/product/coverity-static-application-security-testing)
- [CodeSonar Static Code Analysis — Verifysoft](https://www.verifysoft.com/en_codesonar.html)
- [A reaching definition engine for binary analysis in angr](https://degrigis.github.io/posts/angr_rd/)
- [BAP: A Binary Analysis Platform — CMU CAV 2011](https://users.ece.cmu.edu/~aavgerin/papers/bap-cav-11.pdf)
- [Static Detection of Uninitialized Stack Variables in Binary Code — ESORICS 2019](https://arxiv.org/pdf/2007.02314)
- [StackAnalyzer for ARM — AbsInt](https://www.absint.com/stackanalyzer/arm.htm)
- [Static Program Analysis — Møller & Schwartzbach (textbook)](https://cs.au.dk/~amoeller/spa/spa.pdf)


- [Analysis Tools — Assembly tag](https://analysis-tools.dev/tag/asm)
- [SAST False Positives — Pixee](https://www.pixee.ai/blog/sast-false-positives-reduction)
