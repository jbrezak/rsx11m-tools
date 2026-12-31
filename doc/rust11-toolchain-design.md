# Rust toolchain design

A reproducible cross-development path that turns a bounded, freestanding
`#![no_std]` Rust crate into a real RSX task image, using the existing
GCC / MACRO-11 / LINK11 pipeline rather than a new object format or an
on-target compiler.  rustc never runs on the PDP-11: the host compiles Rust
to C, and the C goes through the same `rsxcc` → `macro11` → `link11` route
as C sources (see [gcc-rsx11m.md](gcc-rsx11m.md)).

<!-- toc -->

- [1. Pipeline](#1-pipeline)
- [2. Requirements](#2-requirements)
  - [2.1 Host tools](#21-host-tools)
  - [2.2 The pinned Rustic toolchain](#22-the-pinned-rustic-toolchain)
  - [2.3 Target specification and preamble](#23-target-specification-and-preamble)
  - [2.4 Target core subset](#24-target-core-subset)
  - [2.5 Runtime](#25-runtime)
- [3. Use-cases](#3-use-cases)
- [4. Contracts](#4-contracts)
- [5. Recommended shape](#5-recommended-shape)
  - [5.1 Layering](#51-layering)
  - [5.2 The driver is the contract](#52-the-driver-is-the-contract)
  - [5.3 Build-model integration (R7, built in mkcross)](#53-build-model-integration-r7-built-in-mkcross)
  - [5.4 Profile growth](#54-profile-growth)
- [6. Relationship to other documents](#6-relationship-to-other-documents)
- [7. Limitations and prioritized work](#7-limitations-and-prioritized-work)
  - [7.1 The gaps](#71-the-gaps)
  - [7.2 Prioritized work](#72-prioritized-work)
- [Appendix A. Implementation handoff: mission, target contract and milestones](#appendix-a-implementation-handoff-mission-target-contract-and-milestones)
  - [Agent implementation handoff — 2026-12-26](#agent-implementation-handoff--2026-12-26)
  - [1. Mission and deliverables](#1-mission-and-deliverables)
  - [2. Source inventory and existing baseline](#2-source-inventory-and-existing-baseline)
  - [3. Architecture and target contract](#3-architecture-and-target-contract)
  - [4. Integration with rsx11m-tools](#4-integration-with-rsx11m-tools)
  - [5. Runtime and safe RSX crates](#5-runtime-and-safe-rsx-crates)
  - [6. Power Toys: stackrs as peer of stackpp](#6-power-toys-stackrs-as-peer-of-stackpp)
  - [7. Milestones, gates and acceptance](#7-milestones-gates-and-acceptance)
  - [8. Practical references and constraints](#8-practical-references-and-constraints)
- [References](#references)

<!-- /toc -->

This document defines the toolchain: what it requires, what it is for, and
the shape it should take.  It is the definition layer; the design rationale
and milestone gates live in
Appendix A, and the
as-built findings, gate results and open items live in `rust/README.md`.

**Status (2026-12-29):** the path is proven through the R0–R4 qualification
gates, the rsx11m-rt + cguprobe increment, the R7a trait/vtable qualification,
and the stackrs application milestones M1–M4.  On The target the probe suite
runs **14/14** (`tests/rust/run.sh`: hello, cprobe, r3probe, r4probe, abiprobe,
cguprobe, dynprobe — each flat and split I/D) and the stackrs application suite **2/2**
(`tests/stackrs/run.sh` in rsx11m-powertoys).  A host differential replays the game logic against
a C oracle byte-for-byte.  The build-model integration (the mkcross Rust node,
R7) is in: see §5.3 and the [user guide](rust11-user-guide.md).  Not done: the second display backend (R6), heap/alloc (R8), and widening the
language profile beyond the bounded subset below — the gap assessment and the
order to close them in are §7.

## 1. Pipeline

```text
crate (#![no_std], Cargo.toml, host-only)
    --pinned rustic rustc + rustc_codegen_c-->  generated C + rsxrustc.json manifest
    --rsxrustc.py / rsxcc.py (xgcc -S -mdec-asm)-->  RSX assembly normalization
    --macro11-->  .OBJ
    --link11 + TKB + START.OBJ + GCC.OLB + SYSLIB-->  .TSK / .MAP
    --rsxtest-->  RSX-11M-Plus (The target)
```

`tools/rsxrustc.py` is the single driver: Cargo.toml in, objects + manifest
out.  It owns the rustc C export, the cross-language name normalization
(jointly with `rsxcc`), the C-unit compilation, and cleanup of partial
products on any error.  Linking is deliberately left to the caller's build
script or build model.

## 2. Requirements

### 2.1 Host tools

| Need | Provided by |
|---|---|
| python3 3.11+ (`tomllib` for Cargo.toml) | host |
| GNU `make` | only for the build-model (mkcross) route |
| `macro11`, RSX-capable `link11` (`--tkb`), `lbr.py` | `bin/<system>`, lbr11 |
| `xgcc` (GCC 16.2.0 `pdp11-aout`, C only) | `tools/build-gcc-pdp11.sh`; named by `RSXCC_GCC` / `--gcc` |
| a Unix-like host | — |

The older RT-11-only `link11` is not sufficient.  No host C compiler is needed
beyond `xgcc`; the generated C is compiled by `rsxcc.py` driving `xgcc
-mdec-asm`.

### 2.2 The pinned Rustic toolchain

The compiler is a **paired fork**, not stock rustc:

- [rustic-compiler/rust](https://github.com/rustic-compiler/rust), branch
  `rustic-1.94.1` — rustc 1.94.1 plus the codegen integration.  `main` tracks
  upstream and does **not** contain it.  Local commits add the PDP-11 C-ABI
  callconv lowering and the dependency-format report.
- [rustic-compiler/rustc_codegen_c](https://github.com/rustic-compiler/rustc_codegen_c)
  — the C backend ("Rustic").  Local commits add RSX target support (preamble
  selection, pdp11 compile/link gates), rmeta retention, and pdp11
  const/static codegen.

The independent [rust-lang/rustc_codegen_c](https://github.com/rust-lang/rustc_codegen_c)
is a reference only and is **not** interchangeable.  Exact commits are pinned
in `rust/README.md` ("Pinned revisions").

Checkouts live outside both git repos at `~/Source/rustic/{rust,rustc_codegen_c}`
(handoff: keep rustc sources as a pinned external checkout; do not vendor large
code).  `tools/build-rustic-rsx.sh` verifies the pin table, lays out the build
tree (the backend symlink + `bootstrap.toml` with `codegen-backends = ["c"]`
and `download-ci-llvm = false`), builds stage 2, and links the toolchain:

```sh
tools/build-rustic-rsx.sh          # -> rustup toolchain link rustic <stage2>
RUSTC_RSX="rustup run rustic rustc"   # the default the driver uses
```

### 2.3 Target specification and preamble

- `rust/target.json` — the custom target `pdp11-dec-rsx11m`: 8-bit bytes,
  **16-bit pointers** (usize/isize), `int` 16 / `long` 32 / `long long` 64 /
  `size_t` 16, little-endian, static relocation model, no dynamic linking.
  Validated against the pinned rustc's `TargetSpecJson` schema; `arch: pdp11`
  rides the `Arch::Other` escape hatch (no enum patch needed).
- `rust/preamble/rsx_preamble.c` — a freestanding replacement for the backend's
  default preamble (no `__int128`, no 64-bit pointer aliases, no TLS/unwind/
  host headers).  Installed in the backend as `src/c/rsx_preamble.c` and
  selected by `preamble_for_arch()` for this target.  Both copies must stay in
  sync; the backend copy is what ships.

### 2.4 Target core subset

`rust/core/` is a minimal `core` (minicore pattern: lang items + panic_info +
prelude), compiled `--crate-name core` under `RUSTC_BOOTSTRAP=1`.  It produces
`libcore.rmeta` + `libcompiler_builtins.rmeta` (passed downstream with
`--extern core=...`) and exports its C for the panic lang-item bodies.  It
carries **no** `alloc`, `Iterator` ergonomics, or `fmt` — those grow on demand
(`Result<T,E>` landed for stackrs; everything else waits for a consumer).
`rust/builtins/` is the empty `#![compiler_builtins]` placeholder that satisfies
the backend's injection into every `#![no_std]` graph.

### 2.5 Runtime

The runtime is the GCC PDP-11 freestanding set, linked once per task:

- `START.OBJ` (`tools/rsxlib/start.mac`) — the task entry: `JSR PC,MAIN`,
  scalar status ignored (the GCC C ABI entry, not DEC C's).
- `GCC.OLB` — the SYSLIB adapters (`G$*`, generated by `mkadapt.py` from
  `rsxadapt.json`/`rsxdec.json`), the freestanding C library (stdio, string),
  and `libgcc` (the division/remainder/multiply helpers).
- `LB:[1,1]SYSLIB.OLB/LB` — the executive.

Panic is **abort**: one handler records a minimal diagnosis (a line to TI: is
the established pattern) and spins/aborts.  There is no unwinding, and unwind
code must never cross the FFI boundary.  No heap initially; bounded alloc is an
R8 option.

## 3. Use-cases

1. **Freestanding crates → task images.**  The core case: a bounded
   `#![no_std]` crate (panic=abort, no std/alloc/threads) builds into a `.TSK`
   that runs on RSX-11M-Plus.  This is what every probe and stackrs does.

2. **Mixed-language interop.**  Rust calling C and executive services through
   the `G$` adapters (FFI via `#[link_name]`, the rust/hello R1 pattern), and C
   calling Rust across the boundary.  The abiprobe (M4) and r4probe qualify
   both directions: u32 by value, sign extension, callbacks, many-argument
   calls.

3. **Semantic qualification (the probe gates).**  hello, cprobe, r3probe,
   r4probe and abiprobe are not throwaway tests — they are the acceptance
   surface for the language profile: integer semantics, casts, wide integers,
   constants, aggregate layout, slices, enums, generics, FFI breadth, and the
   32-bit scalar ABI known-answer vectors.  A construct is only "supported"
   once a probe passes it on target.

4. **Applications, with a reference vehicle.**  stackrs — the Rust port of the
   stackpp "Stacklight" powertoy — is the peer implementation the handoff
   names: same game loop and architecture as the C/C++ stackpp, VT100 first,
   with the game rules and key decoder ported natively once the compiler was
   qualified.  It exercises the terminal/display/scene layers, the FFI surface,
   and the build pipeline together.

5. **Host-side logic testing.**  The pure-Rust logic tier (game/keys/scene)
   compiles natively on the host with no RSX dependency, so a host differential
   can replay deterministic vectors against a C oracle (clang + sanitizers)
   byte-for-byte before any image is built.  This caught a real port bug (a
   dropped negation in spawn) pre-image.

6. **Build-model integration (forward, R7).**  The recommended shape is a Rust
   crate **node** in `rsx11m.build.json`, built by `mkcross` (the host
   cross-makefile generator) alongside C/MAC targets — see §5.3.  Today the
   probes and stackrs build through hand-written `build.sh` scripts.

## 4. Contracts

These are the invariants the toolchain must hold; each is qualified by a probe
or a differential, not assumed.

- **ABI.**  16-bit pointers; the **GCC** PDP-11 C ABI (not DEC C's).  On the
  target `unsigned long` is 4 bytes and `short` is 2, so the backend's mapping
  `u32 ↔ uint32_t` / `i16 ↔ int16_t` agrees with C at the object level.  Sign
  extension, truncation, shifts, div/mod and many-argument calls are
   known-answer qualified on target (abiprobe, M4).

- **Word order (bounded, approach 1).**  Runtime scalar storage and transmutes
  use the **native xgcc representation** (32-bit values high-word-first, low
  byte first within each 16-bit word); byte-array allocations carry the rustc
  little-endian image and are for FFI byte buffers or single-word data.  No
  silent reinterpretation between the two.  Enforcement was to be
  `-D unnecessary_transmute`, but that name is unknown to this rustc (the
  builtin is `unnecessary-transmutes`), so the flag has never fired — enabling
  the real lint is a separate re-validation increment (open item 6).  The
  approach-2 formalization (a native mixed-endian backend) stays deferred.

- **Integer semantics.**  Exact width, signedness and modulo per type;
  wrapping via the operators with `-Coverflow-checks=off`; checked arithmetic
  lowers to qualified helpers; no native `__int128` (128-bit uses limbs or is
  rejected).  The backend lowers `u32` arithmetic through the wide (64-bit)
  type with explicit truncation, which xgcc's value-range analysis lands on the
  32-bit `G$` helpers — no 64-bit helpers are needed for the qualified surface.

- **Panic and concurrency.**  panic=abort, no unwinding across FFI; no OS
  threads, TLS, native atomics, signals, SIMD or floating point in the MVP.
  Unsupported safe constructs must fail with a diagnostic, not miscompile.

- **Symbols.**  RSX globals are six RAD50 characters; Rust v0 mangled names and
  cross-crate generics exceed that.  The Z+5 base-36 scheme (reused from the C++
  path, not DEC C truncation) maps them; `rsxrustc.json` records every defined
  global as rustc name → RSX object name.  A collision is a hard failure —
  never a silent alias (handoff 4.1).

## 5. Recommended shape

### 5.1 Layering

```text
  application / probe crate        (stackrs, abiprobe, ...)
  ----------------------------------------------------------
  rsx11m        typed LUN/EFN leasing, terminal, QIO, timers   } the safe
  rsx11m-sys    raw G$ FFI bindings, DPB/IOSB, 16-bit types    } RSX layers
                                                        (handoff §5)
  ----------------------------------------------------------
  rsx11m-rt     START entry, panic-abort handler, mem/arith helpers
  ----------------------------------------------------------
  rust/core     target core subset (lang items, no alloc/Iterator/fmt)
  ----------------------------------------------------------
  rustc_codegen_c + target.json + rsx_preamble.c   (host C export)
  rsxrustc.py   driver: export, names, C units, manifest
  ----------------------------------------------------------
  rsxcc → macro11 → link11 → rsxtest        (the shared C pipeline)
```

The safe-layer crate split (`rsx11m-rt` / `rsx11m-sys` / `rsx11m`) is the
handoff's target.  Today each probe carries "handoff section 5 inside one
crate" (the raw `extern` block with `#[link_name]` on the `G$` names, plus safe
wrappers); stackrs likewise keeps its raw layer in `sys.rs`.  Factor into
separate crates when a **second consumer** appears — not before.

### 5.2 The driver is the contract

`tools/rsxrustc.py` is the stable surface everything else builds on:

```sh
python3 tools/rsxrustc.py <crate>/Cargo.toml --emit-obj DIR [--core-dir DIR]
        [--name STEM] [--keep] [--emit-c] [--gcc DIR] [--macro11 PROG]
        [--rustc CMD] [-I DIR]... [--rustflag FLAG]...
```

- `--core-dir` reuses a prebuilt rmeta pair; standalone, the driver builds the
  core subset itself (and exports its C).
- `--name` sets the object stem (one `.OBJ` per CGU; single-CGU crates — every
  crate in the bounded subset today — produce one).
- The manifest `rsxrustc.json` records the rustc command line, the tool paths,
  the dependency rmetas, and each unit's symbol map.
- Any error deletes the run's partial products.

Keeping the driver as the single entry point is what makes the build-model
integration (§5.3) a thin wrapper rather than a second implementation.

### 5.3 Build-model integration (R7, built in `mkcross`)

The hand-written `build.sh` scripts work but live outside the shared build
model.  The recommended shape is a **Rust crate node** in `rsx11m.build.json`,
consumed by `tools/mkcross.py` (the host cross-makefile generator — *not* the
on-target MKE route, since rustc is host-only):

- a `sources` entry naming the crate (`Cargo.toml`), with per-node options
  (object stem, rustflags) riding the existing `parse_sources` dict convention;
- `mkcross` emits three rules — the core-subset rmeta, the crate (via
  `rsxrustc.py`), and the core-C object — and joins the resulting objects to
  the task link with `START.OBJ` + `GCC.OLB` included exactly once;
- flat and split I/D come from the existing `tkb.idSpace` mechanism (a second
  target), no new machinery;
- a regression pipeline: unit tests on the generated makefile text, plus an
  end-to-end generate → `make` → image test guarded on toolchain availability.

This is scoped in detail in the R7 increment; the toolchain's job here is to
keep `rsxrustc.py`'s contract stable so the node stays thin.

**As built:** the node, its rules and its tests are described in the user guide
(§6.3 and §6.6); this section keeps the design.

### 5.4 Profile growth

Widen the language profile **only on demand**, and each addition lands with a
host test in the core-subset harness and re-validation through the probe suite.
`Result<T,E>` is the precedent (added for stackrs' play loop).  Iterator
ergonomics, `fmt`, `alloc`, and the wider crates stay out until a real consumer
needs them — the handoff is explicit that a trivial C translation assembling is
not a working Rust target, and the same discipline applies to profile growth.

## 6. Relationship to other documents

| doc | role |
|---|---|
| Appendix A below | the design handoff: mission, target contract, milestones R0–R8, test matrix |
| `rust/README.md` | as-built: findings per gate, gate results, open items, the stackrs record |
| [gcc-rsx11m.md](gcc-rsx11m.md) | the C path this parallels (`xgcc` → `rsxcc` → `macro11` → `link11`) |
| [cross-tools.md](cross-tools.md) | `mkcross` — the host cross-build generator the Rust node (R7) extends |
| `stacklight-build.md` (powertoys) | the stackpp C/C++ reference architecture stackrs models |

## 7. Limitations and prioritized work

A comparative assessment: where the RSX-11M Rust path stands against other
Rust implementations, and the order the gaps should be closed in.  "Other
Rust" means host/std Rust (x86_64) and other `no_std` embedded targets
(thumbv7em, riscv32 — and the handoff's named 16-bit precedents, AVR/MSP430).
The as-built detail behind each item lives in `rust/README.md` (findings, open
items); the milestone gates live in the handoff §7.

The path is **deep but narrow**: the integer/scalar/FFI core is well-qualified
(R1–R4, M4), but the breadth that makes Rust feel like Rust — closures,
iterators, collections, formatting, a coherent memory model — is largely
absent, and the word-order contract (§4) is the one place a "safe" construct
could still miscompile.

### 7.1 The gaps

**The core subset is a *minicore*, not `core` — the largest gap.**  Real
`core` (which even bare-metal embedded Rust gets) ships iterators, `core::fmt`,
`str`, rich slice/array methods, `Option`/`Result` ergonomics, `From`/`Into`/
`TryFrom`, `Default`, `Hash`, `Deref`/`Index`, the `Fn*` traits, `Range`.  The
RSX subset carries 42 lang items and none of those — only the sized chain,
`Copy`, `drop_in_place`, `Sync`/`Freeze`, `Option`, `Result`, the arithmetic
operator traits, the panic helpers, and the `mem` intrinsics.  Measured
consequences: `to_le_bytes` &c. → E0599, array/slice indexing → E0608, and
**closures do not work** (no `Fn*` lang items).  The practical upshot: the
crates.io ecosystem is essentially inaccessible — only hand-written
minicore-pattern crates compile.

**No heap, no alloc, no collections — by design, R8.**  No `Box`/`Vec`/`String`/
`HashMap`/`Rc`; applications live on fixed arrays (stackrs' `[[u8;10];20]`).
Embedded Rust often has `alloc` via a global allocator; host Rust has the full
collections stack.  Deliberately deferred (handoff §7 R8).

**No floating point — by design (MVP).**  The xgcc baseline is `-msoft-float`
and the preamble has no math; other targets (even tiny ones) have `f32`/`f64`.

**The word-order / representation contract — the deepest *semantic* gap.**
PDP-11 GCC stores 32-bit values high-word-first, low-byte-first within word
(`0x12345678` → `34 12 78 56`); neither LE nor BE Rust describes this.  The
subset uses "approach 1" (§4): native xgcc scalar representation + rustc LE
byte-array images for FFI buffers — two representations that differ.  Other
targets have one coherent endian, so const-eval, `to_le_bytes`, `transmute` and
allocations all agree.  Here the enforcement lint (`unnecessary_transmute`) is
**inert** (the name is unknown to this rustc — E0602; `rust/README.md` open
item 6), byte-conversion methods are absent, and "approach 2" (a native
mixed-endian backend) is deferred.  The handoff is explicit: *do not call this
general Rust.*

**Trait objects / `dyn` / vtables — qualified at R7a (2026-12-29).**  The dyn
probe (`rust/dynprobe/`, gated on The target flat + split I/D) exercised `&dyn Trait`
end to end: the core subset gained the `unsize`/`coerce_unsized`/
`dispatch_from_dyn` lang items, `&dyn Trait` is two 16-bit words (data + vtable),
dispatch is a vtable-relative load, and the vtables land in D-space.  The prior
`_RV`/`_RC`/`_RT` global-symbol prediction did **not** manifest — the backend
emits vtables as module-local `static const struct {...} _bytesN` (never `.globl`),
so no symbol mapping was needed (§4 symbols; full findings in `rust/README.md`,
"R7a / the dyn probe").  This qualifies the trait-object dispatch shape for the
second-backend decision (§5.4, handoff §6): `&dyn Display` is viable on target.

**ABI / FFI breadth — partially qualified.**  Qualified: 0/1/many arguments,
sign extension, pointers, i32/u32 scalars.  Open: struct returns, varargs,
sub-word (i8/u8) widening.  FFI is restricted to 16-bit scalars + pointers to
known layouts (handoff §4).

**Target-unique constraints** (not language gaps, but ecosystem limits):
6-char RAD50 symbols with v0 names hashed (Z+5 base36) and no COMDAT/weak
symbols (single canonical ownership required); no threads/TLS/atomics/signals/
SIMD/dynamic linking (by design for a single-task executive); no native
`__int128` (i128/u128 rejected or limb-implemented, where host Rust has them).

**Not really gaps** (by design): `no_std`/`no_main`, `panic=abort` (normal for
embedded), the RSX `START.OBJ` entry convention.

### 7.2 Prioritized work

**Tier 0 — in flight.**  R7a trait/vtable qualification is **done** (the dyn
probe: core `unsize`/`coerce_unsized`/`dispatch_from_dyn` + the probe; the
`_RV`/`_RC`/`_RT` symbol mapping turned out unnecessary — vtables are local
statics); next is R6's ReGIS backend (stackrs), whose dispatch shape R7a
qualified (trait objects viable).

**Tier 1 — correctness hardening** (closes the "do not call this general Rust"
gap).  Enable the real `unnecessary-transmutes` lint (open item 6) and
re-validate the representation-observing class it was meant to catch — small,
high-value, and the one gap that is a *miscompile hazard* rather than a missing
feature.  Then ABI breadth: struct returns + sub-word widening (the open items
beyond R1), needed before any non-trivial FFI crate.

**Tier 2 — widen the language surface** (the minicore gaps, §5.4's
on-demand discipline).  In dependency order: `Fn*` traits (closures) →
`Deref`/`Index` → `From`/`Into`/`Default` → richer `Option`/`Result` methods →
iterators → `core::fmt` (even without `alloc`: `Debug`/`Display` for
diagnostics, replacing today's hand-rolled `putline`).  Each lands as a
minicore-pattern addition with a host test and probe re-validation.

**Tier 3 — R8** (optional, when justified): bounded alloc (a pool allocator,
not a general heap) → `Vec`/`String`-shaped types; file I/O, task args, BQTCP
network utilities; floating point only if a use case appears.

**Deferred (recorded, not scheduled):** R7b ODL overlays (no reproducible
baseline yet; link11's resident-overlay path is partial), R6b X11, i128,
threads/atomics.

## Appendix A. Implementation handoff: mission, target contract and milestones
### Agent implementation handoff — 2026-12-26

**Primary target:** PDP-11/70, RSX-11M-Plus V4.6 BL87 (The target); host macOS and Linux.  
**Status:** design and initial source-based feasibility assessment, not a working Rust port.  

### 1. Mission and deliverables

Add a reproducible Rust cross-development path to `rsx11m-tools` that generates real RSX task images with the existing GCC/MACRO-11/LINK11 pipeline. Start with a deliberately bounded freestanding Rust profile, qualify semantics before widening the profile, then use `rsx11m-powertoys/src/stackpp` as the reference architecture for a peer Rust implementation, provisionally `stackrs`.

Do not attempt to run rustc on PDP-11. Do not start with LLVM target development, a full standard library, native Rust unwinding, a general heap, or a rewrite of RSX/X11 libraries. Do not declare a working Rust target solely because a trivial C translation assembles.

Deliver:
- Reproducible pinned compiler/backend build and documented custom target.
- Target-specific Rust-to-C lowering/preamble and qualified Rust integer/layout semantics.
- A driver (proposed `tools/rsxrustc.py`), generated-C preservation, cross-language names manifest, normal object/library/task artifacts.
- A bounded panic-abort runtime, generated raw RSX FFI bindings and safe wrappers.
- Host and on-target compiler tests; mixed-language Stacklight, VT100 first, then ReGIS and X11; compare against existing C/C++ implementations.
- Documentation of supported/excluded language features, exact tool commits, maps, test logs, reproducible instructions and known failures.

### 2. Source inventory and existing baseline

Read the build models and source at the actual checked-out revision before making changes. Record commit IDs for all repos. Existing docs can lag implementation.

| Source | What to inspect |
|---|---|
| This repository | `doc/gcc-rsx11m.md`, `tools/rsxcc.py`, `tools/build-gcc-pdp11.sh`, `tools/rsxnames.def`, `tools/mkadapt.py`, `tools/rsxadapt.json`, `tools/rsxdec.json`, `tools/rsxlib/`, `tests/gcc/`, `mkcross.py`, `rsxtest.py`, MACRO-11 and LINK11 |
| [Rustic compiler](https://github.com/rustic-compiler/rustc_codegen_c) | Primary candidate; coordinated fork [rustic-compiler/rust](https://github.com/rustic-compiler/rust) |
| [rust-lang/rustc_codegen_c](https://github.com/rust-lang/rustc_codegen_c) | Independent experimental reference, not interchangeable with Rustic |
| [crustc](https://github.com/FractalFir/crustc) | Alternative C backend to evaluate if Rustic port becomes disproportionately difficult |

The reviewed GCC document describes GCC 16.2.0, `pdp11-aout`, `-mdec-asm -m45 -mint16 -msoft-float -Os -ffreestanding -fno-builtin`, assembly-label fix and RSX section/name rewriting. It records target execution of hello, cprobe, ttio, no-ReGIS Stacklight, BQT samples, DEC runtime adapters, split I/D support, ODL overlays and freestanding C++ without exceptions/RTTI. ReGIS acceptance is separate from a no-ReGIS capability test. Preserve these baselines. Do not confuse the older opening status paragraph of the GCC doc with its later completed items.

Actual `src/stackpp/README.md` describes the C++ game using unchanged `game.c`, `keys.c`, `regis.c` and classes Sink, Display, Scene, Vt100Display, RegisDisplay, X11Display, Canvas, Input and Options. Factories permit sibling display overlays; existing STACKX reportedly ran on The target with XQuartz. The higher-level design must be shared by terminal and X11 variants.

#### 2.1 Source-level Rustic findings

Rustic README documents a paired rustc fork, codegen backend selection in bootstrap.toml, generated C export through Cargo and a generated make build route. Its advertised UI pass rate applies to its tested hosts, not PDP-11. Pin compatible backend and rustc revisions; the standalone backend need not build as a drop-in dylib for stock nightly. Start from the documented upstream build, retain host regression tests, then isolate RSX-specific changes.

Directly inspected files on main:
- [src/type_of.rs](https://github.com/rustic-compiler/rustc_codegen_c/blob/main/src/type_of.rs): maps usize/isize to pointer-width integer types, scalar pairs to C structs, aggregates often to byte-array structs; scalar integers include 128-bit. Verify ABI, alignment, offsets and return-by-value behavior; aggregates represented by bytes may lack required alignment. Do not assume rustc FnAbi and GCC agree.
- [src/module.rs](https://github.com/rustic-compiler/rustc_codegen_c/blob/main/src/module.rs): C serialization inserts a common preamble and generated declarations. Good place for target-specific output and diagnostics.
- [src/c/preamble.c](https://github.com/rustic-compiler/rustc_codegen_c/blob/main/src/c/preamble.c): **concrete blocking issues**: unconditional error if no native __int128; pointer-width aliases handle 64 vs 32 only; TLS, weak symbols, setjmp and longjmp unwind path, math/atomic/host headers. Width-overflow helpers rely on widening 64 to 128. Replace or conditionally select a freestanding RSX preamble, not just a different CC executable. Do not use fake 128-bit or floating-point typedefs.
- Audit [src/builder.rs](https://github.com/rustic-compiler/rustc_codegen_c/blob/main/src/builder.rs), [src/consts.rs](https://github.com/rustic-compiler/rustc_codegen_c/blob/main/src/consts.rs), [src/intrinsic.rs](https://github.com/rustic-compiler/rustc_codegen_c/blob/main/src/intrinsic.rs), context.rs, types.rs, builtins.rs, allocator.rs, codegen-unit and link/export paths. These are work items, not proven correct.

### 3. Architecture and target contract

```text
Cargo / pinned rustc (host-only compiler)
    -> MIR / target-aware C codegen (Rustic fork)
    -> generated C + build manifest + exact symbols + native deps
    -> rsxcc -> xgcc -S -mdec-asm -> RSX assembly normalization
    -> macro11 -> .OBJ -> lbr11 .OLB as needed
    -> link11/TKB + START.OBJ + GCC.OLB + SYSLIB
    -> .TSK/.MAP -> rsxtest on RSX-11M-Plus
```

Keep rustc metadata and Cargo artifacts on host. Do not make MACRO-11 OBJ files pretend to be ELF objects. First prove a single build's complete generated-C export; if backend insists on host object/rlib formats or GNU link tools, add an explicit export stage that retains crate metadata separate from RSX object production. A mere linker wrapper cannot fix an incorrect ABI. Disable incremental/LTO/multicgu initially if necessary to control ownership and deduplication.

Target provisionally `pdp11-dec-rsx11m`: 8-bit bytes; 16-bit pointers including usize/isize; int16, long32, long long64, size_t16; panic abort; no OS threads/TLS; no native atomics claimed; no SIMD, dynamic linking, OS signals, floating point in MVP. Measure alignment for each scalar, array and aggregate with actual xgcc; ordinary word alignment is expected at 2 bytes. Define function ABI via source probes (return registers, stack layout, hidden sret, function-pointer representation). Compare to current GCC C ABI, not DEC C ABI. No assumption that Rust custom JSON is sufficient: rustc target spec, rustc_abi layout, target_arch cfg values and callconv dispatch may need patches in the paired fork. Use AVR/MSP430 as 16-bit precedents, not as substituted targets. Record target JSON/schema from pinned rustc; do not hard-code unverified JSON.

#### 3.1 Word order: first-class feasibility gate

PDP-11 GCC documents 32-bit integers high-word first with low byte first within each 16-bit word. For 0x12345678 native bytes are 34 12 78 56. Probe 64-bit order, pointer/function addresses, floating types (do not support until verified). Neither conventional LE nor BE Rust fully describes this. Rust's target endian affects constant evaluation, native byte conversion, validity, allocation bytes and optimizations *before* C is emitted.

Compare two approaches:
1. **Canonical Rust little-endian memory representation** for Rust storage, lower multibyte load/store and constants explicitly, convert at C/RSX crossings; scalar temporaries in GCC native representation. Requires a systematic distinction between Rust memory (including references, slices, memcpy, unions and relocations) and C-native memory. Explicit FFI wrapper types/serialized arrays for multibyte data. No silent reinterpretation.
2. **Native mixed-endian representation** by teaching rustc layout/const handling and backend about mixed endian. More invasive; may break assumptions in core and external crates. Audit transmute, const eval and cfg(target_endian), byte conversion routines and serialized allocations; document compatibility.

Choose one contract and enforce it. A restricted experimental MVP may use native C scalar arithmetic and explicitly encoded byte storage while rejecting representation-observing cases that are not yet proven. Do not call this general Rust or rely on user discipline for a safe language feature. Unsupported safe constructs must fail with a diagnostic, not miscompile. C arithmetic parity alone is insufficient. Compare target constant bytes and *runtime* bytes against a host reference with specified encoding. Test from/to_le_bytes, from/to_be_bytes, to_ne_bytes, transmute, static aggregates, pointers, relocations, packed fields, enum niches and repr(C). A mismatch is a release blocker for the affected language profile.

#### 3.2 Integer and memory semantics

- Generate target stdint/stddef/stdbool headers using verified GCC types, size and alignment assertions, 16-bit uintptr_t/size_t. Fix preamble pointer-width cases. Avoid hosted headers and _Thread_local/weak references. Panic-abort branch omits all unwind code; do not compile fake unwind stubs that allow a panic to resume.
- Scalar u8/u16/i16 arithmetic may promote differently on a 16-bit int compiler; enforce exact width, signedness, modulo semantics and overflow handling. C signed overflow, shift counts, signed minimum / -1, aliasing, pointer provenance and unsequenced side effects require explicit lowering. Do not replace Rust checked arithmetic with C UB; do not rely solely on -fwrapv.
- u32/i32 use existing GCC arithmetic helpers. Audit u64/i64 generated libgcc calls (including shifts, compare, conversion, multiplication and division). Add only required qualified helpers to GCC.OLB; test known-answer vectors on target.
- No native __int128 assumed; run xgcc predefines and compile probes. Implement true 128-bit operations using 16- or 32-bit limbs with signed and unsigned cases, or reject unsupported uses explicitly. Core/formatting/compiler_builtins may need i128 even for small applications. Remove unconditional preamble dependencies; avoid mock typedefs or truncation. 64-bit overflow tests should not require native 128-bit widening.
- Handle Rust bool validity, ZSTs and pointers to ZSTs, slice metadata, exact enum/niche layouts, function pointer vs data pointer, over-aligned objects; use compile-time size/offset checks for native C types. Packed/unaligned accesses must lower to byte ops/memcpy; PDP-11 word access at odd addresses can trap. Ensure volatile operations and compiler barriers mean what RSX asynchronous storage needs.
- No native atomic types advertised initially except explicitly demonstrated properties; never use volatile as atomic synchronization. AST exclusion or an executive-mediated implementation must be separately designed and qualified before atomics become available.
- Avoid compiler-generated code in writable/D-space. Verify all constant data/vtables sit in readable D-space for split I/D, including read-only psects.

### 4. Integration with rsx11m-tools

Preserve current ABI translation: GCC stack arguments, GCC register returns, R2-R5 callee saved; DEC C uses a caller result slot and SYSLIB FORTRAN-style argument vectors. Reuse adapters generated by mkadapt.py; external names from assembler map, e.g. `G$TIM`. Do not call raw DEC entries as extern "C". Probe long/pointer/struct return conventions both directions; initially restrict FFI to 16-bit scalars and pointers to known layouts. Use C shims with explicit asm names where Rust cannot name the target symbol directly.

#### 4.1 Cross-task symbol identity

RSX global names are six RAD50 characters; Rust's v0 mangled names and cross-crate generics exceed that limit. Reuse/generalize current C++ Z+5 base36 scheme, not DEC C truncation. Create a deterministic manifest of all defined/referenced names for a link unit or a reproducible global registry shared by libraries; reserve C/SYSLIB, C++ and runtime spaces. Map references, defs, vtables, relocations, library module names consistently. Detect collisions across modules and archives (including external libraries); deterministic resolution or hard failure, never silently alias. Preserve explicit foreign names. Include reverse map for PMD/map tools. Object module names and file names also have length constraints. Use static/private symbols only when not externally referenced, and ensure assembler local-name limits.

No COMDAT/ELF weak symbols assumed: single canonical ownership of generic functions/vtables/statics, explicit monomorphization decisions or link manifest deduplication with identical-definition verification. Test multiple crates and repeated use. Preserve existing C/C++ symbol mapping regression suite.

#### 4.2 Proposed changes (adapt to actual file tree)

- `tools/build-rustic-rsx.sh`: pinned rustc/backend and host toolchain, reproducibility; no target compiler binaries checked in.
- `tools/rsxrustc.py`: call backend export, record flags/source/dependencies, normalize names jointly with rsxcc, compile C units, emit manifest/object paths; --keep and --emit-c; delete partial build products on any error.
- `rust/`: target specification, source patches, preamble, generated raw FFI, runtime/shims, minimal Cargo example. Keep rustc sources as pinned external checkout/fork; do not vendor large code without a reason.
- `tools/mkcross.py`: optional Rust crate nodes; Cargo dep manifests and unambiguous linker order, GCC runtime/START included once. Extend build model after manual driver works. Support existing flat/split-I/D profiles. ODL support later; generated C unit partitioning is part of overlay build contract.
- `tests/rust/`: compile-only, host oracle, native RSX probes, model and rsxtest logs. `doc/rust11-user-guide.md`: actual support, limitations and workflow.
- Keep canonical system adapters in rsxlib. Generate bindings from rsxadapt.json/rsxdec.json where schemas provide sufficient type information; extend schemas with types, direction, optional arguments and ownership annotations as needed. Do not infer pointer lifetimes or semantics from arity.

Example *proposed* driver (establish actual names/flags during implementation):
```sh
python3 tools/rsxrustc.py examples/hello/Cargo.toml --emit-obj build/hello --keep
# Link objects with the existing mkcross/LINK11 model, START and GCC.OLB.
# Run the resulting model via existing rsxtest documented command.
```

### 5. Runtime and safe RSX crates

- `rsx11m-rt`: C/GCC startup entry MAIN with scalar status; one panic handler recording minimal diagnosis followed by an RSX exit/abort; no unwinding; memcpy/memmove/memset/memcmp; required arithmetic and compiler helpers. Initially no heap, optional bounded alloc later. Do not assume global destructor execution after task abort. Ensure entry and termination behavior from START.MAC actual code.
- `rsx11m-sys`: generated raw FFI, DPB/IOSB/task names, verified 16-bit type definitions, syntax wrappers over adapters. Separate DEC C runtime BQT mode and freestanding mode; do not mix profiles without adapter proof. Validate DSW submission vs IOSB completion vs network status.
- `rsx11m`: typed LUN/EFN leasing, terminal, event flags, timers, QIO, task refs; Result-style errors, no dynamic allocation. Rust Drop on normal scope exit is useful but not a substitute for verified cancellation/completion.
- `rsx-regis`: protocol-only drawing.
- `rsx-tcp`: BQTCP transport, leases, read/write operation state, independent TCP LUN or actual BQT handle. Reuse verified wrappers. Do not invent POSIX sockets if BQT interface differs.
- `rsx-x11-sys` and `rsx-x11`: X11RES via C/MACRO-11 shim. **X11RES generates protocol requests and parses replies only; client owns actual I/O, LUN/flags, context and buffers.** It does not need to own a TCP LUN. Separate TI and TCP resources; preserve ability to log via TI while X11 is open. Verify actual x11c transport and remove hard-coded collision there.

Safe asynchronous interface: do not make a stack-borrowed pending QIO safe merely by joining in Drop; safe Rust can forget/drop-leak guards. Start with synchronous operations or task-resident owned/pinned pool buffers and IOSBs retained by the operation registry independent of user handle. Only release after completion and any queued callback is quiesced. Dropping a token triggers cancellation or detaches a *still-owned* operation; forgetting it cannot expose a dangling buffer. Direct foreign async calls with arbitrary borrowed storage remain unsafe until a sound scoped API is proven. Exclusive device/LUN ownership if IO.KIL has LUN-wide effects. AST callbacks are tiny resident no-panic/no-unwind shims that defer work to normal task context. Do not let Rust or C++ unwinding cross the FFI boundary.

### 6. Power Toys: stackrs as peer of stackpp

Keep the C and C++ references unchanged except separately reviewed bug fixes. First app uses C game.c/keys.c/regis.c through qualified FFI like stackpp. Once compiler qualified, port logic and compare behavior; not a new game design.

```text
src/stackrs/
  Cargo.toml              # no_std, panic abort
  src/{main,options,play,scene,display,input}.rs
  src/{vt100,regis,x11}.rs
  src/{game,keys}.rs      # replace C modules only after hybrid baseline
tests/stackrs/             # shared deterministic input/output vectors
```

Map C++ interfaces Sink, Display, Input, Canvas to Rust traits; Scene implements dirty redraw; Options chooses backend. Prototype generics first for single-backend builds to simplify qualification; compare trait objects (expected two 16-bit pointers, verify) and enum dispatch after vtables work. Generic monomorphization can increase I-space; dynamic dispatch can simplify overlays. No mandatory heap.

Use same game loop for /VT, /REGIS, /X11. Choose VT100 first for ordinary terminal automation; ReGIS with RSXTERM TC.RGS enabled; X11 via existing client shim/X11RES and XQuartz. Support terminal-only build (no X11RES), full build (all three, requires X11RES), and optional standalone linked X11 code only if supported, not a separate source architecture. STACKX-style task may remain useful as separate deployment build while qualifying. The LUN 1 conflict is not intrinsic; select independent TI and TCP I/O resources. Check X11 library linkage and client memory/I/O lifetime independently.

Sibling overlays: factory entry autoloads selected backend; never switch siblings while a live object, drop glue, vtable, callback, pending I/O, or saved return context refers to the unloaded overlay. Keep all AST stubs and operation records resident. Put data/vtables in correct D-space; inspect maps/ODL. Initially link all code resident; distinguish split I/D support from overlay support. Test backend teardown before switching/reusing shared memory. Use six-character task names as local convention if desired; STACKRS source name is provisional (choose installed task name per TKB/MCR). Avoid overlays until baseline reproducible.

### 7. Milestones, gates and acceptance

| Phase | Deliverable / pass criterion |
|---|---|
| R0 | Record actual repos/revs and run unchanged GCC C/C++ baselines, TKB/LINK11 maps and existing native CCC oracle. Measure target layout; confirm Rustic host build and exported C. |
| R1 | Custom 16-bit target layout, no_core tiny controlled probes if needed; C preamble compiles under actual rsxcc. Reject unsupported representations, no false 32-bit pointer aliases. Basic scalar and pointer functions called by C on RSX. |
| R2 | Genuine no_std hello + cprobe using target core subset, panic abort, startup and symbol mapper; link .TSK; test both flat and split I/D. Prove no host libc/unwind/TLS imports. |
| R3 | Core and semantic qualification: math including checked/wrapping/overflow, casts, wide integers, constants and native/explicit endian, aggregate layout, slices, enums/niches, generic instantiation and FFI. Document restricted features and blockers. |
| R4 | Raw bindings and safe minimal RSX API; hello clock/terminal, ttio and ttprb; test cancellation and mixed C/Rust boundary. |
| R5 | Stackrs hybrid VT100, then native Rust rules/keys/scene. Host differential and RSX terminal acceptance. |
| R6 | ReGIS, X11 full build and transport separation, separate terminal-only link; XQuartz test, LUN independence, split I/D. |
| R7 | Trait/vtable and ODL overlay placement qualification. Add Cargo/mkcross build model and regression pipeline; install/package only after stable. |
| R8 | Optional alloc, file I/O, args, BQTCP network utilities, wider core/crate support. No full std until justified. |

R1 is go/no-go: if preamble masks deeper inability to support 16-bit rustc ABI, or endian contract cannot be made safe, stop and report the exact failures and evaluate alternative backend. Do not hide failures by targeting a 32-bit architecture and compiling with 16-bit GCC. R2/R3 must distinguish experimental narrow profile from general Rust.

#### Test matrix

- C↔Rust ABI: 0/1/many arguments, sign extension, pointers, function pointers, callbacks, u32/u64 by value once qualified, size/offsetof, struct returns, repr(C), packed field bytes, static relocations. Cross-crate repeated generic, trait vtable, native external RAD50 collision. Intentional unsupported construct must fail build.
- Exhaustive u8 arithmetic and representative u16 boundaries; random deterministic u32/u64/128 software vectors; signed min/max, shift 0/width-1, overflow checks, set of deliberate panic tests in isolated tasks. Host compare numeric values and exact target bytes per declared endian contract.
- Fuzz small deterministic game move/collision/rotation sequences and fragmented arrow-key packets; compare game-state serialization and output byte-for-byte against C/C++ or semantic render commands where renderer differs. ReGIS initial/dirty refresh and VT100 cursor state. Input and timer simultaneous readiness, cleanup after early exit, non-ReGIS refusal, X11 close.
- Repeated resource acquisition/cancel/release; EFN/LUN conflict and reuse, rejected QIO, completed/cancel race, no pending callback to freed buffer. TI output works with live X11 transport.
- Map budget per task: root/resident code bytes, overlay maxima, D-space bytes, stack high-water, heap/pool occupancy; compare DEC C, GCC C, GCC C++, Rust generated C. Report game update time and terminal latency on same configuration. No invented performance targets: measure baseline then agree acceptable regression.
- Every test records host/target commit, optimization, task ID/ODL flags, expected and observed results. Submit minimal repros upstream where possible.

### 8. Practical references and constraints

- GCC [PDP-11 options](https://gcc.gnu.org/onlinedocs/gcc/PDP-11-Options.html).
- Rust [custom targets](https://doc.rust-lang.org/rustc/targets/custom.html), [target specs source](https://github.com/rust-lang/rust/tree/master/compiler/rustc_target/src/spec), [Rust type layout](https://doc.rust-lang.org/reference/type-layout.html), [behavior considered undefined](https://doc.rust-lang.org/reference/behavior-considered-undefined.html), [mem::forget safety](https://doc.rust-lang.org/core/mem/fn.forget.html).
- The RSX-11M-PLUS Executive Reference and the Task Builder manual (OCR text). Use exact target macros/libraries and native oracle; do not commit harvested DEC proprietary headers/objects. Respect upstream licenses and record patches.
- Original user requirement: optimize reuse of rsx11m-tools and Power Toys. This document is a design handoff based on the inspected project documentation and selected upstream source; no compiler build or target execution was performed in producing it. Work against pinned current source, validate proposed interfaces, and update assumptions with evidence.

## References

- Rustic: [rustic-compiler/rustc_codegen_c](https://github.com/rustic-compiler/rustc_codegen_c) (the C backend) and its paired compiler fork [rustic-compiler/rust](https://github.com/rustic-compiler/rust).
- The independent [rust-lang/rustc_codegen_c](https://github.com/rust-lang/rustc_codegen_c) (the upstream experiment; not used).
- The Rust compiler target specifications: <https://github.com/rust-lang/rust/tree/master/compiler/rustc_target/src/spec>.
- RSX-11M-PLUS Task Builder Manual (task image, overlays, libraries) and Executive Reference Manual.
- `rust/README.md`: the pinned revisions, build steps and gate results of this repository.
