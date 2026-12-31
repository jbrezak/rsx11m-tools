# RSXTL design

RSXTL, the RSX11 Template Library, is the C++ library for RSX-11M-PLUS tasks built with the PDP-11 GCC cross compiler: resource ownership (RAII),
ASTs, structured exception handling over the executive's SST, and optional C++ exceptions.  This document is the design, the facts it rests on, and
the status of the work.  How to use the library is in [RSXTL-user-guide.md](RSXTL-user-guide.md); the compiler and runtime it stands on are in
[gcc-rsx11m.md](gcc-rsx11m.md).

<!-- toc -->

- [0. Review of 2026-12-26: what was checked and what changed](#0-review-of-2026-12-26-what-was-checked-and-what-changed)
- [1. Objective](#1-objective)
- [2. Repositories, baseline and evidence](#2-repositories-baseline-and-evidence)
  - [2.1 Observed improvement opportunities in current code](#21-observed-improvement-opportunities-in-current-code)
- [3. Profiles, architecture and conventions](#3-profiles-architecture-and-conventions)
- [4. Proposed small template library](#4-proposed-small-template-library)
- [5. Executive resources and QIO](#5-executive-resources-and-qio)
  - [5.1 Ownership contracts](#51-ownership-contracts)
  - [5.2 Async lifetime state machine](#52-async-lifetime-state-machine)
- [6. AST subsystem (mandatory base facility)](#6-ast-subsystem-mandatory-base-facility)
  - [6.1 AstGuard](#61-astguard)
  - [6.2 Static trampolines and delegates](#62-static-trampolines-and-delegates)
  - [6.3 Deferred work / reactor](#63-deferred-work--reactor)
- [7. BQTCP and X11 transport](#7-bqtcp-and-x11-transport)
- [8. Optional C++ exceptions: compiler and runtime plan](#8-optional-c-exceptions-compiler-and-runtime-plan)
  - [8.1 Feasibility and compiler configuration](#81-feasibility-and-compiler-configuration)
  - [8.2 Exception storage and failure policy](#82-exception-storage-and-failure-policy)
  - [8.3 Application error hierarchy](#83-application-error-hierarchy)
- [9. SST integration after ordinary EH](#9-sst-integration-after-ordinary-eh)
  - [9.1 Executive semantics (source-verified)](#91-executive-semantics-source-verified)
  - [9.2 Controlled SST-to-exception gateway](#92-controlled-sst-to-exception-gateway)
  - [9.3 AST/EH coexistence](#93-asteh-coexistence)
- [10. Overlays, I/D and task sizing](#10-overlays-id-and-task-sizing)
  - [10.1 Which runtime code can live in a supervisor library (GCCRES), analysis 2026-12-29](#101-which-runtime-code-can-live-in-a-supervisor-library-gccres-analysis-2026-12-29)
- [11. Implementation structure and phases](#11-implementation-structure-and-phases)
- [12. Qualification and acceptance matrix](#12-qualification-and-acceptance-matrix)
- [13. References](#13-references)
- [14. Implementation plan (proposed, not started)](#14-implementation-plan-proposed-not-started)
  - [Decisions (answered 2026-12-26)](#decisions-answered-2026-12-26)
  - [Phase C0: baseline and facts (no library code)](#phase-c0-baseline-and-facts-no-library-code)
  - [Phase S0: frames, setjmp/longjmp (before any library class)](#phase-s0-frames-setjmplongjmp-before-any-library-class)
  - [Phase S1: SST dispatcher and C-level SEH](#phase-s1-sst-dispatcher-and-c-level-seh)
  - [Phase S2: C++ cleanups on the same chain](#phase-s2-c-cleanups-on-the-same-chain)
  - [Phase S2b: C++ throw and catch](#phase-s2b-c-throw-and-catch)
  - [Phase C1: value types and storage (host-testable, no executive)](#phase-c1-value-types-and-storage-host-testable-no-executive)
  - [Phase C2: executive resources](#phase-c2-executive-resources)
  - [Phase C3: AST and reactor](#phase-c3-ast-and-reactor)
  - [Phase C4: TC: network (first slice)](#phase-c4-tc-network-first-slice)
  - [Status 2026-12-28 (checked against the repositories; The target gcct 52/52 and stackx_x11.py 9/9 on 2026-12-28, built with the compiler that has the empty-string and ext-dce patches)](#status-2026-12-28-checked-against-the-repositories-the-target-gcct-5252-and-stackx_x11py-99-on-2026-12-28-built-with-the-compiler-that-has-the-empty-string-and-ext-dce-patches)
  - [Later phases (re-planned after C3)](#later-phases-re-planned-after-c3)
  - [Risks](#risks)
- [15. SEH: structured exception handling for RSX (new, from the 2026-12-26 decisions)](#15-seh-structured-exception-handling-for-rsx-new-from-the-2026-12-26-decisions)
  - [15.1 Why a frame chain (D1)](#151-why-a-frame-chain-d1)
  - [15.2 Model](#152-model)
  - [15.3 Hard rules (from the manual)](#153-hard-rules-from-the-manual)
  - [15.4 Supervisor-mode safety (question on D3)](#154-supervisor-mode-safety-question-on-d3)
  - [Allocator moved to BQTLIB (2026-12-27)](#allocator-moved-to-bqtlib-2026-12-27)
  - [Heap backends (2026-12-27)](#heap-backends-2026-12-27)
  - [SJLJ is the production compiler (2026-12-27)](#sjlj-is-the-production-compiler-2026-12-27)
- [Appendix A. Facts about the executive and the network transport](#appendix-a-facts-about-the-executive-and-the-network-transport)
  - [1. Baseline (2026-12-26)](#1-baseline-2026-12-26)
  - [2. Event flags and LUNs: who uses what](#2-event-flags-and-luns-who-uses-what)
  - [3. AST frames (M, Executive Reference 2.3.3-2.3.4; stack at entry, offsets octal)](#3-ast-frames-m-executive-reference-233-234-stack-at-entry-offsets-octal)
  - [4. SST (M, 2.3.1-2.3.2)](#4-sst-m-231-232)
  - [5. TC: and UD: (BQTCP/IP) QIO interface (M, tcpipdoc 12.2-12.3)](#5-tc-and-ud-bqtcpip-qio-interface-m-tcpipdoc-122-123)
  - [6b. Compiler bug found by C4 (production GCC, -O0): fixed](#6b-compiler-bug-found-by-c4-production-gcc--o0-fixed)
  - [6. Probe astprb0 (tests/gcc/c0/astprb0.mac)](#6-probe-astprb0-testsgccc0astprb0mac)
  - [6a. Target results of 2026-12-27 (The target, gcct: 38 of 38)](#6a-target-results-of-2026-12-27-the-target-gcct-38-of-38)
  - [7. Open items for the rest of C0](#7-open-items-for-the-rest-of-c0)
  - [8. Size ledger: what GCC.OLB adds to a task (bytes; tools/mapsize.py, written to sizes.txt by tests/gcc/build.sh)](#8-size-ledger-what-gccolb-adds-to-a-task-bytes-toolsmapsizepy-written-to-sizestxt-by-testsgccbuildsh)
- [Appendix B. GCC runtime and supervisor-mode libraries](#appendix-b-gcc-runtime-and-supervisor-mode-libraries)
  - [Rules from the manual](#rules-from-the-manual)
  - [Findings](#findings)
  - [Gaps](#gaps)
  - [Suggested test](#suggested-test)
- [Reference manuals and projects](#reference-manuals-and-projects)

<!-- /toc -->

Contents: the design and plan (sections 0-15), then appendix A (facts about the executive and the network transport that the design uses), appendix B
(the GCC runtime and supervisor-mode library rules) and the references.


**Target:** PDP-11/70, RSX-11M-Plus V4.6 BL87 (The target), GCC PDP-11 cross toolchain on macOS/Linux.  
**Status:** implemented and tested (host, simh, The target); this started as the design and plan of 2026-12-26, and §14 carries the current status table (2026-12-28). The text below is the design as it was approved, with corrections where the measurements changed it. §0 lists what the review changed, §14 is the plan.  

## 0. Review of 2026-12-26: what was checked and what changed

Checked against this repository (`tools/rsxlib/cxx/*`, `tools/build-gcc-pdp11.sh`, `doc/gcc-rsx11m.md`), the Stackpp sources, the production GCC build, and the DEC manuals (`RSX11-M_Executive_Reference.md`, `tcpipdoc.md`, `bqtlib.doc`). The original architecture stands; these facts were wrong, missing or unverified and are corrected in the text below.

| # | Finding | Evidence | Effect |
|---|---|---|---|
| 1 | **BQTCP is not BQTLIB.** BQTCP/IP is a set of RSX drivers, `TC:` (TCP) and `UD:` (UDP), used by QIO (`IO.CON`, `IO.ACC`, `IO.RCV`, `IO.XMT`, `IO.CAN`, `IO.TIM`, ...) with per-endpoint timeouts and *unsolicited ASTs with a user parameter* (`tcpipdoc.md` ch. 2, 12). `bqtlib.doc` is a different thing: a C library (DECnet, strings, `aio_t`/`mkaio`/`arcv`/`aiowait`/`mkatmr`). The original text mixed the two. | tcpipdoc.md 2.3, 2.4, 12.2, 12.3; bqtlib.doc 2.2 | §2, §7 rewritten. The native transport is QIO to `TC:`/`UD:`; the BQTLIB aio layer is an optional DEC-runtime adapter. |
| 2 | **Event flags: only 1-24 are task-private and free.** 25-32 and 57-64 are system; 33-56 are *common to all tasks*; 65-96 are group global. A "task-local EFN pool" is therefore 1-24, and it must be split by wait group (below). | Executive Reference, event flags (line ~1461) | §5.1 EventFlagPool, §14 decision D2 |
| 3 | **`WTLO$`/`WFLORS` waits on one group of 16 flags** (group 0 = 1-16, group 1 = 17-32, ...); flags from different groups in one wait are not allowed (the manual: the task is terminated). Usable local flags thus form two groups: 1-16 and 17-24. Everything in the current code (EFN 1,2,3 and X11's `XC_DATA_EFN` 10) is in group 0. | WTLO$ description and DSW codes (`IE.IEF`) | §5.1 EventSet, §6.3 |
| 4 | **LUN 4 / `prlun.mac`:** the comment in `tty.cpp` says LUN 4 is reserved "by prlun.mac"; no such file exists in the repository (rsxlib has only `start.mac`, `decmain.mac`). The stdio layer uses LUN 1. Who reserves LUN 4 is unknown and must be established (it decides the LunPool design). | grep of the repository | §2.1, C0 |
| 5 | **`cxxrt.cpp` size bug:** `n = (n + 1) & ~1u` wraps for `n >= 65535`, so `operator new(65535)` returns a 2-byte block. Also allocation is 2-byte aligned only (header is one 16-bit word); `new` failure prints and spins. | `tools/rsxlib/cxx/cxxrt.cpp` | §2.1; first C1 test |
| 6 | **`Tty::arm`/`Timer::arm` truncate the tick count to 16 bits** (`(short)((ms*(long)ticks_+999)/1000)`): at 60 ticks/s any wait over about 9 minutes wraps. Tty and Timer both use EFN 2 and duplicate the conversion. | `tty.cpp`, `timer.cpp`, `timer.h` | §2.1 |
| 7 | **There is no libgcc, libsupc++ or setjmp in the build.** `build-gcc-pdp11.sh` runs `make all-gcc` only (`--without-headers`); `rsxlib/libgcc.c` is hand-written (soft multiply etc.); `grep setjmp` in rsxlib is empty. Every EH runtime piece (unwinder, personality, `__cxa_*`, setjmp) has to be ported and compiled by `rsxcc`, not merely linked. | build script; rsxlib listing | §8, E0 |
| 8 | **`-fexceptions` does not work today.** On the production compiler `xg++ -fexceptions` on a 3-line try/catch fails with an internal compiler error in `assemble_integer` (no 4-byte integer data op for the EH tables); `-fsjlj-exceptions` is not a command-line option at all (SJLJ is the configure option `--enable-sjlj-exceptions`). | run 2026-12-26, §8.1 | §8.1: E0 spike compares SJLJ and DWARF-table EH |
| 9 | **The DWARF work changes the EH choice.** The GCC DWARF patch (`gcc-pdp11-dwarf.patch`, committed with the DWARF design) already defines the CFI macros (return-address column 7, CFA = SP+2 at entry), which is what DWARF-table unwinding also needs. SJLJ is simpler for the runtime, DWARF EH has zero cost on the normal path and shares tooling with source debug. Neither was evaluated in the original. | gcc-dwarf-dap-design.md §2b | §8.1, decision D1 |
| 11 | Confirmed as written: SST vector table order and offsets, the memory-protect and TRAP/EMT stack layouts, "an AST cannot interrupt an AST but an SST can interrupt an AST", AST frame = wait mask, DSW, PS, PC plus source parameters, `IE.ITS` from `DSAR$`/`IHAR$` when already disabled, `Tty` behaviour in §2.1 (IO.ATT, full duplex save/restore, IO.KIL then WAITFR), `XwInput` queue drops bytes when full, Stackpp ownership pattern, GCC doc statements (Z+5 base-36 names, key functions, flat DEC runtime, split I/D done). | sources above | none |
| 12 | The user-facing wording "Agent implementation handoff" and "no source changes" are replaced: this is a design, and the plan in §14 is not started. | | header, §14 |


## 1. Objective

Make modern freestanding C++ genuinely useful for RSX systems programming: deterministic resource acquisition/release, typed executive directives, BQTCP networking, safe asynchronous resource lifetimes, AST delegates and a small event reactor. Extend the already functioning C++ GCC port and Stackpp application rather than introducing a competing runtime. Add optional C++ language exceptions with destructor unwinding; integrate selected RSX synchronous system traps (SSTs) only after normal exceptions work.

Use an incremental approach. Status-returning RAII works even if exceptions are unavailable; AST callbacks are not a source of exceptions across the interrupted task's stack. Keep native RSX semantics, not a disguised POSIX API. Retain existing C/MACRO-11 callers and build/test patterns.

Deliver: a library under the existing rsxlib/cxx structure, generated adapters and resident MACRO-11 bridges, small reusable templates, optional networking and exception libraries, documentation, host and RSX probes, Stackpp refactoring, and deterministic compiler/system qualification. Library must work with flat and split I/D tasks and eventually ODL overlays. Do not require full libstdc++ or enable unrestricted RTTI. No changes to X11RES merely to fix client LUN allocation.

## 2. Repositories, baseline and evidence

Read the actual checkouts. Record all revisions before coding. Preserve and rerun existing test suites, including native CCC/TKB oracle where applicable.

| Repository | Key source |
|---|---|
| This repository | doc/gcc-rsx11m.md, tools/rsxcc.py, tools/rsxnames.def, tools/build-gcc-pdp11.sh, tools/mkadapt.py, tools/rsxadapt.json, tools/rsxdec.json, tools/rsxlib/cxx, tools/rsxlib/x11, tests/gcc (including cxx), mkcross, rsxtest, macro11, link11, lbr11 |
| DEC manuals (OCR) | RSX11M-Plus/RSX11-M_Executive_Reference.md; IO-Operations (actual file IO-Operatations.txt), IO-Drivers-Reference-Manual.txt, TKB.txt, **tcpipdoc.md (BQTCP/IP: the `TC:`/`UD:` QIO interface)**, bqtlib.doc (BQTLIB: C library with aio objects, DECnet) and local catalog |
| [GCC source](https://github.com/gcc-mirror/gcc) | exact release of gcc/config/pdp11, gcc/except.cc, libgcc/unwind-sjlj.c, unwind.inc/unwind-pe.h, libstdc++-v3/libsupc++ |

Reviewed GCC document describes GCC 16.2.0 with DEC assembly output, label fix, GCC.OLB, SYSLIB adapters, optional DEC runtime/IPC adapters, deterministic 6-character C++ symbol mapping (Z+5 base36), constructors/destructors, no exceptions or RTTI, split I/D and overlays. Existing BQT IPC and EMACS samples are run against native oracles. DEC runtime mode is flat per doc; do not promise split-I/D BQT/DEC mode until verified or a native GCC ABI bridge exists. C++ port uses key functions for polymorphic classes because object format lacks COMDAT. Preserve existing section names and library link order.

### 2.1 Observed improvement opportunities in current code

These findings refer to inspected main-branch files, not a guarantee about subsequent user changes.

- (verified) cxx/tty.cpp: hard-coded LUN 4 (its comment cites a `prlun.mac` that does not exist: find out who reserves it) and EFNs 1, 2, 3 (EFN 2 is also `Timer::EFN`; the tick conversion is duplicated and truncated to 16 bits); GETTIM and ASNLUN; IO.ATT/DET, full-duplex characteristic modification and restoration; outstanding one-byte read with IOSB; WTQIO for synchronous I/O; IO.KIL + WAITFR on close; MARK/CANMT and WFLORS. Cleanup currently lacks reliable reporting of every cancel/detach failure; close must never discard live storage on failed cancel. Probe IO.KIL scope per device. Avoid posting a second request while first is active. Restore exact acquired setting, not presumed default.
- cxx/timer.cpp: uses fixed EFN, duplicates Tty timer conversion, MARK/CANMT/CLREF/READEF; make EFN a lease, distinguish timer expiry from error; validate duration conversion, repeated arm, wrap and cancellation races.
- (verified) cxx/cxxrt.cpp: static 4096-word default arena, simple free list, no coalescing, failure prints and loops. Known defect: the rounding `(n + 1) & ~1u` wraps for sizes of 65535 and above, so a huge request returns a tiny block; the header word leaves only 2-byte alignment. Validate 16-bit arithmetic and rounding overflow, alignment and split arithmetic, provide nonthrowing allocation and deterministic fatal exit; exceptions mode can provide genuine throwing new if appropriate. Do not assume allocator is AST-reentrant. Optional coalescing/pool improvements, not required to start.
- stackpp.cpp: TtySink/TtyInput forwarding; explicit tty.close/delete on early returns. Refactor to scope-bound objects and factory ownership, with cleanup order guaranteeing display dies before its dependent tty and overlay.
- xwport.cpp: XwCanvas destructor calls xcclos when open; XwInput manually queues bytes, polls and waits on XC_DATA_EFN + Timer::EFN. Queue can discard input when full; generalize bounded queue policy and combined wait. Verify partial xcopen failure rollback and close semantics.
- (verified) Stackpp README: (before 2026-12-29) VT100 and ReGIS backends were sibling overlays and a separate STACKX held the X11RES dependency; now one split I/D task; XQuartz test on The target reported. Unified client architecture described below.

## 3. Profiles, architecture and conventions

```text
Application (Stackpp / X11 client / TCP tools)
   rsx::Tty / Terminal     rsx::net     rsx::Reactor
       typed executive + BQTCP resource wrappers
  status/result, resource, span, delegate, pool, event queue
  GCC ABI adapters + resident AST/SST assembly shims
  SYSLIB / RSX executive             IPC.OLB / BQTCP
```

Profiles, selected by build/link model:
- **Base:** C++17 subset, -fno-exceptions -fno-rtti, status-returning APIs, zero heap by default where practical.
- **Network:** base plus BQT adapters/library (DEC runtime compatibility or verified freestanding bridge); optional.
- **EH:** compiler-qualified -fexceptions (SJLJ or DWARF-table, decided by the E0 spike, §8.1), still -fno-rtti where supported (catch matching requires type descriptors nevertheless); explicit exceptions opt-in, not global flag switch.
- **SST:** EH optional controlled synchronous trap integration, diagnostics; ordinary SST handler can exist with no EH.
- No requirement for full C++ standard library, threads, RTTI, dynamic loading, coroutine runtime, full POSIX or Boost. Keep ABI identical across base and EH headers and build configurations where it is meaningful; avoid ODR mismatches across differently macro-configured TUs. Do not let exceptions propagate through frames compiled without required cleanup or foreign libraries.

Prefer small templates over macros when useful, with shared non-template implementations for expensive code to avoid monomorphization. All destructors noexcept, bounded, allocation-free, and call required cleanup; explain fatal behavior if required quiescence cannot be established. RAII is not guaranteed on ABORT, abrupt task exit, fatal corruption or power loss. Explicit close/shutdown reports failures; destructor fallback must not lie about release. Error reporting avoids recursive network operations or allocation.

Raw API follows GCC ABI (first arg stack at 2(SP), caller cleanup, result R0 for word, R2-R5 callee-saved); verify long/struct results. Native DEC C's reserved result slot and SYSLIB FORTRAN linkage differ. Extend mkadapt/JSON or use small explicit MACRO-11 wrappers; document exact register/stack use. Don't pass C++ class layout or member pointer to foreign code. Retain six-character RAD50 policy and deterministic task-wide collision checking including runtime symbols, generic/vtable/typeinfo references and across OLBs. No COMDAT assumed; single owning TU, explicit template instantiation, deterministic symbol/definition handling after verified identity; do not silently drop duplicate definitions.

MACRO-11: octal default, decimal trailing dot, hex ^X, numeric local labels, unique <=6-char global names; use R0-R5 only as agreed, preserve appropriate registers, even alignment, byte instructions for odd addresses, resident code/data for callback paths; honor split I/D and EXEC conventions. Use existing naming exceptions only for existing ABI symbols with $ where required.

## 4. Proposed small template library

| Facility | Design |
|---|---|
| Status / Result<T> | Typed native status domain, raw DSW/IOSB/BQT and library error, distinct value/no-value; compact discriminant; no hidden allocations |
| UniqueResource<Policy> | Move-only handle owner for simple synchronous release, explicit adopt/borrow/release; policy-specific invalid sentinel and close result |
| UniquePtr<T,Deleter> | Optional heap object or pool owner, stateless deleter where possible; explicit deletion at correct overlay |
| ScopeExit<F> | Move-only callable guard with dismiss, noexcept cleanup |
| Span<T>, Array<T,N> | Non-owning pointer+word length and fixed array; explicit const correctness; overflow/bounds checks |
| Optional<T> | In-place storage with explicit construction/destruction and alignment |
| Delegate<R(Args...)> | Free/function plus context pointer, static template member adapter; no allocating std::function; ordinary callbacks distinct from AST callbacks |
| RingBuffer<T,N>, IntrusiveList<T> | Fixed capacity queue, no allocation, explicit full behavior and synchronization; list links embedded |
| StaticPool<T,N>, BufferPool<Size,N>, Arena | Stable-address storage, per-slot lease and checked generation; alignment/overflow checked; no movement of live I/O storage |

Do not silently ignore failed release in UniqueResource::reset. Make close return Status and preserve handle on failure where retry is possible. Destructors have a defined fatal/quarantine path if live storage could be destroyed. Policy-based helper limited to simple handle semantics; active I/O, timers, ASTs and overlay leases require explicit state machines. A handle view never owns or implicitly aborts/closes the underlying resource. Use move only for resources whose actual addresses do not escape. Avoid exceptions from destructor or cleanup callback, including during unwinding.

Example API shape (not existing):
```cpp
rsx::Status tryConnect(rsx::net::Endpoint ep) noexcept;
void connect(rsx::net::Endpoint ep);  // in optional EH facade
rsx::Result<rsx::LunLease> reserveLun(rsx::LunPool&) noexcept;
```

Specify status domains in headers; actual success convention depends on source. Do not treat all nonnegative results as successful I/O: DSW accepted versus IOSB completed and status bytes/count versus BQT result. Preserve raw code and source operation. Some error results (e.g. already disabled AST) convey state, not catastrophic failure.

## 5. Executive resources and QIO

### 5.1 Ownership contracts

| Class | Resource/semantics |
|---|---|
| LunPool / LunLease / LunRef | Reserve task LUN respecting TKB LUN count, C runtime, FCS/BQT reservations and PRLUN mechanism; assign/restore per ASNLUN semantics. No universal free directive assumed. Borrow known reserved LUNs explicitly. |
| EventFlagPool / EventFlagLease / EventFlagRef | Task-local numbered EFN lease, not OS dynamic allocation. The pool is flags 1-24 only (25-32 and 57-64 are system, 33-56 are common to *all* tasks, 65-96 group global) and is partitioned by wait group (1-16, 17-24) so that anything a Reactor waits on together comes from one group. Set, clear, read, wait with verified directives. Release only when no producer can set flag. |
| EventSet | Own/borrow distinct flags, compile legal WFLORS/WFLAND masks/ranges under actual manual. One wait covers one 16-flag group; mixed groups are not allowed. The pool hands out flags of one group for a reactor's sources and refuses to mix. |
| AttachedDevice | Attach/detach or restore device state per driver; dependencies on LUN outlive owner. |
| TerminalModeGuard / Tty | Save and restore exact mode bytes, full duplex and capabilities; cleanup on partial open. |
| Timer | MARK/CANMT lifecycle, leased/shared event flags explicitly identified, checked ticks conversion; cancellation semantics and pending AST quiescence. |
| QioOperation / QioRequest<N> | Submission, IOSB, buffer, EFN and optional completion AST; stable-address nonmovable while referenced. |
| TaskRef / Mailbox | Nonowning task name/reference, send/receive; explicit owned sessions only, no destructor abort of arbitrary task. |
| Region / Mapping / OverlayLease | Later: executive memory/window ownership, correct mapping context and residency, ref counts/ordering. |
| ExitHandler | Later: native exit AST lifecycle, not guaranteed C++ scope unwind on arbitrary task abort. |

Start with pools configurable by application build plan, explicit pre-reserved numbers and diagnostics. Audit TKB UNITS/EFNs, DEC runtime FCS reservations, PRLUN and BQT conventions. Do not reserve EFNs from an assumed universally available range.

### 5.2 Async lifetime state machine

```text
Idle -> Submitting -> Pending -> Completed -> Reaped -> Idle
                          |-> CancelRequested -> Completed
Rejected submit -> Idle (only if executive accepted no request)
Unknown terminal state -> quarantine stable storage or terminate task
```

QIO submit stores all stable completion state before issuing directive; completion may precede the submit call's return, AST may arrive at any point, and pending state must not overwrite completed state. Read IOSB exactly per executive/driver contract, including signed/byte status and byte count. Verify whether DPB/parameters are copied or must remain live. Mark/clear EFN before submission as appropriate; never clear after completion simply because caller did not observe it. Separate DSW and IOSB. Reject overlap with same slot/LUN as appropriate.

On close/destruction: cancel only targeted requests or hold exclusive ownership where IO.KIL cancels a LUN-wide set; establish completion and drain any queued AST; restore device settings; detach; release EFN/LUN. No freeing IOSB/buffer/handler context while executive or BQT can still access it. Cancellation failure or unsupported wait does not imply completion. Use resident operation records for delayed cleanup; for stack-owned storage where no safe quarantine can retain it, fail closed (controlled task termination with diagnostic) rather than returning from destructor. Do not wait on completion that requires a running AST while AST recognition is inhibited. For asynchronous BQTCP cleanup distinguish abort/local quiescence from remote TCP graceful close, with bounded policy. Verify actual BQT semantics rather than assume POSIX.

```cpp
// Illustrative status-returning usage. Declaration order expresses dependency.
rsx::LunLease lun;
rsx::AttachedDevice dev;
rsx::EventFlagLease done;
rsx::QioRequest<128> read(dev, done);
// reserve/attach/reset validated by caller
if (!read.submit(/* function */, /* args */).ok()) return 1;
if (!read.wait().ok()) return 1;
consume(read.bytes());
```

Non-copyable and non-movable operation with owned stable buffer; borrowed external buffer is caller contract until completion, prefer pool-owned. Do not expose an active IOSB as a movable value. Keep owner in resident storage if used across overlay boundary. In tests, inject failed submission, completed synchronously, cancellation racing with completion, cancel failure, and queued AST after completion; verify reuse does not receive stale events.

## 6. AST subsystem (mandatory base facility)

Use executive reference chapter 2.3.3-2.3.4 and directive descriptions. Directly inspected RSX11-M_Executive_Reference.md: executive saves wait mask, DSW, PS and PC plus source-specific params; general registers are not saved. ASTs queue during another AST (no nested AST delivery), but an SST can interrupt an AST. AST routine removes source-specific parameters, preserves registers, then issues AST Service Exit (not arbitrary RTI or ordinary RTS). The interrupted task may be waiting/stopped; recognition inhibition queues ASTs. Verify exact stack offsets for each source and actual ASTX directive macro on target. The manual warns against modifying saved wait-for mask.

### 6.1 AstGuard

Disable/Inhibit AST Recognition (DSAR$/IHAR$) is documented; IE.ITS means already disabled. Verify enable counterpart (ENAR$ or actual macro), DSW and whether previous state can be observed. Acquire guard only if task changed enabled -> disabled; nested/already-disabled guard must not reenable ASTs on destruction. Handle implied AST-context inhibit explicitly; do not rely on an unverified shared recursion count when external code changes recognition. Use inline compiler barriers around native directives where needed to prevent reordering. Keep guards tiny: no blocking waits, callbacks, allocation, I/O or throwing inside critical sections unless rigorously safe. AST inhibition is not interrupt masking or general multiprocessor synchronization. SSTs can still occur.

### 6.2 Static trampolines and delegates

- Resident MACRO-11 module per source or shared normalized trampoline with source-specific entry. Preserve R0-R5 and executive frame exactly, normalize only relevant documented params (e.g. I/O/timer source, EFN or IOSB as supported), GCC ABI stack frame, explicit task-local in-AST flag, call noexcept C-compatible delegate, restore and issue documented AST service exit.
- No dynamically generated instruction trampolines; split I/D forbids assuming writable executable D memory. A fixed trampoline table or source-provided cookie resolves registered object; verify sources without context argument and limits.
- AstRegistration binds a stable object + static delegate, separate from event source registration. It cannot be copied/moved while armed. Deregister source, wait for completion and queued AST drain, only then release slot and object; generation counters alone do not make a stale callback safe if pointer has already been reused. If source cannot guarantee quiescence, retain entry until task exit or use resident table owning storage.
- Never call virtual methods in unloaded overlays. All AST entry, dispatch, records, callbacks needed at AST time resident. AST handlers no exceptions, no general heap, no arbitrary stdio/long wait; use bounded operations that source documents as AST safe.
- Avoid direct throwing callback even in EH builds; normal task context dispatches error after AST return. Fault in AST goes fatal SST path, never unwind into task.

### 6.3 Deferred work / reactor

```cpp
struct Completion { unsigned slot; unsigned generation; rsx::Status status; };
rsx::AstQueue<Completion, 8> queue;   // proposed bounded queue
```

AST posts completion state (resident record) and signals flag, returns. Reactor drains normal-context callbacks. Queue indices must be safe on 16-bit PDP-11; no unverified lock-free or volatile-as-atomic semantics. Use AST guard around consumer mutation, and barriers; no blocking with guard held. Coalescing readiness permissible, losing completion not. On overflow mark sticky rescan flag and retain authoritative per-operation state; no dropped lifecycle. Ensure queue/event wake protocol avoids check-clear-wait race: under short exclusion, reconcile source state and clear consumed notification; re-enable delivery before waiting on latched flag; test immediate completion and simultaneous flags, overflow, rapid rearm and normal dispatch fairness. Reactor tests validate legal WFLORS grouping rather than assume flags across ranges can be combined arbitrarily.

Unify `TtyInput::wait` and `XwInput::wait` over event sources: terminal read, MARK timer, BQT network readiness, deferred AST, optional mailbox. Reactor<N> contains a bounded registry (stable tokens), shared non-template wait logic, callbacks in task context; no dependency on dynamic polymorphism if static delegate sufficient. Timeout is a normal state/status unless a caller explicitly chooses a throwing API.

## 7. BQTCP and X11 transport

**Sources, corrected.** BQTCP/IP (`tcpipdoc.md`, Y2.19) exposes TCP as device `TC:` and UDP as `UD:`, driven by QIO: for TCP `IO.CEP` (create endpoint), `IO.SCR`, `IO.CON`, `IO.LSN`/`IO.ACC`/`IO.REJ` (server side; a connection can be accepted on another LUN or by an offspring task), `IO.RLB`/`IO.WLB`/`IO.RCV`/`IO.XMT`, `IO.GCO`, `IO.CLN` (close), `IO.RAS` (unsolicited AST on data), `IO.CAN`, `IO.FLS` (UDP also has `IO.TIM`, a timeout), with TCP modes (raw, text/line, NVT, latency, partial receive, push, no-block) set per endpoint. Facts that shape the design: each opened endpoint gives the LUN a *context* that stays until closed (the manual states it for UDP and says TCP is the same; task rundown closes it), so an RAII close is about order and reporting, and a missing close is not a hang but is not a clean shutdown either; ports below 1024 need privilege; TC: buffers writes, so completion of a write is not delivery. BQTCP needs a split I/D *system*. BQTLIB (`bqtlib.doc`) is the other half: its `aio_t` (`mkaio`, `arcv`, `mkatmr`, `aiowait`) is a ready-made wait-on-many layer for the DEC C runtime, and the IPC samples (`tcp`, `_gep`, `host2ip`) are the DEC-runtime route that `doc/gcc-rsx11m.md` already runs.

Therefore two transports behind one `rsx::net` interface: **native** (freestanding: QIO to `TC:`/`UD:`, our Reactor and EFN/AST leases; needs the manual matrix of function codes and IOSB meanings, built from tcpipdoc.md ch. 12 and IO-Operations) and **DEC-runtime** (BQTLIB/IPC calls through the existing adapters, flat tasks only). Start with native; it is the one that composes with the Reactor and with split I/D.

Table to produce before coding (C0): per QIO function: code, parameter words, IOSB word 0/1 meaning, blocking behaviour, AST form and user parameter, effect on LUN context, cancel semantics (`IO.CAN` vs `IO.KIL`). Do not invent Berkeley calls that the drivers lack. Verify current wrapper limits (long values/results, aggregates, float, varargs, callbacks) before the DEC route. Add a reverse (callback) shim only when ABI and stack layout are known. Keep freestanding and DEC-runtime modes separate; never require both incompatible startup libraries.

Proposed namespace rsx::net:
- Endpoint/IPv4Address/Port encode network byte order explicitly (PDP-11 mixed-endian 32-bit representation: swap longs at the GCC/DEC C boundary). Resolver explicit/later (the resolver ACP, tcpipdoc.md 9.4).
- TcpConnection (move-only), TcpListener, UdpEndpoint, borrowed refs. Explicit tryConnect/listen/accept/read/write, partial results and EOF, shutdown policy, pending QIO/AST operation owners. Close = `IO.CLN`-style release verified from the manual; the destructor must always release the LUN context (rundown is the backstop, not the plan).
- Buffer/SessionPool fixed capacity; TcpServer<Session,N> thin template on a common engine. On exhaustion refuse/defer consistently; no unbounded allocation. Handle remote disconnect during wait and cancellation.
- The transport adapter exposes the same completion interface as QIO. Optional archive so terminal-only apps do not link it.

**X11RES is protocol-only** (request generation, response parsing); client code owns LUNs, flags, socket and I/O state. Verify actual transport/shim location in tools/rsxlib/x11 and the Stackpp sources, separate TI and TCP resources there. Do not retrofit LUN management into X11RES. Terminal diagnostics during live X11 session must be possible. X11 presentation backends use shared Display/Input/Sink/Canvas interfaces with an owned connection and protocol context. X11RES is a task-level supervisor library dependency; placing it behind an overlay does not automatically make it optional at runtime. Build terminal-only task without it and full task with VT100/ReGIS/X11 sibling overlays; one shared app source. Separate task deployment build remains acceptable. Consider static client library linkage separately if supported. Manage dependency lifetime and verify full/terminal-only maps.

## 8. Optional C++ exceptions: compiler and runtime plan

### 8.1 Feasibility and compiler configuration

**Measured today (2026-12-26):** the production `xg++ -fexceptions -fno-rtti` ICEs in `assemble_integer` on a try/catch with a destructor (EH tables need 4-byte data like the DWARF sections did, which `pdp11_assemble_integer` now handles only for debug sections); `-fsjlj-exceptions` is rejected as an option; libgcc/libsupc++ are not built. So E0 is a real spike, not a formality.

**Two candidate models, decided by E0 (decision D1).**
- *SJLJ* (`--enable-sjlj-exceptions`, compiler rebuild): per-function contexts registered at run time, no CFI tables needed, simplest runtime, costs on the normal path and 16-bit stack frames.
- *DWARF-table* (`.eh_frame`/`.gcc_except_table`, GCC's default once CFI macros exist, which the DWARF patch now provides): zero normal-path cost and shared tooling with the DWARF source-debug work, but needs a ported `unwind-dw2` (register size 2, return column 7), 4-byte pointer encodings in LSDA, and the `;@DW1`-style transport for `.eh_frame` through macro11 (EH tables must be real data, not comments).
The text below describes SJLJ in detail because it is the lower-risk first target; the same gating applies to either model.

Initial model: GCC SJLJ (setjmp/longjmp-based), **not** manual longjmp replacing C++ unwinding. SJLJ records per-function contexts and compiler-generated landing pads; libgcc personality dispatches exception search and cleanup. This avoids needing full DWARF CFI on RSX but still requires correct LSDA, typeinfo relocations and generated tables. Check that the PDP-11 backend with this target accepts --enable-sjlj-exceptions, whether it selects UI_SJLJ, whether builtin setjmp is available and supported, EH lowering and assembly. Proposed configure addition for the spike only, in a scratch clone (never the production tree): --enable-sjlj-exceptions on the existing pinned build script, plus building libgcc's unwinder sources with rsxcc. Inspect xgcc -dM for exception mode, use -fexceptions -fno-rtti -mdec-asm etc. on test TUs. Verify that ordinary no-EH tasks still build, and don't pass -fexceptions on unsupported profile. Do not ship enabled compiler until assembly/target probes pass.

Directly inspected [libgcc/unwind-sjlj.c](https://github.com/gcc-mirror/gcc/blob/master/libgcc/unwind-sjlj.c): linked stack contexts contain prev, call_site, four unwind words, personality, LSDA and jmp buffer; task-local chain via single-thread fallback when gthreads disabled; installs target via longjmp; exported SJLJ raise/resume/forced unwind names. Source from GCC master is reference; pin actual 16.2 release sources and cross-check compiler-generated context layout with exact target types in gcc/except.cc. SJLJ does not automatically make hardware faults unwindable.

Use upstream GCC EH pieces whenever feasible, not custom throw ABI. Candidate runtime symbols (inspect generated references, exact spelling and variant, no claim list complete):
- _Unwind_SjLj_Register/Unregister/ RaiseException/Resume/Resume_or_Rethrow; context accessor functions and personality (__gxx_personality_sj0); include shared unwind.inc/unwind-pe.h as selected.
- __cxa_allocate_exception/free_exception, __cxa_throw, __cxa_begin_catch/end_catch, __cxa_rethrow, __cxa_get_globals(_fast), typeinfo support, std::terminate and required dependent exception/allocation/terminate support, compiler helpers determined by link tests.
- For RTTI-off classes, GCC still generates descriptors needed by catch matching. Support correct identity, base adjustment and qualifier rules; no fake type descriptors. Check typeinfo class vtables/COMDAT and weak references. Start with exact type and catch(...), then base-class matching, rethrow, nested catches and conversions.
- Setjmp/longjmp: if GCC builtin code works, use it; otherwise port the exact compiler-required jmp buffer layout and ABI with MACRO-11. Save required callee registers, SP/PC and other actual state, correct nonzero return and compiler barriers/returns_twice. Test optimized code, frame omission, nested calls, R5, no AST crossing. Never use plain setjmp/longjmp to bypass destructors; the unwinder invokes compiler landing pads.
- Inspect .gcc_except_table/LSDA and encoding output, typeinfo, section directives, differences/relocation expressions, external mangled runtime/ABI names and library extraction; extend rsxcc/macro11/link11 if necessary. Use correct native target data bytes (including pointer encodings, signed/unsigned LEB128 and word order). D-space accessible LSDA/typeinfo; code in I-space. Generate one canonical instance of descriptors/tables and verify references across OLB. Test high addresses and I/D relative addresses, not merely trivial low-address tasks.

### 8.2 Exception storage and failure policy

Optional archive CPPEH.OLB (name provisional) and separate CPPSST.OLB for SST. Keep ordinary GCC.OLB working. Task-resident exception pool with aligned ABI header plus payload, configured size/count, optional emergency slot. Measure actual __cxa_exception/unwind header and alignment; budget against D-space; no assumed header layout; ensure exception_class 64-bit representation and alignment per GCC ABI. Support nesting/rethrow/refcount as required. Use standard-compatible allocation/free hooks, not arbitrary payload pointer. Oversized exception or pool exhaustion deterministically invokes terminate/abort; never recurse allocating an error exception on failure. Keep stack reserve for unwind. No exception handling or allocation from AST. Status API remains available in all builds. In EH profile verify throwing new vs nothrow new and partially constructed object cleanup.

### 8.3 Application error hierarchy

Small value types, not necessarily virtual: rsx::Exception (domain, raw code, op), DirectiveError (DSW), IoError (IOSB), NetworkError (BQT), ResourceError, Timeout, SystemTrap (normalized trap), plus fatal diagnostics. Expose paired APIs (tryConnect/status and connect/throw on opted-in operation). Expected events like EOF/timeouts can remain statuses. Constructor that fails only destroys fully constructed members and local guards, not its own destructor; acquire in RAII members or transactional locals. All destructors noexcept; explicit cleanup gives application error return; destructor failure during unwind uses safe quarantine/termination, never second exception. A catch must not assume unwinding repairs corrupted memory.

Top-level task boundary catches and reports known errors, catch(...) reports unknown and exits. No exception escapes into DEC C, SYSLIB, BQT callback, AST/SST raw handler, MACRO-11 shim, or C foreign frame unless a specific shared ABI/unwind contract is qualified. C++ callbacks at C boundary catch and translate to status; foreign API error -> throw only after normal call returns. Runtime state task-private; if future shared supervisor runtime, ensure per-task D-space/context, not global shared exception chain.

## 9. SST integration after ordinary EH

### 9.1 Executive semantics (source-verified)

Executive reference sections 2.3.1 and 2.3.2 describe SVTK$ task table and SVDB$ debugger precedence. A missing entry ordinarily causes abort; task handler saves used GPRs itself. Executive supplies PS/PC and source-dependent extra words. After removing extras, SST may return RTI/RTT or redirect elsewhere in task. Executive treats SST as ordinary task code, so nested SST or AST may interrupt it; AST context rules still apply if SST occurred inside AST. DSW/event flag/register changes persist unless preserved. Verify actual vector macro definitions and target version before assembly.

| Word index | Byte offset (octal) | Symbol | Meaning |
|---:|---:|---|---|
| 0 | 0 | S.COAD | odd/nonexistent memory; on some processors also illegal instruction |
| 1 | 2 | S.CSGF | memory protection |
| 2 | 4 | S.CBPT | trace/BPT |
| 3 | 6 | S.CIOT | IOT |
| 4 | 10 | S.CILI | reserved instruction |
| 5 | 12 | S.CEMT | non-RSX EMT |
| 6 | 14 | S.CTRP | TRAP |
| 7 | 16 | S.CFLT | synchronous FIS (PDP-11/40 only) |

Manual stack layouts (offsets **octal**, before bridge pushes anything):
- ordinary SST: PC at SP, PS at SP+2, subject to trap variant.
- memory protection: SR1 at SP, SR2 at SP+2, SR0 at SP+4, PC at SP+6, PS at SP+10.
- TRAP/non-RSX EMT: operand low byte times 2 (not sign extended) at SP, PC at SP+2, PS at SP+4. Decode operand instead of reading I-space instruction through D-space. Preserve executive-reserved EMT 377/376 semantics; never repurpose these. Check exact software trap number availability with user/project.
- PDP-11/70 FP11 errors need separate examination (manual describes FPP exception AST, not the 11/40 FIS SST). Do not claim synchronous FIS covers FP11 or software arithmetic.

Register resident SST table and entry code via SVTK$, preserve prior owner/table if documented GET-task-parameters mechanism permits; otherwise explicit single-owner policy. Don't clobber debugger vectors, preserve BPT/trace handling, test with ODT. Keep default fatal handling for unrecognized/missing traps. Normalize captured r[6], interrupted SP, PC, PSW, trap type, optional SR words/operand in resident aligned record with valid-extra mask. No reading unfounded extra words. Capture frame carefully before any register clobber. Use bounded preallocated emergency record/stack strategy for nested or near stack exhaustion; cannot assume executive can deliver a trap with an unusable stack. Prevent recursive fault in diagnostics. Record DSW/recognition state as needed. Fatal route is best-effort diagnostic and controlled task abort, not general recovery.

### 9.2 Controlled SST-to-exception gateway

Ordinary C++ throw should use __cxa_throw, not TRAP; compiler sees throwing call sites. An optional reserved TRAP gateway is useful for MACRO-11/C interoperability and controlled fault injection.

**Safe first design:** a GCC ABI callable function (declared potentially throwing, not pure/noexcept) invokes a controlled software TRAP. SST handler recognizes only approved operand and cookie/site in task context, captures normalized record and either returns normally to wrapper with a status or redirects to a verified GCC-ABI normal task gateway. Prefer returning status to the wrapper, then throw SystemTrap from that explicit call after the raw SST has returned. This gives compiler a valid throwing edge and ensures SST frame restored. MACRO-11/C callers use status-only gateway unless EH boundary proven. Verify DSW/register/PC behavior and trap recursion. No C++ exception thrown directly from raw handler in MVP.

**Non-call faults are a separate experimental milestone.** GCC -fnon-call-exceptions may add edges for target trapping instructions only; check target implementation and actual SJLJ call-site state near eligible load/arithmetic operation. Undefined behavior (null/invalid deref, corruption, overflow) is not a recoverable portable C++ exception. To translate a fault directly, prove correct interrupted PC/state, compiler-generated LSDA/cleanup region and stack contexts; normal task context only, not AST, unwind or allocator; restore/remove SST frame with documented mechanism, no stale AST flags; validate against optimized code and partial construction. A call to __cxa_throw from an SST handler by itself proves nothing. No general hardware-trap recovery claim without evidence. If -fnon-call-exceptions unsupported, keep status-return controlled gateway and fatal diagnostics; do not patch arbitrary saved PC to a hand-written longjmp.

| Trap source | Default behavior |
|---|---|
| C++ throw / failed explicit directive, QIO or BQT status | Ordinary typed exceptions in normal task context |
| Approved software TRAP from wrapper | Capture/return status, conventional C++ throw |
| Verified intentional arithmetic trap | Optional experiment after compiler gating |
| Memory/odd address, illegal opcode, unexpected EMT/IOT/TRAP | Fatal by default |
| BPT/trace | Debugger precedence/default preserved |
| Stack overflow, SST during AST/unwind/cleanup, recursive fault | Fatal path, no unwinding |

### 9.3 AST/EH coexistence

No EH context registration or exception pool access in AST by default; compile AST translation units with no exceptions, no calls to throwing paths. Audit generated references even on AST helper calls. Resident in-AST marker only set/restored at trampoline; SST checks it. Protect shared registry with short AST guards around critical mutations, not across entire unwind: waiting destructors may need ASTs. Normal task SJLJ context chain must not be modified by an AST. Test delivery during normal catch, unwinding/destructor and registration; if enabling AST-local catches later, separate context chain/exception pool and strict boundary, not MVP.

## 10. Overlays, I/D and task sizing

Baseline flat task, then split I/D, then ODL. For split I/D confirm resident I code/entry addresses and D-space metadata, LSDA/vtables, exception contexts, IOSB/DPB, pool and vector tables; no assuming a function address is dereferenceable as data. Task layout determined by TKB/LINK11. Map verification includes all required code/data psects. Preserve existing link order and one-pass archive behavior; START entry/DECMAIN and archive extraction variants measured, do not create circular OLB references.

All active objects, saved EH contexts, cleanup/destructor landing pads, type descriptors, AST callback targets, return PCs and protocol/transport operations must reference resident or correctly pinned overlay. Keep unwinder/personality/allocator/SST/AST/dispatcher root resident. Sibling overlay may not unload while live context points into it; no load of sibling in destructor/catch while unwinding that sibling. Initially one selected display per task execution (matching Stackpp). Test factory loading, throw within selected overlay/root catches, destructor located in overlay, cleanup fails, overlay teardown after quiescence. Only permit backend switching once explicit residency/lifetime lease proven. A dynamic overlay lease is future work, not automatic guarantee.

Track resident I-space, largest overlay I/D footprint, total task image, resident D-space, stack high-water, exception pool, nesting overhead and reactor event latency. SJLJ adds registered stack contexts/work on normal paths. Longer-term native table-driven compact PDP-11 unwinder may reduce hot path overhead, but requires verified frame info and compiler/table format, plus overlay/SST semantics. Do not start there.

### 10.1 Which runtime code can live in a supervisor library (GCCRES), analysis 2026-12-29

The supervisor libraries (X11RES) set the rules: code only, reentrant, state owned by the caller, one 8 KB supervisor APR window each (X11RES takes two), a CSM call per entry, the library reads task data through the caller's pointers (MFPD, or `MSDS$` for its own tables), and a call back into task code is possible (PoC 2) but is the expensive path. What the STACKPP map shows (all three backends, split I/D, `-Os`, bytes of code and data): the GCC runtime that the task links from GCC.OLB is 11.6 KB, of which Tty 4.6 KB (RSXTL, not the runtime), STDIO 1.4 KB, EXEC 1.0 KB, LIBGCC 0.9 KB, TERMINAL 0.8 KB, STRING 0.6 KB, TIMER 0.5 KB, AST 0.4 KB; the EH runtime is another 2.95 KB when exceptions are on.

| Piece | In a supervisor library? | Why |
|---|---|---|
| Exception search: LSDA parser (`lsda.c`), type matching and base-class walk (`cxxeh.cpp` `catches`/`upcast`), about 2.4 KB | **yes, the best candidate** | pure code over tables the task passes in; cold (a throw is 20 to 80 times a call, one CSM crossing is small next to it); no state of its own |
| Frame push and pop (`rsx_pu`, `rsx_po`), `rsx_top`, the exception pool, `rsxjmp`, the unwind loop that runs cleanups and lands in a handler | no | per-call hot path, task state, and it ends in a jump into task code (a library cannot return somewhere else without rewriting the saved user context) |
| SST dispatcher and `rsxsst` (E3) | no | the vector table is the task's (`SVTK$`), the faulting context is user mode |
| LIBGCC (multiply, divide, shifts) | no | called in tight loops: a CSM crossing is more than the work |
| STDIO `printf` formatting, STRING (`memcpy` and the like), EXEC wrappers | possible, only for what is cold | `printf` formats into a caller buffer (pure) but its `putchar` does a QIO; `strlen`/`memcpy` are hot |
| Tty, Terminal, Timer, Reactor, AST | no | objects with callbacks and AST state |

So GCCRES would buy about 2.4 KB per exception-using task (5%) for the search half of EH, at the price of a call interface (a handful of entries), pointer validation in the library and a second place to debug an unwinder; the portion that is both large and cold is small. The cheap wins were taken first: the SST machinery no longer comes with plain exceptions (1 KB), and compiling only the application with exceptions saves another 0.5 KB. A resident library in user mode (a PIC or fixed-address `LIBR`, read-only) would take more (all of the runtime above that is pure), but it uses user APRs, which a large split I/D task may not have to spare (the APR use of STACKPP has not been counted here); a supervisor library does not. Recommendation: do not move EH into GCCRES for size alone; revisit when a task comes within one APR of the 64 KB limit, and then move the search half first.

## 11. Implementation structure and phases

Extend actual tools/rsxlib/cxx with include/rsx/{status,result,resource,unique_ptr,scope_exit,span,delegate,ring,pool,lun,event,timer,qio,ast,reactor}.h and corresponding .cpp files alongside existing terminal, tty, args. Separate include/rsx/net/* and networking implementation; assembly modules in appropriate existing directory (e.g. astentry.mac, sstentry.mac, directive bridge if needed). Use tools/mkadapt.py and additional verified adapter schema data; no guessed DPB layout. Optional eh/ subdir and CPPEH/CPPSST archives, explicit build profile in rsxcc/mkcross. Existing `GCC.OLB` retains compatible baseline; library partitioning as dependencies require (RSXCPP.OLB/NETCPP.OLB if useful). Add doc/cpp-rsx11m.md, doc/cpp-eh-rsx11m.md, and native model tests. Names provisional and may change per existing conventions.

| Phase | Deliverable / acceptance gate |
|---|---|
| C0 | Record exact repo versions, test baseline C/C++ and native GCC/DEC ABI and maps. Source manual matrix for executive and BQT operations; actual QIO, AST exit, flags, timers, traps. |
| C1 | Shared templates, status and result, resource pools, improved allocator/failure path. Host unit tests + target test for deterministic destruction and 16-bit arithmetic, no EH dependency. |
| C2 | LUN/EFN pools, attached device/Tty and timer RAII; QIO stable lifetime/cancellation. Refactor Stackpp explicit cleanup without changing game behavior. |
| C3 | AST guard, resident static trampolines (at least QIO and timer sources), AST registration, deferred queue, safe drain and reactor. Verify DSW, registers and wait state around AST; no unsafe cross-overlay callbacks. |
| C4 | BQTCP native bindings and connection/listener/operation RAII, echo/network probes, reactor handles TCP+TI+timer. Refactor client LUN/EFN conflicts; X11RES stays protocol-only. |
| C5 | Full Stackpp /VT /REGIS /X11 with configurable transport; terminal-only profile optional X11RES, split I/D and overlays per supported link modes. Verify XQuartz/RSXTERM and TI logging. |
| E0 | In parallel with base work if desired, compiler EH spike in a scratch clone: fix the `assemble_integer` ICE for EH data, try SJLJ and DWARF-table models, inspect generated metadata, build unwinder sources with rsxcc, minimal setjmp and throw/catch link probes, record blockers and choose the model (D1). |
| E1 | CPPEH implementation and resident ABI state: exact type, catch-all, RAII cleanup, partial construction, nested catches/rethrow, OOM/terminate. Flat tasks first. |
| E2 | Throwing facade over proven executive/BQT classes with no-exception status mode preserved. AST-safe handling, pending-op cleanup during unwinding and callbacks. |
| E3 | CPPSST diagnostics and SVTK$ trap probes; controlled software TRAP that returns through correct SST path and then throws from wrapper. Debugger and fatal defaults. |
| E4 | Split I/D, overlays, cross-TU/OLB typeinfo, high address/metadata qualification, performance comparisons. Non-call traps optional separate gate, not required for C++ EH success. **Done 2026-12-29** (status below). |

If GCC does not produce correct SJLJ on PDP-11, isolate backend limitations and keep base library shipping. Do not complete EH using destructor-skipping longjmp or manual cleanup in lieu of true C++ semantics. If SST non-call faults are not compiler-qualified, restrict SST to controlled gateway and diagnostics; ordinary exceptions remain useful.

## 12. Qualification and acceptance matrix

Create deterministic low-overhead host tests (fake executive/BQT operations with injectable outcomes) and native probes with unique names. Proposed names adjust to ODS-1, RAD50 and task naming rules. Use rsxtest build models, capture TKB map and exact task output. Negative fault tests run as separate unprivileged tasks on test system, not in critical network services.

| Task | Required behavior |
|---|---|
| RAII/RAIIPR | normal/multiple early exits; move ownership, adopt/release, pool full, constructor partial failure; cleanup order and exactly-once release |
| QIOPRB | submit rejection, fast completion, cancel+completion, cancel failure, buffer/IOSB stable, no reuse until callback quiescent; device mode restore |
| ASTPRB | QIO/timer notifications, registers + DSW + PC/PS and wait mask preserved, nested AstGuard/external already-disabled, queue overflow rescan, stale AST registration, cancellation |
| EVTPRB | simultaneous TCP/key/timer, coalescing, check-clear-wait race, legal EFN groups, fairness; no lost wake or indefinite hang |
| TCPECO/TCPSRV | BQT connect/read/write/partial/EOF, remote close, failed accept, concurrent bounded pool, cancel and reuse, no leak on failed connect |
| EXCPRB | basic exact/catch-all, inheritance, nested catches/rethrow, cross-TU typeinfo and library extraction, correct unwinder context chain |
| RAIIPR EH | destructor ordering, partial member construction, throwing allocation exhaustion, catch reference/value, no stale context on normal return |
| QIOEXC/TCPEXC | throw after accepted pending operation; destructor quiesces native request, timer, device, network and releases flags only after actual completion |
| ASTEXC | AST during throw/unwind, normal reactor throws reported error, no unwinding across AST; verify callbacks cannot throw across foreign boundary |
| SSTPRB/SSTEXC | verify vector indices, captured frame fields including operand, expected return and DSW/register state, controlled wrapper throw and cleanup; malformed/unexpected and AST/unwind faults terminate safely; BPT/ODT behavior |
| OVLEXC | exception from loaded overlay caught resident; destructor/vtable/typeinfo lifetime, flat and ID maps; no sibling reload while context active |
| STACKPP | original native C/C++ parity; VT100, ReGIS capability/draw, X11 window and keyboard/close, TI logs while TCP active; repeated run and exit; terminal-only no X11RES; no-EH vs EH profile code size |

Failure injection should include cancellation failed and executive status already changed, peak slot use, size_t overflow, empty and maximal buffer, 16-bit timer conversion edge, exception pool oversized payload/nesting, uncaught exception, double exception, and repeated runs. Compare unprivileged RSXTERM test sessions plus XQuartz/xwd/xsend tests as existing. No fabricated QA: log observed results, unavailable facilities and untested behavior. Gate each feature on host + target evidence; map budget and runtime metrics relative to current implementation measured under same flags. Native TKB oracle when a cross-link feature is changed.

## 13. References

- RSX executive OCR, chapter 2.3 and directive descriptions; I/O operations; I/O drivers; TKB reference. Verify OCR against diagrams/scans and target macro expansion especially trap offsets.
- [GCC internals EH output](https://gcc.gnu.org/onlinedocs/gccint/Exception-Region-Output.html), [code generation options](https://gcc.gnu.org/onlinedocs/gcc/Code-Gen-Options.html), [SJLJ implementation](https://github.com/gcc-mirror/gcc/blob/master/libgcc/unwind-sjlj.c), [libsupc++](https://github.com/gcc-mirror/gcc/tree/master/libstdc%2B%2B-v3/libsupc%2B%2B), [Itanium C++ EH ABI](https://itanium-cxx-abi.github.io/cxx-abi/abi-eh.html) (ABI reference, not claim of an Itanium-specific target implementation). Use exact pinned GCC runtime contracts.
- GCC RSX design, Stackpp design, Stacklight build guide.

## 14. Implementation plan (proposed, not started)

Rules for every step: tests first (host test, then target probe, then the change); one commit per step in the repo that owns the file; no push without being asked; target runs use the one The target session, SYSTEM account, password from the environment only, scratch directories only (never LB:[...] with real files); every phase ends with the existing suites rerun (`pytest tests`, `tests/gcc` build and run, the Stackpp native oracle where it applies) and a written result in `test-results/`.

### Decisions (answered 2026-12-26)

| ID | Decision | Outcome |
|---|---|---|
| D1 | Exception model | **SJLJ-style frame chain**, as the base of SEH (§15): it is the better fit for a 16-bit, 64 KB-per-space task (reasons in §15.1). DWARF-table EH stays an option only if the E0 spike shows SJLJ cannot work. |
| D2 | EFN and LUN policy | **Fixed ranges**, set by the build. Existing defaults are respected: `RESLUN` = `.USLU2` / `RESEFN` = 1 (resolver), `.MSG` uses LUN/EFN 5, ODT uses LUNs 7 and 8 and EFN 28. See `cpp-rsx11m-facts.md` §2. |
| D3 | Where the code lives, and which library | Source in `tools/rsxlib/cxx`. Base pieces (status, pools, Tty, Timer, allocator) stay in **GCC.OLB**, as today: extraction is per module, so unused parts cost nothing. The optional parts go in separate archives, **RSXEH.OLB** (frame chain, SEH, unwinder) and **RSXNET.OLB** (TC:/UD:), because the six-character object-name space is shared task-wide and each archive adds collision risk. Not supervisor-mode: see §15.4. |
| D4 | Network | **Use BQTCP's own interface** (`TC:`/`UD:` QIO, resolver in IPLIB, tcpipdoc.md), natively from C++; no library of our own beyond thin RAII wrappers. BQTLIB's aio layer is used only on the DEC-runtime route. |
| D5 | Order | **SEH before RAII** (§15): new phases S0-S2 come before C1. C0 is unchanged and in progress. |

### Phase C0: baseline and facts (no library code)
1. Record revisions of this repository, the Stackpp and X11 sources, the GCC tree (with the DWARF patch) and run the baselines: `pytest tests` (582), `tests/gcc` C and C++ builds, Stackpp host tests, the native oracle runs listed in `doc/gcc-rsx11m.md`.
2. Write the facts document (since folded into this document): the QIO/directive matrix (function codes, DPB/parameters, IOSB, DSW codes) for the directives the library uses, the AST frame per source (QIO, MARK, ...) read from the manual and **confirmed by a target probe**, the TC:/UD: function table (§7), and the EFN/LUN inventory of a built Stackpp and a built X11 client (TKB map: UNITS, EFN use). Find the owner of LUN 4.
3. Acceptance: every row has a manual reference; probe outputs are in the repo as logs.

### Phase S0: frames, setjmp/longjmp (before any library class)
Tests first on the host, on a bare PDP-11/70 under simh (`tests/test_seh_s0.py`; programs in `tests/seh`, built with the real compiler, macro11 and link11, run to HALT with the result in R0), then a target probe on The target: a per-task frame chain (`RsxFrame` = previous, handler, saved registers, jump state), `rsx_setjmp`/`rsx_longjmp` in MACRO-11 (GCC ABI: R2-R5 callee saved, SP, PC), nested frames, unwinding order, `-O0`/`-Os` correctness (frame pointer rules from the frameptr patch), frames across the overlay root. Acceptance: the simh tests pass at -O0 and -Os (done 2026-12-26 for chain, unwind order, register/SP restore, invalid-target fatal); probe `SEHPRB0` passes on The target, flat and split I/D (pending). Six-character object names force short API names (`rsx_sj`, `rsx_lj`, `rsx_ph`, `rsx_pp`, `rsx_pc`, `rsx_uw`); a collision is a compile error in rsxcc.

### Phase S1: SST dispatcher and C-level SEH
Resident `sstentry.mac` (vector table via `SVTK$`, preserving the debugger's vector), one normalized exception record per SST (code, PC, PS, SP, operand or SR0-SR2, DSW), a normal-context dispatcher that walks the chain, calls the filter, and either resumes (`CONTINUE_EXECUTION`, return by RTI after a fix-up) or unwinds to the handler (`EXECUTE_HANDLER`: run `finally` blocks of the frames passed, reset SP, no RTI) or passes on (`CONTINUE_SEARCH`, default: fatal diagnostic and abort). Macros `RSX_TRY` / `RSX_EXCEPT(filter)` / `RSX_FINALLY`; software raise through a reserved TRAP. Probes: odd address, memory protection, reserved instruction, TRAP, IOT, BPT preserved for ODT, SST inside an AST (fatal), nested fault in a filter (fatal). Acceptance as §12 SSTPRB.

Status 2026-12-26: dispatcher, entries (`rsxsst.mac`), filters, resume, software raise, cleanups, and the three fatals (no handler, fault inside a filter, fault inside an AST) pass on the simh bare machine at -O0 and -Os (`tests/seh/s1_seh.c`); the memory-protect frame is decoded from a hand-built frame because simh runs without the MMU here. API: `RSX_TRY(f, filter)` / `RSX_EXCEPT(f)` / `RSX_END`, `RSX_LEAVE(f)` before leaving a block early, `rsx_pc`/`rsx_fn` for cleanup frames, `rsx_rs` to raise, `rsx_si()` to install the table, `rsx_fatal` (default in `rsxinit.mac`). Library: `RSXEH.OLB`. Pending on The target: `sehprb1` (test `seh_sehprb1`): the real executive's frames, TRAP/EMT operand, BPT left to ODT, split I/D.

### Phase S2: C++ cleanups on the same chain
Compiler spike in a scratch clone (E0 of §11): SJLJ configuration of the backend, GCC's personality and `_Unwind_SjLj_*` ported over the S0 chain so a C++ destructor runs when a hardware fault or `throw` unwinds through it; `-fnon-call-exceptions` gate for fault-edge placement. Acceptance: EXCPRB/RAIIPR EH rows of §12 on The target. If the backend cannot do it, C-level SEH (S1) still ships and C1+ RAII is status-based.

Status 2026-12-26 (spike result, **SJLJ works on this backend**):
- The compiler configured `--enable-sjlj-exceptions` (`GCC_SJLJ=1 sh tools/build-gcc-pdp11.sh WORKDIR`, a tree of its own) compiles `-fexceptions` C++ without the ICE the DWARF-table model had. Its output for `-fno-exceptions` code is identical to the production compiler's (34 comparisons over rsxlib/cxx, tests/gcc/cxx and Stackpp at -Os and -O0: 0 differences), so switching the production compiler to SJLJ changes nothing for existing code.
- What GCC emits per function with cleanups: a context on the stack (prev, call_site, data[4], personality, lsda, three-word `__builtin_setjmp` buffer, 22 bytes), `_Unwind_SjLj_Register/Unregister`, a landing pad that dispatches on the context's `call_site` field and ends in `_Unwind_SjLj_Resume`; LSDA in `.gcc_except_table` (no 4-byte data, no ICE). The assembler is told no LEB128, so call-site format is `udata4` but the records are ULEB128 pairs (as libgcc reads them).
- Runtime written (`tools/rsxlib/eh`): `RsxFrame` now *starts with* GCC's context layout, so SEH frames and compiler frames share one chain and one unwind (`frame.c`); `lsda.c` finds the cleanup landing pad for the call a frame is making (landing pad number = record field + 1, installed as `call_site = pad - 1`, as libgcc's `_Unwind_SetIP` does); `unwind.c` has `_Unwind_SjLj_Register/Unregister/Resume`, a stub personality and `abort`. Seven object names were added to `rsxnames.def`; `rsxcc` maps `.gcc_except_table` to `$LSDA,RO,D`.
- Tests (simh, -O0 and -Os, `tests/seh/s2_cleanup.cpp`): destructors run newest first when a fault, a software raise, or a nested handler unwinds through them; a resumed fault runs none until scope exit; chain is clean afterwards.
- Rules found and now documented for users of `RSX_TRY`: an object with a destructor *declared inside the protected block of the same function* is not destroyed by a fault (the compiler's frame is older than the SEH frame); put such objects in a called function. A forced unwind runs cleanups only; it never enters a catch clause.
- Not done: `-fnon-call-exceptions` for faults at non-call instructions, a target probe (sehprb2) on The target.

### Phase S2b: C++ `throw` and `catch`
Status 2026-12-26 (done on simh, -O0 and -Os, `tests/seh/s2b_throw.cpp`, `s2b_misc.cpp`, `s2b_uncaught.cpp`):
- `tools/rsxlib/eh/cxxeh.cpp` (build with the SJLJ compiler and `-fno-rtti`): `__cxa_allocate_exception/free/throw/begin_catch/end_catch/rethrow/call_unexpected/call_terminate`, `std::terminate`, the ABI type_info vtables (class, si-class, vmi-class, pointer, fundamental, enum, array, function, pbase, pointer-to-member) and the typeinfo objects libstdc++ supplies (`_ZTIv b w c a h s t i j l m x y f d e`, `Pv PKv Pc PKc`). A pool of four 32-byte exception objects; exhaustion, an oversized object, no handler and terminate end in `rsx_fatal` (codes 7, 7, 6, 8).
- A throw is two-phase over the one chain. Phase 1 walks newest first without changing anything: a compiler frame asks `rsx_lk` (`lsda.c`) whether a catch clause at its current call takes the type, an SEH frame is asked through its filter with `RSX_X_CPP` (`info` = the object). Phase 2 (`rsx_uh`/`rsx_ux`) runs the cleanup pads of the frames before the answering one, then lands in its pad with the exception and the selector (the compiler's own dispatch picks the clause). `_Unwind_SjLj_Resume` hands the unwind state back through the exception header, so a destructor that throws and catches inside a cleanup does not lose the outer unwind.
- Type matching is by name string (objects have no COMDAT: two translation units emit `_ZTI1B` separately), exact for fundamental types, derived-to-base for single inheritance and non-virtual public bases of multiple inheritance (the pointer is adjusted; checked with a second base), pointers by identical type or to `void *`.
- A hardware fault still never enters a catch clause, `catch (...)` included (forced unwind runs cleanups only): checked. A C++ exception can be taken by an SEH frame: the filter sees `RSX_X_CPP`, the handler reads `rsx_ex()->info` and ends the exception with `rsx_ce()`.
- Rethrow, nested throw from a handler, by-value and by-reference catch, pool reuse over 20 throws: checked. Not supported (fatal or no match, never a wrong catch): virtual bases, pointer-to-base conversion and qualification changes other than to `void *`, exception specifications beyond terminating, `std::uncaught_exceptions`, throwing during unwinding (terminate).
- Gotchas found: `operator delete(void *, size_t)` is needed by virtual destructors (`size_t` is `unsigned short` here, mangled `t`); GCC builds `throw T(...)` in place, so a copy constructor does not run.
- Debug unwind (user policy, memory `project_debug_unwind`): the frame chain (`rsx_top`, the compiler context layout in `frame.h`) is what the extension reads to unwind GCC code; heuristics stay for code without it.

### Phase C1: value types and storage (host-testable, no executive)
Tests first for each: Status/Result, ScopeExit, UniqueResource, Span/Array, Optional, Delegate, RingBuffer, IntrusiveList, StaticPool/BufferPool, then fix `cxxrt.cpp` (size wrap, alignment, nothrow `new`, fatal exit that does not spin) under the test that currently fails. Host tests use the host compiler with a 16-bit-size shim for the arithmetic checks, and a cross build `-m45 -mint16` run on The target for 16-bit and ABI behaviour (one `rsxtest` model). Acceptance: all green on host and target, `-fno-exceptions -fno-rtti`, code-size table recorded.

Status 2026-12-26 (C1 done on host and simh; the The target run is pending with the C0 probes):
- Headers in `tools/rsxlib/cxx/include/rsx/`, all header-only, no standard library, `-fno-exceptions -fno-rtti`, C++17: `base.h` (`Size` = `unsigned short` on every host so the overflow checks are the PDP-11's, `fail`, move/forward, placement construct with a tag of ours, `Storage<T>`), `status.h` (domains Ok/Pending/Dsw/Iosb/Net/Lib/App; `fromDsw` accepts only IS.SUC, `fromIosb` reads the low byte), `optional.h`, `result.h` (an ok Status without a value is a failed contract), `scope_exit.h`, `unique_resource.h` (policy with `close` returning Status, a failed `reset()` keeps the handle, the destructor reports through `Policy::leaked`; `ResourceRef` is the non-owning view), `unique_ptr.h`, `span.h` (+`Array`; sub-range checks never add offset and length), `delegate.h` (two words, `method<&C::f>(obj)`, `function<&f>()`, `fromPointer`), `ring.h`, `list.h` (intrusive, a node leaves its list when destroyed, a list releases its nodes), `pool.h` (`StaticPool` with generation ids that go stale on free, `BufferPool`, `Arena`), `new.h` (`rsx::nothrow`).
- `cxxrt.cpp`: the size bug is fixed (a request over the arena, including 65535, is refused instead of rounding to a 2-byte block); plain `new` that cannot be satisfied calls `rsx::fail`, `new (rsx::nothrow)` returns 0; delete checks the pointer is inside the arena, even, and not already free; the free list is in address order and joins neighbours (a 400-byte request works after the arena was run dry in 20-byte pieces). Alignment: blocks are word aligned, the strictest alignment of any type on this target, so no wider header was needed. `fail.cpp` is the default `rsx::fail` (message, then IOT in a loop that cannot be passed): in `GCC.OLB` and `mkcross`'s runtime list.
- Tests: `tests/cxx/c1_types.cpp` (eleven sections, about 115 checks) runs on clang++ and g++ (`-Wall -Wextra -Werror`, -O0/-O2: `tests/test_cxx_c1.py`) and on the PDP-11 under simh at -O0 and -Os (`test_value_types_on_the_pdp11`); `tests/cxx/c1_alloc.cpp` runs the allocator on a 512-byte arena under simh. The first run of the allocator test failed on the old code path (and on the free list without coalescing), as the plan required.
- Code size (production compiler, -Os, objects): `cxxrt` 744 -> 1222 bytes, `fail` 202 bytes; the templates cost nothing until used.
- Findings: GCC folds a pointer comparison after `delete` (a new pointer is assumed distinct from a freed one), so tests compare addresses as numbers; the compiler calls `abort` for paths it proves unreachable at -Os, so a freestanding program defines it.
- Not done: the same checks as an `rsxtest` model on The target (needs a `puts`-reporting main and the library rebuilt there), the code-size table for the larger Stackpp link.

### Phase C2: executive resources
LunPool/Lease, EventFlagPool/Lease, AttachedDevice, TerminalModeGuard, Timer (shared conversion, 32-bit-safe ticks), QioRequest with the §5.2 state machine, with a fake-executive host layer for failure injection (rejection, fast completion, cancel races) and target probes `QIOPRB`/`RAIIPR`. Then refactor `rsx::Tty` and `rsx::Timer` onto them and Stackpp's TtyInput/Sink onto scope-bound objects, keeping behaviour: Stackpp parity run on a real terminal and RSXTERM.

Status 2026-12-27 (library, fake executive and probe done; the refactor of `rsx::Tty`/`rsx::Timer` is done under C3 below; `c2_qioprb` passes on The target (gcct, 2026-12-27); see the status of 2026-12-28 at the end of C4):
- `include/rsx/exec.h` is the executive as the classes see it (raw DSW values, no policy): `exec_rsx.cpp` implements it with the existing verified adapters (ASNLUN, QIO, WTQIO, WAITFR, WFLORS, READEF, CLREF, MARK, CANMT, GETTIM); the tests link `tests/cxx/fake_exec.cpp` instead, which can reject, finish on submit, fail or not complete a cancel, fail a synchronous request by function code, and counts waits nothing will end (instead of hanging). Missing adapters, so missing features: SETEF (a set is only readable), GLUN (a lease cannot learn the device it replaces: `restoreTo(dev, unit)` is told it), WFLORS for more than two flags (`EventSet` holds two).
- `lun.h`: `LunPool(first, count)`, `LunLease` (move-only, returns the LUN; a failed `restoreTo` reassignment keeps the LUN out of the pool), `LunRef`. `event.h`: `EventFlagPool` (refuses a range that is not task-local, 1-24, or crosses a 16-flag group), `EventFlagLease` (clears the flag on release), `EventFlagRef`, `EventSet` (refuses a flag of another group, because that wait aborts the task). `ticks.h`: `ticksFor(ms, tps)` in 32 bits, refuses what MARK cannot take (more than 32767 ticks), never 0. `marktimer.h`: `MarkTimer`.
- `qio.h`: `QioSync` (WTQIO to a Status), `QioRequest<N>` with the section 5.2 state machine (Idle, Submitting, Pending, CancelRequested, Completed; a rejected submit goes back to Idle and nothing is pending; busy and over-long submits are refused; the flag is cleared at submit and not at reap; completion is seen in the status block, so completion before `qio` returns, a cancel racing a completion, and a flag left set by the last request are all handled), `AttachedDevice`, `TerminalModeGuard` (restore newest first, stops at a failure and keeps the rest). Destroying a request still in flight cancels it and waits; if that cannot end it, `rsx::fail`: its storage cannot be given back. **Found by the fake:** a synchronous IO.KIL sets the event flag it is given, which looks like the request completing, so `QioRequest` takes a second flag for control requests.
- Tests: `tests/cxx/c2_resources.cpp` (about 100 checks) on clang++ and g++ and on the PDP-11 under simh at -O0 and -Os. Target probe `tests/gcc/c0/qioprb.cpp` (model test `c2_qioprb`, built by `tests/gcc/build.sh`; passes on The target): it records what the manuals leave open (CANMT after the mark fired, the status of a killed read, the TC.FDX round trip) as `info` lines.
- **Compiler bug found and fixed in a patch (`tools/gcc-pdp11-lshr.patch`, applied to the production compiler on 2026-12-27; target tasks built before then must be rebuilt):** a variable logical right shift by 0 lost the low bit (`x >> n` was `(x >> 1) >> (n - 1)`, a left shift by one for n = 0; `!(used & (1u << i))` was wrong for bit 0). `tools/gcc-pdp11-lshr.patch` (applied by `build-gcc-pdp11.sh` to existing trees, once) skips the shifts for a count of 0 and corrects the QImode path; `tests/cxx/c1_shift.cpp` is the regression test (xfail on the unpatched production compiler, passes with the patch in a scratch build). The pools use a bit table so they do not depend on it.
- Also found: `build.sh` did not put `lsda.c` in RSXEH.OLB since S2 (the SEH probe could not link); the bare-metal test stack moved from 070000 to 0157000 because the 8 KB `cxxrt` arena could reach it at -O0.
- Done afterwards (2026-12-27): `Tty` and `Timer` are facades over `TerminalInput` and `MarkTimer` (commits 5db468b, d0aaa1d), with the shared tick conversion. Not done: Stackpp's own `TtySink`/`TtyInput` classes (`src/stackpp/stackpp.cpp`) still wrap `rsx::Tty` by reference rather than being scope-bound objects of their own, and `xwport.cpp` (`XwCanvas`, `XwInput`) is not moved onto the leases.

### Phase C3: AST and reactor
`AstGuard`, resident trampoline for the QIO and MARK sources (MACRO-11, in the resident psect), AstRegistration, bounded AstQueue, Reactor over one EFN group, `TtyInput::wait`/`XwInput::wait` moved onto it. Target probes `ASTPRB`, `EVTPRB`. Acceptance: registers, DSW, PS/PC and wait mask preserved (checked by the probe), no lost wake, overflow rescan. **Stop here for review.**

Status 2026-12-27 (library, fake executive, emulated-executive test and probe done; the target run of `astprb1` is done (`c3_astprb1` passes on The target); **the move of `TtyInput::wait`/`XwInput::wait` onto the reactor is not**):
- Resident part `tools/rsxlib/ast` (RSXAST.OLB, link in the root segment): `rsxast.mac` has the directive wrappers `RSX.DS/EN` (DSAR/ENAR, DSW in R0), `RSX.QA` (QIO with an AST address and six parameters), `RSX.MA` (MRKT with an AST), `RSX.WL` (WTLO with a hand-built DPB, because `WTLO$S` wants a literal group), `RSX.RA` (RDAF), `RSX.SF` (SETF), and the two AST entries `RSX.AQ`/`RSX.AM`. An entry saves R1 and R0 (the executive saves no general registers), pushes the source word (IOSB address for QIO, EFN for MARK) and the kind, calls `rsx_ai`, drops its arguments and the source word and leaves through `ASTX$S`. `ast.cpp` is the registry: `RSX_AST_SLOTS` slots (default 8) keyed by (kind, IOSB address or EFN); `rsx_ai` sets `rsx_ia` while the routine runs; an AST for an unknown key is counted (`rsx_ao`), not fatal. `rsx_ia` lives in `eh/rsxia.c` (RSXEH.OLB) so SEH and the AST layer share it.
- `rsx/ast.h`: `AstGuard` (disables only if recognition was enabled, so nested guards, a guard inside an AST and a task that already disabled all leave the state alone), `AstRegistration` (statuses Lib 40 armed, 41 table full, 42 key in use; disarm only removes the binding, the source must be finished first), `AstQueue<T,N>` (producer is the AST routine; overflow sets a sticky flag the consumer takes with `takeOverflow()` and answers by rescanning the authoritative per-operation status blocks; an optional wake flag is set with SETEF).
- `rsx/reactor.h`: `Reactor<N<=16>` over the flags of one 16-flag group (Lib 50 other group, 51 bad or duplicate, 52 full, 53 no sources). `runOnce` snapshots with RDAF, waits with WTLO, serves set flags in rotation (fairness) and **clears the flag before the callback**, so a completion arriving during the callback is seen on the next pass. WFLORS through the SYSLIB adapter handles only two flags; WTLO is why the reactor needs its own wrapper.
- Tests: `tests/cxx/c3_ast.cpp` (about 30 checks on the fake executive, which models AST delivery: deferred while disabled or inside an AST, FIFO, drained at enable; host clang++/g++ and simh) and `tests/cxx/c3_tramp.cpp` (the real `rsxast.mac` and `ast.cpp` on the PDP-11 under `tests/ast/astemu.mac`, a small EMT emulator: DPB words of every wrapper, DSAR/ENAR, trampoline calls the registered routine with the right context and key, `rsx_ia` is 1 inside and 0 after, `$DSW` and R0-R5/SP are intact on return, an unknown key is counted, a disarmed key is silent). Limits of the emulator: the values of DSAR on an already-disabled task (-8 is assumed) and the real ASTX frame are verified only on the target.
- Target probe `tests/gcc/c0/astprb1.cpp` (model test `c3_astprb1`, built by `tests/gcc/build.sh`): real DSAR/ENAR codes, RDAF bit order, MARK and QIO ASTs through the registry, reactor wake-up. Passes on The target (gcct, 2026-12-27: `ASTPRB1 done bad=0`).
- Not done: exceptions inside an AST routine (forbidden by rule). Since this note: `TtyInput::wait` and `XwInput::wait` are on the reactor and run on The target, and the AST cost is measured (below).

Status 2026-12-27, after C3: `TerminalInput` (`rsx/terminal_input.h`) puts the Stackpp input (attached TI:, one outstanding read, MARK timer, reactor over the key and tick flags, full duplex while open, write, characteristics) on the C2 and C3 classes, with host and simh tests against the fake executive (`tests/cxx/c3_input.cpp`). `rsx::Tty` is now a facade over it with the same interface (LUN 4, flags 1-3), so Stackpp is unchanged. GCC.OLB carries `exec_rsx`, `rsxast`, `ast` and `rsxia` (`mkcross` and `tests/gcc/build.sh`); a task that uses `Tty` grows by about 4.6 KB. Also: the standard spellings (`has_value`, `value_or`, `error`, `scope_exit`) next to the project's own. On The target the `gcct.stackpp_*` tests (STACKPP on a VT100 terminal over the telnet session, a key sent, the refusal paths) pass with the new `Tty` (gcct 38/38 and, after the SJLJ switch, 48/48). Not checked: STACKPP on a physical terminal or in RSXTERM, and STACKX in a real X11 window through the new `Timer` (the X11 test `test/stackx/stackx_x11.py` (rsx11m-powertoys) is separate and was not rerun against it).

### Phase C4: TC: network (first slice)
Status 2026-12-27 (host and simh tests done; **target probes `netprb1`, `udpprb1`, `srvprb1` pass on The target; the C4 follow-ups are done (below)**):
- Not sockets: the BQTCP driver has no Berkeley model (an endpoint context lives on a LUN until IO.CLN, a server endpoint is read to learn who is asking, a request is adopted onto a LUN of its own), so `rsx/net.h` follows the driver and the library's own conventions (Status results, owned resources, QioRequest completion) rather than socket names or behaviour.
- `net::Endpoint` (6 bytes: address octets, then the port word low byte first, as the driver wants it), `net::TcpEndpoint` (move-only, closes with IO.CLN in the destructor; create, adopt, connect, listen, nextRequest, accept, reject, read with a FIN flag, write with push, remote, options, flush), `net::TcpServerEndpoint` (create + listen, adopt + accept onto the caller's endpoint, a failed accept closes the half-made endpoint). Asynchronous I/O is an ordinary `QioRequest` on `endpoint.lun()` with `net::fn::RLB`, so it composes with the Reactor.
- Function codes, option bits, IOSB meanings and the target measurements (endpoint layout, SCR + ACC adoption, IO.KIL not ending a pending read where IO.CAN and IO.CLN do, IE.EOF on a remote close) are in the facts section of this document (it was `cpp-rsx11m-facts.md` before the documents were consolidated). `QioRequest::cancel` uses IO.KIL, so a TC: request is a `net::TcpRequest` (cancel function IO.CAN, `QioRequest`'s new fourth constructor argument) and a plain `QioRequest` on a TC: LUN would never be cancelled.
- Probe `tests/gcc/c0/netprb1.cpp` (model test `c4_netprb1`): build with `NETPRB_ADDR=a.b.c.d sh tests/gcc/build.sh DIR` (the address the target reaches itself at; kept out of the repository).
- Tests: `tests/cxx/c4_net.cpp` on the fake executive's TC: model (records every call with P1..P4, scripted read data and status, IO.CLN count); host clang++/g++ and simh.
- Found on the way: a production-compiler bug at -O0 (a long loaded through R0 into R0:R1 loses the address, facts section 6b); `rsxcc` now gives GCC clone symbols (`f.constprop.0`) the hashed name of their base so two clones no longer collide after macro11 truncates them.

### Status 2026-12-28 (checked against the repositories; The target gcct 52/52 and `stackx_x11.py` 9/9 on 2026-12-28, built with the compiler that has the empty-string and ext-dce patches)
| Phase | State |
|---|---|
| C0, C1 | done; host, simh and The target (gcct) |
| C2 (resources, `QioRequest`, guards) | done; `c2_qioprb` passes on The target |
| C3 (AST guard, trampolines, queue, reactor) | done; `c3_astprb1` passes on The target. `TtyInput::wait` already runs on the reactor (through `Tty` and `TerminalInput`); `XwInput::wait` moved onto a `Reactor<2>` on 2026-12-28 (Stackpp; `stackx_x11.py` passes 9/9 on The target with XQuartz, 2026-12-28). AST cost measured on The target (2026-12-28, `c3_astlat1`, 30000 cycles of a QIO to NL: per figure, GTIM$ ticks): plain QIO and flag 31 us per cycle; with a completion AST through the registry that sets a flag 163 us, so one AST delivery costs about 130 us; with a Reactor on the flag 126 us (no measurable cost for the reactor over a flag wait); an `AstGuard` pair (DSAR$ and ENAR$) 18 us. |
| `Tty`, `Timer` on the leases | done (facades); gcct `stackpp_*` pass on The target. Stackpp and Stackx hold the display and the terminal probe in `UniquePtr` and let the `Tty` detach in its destructor (2026-12-28, Stackpp; `stackpp_*`, `stackx_no_display` and `stackx_x11.py` pass on The target); `XwCanvas` closes in its destructor and `XwInput` is on a reactor. `TtySink`/`TtyInput` stay thin adapters over `Tty`. STACKPP runs in an RSXTERM window (`test/stackpp/stackpp_rsxterm.py` in the rsx11m-powertoys tests, 8/8 on The target with XQuartz, 2026-12-28). **Open:** no run on a physical terminal (none available to the test rig) |
| C4 (TC:, UD:, `TcpServer<N>`) | done; `netprb1`, `udpprb1`, `srvprb1` pass on The target. `net::UdpRequest<N>` (asynchronous datagram receive with the source in the request, and send; 2026-12-28, host and simh tests, `c4_udpprb2` passes on The target). `net::Resolver` (2026-12-28: `rsxres.mac` adapter over IPLIB `H2IPP`/`IP2H`, `exec::resolveHost/resolveAddress`; host and simh tests, links with IPLIB behind GCC.OLB; probe `c4_resprb1` passes on The target (2026-12-28: localhost lookup, reverse, name:port, unknown name)). `net::DataNotice` (IO.RAS data-ready AST for sockets and datagram endpoints; frame measured, `c4_rasprb1` and `c4_rasprb2` pass on The target for TC: and UD:, 2026-12-28). Found on the way: GCC emitted an empty string literal as a bare `.asciz`, which assembles to no byte; fixed in the compiler (`gcc-pdp11-asciz.patch`, 2026-12-28) with an `rsxcc.py` rewrite as a safety net; no deployed object contained such a literal |
| C5 (Stackpp VT, ReGIS, X11 profiles) | not started |
| Exceptions: S0-S2b, E-phases | SJLJ is the production compiler; `throw`/`catch`, throwing `new`, overlay targets (`c4_ovx`) pass on The target (gcct 48/48). **E1 done (2026-12-29, simh, `tests/seh/s2b_lib.cpp`, O0 and Os):** `scope_exit`, `UniquePtr` and `Optional` released by a throw, destruction order, partial construction, base/catch-all/wrong-type matching, rethrow, deep unwinding, 20 throw rounds leave the frame chain empty (the OOM and uncaught paths are `s2b_new` and `s2b_uncaught`). **E2 first slice done (2026-12-29, `rsx/throwing.h`, `tests/cxx/e2_throwing.cpp`, simh O0 and Os):** `rsx::Error{Status, what}`, `eh::check/raise/value/submit/finish` over the unchanged status API; a refused submit leaves nothing in flight, a throw across a pending `QioRequest` cancels it and returns the LUN and flags, a pending `MarkTimer` is cancelled, status mode works beside it. **E3 done (2026-12-29, `rsx/sst_throw.h`, `eh::trapped()`: a fault reaching the frame chain unwinds to the call and is thrown as `rsx::Fault`; destructors in between run, C++ exceptions pass the frame, nesting and 40 rounds clean; simh `s2b_sst.cpp` O0/Os and The target `sstprb1`, model test `e3_sstprb1`, through the real SVTK$ table).** Rules found: the protected code has to run in a function of its own (the callable is called through a non-inlined `run`), as for `RSX_TRY`; `main` may hold a frame, so tests compare the chain top with its value at entry. **E4 done (2026-12-29; The target `e4_xtu_flat` and `e4_xtu_id`, 21 checks each, gcct 56/56 after the changes):** exceptions across translation units and an object library (`tests/gcc/e4`: classes and their type_info in `E4LIB.OLB`, a type of main thrown through library frames with guards, a `catch (...)` that rethrows, catches in both directions, two bases, 50 rounds, the frame chain empty afterwards), in a flat task and with split I/D (`/ID`), the metadata above 16 KB (a 24 KB table ahead of it; the flat task has the vtable at 0x9554, above 32 KB). Overlays were done earlier (`c4_ovx`). Three things were found and fixed: (1) the compiler for this target has no weak or COMDAT support, and GCC 16 still gave the vtable of a class without a key function (every virtual function inline) external linkage in every unit that needs it (`import_export_decl`, the "ordinary definition" branch for targets without weak symbols), so several units defined one global symbol ("MULTIPLY DEFINES SYMBOL" in the task builder, "duplicate object library entry point" in `lbr.py`): `tools/gcc-pdp11-vtable.patch` makes those copies internal, as the inline functions and type_info already are (`tests/test_gcc_backend.py`). Checked on The target: the native MACRO V05.05 accepts `.WEAK`, but the native TKB (H49) still reports "multiply defines symbol" for the second of two weak definitions that follow a reference (the TKB manual, appendix A: a weak definition is ignored unless a reference came before it), so weak definitions would not have made the objects link on the target; link11 and `lbr.py` were left as the native tools behave. (2) the type_info of a unit that does not own the type is a local copy whose name starts with `*` ("compare the addresses"), so the runtime's name comparison failed between the library's `7Derived` and main's `*7Derived`: `same()` now ignores a leading `*` (two types of one name in anonymous namespaces of different units would match, noted); (3) a pointer catch only matched the identical pointer type: a `Derived *` is now caught as `Base *` (the thrown pointer is adjusted in the exception object) and const may be added. Size, whole STACKPP task (the split I/D image with all three backends), compiled and linked with and without exceptions (the runtime `cxxeh/unwind/frame/lsda` and `rsxeh.olb` added, the library compiled both ways): 45,568 bytes without, 50,176 with (+4,608, +10%); the objects of the RSXTL sources grow 18% in total (the terminal class 14%, the display backends 12 to 28%, files with no cleanups 0%). The growth is the runtime, about 2,950 bytes (`CXXEH` 1,822, `LSDA` 558, `FRAME` 352, `UNWIND` 74, `RSXFAT` 62, `RSXJMP` 52, `SEHX` 36), and about 1,650 bytes of frames and tables in the application and the library classes; compiling only the application with exceptions and keeping the library in its status-code mode saves 512 bytes more. The first measurement was 51,200: the SST dispatcher (`SEH`, `RSXSST`, 900 bytes) was linked into every task that throws, because `rsx_hs` lived in it and `rsx_fatal` shared a module with `rsx_si`; `sehx.c` and `rsxfatal.mac` now stand apart, so a task that does not use `eh::trapped` does not link the SST machinery. Time, per second of the clock (not a fixed hardware, so the ratios matter): a plain call 1.06 M, a call through a frame with a guard and a try that does not fire 0.31 M (about 3.4 times a call), a throw caught one frame up 45 k (about 23 times), a throw through two frames with a rethrow 13.6 k (about 78 times); split I/D showed the same order. Non-call traps (S4) stay a separate optional gate, as planned. **E2 complete on the host (2026-12-29):** `RSX_CHECK(expr)`/`RSX_VALUE(expr)` throw with the text of the expression as `what`; `eh::check(bool)` for the bool interfaces; `eh::wait(TerminalInput&)`; tests `e2_throwing_io.cpp` (simh O0/Os): a throw with a read pending on a TC: endpoint cancels with IO.CAN (not KIL) and closes it afterwards, a throw with the terminal open and a read pending cancels and detaches it, double open and a not-yet-created endpoint throw their Lib statuses. `Result<Connection*>` and `Reactor::runOnce` go through `eh::value`. **Open:** a The target probe of the same unwinding (e2prb1), E4, exceptions inside an AST routine stay forbidden |
| Replace STACKPP/STACKX by a version built on the library | done 2026-12-29 for the structure: one split I/D task `STACKPP` (no overlays, no STACKX) with the three backends chosen at run time through a `Session` (`termsession.cpp`, `x11session.cpp`); X11RES is a dependency of every run (user decision). gcct `stackpp_*` and `stackpp_x11_no_display` pass on The target. Remaining: moving more of the game onto RSXTL (`Reactor`-driven loop) |
| After the RAII work: rebuild everything with the SJLJ compiler and retest | the production compiler was already switched on 2026-12-27 and the Stackpp C targets rebuilt; what remains is the rebuild after C5 and after the Stackpp replacement, and a redeploy of anything deployed on the target with a compiler older than the lshr and movsi patches |

### Later phases (re-planned after C3)
C4 network on TC:/UD: (probes against the local loopback and The target's real stack), C5 Stackpp VT/ReGIS/X11 profiles; E0 compiler EH spike (scratch clone, see §8.1; can start any time since it does not touch the library); E1-E4 as in §11.

### Risks
- The BQTCP and AST behaviours are documented but never exercised here: C0 turns them into facts before any class depends on them.
- EH may not be achievable on this backend within reason; the base library is designed to ship without it (§11 last paragraph).
- Each target probe uses The target exclusively; test batches are grouped so The target is blocked for minutes, not hours.

Plan approved 2026-12-26 with the decisions above. Order: C0, S0, S1, S2, C1, C2, C3, then review. C0 is in progress.

## 15. SEH: structured exception handling for RSX (new, from the 2026-12-26 decisions)

### 15.1 Why a frame chain (D1)
The task has 64 KB of I-space and 64 KB of D-space, a 16-bit stack, and overlays. A table-driven unwinder (DWARF) needs a CFI interpreter, LEB128 and pointer-encoding decoders and 4-byte table fields: roughly 8-10 KB of resident code plus tables in D-space, and every table must be reachable while its overlay is out. A frame chain costs a few words per protected frame on the stack and a small resident dispatcher, needs no tables to find a handler, and it is exactly what the classic x86 SEH is (a linked list of handler records on the stack). It also matches how RSX delivers faults: an SST routine runs as ordinary task code, so the dispatcher can walk the chain right there. The price is a cost on the normal path of each protected frame and no zero-cost try; for a system-programming library that is the right trade.

### 15.2 Model
- `RsxFrame` on the stack: previous frame pointer, handler/filter entry, saved R2-R5, SP, PC (the setjmp state). The head of the chain is task-private data.
- `rsx::Exception` record built by the SST entry: code (the SST kind, or a software code), PC, PS, SP at the fault, operand (TRAP/EMT) or SR0-SR2 (memory protection), DSW, flags (in-AST, from-SST or raised in software).
- Filter result: continue search, execute handler, continue execution (return from the SST with RTI after the filter or handler fixed the cause). `finally` blocks run in unwind order when a handler is chosen, before control reaches it.
- Language surface: C macros `RSX_TRY/RSX_EXCEPT(filter)/RSX_FINALLY`; in C++ the same frames plus compiler cleanups (S2) so that a destructor is a `finally`. That is the connection to RAII: scope guards written as `finally` today, destructors tomorrow, same chain.
- GCC has no `__try/__except` for this target, so the surface is macros over `rsx_setjmp`. A native `__try` would be a compiler project and is not planned.

### 15.3 Hard rules (from the manual)
- An SST routine is ordinary task code and can itself be interrupted by an AST or another SST: the dispatcher is reentrant, its record is per exception, and it never waits for an AST while recognition is disabled.
- A fault **inside an AST routine** cannot be unwound out of the AST (the AST must exit through `ASTX$`); it is fatal with a diagnostic. The in-AST marker is set and cleared by the AST trampoline.
- Missing SST table entry aborts the task; the debugger's vector (`SVDB$`) is consulted first and BPT/trace stay the debugger's. Unrecognized sources are left to the default (abort) path.
- Hardware faults leave state unknown: a handler can restore invariants it owns but a memory-protection or odd-address fault in the middle of a data-structure update is not repaired by unwinding.
- Stack overflow gives an SST with an unusable stack: the dispatcher reserves a small emergency stack for the record; if even that is gone the task aborts.

### 15.4 Supervisor-mode safety (question on D3)
A supervisor-mode library (RESSUP/SUPLIB, as X11RES) maps only supervisor I-space; it cannot touch task code (a callback is a memory-protect violation), cannot own writable data or data psects, and must be reentrant and stateless (`x11-environment.md` 2.3). Therefore:
- The **templates, status types and resource wrappers** are header-only and compile into the task: nothing to share.
- The **exception runtime, SST dispatcher, frame chain, allocator and pools** need task data and call task code (filters, finally blocks, destructors): they **cannot** be supervisor code.
- A library that is itself supervisor-mode (X11RES) must not raise through the chain from supervisor mode: it returns status, and the task driver throws. Task code that *uses* a supervisor library keeps working; Stackpp already links both.
- Pure helpers with no data (for example a table-free decoder) could move to a supervisor library later; no such helper exists yet.

The review (§0) ran one compiler probe and read sources and manuals; no source change and no target test was made. Actual BQTCP lifecycle and AST source-specific frame layouts, GCC 16.2 PDP-11 SJLJ codegen, linker metadata and SST integration must be verified by implementation agent. User intent: RAII/templates first-class across BQTCP and RSX executive/AST facilities, optional C++ exceptions with meaningful SST integration, unified Stackpp application architecture with separate client I/O resources and X11RES transport independence. Preserve existing workflows and licenses; no harvested proprietary DEC code in public repos.

### Allocator moved to BQTLIB (2026-12-27)
The static arena of `cxxrt.cpp` is removed; `operator new`/`delete` are BQTLIB `ALLOC`/`FREE` (lazy `MEMINI`) through `dm/rsxbq.mac`, with `VMDM.OLB` (INIDM, EXTSK) linked after BQTLIB. `tests/cxx/c1_alloc.cpp` now checks the wrapper against `tests/cxx/fake_bqt.cpp`; `dmprb2`/`dmprb2i` and the whole gcct model (41/41) pass on The target. The earlier text on the arena (size bug, coalescing) describes history. See facts section 8.

### Heap backends (2026-12-27)
The allocator is split: `cxxrt.cpp` keeps the behaviour of `new`/`delete` and calls `rsx_ha`/`rsx_hf` (`rsx/heap.h`), implemented by one of `heapbqt.cpp` (default, in `GCC.OLB`), `heapdecc.cpp`, `heapstat.cpp` or the placeholder `heapvmm.cpp`, selected per target with `gcc.heap`, or named at the call with `new (rsx::bqt) T`. Plain new's failure is `rsx::out_of_memory()`: `newfail.cpp` (rsx::fail) or, in an exception build, `newthrow.cpp` (throws `rsx::BadAlloc`; tests `s2b_new`, The target `c4_newprb`). See `doc/RSXTL-user-guide.md`.

### SJLJ is the production compiler (2026-12-27)
The GCC tree (the one `make-world.sh` builds into `gcc/<system>`) was rebuilt with `--enable-sjlj-exceptions` (`tools/build-gcc-pdp11.sh` now does that by default; `GCC_SJLJ=0` for the old model; the previous build was deleted on request). Checks with it: the local suite 667/667 (the exception tests now run on the production compiler, `RSXCC_GCC_SJLJ` is only an override), and on The target the whole gcct model 48/48, including the objects rebuilt through `rsxcc` (Stackpp, Stackx, probes, `c4_newprb` with throwing `new`). The only project with C targets is Stackpp (`stack`, `cprobe`, `ttprb`): rebuilt, all of them also tested in gcct. Tasks deployed on the target that were built with an older compiler still carry the old `lshr`/`movsi` code until redeployed.
Wired into mkcross the same day: `"gcc": {"exceptions": true}` per C++ target (compile flags, `NEWTHROW/CXXEH/UNWIND/XFRAME/XLSDA.OBJ`, `RSXEH.OLB`). Checked end to end: a target built by `mkcross` + `make` from `newprb.cpp` (no hand-written link line) ran on The target, `NEWPRB done bad=0`. Also fixed: the C++ heap's `VMDM.OLB` rule did not look in the flat library directory (`--lib-dir`), so a root-style build could not resolve `VMLIB.OLB`. The target-side STACK/CPROBE/TTPRB in `[POWTOY]` were built natively by MKE (21-22 Dec), not by this compiler, so nothing there needed redeploying.
Overlays (same day): `"gcc": {"exceptions": true}` works for overlay targets; the ODL names `NEWTHROW`, `CXXEH`, `UNWIND`, `XFRAME`, `XLSDA` in the root and `RSXEH/LB` in the library factor (`tests/gcc/ovl/ovx.odl`). Rule (user, 2026-12-27): unwinding, like `longjmp`, can only follow the branch of the overlay tree from the live frame to the root; it can never cross to a sibling branch, and a context saved from a frame that has returned must not be used after a sibling segment has loaded. Verified on The target with a throw out of one segment caught in the root, after which another segment loads and runs (`c4_ovx`).

C4 follow-ups, done 2026-12-27: (1) `QioRequest(lun, efn, ctl, cancelFn = io::KIL)` and `net::TcpRequest<N>` (cancel with IO.CAN; read/receive/write helpers); the fake executive now models TC: faithfully (IO.KIL accepted and ignored, IO.CAN ends the request). (2) `net::UdpEndpoint` on UD: (create, connect, send, receive with source/timeout/poll, truncation and broadcast bits), codes IO.XMT 014400 / IO.RCV 015000 taken from RSXMAC and verified on the target (`udpprb1`, model test `c4_udpprb1`). (3) `net::TcpServer<N>` with `net::Connection`: bounded session pool, IO.REJ when full, counters (`srvprb1`, `c4_srvprb1`). (4) The 127.0.0.1 retry: TCP and UDP loopback both work now. Host (clang++/g++) and simh tests in `tests/cxx/c4_net.cpp`. Not done: asynchronous accept on a reactor, IO.RAS for sockets, UDP receive with source address as a request.

## Appendix A. Facts about the executive and the network transport

Phase C0 of `rsxtl-design.md` (§14). Every row says where it comes from: **M** manual (OCR), **S** source in a checkout, **P** target probe (observed on The target). Rows marked *pending* wait for a probe run; nothing here is a guess presented as a fact.

### 1. Baseline (2026-12-26)

| Item | Value |
|---|---|
| This repository | `2ddfd08` on main, plus the uncommitted C0 files (this doc, `tests/gcc/c0/`, `build.sh`, model) |
| GCC | 16.2.0 `pdp11-aout`, production tree with `gcc-pdp11-{labels,mulsi,cmpsi,frameptr,dwarf}.patch`, rebuilt 2026-12-26 |
| System libraries | the harvest `tools/systemlibs.py` finds (`build.sh` uses it, or `RSX_SYSTEM`) |
| Host tests | `pytest tests`: 582 passed, 2 skipped |
| `tests/gcc/build.sh` | builds every task (hello, cprobe, ttio, stack, fileio, eofq, cxx1/cxx2/cprobepp, ovl1, long1, stackpp) with the dwarf-patched compiler; GCC.OLB 72 modules, 24 924 bytes |
| Target runs | 2026-12-27 on The target (RSX-11M-PLUS V4.6): the `gcct` model, 38 of 38 passed, built with the lshr-fixed compiler (see §6a) |

### 2. Event flags and LUNs: who uses what

Event flags (M, Executive Reference, event flags): 1-32 task local, **25-32 reserved for the system**; 33-64 common to all tasks, **57-64 reserved**; 65-96 group global. `WTLO$`/`WFLORS` waits on one group of 16 (group 0 = 1-16, 1 = 17-32, 2 = 33-48 ...); a mask or list spanning groups aborts the task.

| User | LUN | EFN | Source |
|---|---|---|---|
| GCC `stdio.c` | 1 (TI:) | WTQIO | S doc/gcc-rsx11m.md |
| `rsx::Tty` | 4 (reserved by whom: **unknown**; the comment cites `prlun.mac`, which does not exist) | 1 input, 2 timer, 3 write | S tools/rsxlib/cxx/tty.cpp |
| `rsx::Timer` | none | 2 | S timer.h |
| Stackpp X11 | x11c shim | `XC_DATA_EFN` = 10, Timer 2 | S Stackpp x11c.h, xwport.cpp |
| BQTCP resolver (IPLIB `RESLIB`) | `RESLUN`, default `.USLU2` (a LUN the task builder guarantees unused; reassigned to `TC:`) | `RESEFN`, default 1 | M tcpipdoc 13.2.3, 13.2.4 |
| `.MSG` macro | `TILUN` default 5 (assigned to TI:) | `TIEFN` default 5 | M tcpipdoc |
| ODT (linked in) | `$0D` = 7 (TI:), `$1D` = 8 (CL:) by task-builder default; `UNITS=` changes them | `$2D` = 034 octal (28), the QIO flag, a system-reserved number | M ODT.txt 6.1.4 |
| sshd | `TCPLUN` = 7, further LUNs per connection | HRC 1, TCP 2, CEP 3, push 4, RN 5; shw: watchdog 2, RN 6 | S ssh/sshd/sshd.mac, shw.mac |

Consequences for the design:
- A library **must not** pick numbers: `LunPool` and `EventFlagPool` take ranges from the build (decision D2: fixed). Suggested default partition, to be confirmed by the C0 inventory of built maps: LUNs 1-6 C runtime/application (TI: on 1, `.MSG` on 5), 7-8 left to ODT, library LUNs from 9 up; EFNs 1-16 group 0 for the reactor's sources (resolver at 1 stays), 17-24 for libraries that wait alone, 25-32 never. The reactor's sources must all come from one group.
- sshd's TCPLUN 7 collides with ODT's `$0D` in an ODT-linked build: that is why `units` is 8 there; record it as an instance of the rule.
- `Tty` and `Timer` both own EFN 2 today: one of them must move when both are in one task.

### 3. AST frames (M, Executive Reference 2.3.3-2.3.4; stack at entry, offsets octal)

| Source | SP+0 | +2 | +4 | +6 | +10 |
|---|---|---|---|---|---|
| I/O completion (QIO with AST) | IOSB address (0 if none) | DSW | PC | PS | event-flag mask word |
| MARK TIME | event flag number (0 if none) | DSW | PC | PS | mask word |
| Exit AST (offspring) | exit status block | DSW | PC | PS | mask word |
| Command arrival (CLI) | command buffer | DSW | PC | PS | mask word |
| Receive data / receive by reference, power recovery | DSW | PC | PS | mask word | |
| Floating-point exception | exception address | exception code | DSW | PC | PS, mask word at +12 |
| BQTCP `IO.RAS` (M tcpipdoc 12.3.4.18) | the *user parameter* given in P2 | DSW | PC | PS | flag mask word |

Rules (M): general registers and SP are not saved; the AST routine removes the first (source specific) word(s), down to but not including the DSW, then issues `ASTX$S`; an AST cannot interrupt an AST (queued FIFO), an SST can interrupt an AST; ASTs are queued while recognition is disabled; the saved wait mask must not be modified. The **QIO AST row and the MARK row are re-confirmed by probe `astprb0`** (pending): see §6.

Patterns already proven in `ssh/sshd/srvio.mac` (S) that the C++ trampoline should reuse rather than reinvent:
- `SAVAST`: one shared entry that saves R2-R5 and calls back into the handler body as a co-routine with R1 = the AST parameter; the body returns normally and `SAVAST` restores registers and issues `ASTX$S`. No handler issues `ASTX$` itself.
- Disable/restore: `DSAR$S`, then `PUSH $DSW`; on exit `TST (SP)+ / BMI` skips `ENAR$S` when ASTs were already disabled (the AstGuard rule of §6.1 of the design).
- Fairness: a write-completion AST does not continue the output chain; it sets a flag and unstops the main loop (`TELSET`), because long AST work starves everything else.
- Quiescence: completion state lives in a flag (`KS.CWT`) set at submit and cleared by the AST; the closer waits on the IOSB itself if the AST has not run, since a waiter inside an AST cannot be interrupted by that AST.
- "An AST cannot enter an overlay": handlers, their data and the dispatcher are resident.

### 4. SST (M, 2.3.1-2.3.2)

| Word | Offset | Symbol | Vector | Cause |
|---|---|---|---|---|
| 0 | 0 | S.COAD | 4 | odd/nonexistent memory (illegal instruction on some processors) |
| 1 | 2 | S.CSGF | 250 | memory protection |
| 2 | 4 | S.CBPT | 14 | T-bit / BPT |
| 3 | 6 | S.CIOT | 20 | IOT |
| 4 | 10 | S.CILI | 10 | reserved instruction |
| 5 | 12 | S.CEMT | 30 | EMT other than the directive EMT |
| 6 | 14 | S.CTRP | 34 | TRAP |
| 7 | 16 | S.CFLT | 244 | FIS exception, PDP-11/40 only |

Entry stacks: TRAP/EMT: SP+0 operand low byte x 2 (not sign extended), +2 PC, +4 PS. Memory protection: +0 SR1, +2 SR2, +4 SR0, +6 PC, +10 PS. Other SSTs: PC, PS. Not saved: R0-R5, SP. Exit with RTI or RTT, or discard PS/PC and continue anywhere. A zero entry aborts the task; the debugger's vector (SVDB$) is consulted first. The TRAP row is re-confirmed by probe `astprb0` (pending).

### 5. TC: and UD: (BQTCP/IP) QIO interface (M, tcpipdoc 12.2-12.3)

Common: `IOSB+2` returns a count or the port; the status in IOSB word 0 low byte follows RSX rules, with 401(8) meaning remote close or push/fin on binary reads. TCP:

| Function | Parameters | Notes |
|---|---|---|
| IO.CEP | P1 port (0 = random), P2 optional remote endpoint buffer (6 bytes) | IOSB+2 = port; gives the LUN a context that persists until IO.CLN (task rundown closes it) |
| IO.SCR | P1 port (optional) | adopt a queued request: for a spawned worker/offspring |
| IO.CON | P1 endpoint (6 bytes), P2 user flags, P3 timeout, P4 keepalive | |
| IO.LSN | P1 endpoint (optional), P2 queue limit (0 = 2) | server endpoint |
| IO.ACC | P1 endpoint (optional), P2 flags, P3 timeout, P4 keepalive | may accept on another LUN |
| IO.REJ | | rejects the first queued connection |
| IO.RLB / IO.RPB / IO.RCV | P1 buffer, P2 size, P3 unblock AST (0), P4 timeout (0 = default) | binary mode reads until P2 bytes or close (IOSB 401); RCV returns early on PUSH/FIN |
| IO.WLB / IO.WAL / IO.XMT | P1 buffer, P2 size, P3 VFC (bit 15 push, 14+15 urgent) | WLB appends CR LF for a space VFC; WAL unformatted |
| IO.GCO | P1 buffer (E.SIZ bytes), P2 entry (0 = own) | connection info |
| IO.CLN | | close |
| IO.RAS | P1 AST address, P2 user parameter | AST when data is available; the user parameter is pushed and must be removed by the routine |
| IO.CAN, IO.FLS, IO.IFL | | cancel, flush output, drop input |
| IO.OPS / IO.OPG | P1 options (P2 keepalive; 0 = unchanged, -1 default) | modes: raw, text, CR pad, NVT, auto newline, no buffering, latency, keepalive, partial receive, push, no-block |
| IO.ADD / IO.REM / IO.RNT | listener management, run network task | privileged |
| IO.TIM (UDP) | P1 timeout seconds | |

Resolver (`IPLIB`, M 13.2.2): `H2IP`, `H2IPP`, `IP2H`, register interface (R0 string descriptor/pointer, R1 address), carry set on error; uses `RESLUN`/`RESEFN` words (defaults above). A privileged `IO.RSD`/`IO.WSD` pair exists for physical-memory buffers: not for application use.
**Function codes** (octal, from the link maps of the BQTCP clients; the driver's own, not derivable from the manual prose): IO.CEP 017425, IO.SCR 017410, IO.CON 015400, IO.LSN 017441, IO.ACC 017447, IO.REJ 017443, IO.GCO 017431, IO.CLN 003400, IO.RAS 017437, IO.CAN 017435, IO.FLS 017433, IO.IFL 017440, IO.OPS 017451, IO.OPG 017453, IO.TIM 017455; the standard IO.RLB 001000 and IO.WAL 000410 are used for data. UD: transmit and receive are **IO.XMT 014400 and IO.RCV 015000** (the codes RSXMAC gives them, 031 and 032 in the high byte, as IO.CON 015400 is 033; verified on The target, `udpprb1`). Not yet found in any map: IO.RPB, IO.WSD (TC: data uses RLB/WAL).

**User option bits** (IO.CON/ACC P2, IO.OPS P1; manual 12.3.1): TXT 1, CR 2, NVT 4, ANS 8, BUF 16, HTR 32, NDY 64, KAF 128, RXP 256 (partial receive: a short read is IS.SUC with the high byte set to 1), TXP 512, NBL 1024 (a full send buffer is IE.DNR, IOSB+2 = bytes written), POR 2048, RBL 4096 (no data: IS.BLK, IOSB+2 = bytes), ACK 8192. IO.OPS returns the old options in IOSB+2; IO.OPG the current ones; P2 of IO.OPS 0 = keepalive unchanged, -1 = default.

**IOSB.** Word 0 low byte is the RSX status; for TC: reads the high byte is 1 when the remote closed or pushed (IOSB 401(8)), so a successful read can carry a FIN: `rsx::net::Received::fin`. IOSB+2 is the byte count, or the port for IO.CEP/CON/ACC/LSN, or the options for IO.OPS/OPG. UDP receive status high byte: bit 0 broadcast, bit 1 broadcast to which no response must go. **Measured (netprb1, 2026-12-27):** a task can connect to its own address (a listener, an asynchronous IO.CON from a second LUN, a read of the listener returning the requester's endpoint, IO.SCR + IO.ACC on a third LUN accepting it); data flows both ways; IO.OPG returns 0 for a fresh endpoint; IO.GCO into a 64-byte buffer returns local address, local port, remote address, remote port (4+2+4+2 bytes, then more); **IO.KIL does not end a read pending on TC:** (it is accepted and nothing happens), **IO.CAN does** (IE.ABO), and so does IO.CLN. A read on an endpoint that is not connected ends at once with IE.EOF.

**Binary and text modes (netprb1, with the option sets ssh and sshd use):** ssh connects with RXP|TXP|KAF|ACK (binary); sshd accepts with TXT|CR|TXP|NVT|KAF|BUF (text, NVT, for the identification lines) and both then switch with IO.OPS to HTR|NDY|KAF|BUF|RXP, keepalive 60. IO.OPS replaces the whole option word (663 before, 496 after, IO.OPG agrees). A text-mode read ends at the line terminator: the terminator is not in the data and its character (13) is the high byte of the status word. A binary read with RXP returns what is there (13 bytes for a 1100-byte request) with the high byte 1. 1024 bytes holding every byte value, CR, LF, NUL and 255 included, crossed in each direction unchanged, each in one read. `rsx::net::Received` has `eof` and `flags` (the status high byte) for this. 127.0.0.1 was not tried after the port order was fixed. The endpoint buffer is 6 bytes: the four address octets in order (a.b.c.d), then the port as a **native PDP-11 word, low byte first** (the clients `MOV #23.,DSOCK+4`); a port in network order is answered with IE.CNR (-96, connection rejected). The manual's "IE.NDA", "IE.DNR" aside, statuses seen: IE.CNR -96 (rejected), IE.EOF -10 (the remote closed, nothing left: a read ends with it and count 0), IE.ABO -15 (a read ended by IO.CAN or IO.CLN), IE.SPC -16 (IO.GCO with an entry number out of range: P2 is the entry, not a size).

### 6b. Compiler bug found by C4 (production GCC, -O0): fixed

Loading a `long` through an address held in R0 into R0:R1 was emitted as `mov (r0),r0` then `mov 2(r0),r1`: the first load destroyed the address (`long get(int c,int w){return arr[c*4+w];}` at -O0; -Os kept the address elsewhere). `tools/gcc-pdp11-movsi.patch` (applied by `build-gcc-pdp11.sh`; applied to the production compiler and the SJLJ scratch compiler on 2026-12-27) makes the word that overwrites the address register the last one moved (`pdp11_expand_operands` picks the order for an address in the first or last register of the pair; `output_move_multiple` reorders for the middle registers of a four-word value). Regression tests: `t_long_load` and, for R1/R2 as the address of a four-word load (register variables, PDP-11 only), `t_wide_load` in `tests/cxx/c1_types.cpp` (fails on the unpatched compiler, host and simh). **Objects built before the patch with a long load through the first register of the pair (any optimization level that allocates it so) must be rebuilt**; the full rebuild planned for the SJLJ switch covers it. The fake executive's word-array workaround (`netParams`) can go back to longs.

### 6. Probe `astprb0` (tests/gcc/c0/astprb0.mac)

Plain MACRO-11, flat, built by `tests/gcc/build.sh`, model test `c0_astprb0`. It prints: whether the QIO AST's first word is the IOSB address, the DSW and the event-flag mask word seen by the QIO AST, the event flag number seen by the MARK AST, TRAP operand x 2 (TRAP 5 must give 12 octal), the DSW after the first and the second `DSAR$S` (the second must be `IE.ITS`). Result: *pending* (The target busy); record the exact output here when run.

### 6a. Target results of 2026-12-27 (The target, `gcct`: 38 of 38)

Measured by `astprb0`, `sehprb1`, `qioprb` and `astprb1`; the manual rows agree unless noted.
- Clock: 60 ticks per second. MRKT with a 100 ms interval fires; a 1 000 000 ms interval does not fit in the 16-bit magnitude (refused by `MarkTimer`, status 2).
- DSAR returns 1 when recognition was enabled and -8 (IE.ITS) when it was already disabled; ENAR returns 1 when it enables and -8 when ASTs were already enabled. This is what the emulated executive and `AstGuard` assume.
- RDAF: flag 1 is bit 0 of word 0, so flag 17 is bit 0 of word 1. WTLO with a hand-built DPB and group numbers from 0 works as the reactor needs; MRKT and QIO ASTs reach the registry once each with `rsx_ia` set, and nothing arrives for an unknown key.
- A QIO with an AST gives IOSB `1 18` for an 18-byte write. A cancelled terminal read (IO.KIL on the LUN) ends with IE.ABO (-15) in the IOSB and the cancel itself returns 1.
- **A write to a terminal queues behind a read that is still pending on it** (the terminal is not full duplex): a probe that prints while its read is out blocks until a key is typed. The probe now records first and prints after the cancel; library users must not write to an attached terminal while a read is outstanding, unless TC.FDX is on.
- **`MOV SP,-(SP)` pushed the decremented SP on this CPU** (the stack held its own address): `rsxsst.mac` used it to pass the block pointer, so every SST handler read garbage as the exception kind. The stub now copies SP to R0 first. Do not use that idiom anywhere.
- The SEH probe needs more than 256 words of stack once printf is called in a handler; `sehprb1` is linked with `STACK=1024`.

### 7. Open items for the rest of C0
1. ~~Run the baseline and the probes on The target~~ done 2026-12-27, §6a.
2. Inventory LUN/EFN use in the TKB maps of STACKPP, STACKX, the sshd task and one DEC-C task (`UNITS`, `.USLU` references) to confirm the partition in §2.
3. Find or establish who reserves LUN 4 for `rsx::Tty` (stale `prlun.mac` comment).
4. Extend §5 with the IOSB and endpoint details (C4 prerequisite).

### 8. Size ledger: what GCC.OLB adds to a task (bytes; `tools/mapsize.py`, written to `sizes.txt` by `tests/gcc/build.sh`)

Measured 2026-12-27 from the TKB maps of the gcct build (production compiler, -Os per rsxcc default). "gcc" is what came out of GCC.OLB, "own" the program's objects, "syslib" the executive's SYSLIB glue.

| task | I gcc | I syslib | I own | D gcc | D own | notes |
|---|---|---|---|---|---|---|
| hello (C) | 84 | 232 | 356 | 0 | 82 | the C floor |
| cprobe (C) | 2248 | 194 | 130 | 90 | 68 | |
| cprobepp (C++, Tty) | 9878 | 688 | 322 | 8710 | 170 | pulls TTY 4528, STDIO 1318, LIBGCC 888, EXEC 880, TERMIN 608, CXXRT 590, AST 356, RSXAST 260; **D: CXXRT 8288** |
| stackpp | 10688 | 1092 | 8888 | 8710 | 1538 | the same runtime, one copy |
| astprb1 (RAII types, AST, reactor) | 4152 | 688 | 2762 | 164 | 774 | no CXXRT: header-only types need no heap |
| netprb1 (RAII types, TcpEndpoint, QioRequest) | 4152 | 688 | 7386 | 164 | 1538 | its own 7386 is the probe's printf strings and checks |

What the numbers say:
- RSXTL itself is header-only and costs nothing until a task instantiates it: an RSXTL task that does not call `new` carries **no CXXRT, no arena** (astprb1, netprb1: 164 bytes of D from GCC.OLB). The fixed cost of using any RAII class is `EXEC` (880: the directive wrappers) plus, with ASTs, `AST` + `RSXAST` (616) and `LIBGCC` (888, the 32-bit and shift helpers the compiler calls).
- The big items are not RAII: `D:CXXRT` was an 8 KB static heap arena (removed 2026-12-27: `new` is BQTLIB `ALLOC`, see below); `TTY` (4.5 KB of I) is the terminal facade with its VT100 handling, taken by any task that uses `rsx::Tty`; `STDIO` is printf.
- Targets to hold: a task that uses only the RAII resource classes stays under about 2.5 KB of GCC.OLB I space and under 200 bytes of D (the 8 KB arena is gone); regressions are visible by diffing `sizes.txt` between builds.

#### Application services: frames by template (2026-12-30)

Decision: an application is written the way WTL writes a window, by template, not by virtual functions or stored handlers (`rsx/app.h`; user guide section 8a).
`FrameImpl<Self>` supplies inline defaults for the six handlers (`onStart`, `onClose`, `onCommand`, `onRedraw`, `onTick`, `onPaint`); `run<Self>(EventSource &, Self &)` is a
header template, so the handlers are direct calls with no vtable and no storage; a command map (`RSX_BEGIN_COMMAND_MAP` and its entries, after ATL's message map) compiles to one function.
The device stays virtual (`EventSource`): a task picks the terminal, ReGIS or X11 when it runs. `Clock` is a plain class. Virtual-function frames can be added back if a use case appears.

Why: memory is the scarce resource, and the measurements decided it. StackPP's `play.cpp` code and the task image, three forms of the same frame (2026-12-30):

| form | play.cpp code | STACKPP.TSK | STACKVT.TSK |
|---|---|---|---|
| virtual `Frame` | about 734 | 50 688 | 31 744 |
| `Handlers` (handlers registered as lambdas, `Function` slots) | about 1 688 | 51 712 | 33 280 |
| `FrameImpl` + command map (kept) | about 680 | 50 176 | 31 232 |

The lambda form paid for generality it did not use (a slot, a thunk and an is-registered test per handler). WTL's own sources show the same choice: dispatch by template and map, no handler tables.
Task sizes are in 512-byte blocks. Library modules: `app` (the `EventSource` key function), `ttyevents`.

#### GCCRES: a supervisor-mode runtime library (todo)
If the code obeys the supervisor-library rules (design 15.4: supervisor I-space only, no writable data of its own, no calls back into task code, no directives that need task state), the pure parts of GCC.OLB could move into a shared `GCCRES` resident library like X11RES and leave the tasks of a system sharing one copy: candidates are `LIBGCC` (888 I, all register arithmetic), `STRING` (632), the formatting half of `STDIO` (1318 I, but its tables and buffers are data: needs a split), and the code of `CXXRT` (590) (the arena no longer exists). Not candidates: `TTY`, `TERMIN`, `EXEC`, `AST`, `RSXAST` (they issue directives, hold per-task state, or take ASTs into task code). Steps: (1) classify every GCC.OLB module by what it touches (data, directives, callbacks) from the maps and sources; (2) measure the possible saving per task (about 1.5 to 2.5 KB of I space for a C++ task, more once STDIO is split) against the cost of a supervisor-library call (mapping, a vector table, no tail sharing with task-resident code); (3) a probe that links one module (LIBGCC) as supervisor code and runs the arithmetic tests unchanged. Not started.

#### Allocator: heap backends (2026-12-27)
`operator new`/`delete` stand on one of four backends chosen at link time (`bqt` default, `decc`, `static`, `vmm` placeholder): see `doc/RSXTL-user-guide.md` for each one's link line and properties. This section keeps the measurements behind them.

The default backend `bqt` calls BQTLIB `ALLOC`/`FREE` through the glue `tools/rsxlib/dm/rsxbq.mac` (`RSX.BI` MEMINI, `RSX.BA` ALLOC, `RSX.BF` FREE, `RSX.BU` MEMUSE). The static arena is removed: a C++ task carries **0 bytes of static heap** (it was 8288 bytes of D). `MEMINI` is called lazily, once, before the first block, so **a C++ task must not call `MEMINI` itself**. BQTLIB's `ALLOC` passes `n + 2` to `$RQCB`, which reads the sign as its first-fit flag (ORCAM listings of `MEMORY` and `RQLCB`): above 32766 bytes it returns a block of the wrong size (`ALLOC(50000)` gave 15536 bytes, `ALLOC(65535)` gave 4), so the backend refuses larger requests. `ALLOC` extends by 512 bytes per `$EXTSK` and retries; `EXTTSK` only sets the free memory the task starts with. The wrapper (`cxxrt.cpp`) is the same for every backend: plain `new` calls `rsx::fail("out of memory")` when the backend returns 0, `new (rsx::nothrow)` returns 0; `delete` of a null is not passed on. `rsx_bu()` (MEMUSE) gives the bytes in use (exact, 0 after freeing everything).

**How it works on The target (probes `dmprb2`, split I/D `dmprb2i`):** BQTLIB's `MEMORY` module is a thin layer on SYSLIB/VMLIB `$INIDM`, `$RQCB`, `$RLCB`, `$EXTSK`. An image built with no `EXTTSK` has no free memory (16 bytes), so the first allocation extends the task: `$EXTSK` grows the region in steps (about 56 KB in total, 60 KB split I/D, limited by the 64 KB address space and by partition room). `FREE` takes only the address (a 4-byte header: 100 bytes cost 104), so SSHMAIN and other BQTLIB tasks share one manager with C++ code. A task that extends its region also changes the task size a debugger or CDA sees.

**Link order** (done by `mkcross.py` and `tests/gcc/build.sh`; ODL targets name the same in their library factor): `GCC.OLB/LB, LB:[1,1]BQTLIB/LB, VMDM.OLB/LB, LB:[1,1]SYSLIB/LB`. `link11` does not resolve `$INIDM`/`$EXTSK` through `LB:[1,1]VMLIB/LB`, so the two modules are extracted from the system's `vmlib.olb` into a small `VMDM.OLB`, which must come **after** BQTLIB (libraries are searched once, in order). Not yet wired: DEC C targets (`DECMAIN`).

Costs (`tools/mapsize.py`, the gcct tree): D of GCC.OLB dropped from 8288+ to under 500 bytes for every C++ task; I grew by `INIDM`+`EXTSK` (about 460), the glue and BQTLIB's `MEMORY` (730), which are counted under SYSLIB/own.

**DEC C `malloc` as a backend (probe `decmal1`, measured on The target 2026-12-27).** `C$MLLC` (1116 bytes) and `C$FREE` (166) in CEISRSX/CFPURSX are an allocator of their own (own free list in the C runtime's data `C$STDI`/`C$STDC`, grows the task through `C$EXTK`); they do not use `$RQCB` or BQTLIB, so a task must pick one heap. Findings:
- Under DEC's start-up (`DECMAIN`, `C$MAIN`) it works: 100-byte blocks 104 apart (4-byte header), word aligned, a freed 100-byte block is reusable, contents intact, ten 1 KB blocks freed and taken again are all there.
- **Under the GCC start-up (`START.OBJ`, no `C$MAIN`) it works once three things are in place** (probe `decmal2`, ORCAM listings of the modules on The target):
  1. `DECMAIN`/`C$MAIN` initialise nothing themselves; `C$MAIN` calls `C$INIT` first. `C$INIT` issues one directive (`EMT 377`, DIC 63, a task-parameters call into the `$$C` context), runs the init vectors (the `C$INIR` table, which holds **`C$MLLI`, malloc's initialiser**, and the stdio ones), then the list at `C$INI0..3`. With no `C$INIT` call the heap descriptor is not set up and the first `malloc` traps.
  2. The heap's state is not found by name: `C$MLLC` reads the word at address `000056` (`$VEXT`, the end of the task image), subtracts `0o36` and follows the pointer stored there to the `$$C` language context, whose field `0o62` points to the `$$CMLL` descriptor (`C$MLLD`). The pointer table is the module **`VEXTA`** (CEISRSX/SYSLIB): a table of language-context pointers (BP2 and C share the first slot, then DBMS, FEI, FMS and so on) in psects `$$VEX0`/`$$VEX1` placed last, so that `$VEXTA` is the image end. The task must therefore link `VEXTA`, `C$MLLD` and `C$INIT`.
  3. Growth is `C$EXTK`, a plain `EXTK$` directive (no `$EXTSK`, no BQTLIB); the heap runs from the end of the image to the task top.
  Link line that works: `START.OBJ,X.OBJ,GCC.OLB/LB,LB:[1,1]CEISRSX.OLB/LB:VEXTA:C$MLLD:C$INIT,LB:[1,1]CEISRSX.OLB/LB,LB:[1,1]SYSLIB.OLB/LB`; call `C$INIT` (GCC convention, no arguments, keeps R2 and R3) once before the first allocation. Measured: 100-byte blocks 104 apart, reuse before the limit, 37 blocks of 1 KB in a small task.
- Edge: once `malloc` has been refused at the top of the address space, the free list is not usable any more (after freeing everything, `malloc(512)` returns 0 while `malloc(100)` still works). Run-to-exhaustion therefore ends a DEC C heap, unlike BQTLIB's `ALLOC`/`FREE`, which recovers completely (`MEMUSE` 0).
- Consequence for the backends (decided with the user, 2026-12-27): **`bqt` is the default** for C++ tasks; `static` and the future `vmm` are options; a `decc` backend (`C$INIT` once, then `G$MAL`/`G$FRE`, link line above) is feasible and can be added when needed, but a task must use only one heap, and the DEC heap is unusable after the first refusal. DEC C tasks (`DECMAIN`) use DEC's own `malloc` as they always did.

**Todo:** the VMM `VALLOC`/`VFREE` route (SMBACP `src/smb/doc/vmm.md`, RSXTERM) is a paged tier whose blocks are addressable only while locked: suited to large buffers, not objects; an option for later.

**UD: measured on The target (udpprb1, 2026-12-27).** IO.CEP gives a port (64000s when 0), IO.CON on a created endpoint sets the default peer, IO.XMT P1 buffer P2 size P3 destination endpoint (0: the connected peer) P4 TTL, IO.RCV P1 buffer P2 size P3 source endpoint buffer P4 timeout seconds. A receive into a buffer smaller than the packet completes with **status 2 (IS.TNC)** and the head of the packet; the excess is lost. A poll (timeout -1) with nothing queued is **IE.NDA (-78)**; a receive that times out is **IE.TMO (-95)**. **IO.KIL does end a pending UD: receive** (it does not end a pending TC: read; IO.CAN ends both). UDP to 127.0.0.1 is delivered. **TCP to 127.0.0.1 works too** (netprb1 and srvprb1 with the default address pass: a connection accepted on its own LUN, data both ways): the -96 (IE.CNR) the first netprb1 run got for it is gone, so the address kept out of the repository is no longer needed. A request refused by IO.REJ completes the client's IO.CON with -96 (IE.CNR).

**IO.RAS, measured on The target (2026-12-28, `c4_rasprb1`, `c4_rasprb2`, TC: and UD:).** The AST frame is `[user parameter, DSW, PC, PS, flag mask]`: one source word (the user parameter, where a QIO completion has the status block address), so the routine removes exactly one word before `ASTX$S`. The IO.RAS QIO completes at once with status 1. The registration is persistent: one AST per arriving packet or write, no re-arming. It also answers for data already queued when it is made. A second registration replaces the first (one AST per packet, not two). The AST says that data is there; the task reads it itself. RSXTL: `net::DataNotice` (kind `AstRas`, entry `RSX.AN`).

## Appendix B. GCC runtime and supervisor-mode libraries

Review of whether the GCC adapters and `gcc.olb` meet the supervisor-mode
library rules in the Task Builder manual (TKB.txt section 3.1.8, the CMPRT
option in 6.2.5, and the SUPLIB/RESSUP options). The review was done by
reading the manual. No test links a GCC task against a `/SV` library yet.

### Rules from the manual

Contents of a supervisor-mode library:

1. Only `JSR PC,x` calls are used inside the library.
2. No routine uses the stack to pass parameters if tasks call the same
   routine.
3. No data of any kind: no buffers, IOSBs or DPBs (the `$S` directive form is
   fine because its DPB is pushed at run time).

Completion routine (named with `CMPRT=`, in the root segment):

1. Copy the condition codes that matter into the stacked PSW.
2. Write the right value into the user SP (the user stack is not switched).
3. Execute `RTI`. SYSLIB has `$COMPL` (carry), `$CMPAL` (NZVC) and `$CMPRV`
   (privileged).

Building one: `/-HD`, `STACK=0`, `PAR=` with base and length, `CMPRT=`, built
absolute. Coroutines such as `$SAVAL` are excluded from its STB with `GBLXCL`,
so the task keeps its own copy.

Linking against one: TKB replaces each call from the task to a library symbol
with a 4-word vector (switch routine, completion routine, entry point). The
task image is visible to the library as supervisor data space, so pointers and
parameter blocks work. A psect name shared between task and absolute library
can conflict.

### Findings

- `gcc.olb` and the adapters are user-mode code, linked into the task in
  psect `$CODEI,RO,I,LCL,REL,CON`. The library-content rules (no data, no
  stack arguments) apply to code inside a supervisor library, not to its
  callers. So `gcc.olb` is not, and should not be made into, a supervisor
  library.
- Every adapter reaches its target with `JSR PC,routine`. That is the only
  call form TKB can turn into a vector.
- DEC-mode adapters (`tools/rsxdec.json`) push arguments and reserve the
  result slot exactly like DEC compiler output. DEC supervisor-mode C
  libraries (`CCSMRX`, used with `RESSUP`/`SUPLIB` in `ema/EMACS.CMD`) expect
  that frame, so the adapters should link against them.
- GCC-mode adapters call SYSLIB, which is an ordinary object library, so no
  vectors are involved. None depends on `$SAVAL`-style coroutine returns.
- Psect conflict risk: only `$CODEI` is used, the same as DEC's own code. A
  conflict would need a supervisor library carrying that psect absolute.

### Gaps

- Untested: no test links a GCC task against a `/SV` library. The EMACS and
  BQT tasks use `CEISRSX` and `IPC` (plain object libraries).
- Function pointers to supervisor-library routines resolve to the TKB vector,
  not the routine. This should work for signal handlers and `qsort`
  callbacks, but it is untried.
- GCC output cannot go into a supervisor library as is: it keeps data
  (`$$$$` psect, string constants) and passes arguments on the stack. That
  would need a separate mode.

### Suggested test

Link `emacs` from the EMACS sample against `CCSMRX` with `SUPLIB`/`RESSUP`
(as in `ema/EMACS.CMD`) and run it on The target through the `gcct` tests.

## Reference manuals and projects

- RSX-11M-PLUS Executive Reference Manual (AST and SST frames, event flags, directives) and System Directives Reference.
- RSX-11M-PLUS I/O Drivers Reference Manual and I/O Operations Reference Manual (QIO, function codes).
- RSX-11M-PLUS Task Builder Manual (TKB): supervisor-mode libraries, `CMPRT`, `SUPLIB`, `RESSUP`, overlays.
- BQTCP/IP programmer's documentation (the `TC:` and `UD:` QIO interface).
- GCC: [gcc-mirror/gcc](https://github.com/gcc-mirror/gcc), in particular `libgcc/unwind-sjlj.c` and `libstdc++-v3/libsupc++` (the SJLJ unwinder and the C++ runtime support).
- Itanium C++ ABI exception handling: <https://itanium-cxx-abi.github.io/cxx-abi/abi-eh.html>.
