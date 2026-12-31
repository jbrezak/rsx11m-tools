# rust/ - the rustc_codegen_c path for RSX-11M-Plus

PoC scaffolding for the Rust cross-development path described in
`doc/rust11-toolchain-design.md`.  Everything rustc_codegen_c-specific
lives here, peer to `tools/`, `tests/` and `doc/`.

**Naming:** the codegen backend is [rustc_codegen_c](https://github.com/rustic-compiler/rustc_codegen_c)
(project "Rustic"); its paired rustc fork is [rustic-compiler/rust](https://github.com/rustic-compiler/rust).
The independent [rust-lang/rustc_codegen_c](https://github.com/rust-lang/rustc_codegen_c) is a
reference only, not interchangeable.  Do not conflate the two.

## Status

**R7a - trait objects / vtables qualified (2026-12-29).**  `rust/dynprobe/`
is the tree's first crate to emit a vtable: a `&dyn Trait` probe in the
cguprobe's discipline, gated on The target flat + split I/D (`rust.dynp` /
`rust.dynpi`, 6/6 known-answer checks; the full suite re-ran 14/14).  The
core subset gained the `unsize` / `coerce_unsized` / `dispatch_from_dyn`
lang items and their reference impls - without `dispatch_from_dyn` every
`&self` method is E0038 ("self parameter cannot be dispatched on",
`rustc_trait_selection/src/traits/dyn_compatibility.rs`).  The prior
analysis's symbol-name hazard did **not** manifest: vtables are
module-local `static const struct { unsigned char f0[6]; void *f1; ... }
_bytesN` (drop-glue/size/align header + method pointers), never the
predicted `_RV`/`_RC`/`_RT` globals, so `rsxcc.RUST_MANGLED` needs no
change - the `_RNvX`/`_RNvXs_` method shims already match it, and the
`_bytesN` vtables are local statics that never enter the symbol map.
`&dyn Trait` is two 16-bit words (data + vtable); dispatch loads the
method pointer at vtable+6 (`&self`) / vtable+8 (`&mut self`).  The
vtables land in D-space (`$READO`, RO) on both image shapes.  See the
"R7a / the dyn probe" section.

**rsx11m-rt + the unit-partitioning probe (2026-12-29).**  The run-time
tier factored out of its four hand copies into `rust/rsx11m-rt/`
(`putline` + the `G$WTQ` extern + the `#[panic_handler]`; the deferred
exit half landed the same day - see the "rsx11m-rt + the cguprobe
gate" section), and `rust/cguprobe/` became
the tree's first real dependency consumer and the `-Ccodegen-units`
qualification.  The extern bridge works (`--extern rsx11m_rt=<rmeta>`,
with `-L dependency=` for the dependency's own deps - rustc's
`--extern` is direct-only), a bin crate whose only panic handler lives
in an extern lib compiles (the weak-lang-item mechanism),
`-Ccodegen-units=2` survives the backend's pdp11 export (two C units,
each global defined in exactly one, cross-unit calls link), and the
title collision the driver's C-filename-derived titles produce is real
but cosmetic (macro11/link11 don't object).  See the "rsx11m-rt +
cguprobe" section.

**Phase C / R5 first half - stackrs M1 GATE PASSED (2026-12-28).**  The
first application on the path: **stackrs**, the Rust port of the
stackpp powertoy - hybrid VT100 baseline, the game rules and key
decoder the shared C modules from powertoys `src/tetris` behind
qualified FFI, the terminal/display/scene/play loop in Rust.  Crate at
`~/Source/rsx11m-powertoys/src/stackrs/`; harness at `tests/stackrs/` (in rsx11m-powertoys)
(`build.sh`, `STACKRS.TKB`, `stackrs.build.json`, `run.sh`).  On The target:
**2/2** - `stackrs_vt100` + `stackrs_vt100_id` printed `SR-LAY ok`
(the M1 layout qualification: the repr(C) mirror matches C's
sizeof/offsetof), then the STACKLIGHT/SCORE/LEVEL/ROWS/INCOMING
frames, and `q` exited cleanly; flat + split I/D.  The core subset
gained `Result<T,E>` (host-verified, r4probe smoke); the probe suite
re-ran **8/8** the same day, unaffected.  Two findings live in the
"stackrs" section below: the monomorphized `main` frame size vs the
TKB `STACK`, and the `-D unnecessary_transmute` enforcement flag -
inert under that underscore name (E0602), renamed to the real builtin
`unnecessary-transmutes` and re-validated 2026-12-29 (open item
6 corrected there).

**M2 - the build driver landed (2026-12-28).**  `tools/rsxrustc.py`
(handoff 4.2) now runs the crate leg: Cargo.toml -> qualified-profile
rustc C export -> rsxcc units -> `rsxrustc.json` manifest (flags,
dependencies, and a symbol map normalized jointly with rsxcc).
`tests/stackrs/build.sh` switched to it, and the rebuilt images are
**byte-identical** to the M1 gate's - stronger than the run-compare
the milestone asked for.  See the "stackrs" section.

**M3 - the rules went native (2026-12-28).**  `game.rs`/`keys.rs` are
now native Rust ports of powertoys `src/tetris` `game.c`/`keys.c`
(the C modules stay as the host-differential oracle), and the host
differential landed in powertoys `tests/stackrs/`: shared vectors
(bag determinism, wall collision, rotation kicks, pause/tick, the
portable.c two-line-clear and top-out fixtures, fragmented key
packets) replayed through both a clang/sanitizers C oracle and the
crate's logic tier compiled natively - **byte-identical 2380-line
traces**, plus a recording-Display scene smoke.  The differential
earned its keep on the first run: it caught a real port bug (spawn's
`over = !fits(...)` lost its negation) before any image was built.
The FFI and the `SR-LAY` layout pair went away with it; the image
links crate + core only.  On The target: **2/2** re-passed with the native
rules (flat + split I/D, clean `q` exit, no traps); the probe suite
re-ran **8/8**.  See the "stackrs" section.

**M4 - the ABI probe qualified the 32-bit surface (2026-12-28).**  The
abiprobe (`rust/abiprobe/`) is the known-answer qualification the
handoff (line 81) asked for and R3 never ran: 32-bit arithmetic had
only been exercised through the wide-intermediate pattern, never
known-answer verified on target.  Forty-six vectors across ten check
groups - wrapping mul/add/sub, the stackrs LCG chain (mixed u32/i16
arguments), divide/remainder with variable divisors, shifts, sign
extension (i16 -> u32) and truncation (u32 -> i16), and a
three-argument fused shape - each checked twice against a hardcoded
host-computed expected value: the C side computes the same operation
in `unsigned long` and the Rust side calls the exported function, so a
shared bug in the lowered helpers cannot pass by agreeing with
itself.  On The target: `run abi` and `run abii` printed `RUST ABIPROBE
..........` (10/10), flat + split I/D.  The generated C confirms the
lowering the link map only implied: same-type ops stay 32-bit, the
LCG's ULL-constant multiply truncates on store, and every helper
resolves to the 32-bit G$ services (G$MLL/G$DVL/G$MDL/...) - no 64-bit
helpers anywhere.  The full probe suite re-ran **10/10** the same day.

**Phase C / R4 GATE PASSED (2026-12-27).**  The R4 probe (raw bindings
+ safe minimal RSX API: clock, terminal, cancellation, mixed C/Rust
boundary; 16 checks, flat + split I/D) builds end-to-end through the
extended core subset and **ran on The target**: `run r4pb` and `run r4pbi`
printed `RSX R4PROBE ................` (16/16) - the first run's two
failures (raw ASNLUN, safe open) were traced to ASNLUN's
request-semantics LUN argument and fixed with a LUN lease (scan
4..=7).  The R3 regression re-ran 17/17 on both images the same day,
and all four gates (hello, cprobe, r3probe, r4probe - flat + split
I/D) are now wired as an rsxtest model: `tests/rust/run.sh` ran the
full suite **8/8** on The target (2026-12-28).  R4 also resolved the
word-order contract at MVP level (open item 6: contract chosen and
measured; the enforcement lint flag was later found inert under its
underscore name, renamed to the real builtin and re-validated
2026-12-29 - see the "stackrs" section and open item 6) and closed
open item 1
(`tools/build-rustic-rsx.sh` written and validated).  See "R4
findings".

**Phase C / R3 GATE PASSED (2026-12-27).**  The R3 probe (core and
semantic qualification: checked/wrapping arithmetic, casts, wide
integers, constants, aggregate layout, slices, enums/niches, generic
instantiation, FFI) built end-to-end (core-subset rmeta -> rustc C
backend -> rsxcc -> macro11 -> link11) and **ran on The target**: `run r3pb`
and `run r3pbi` printed `RUST R3PROBE .................` (17/17) -
flat and split I/D.  Qualifying the generated C against the R3
checklist surfaced one real backend bug: at the default `-Os` GCC's
ext-dce pass miscompiled a checked `u16` multiply - it stripped a
zero-extension whose upper bits were live, and a fused multiply then
read the dirty PDP-11 register container (see "R3 findings").  Fixed
with a one-hunk patch to the generic `gcc/ext-dce.cc` of the GCC source tree
(`gcc-pdp11-exdce-ashift.patch`); a self-contained differential test
(`dif3`) confirms the corrected `-Os` codegen on target.  See "R3
findings" (and "R2 findings" / "R1 findings" for the earlier gates,
which passed the same day).

## Pinned revisions (2026-12-26)

| repo | ref | commit | notes |
|---|---|---|---|
| [rustic-compiler/rust](https://github.com/rustic-compiler/rust) | branch `rustic-1.94.1` | `eb91ef4252f68b3d327a1816b1de1a6c59325372` + the two patches in `rustic-patches/` (applied by `tools/build-rustic-rsx.sh`; as local commits `96ce3598323`, `e05a0ffbb15`) | rustc 1.94.1 + "feat: add rustic rustc_codegen_c".  `main` tracks upstream (1.96.0) and does NOT contain the integration - use this branch.  Local commits: `96ce3598323` - `rustc_target/src/callconv/pdp11.rs` + dispatch arm, the PDP-11 C-ABI lowering (R1 findings); `e05a0ffbb15` - `rustc_metadata/src/dependency_format.rs` reports no host link dependencies for pdp11 (R2 findings). |
| [jbrezak/rustc_codegen_c](https://github.com/jbrezak/rustc_codegen_c) (fork of rustic-compiler/rustc_codegen_c) | branch `rsx11-pdp11` | `0ac61b7` = `6731c737...` + 6 commits | tag `release-1.94.1-2` is `6731c73`; local commits on top: `199c1fb` (ptr_mask), `478fbd9` (Mach-O asm labels), `5f5e684` (RSX target support: preamble selection, pdp11 compile/link gates, `src/c/rsx_preamble.c`), `5888716` (rmeta retention for RSX targets), `e6b2085` (pdp11 const/static codegen: 16-bit pointer initializers, conditional `#pragma pack` so symbol-bearing initializers compile, preamble newline guard), `1e679f0` (approach-2 word-order: const/static alloc images re-encoded to the native pdp11 scalar layout - high word first, LE within word; gated to pdp11 targets and plain-item HIR nodes; known-answer check `rust/wordorder/check.sh`). The branch carries the same six changes under rewritten hashes (`855752e`, `be85c2e`, `d7200f1`, `a601c43`, `1c60fc1`, `0ac61b7`; the commit messages and comments no longer name the lab target), so the hashes above are those of the earlier local history. No patch has been submitted upstream. |

Checkouts live outside both git repos at `~/Source/rustic/{rust,rustc_codegen_c}`
(handoff: "keep rustc sources as pinned external checkout; do not vendor large
code").  Build layout per the backend README: symlink
`rust/compiler/rustc_codegen_c -> ../../rustc_codegen_c`, plus a
`bootstrap.toml` at the rust root (`[llvm] download-ci-llvm = false`,
`[rust] codegen-backends = ["c"]`);
build with `./compiler/rustc_codegen_c/y build --stage=2 compiler library`
(`y` wraps `./x`, disabling SIMD in build scripts), then
`rustup toolchain link rustic build/host/stage2`.

**CI-LLVM workaround (2026-12-26).**  The backend README says
`download-ci-llvm = true`, but the artifact for this tree's LLVM sha
(`409dedce...`, `rust-dev-1.94.1-aarch64-apple-darwin.tar.xz`) has been
pruned from ci-artifacts.rust-lang.org (404 on both buckets).  It is not
needed: with `codegen-backends = ["c"]`, `llvm_enabled` is false
(`config.rs: enabled_codegen_backends`), so `rustc_codegen_llvm` is never
compiled and no LLVM step is in the build plan.  The only thing that pulled
the pruned artifact was the stage-0 sysroot packaging path
(`Sysroot::run -> dist::maybe_install_llvm_target -> llvm_link_shared()`,
confirmed by backtrace), which probes CI-LLVM whenever `llvm_from_ci` is
true regardless of `llvm_enabled`.  `download-ci-llvm = false` makes that
probe a no-op; no LLVM source build is required.

**Local backend patches (2026-12-27).**

*`ptr_mask` intrinsic.*  Host `std` on
macOS ICEs without it: the queue-based sync primitives
(`library/std/src/sys/sync/{once,rwlock}/queue.rs`, compiled on macOS but not
on Linux, which uses futexes) call `Ptr::mask()` -> `intrinsics::ptr_mask`,
a bodyless intrinsic that neither the shared rustc_codegen_ssa match nor the
backend's own match implemented, so `block.rs` hit its
"must be overridden by codegen backend" bug.  The fork's CI is Linux-only
(green on this exact commit), so the gap was never hit upstream.  Patch:
`rustc_codegen_c/src/intrinsic.rs` gains a `sym::ptr_mask` arm emitting
`(T *)((uintptr_t)ptr & (uintptr_t)mask)` via the backend's `PtrWidth`
machinery (pointer-width-correct, so also right for the 16-bit PDP-11
target).

*Mach-O `__asm__` labels.*  Host `std` then fails to link on macOS: libc
declares `realpath`/`syslog` with `link_name = "...$DARWIN_EXTSN"`, and the
backend emitted `__asm__("realpath$DARWIN_EXTSN")` verbatim.  C asm labels
bypass the leading underscore that Mach-O symbols carry (`__asm__` labels
replace, not supplement, the compiler's naming), while libSystem exports
`_realpath$DARWIN_EXTSN`; the LLVM backend never hits this because LLVM
prepends the underscore itself.  Patch: `context.rs` `asm_label()` becomes a
method that prepends `_` when `tcx.sess.target.binary_format` is `MachO`
(names already starting with `_` are left alone); five call sites
(`context.rs` x4, `consts.rs` x1) switch to `self.asm_label`.  Verified
empirically before patching: a minimal C file compiled with the backend's
flags produces `U _realpath$DARWIN_EXTSN` and links, while the backend's
generated object had `U realpath$DARWIN_EXTSN` (no underscore) and did not.

*Rust rmeta retention (R2).*  The backend produced no crate metadata at
all - only C - so no crate could consume another and a `#![no_std]`
cross-build could not compile (implicit `extern crate core` -> E0463).
`link()` now writes `metadata.full()` to the `OutputType::Metadata` path
for `pdp11` when any crate type `has_metadata()` (Rlib/Dylib/ProcMacro),
exactly where `--emit=metadata` would put it; the host Makefile/link stay
skipped (local commit `5888716`).  Paired fork change `e05a0ffbb15`:
`rustc_metadata::dependency_format::calculate` returns no link
dependencies for pdp11 - rustc never links these targets, and its rlib
demand broke bin builds (R2 findings).

All three are local changes on top of the pinned `6731c73`; the first two
are worth upstreaming to rustic-compiler/rustc_codegen_c (the fork's CI
is Linux-only, which is why neither gap was caught upstream), and the
rmeta retention rides along with the RSX target support.

**Phase B gate findings (2026-12-27).**  Trivial `#![no_std]` program, host
target: `rustup run rustic rustc --edition 2021 -Cpanic=abort
-Cdefault-linker-libraries` with `RUSTC_CSOURCES_DIR` set.

- C export works: one `.c` per CGU (`main_<hash>-cgu_0.c`) plus
  `native_stubs.c` (host-oriented stack-switching fallbacks; not needed for
  RSX).  Export happens during codegen, so the files survive a later link
  failure - `build.sh` stage 1 relies on that.
- The built executable runs; exit value matches the stable+LLVM build.
- `-Cdefault-linker-libraries` is required for core-only host links: rustc
  passes `-nodefaultlibs` (target-spec `no_default_libraries`, default true)
  and macOS ld rejects dynamic executables without libSystem; the C
  backend's `abort()` is a real libc call, unlike LLVM's trap instruction.
  Stable rustc 1.101 fails the same way on this host - environmental, not a
  fork issue.  Moot for the PDP-11 path (link11 does the final link).
- Generated C inspected: `int32_t main(void)` and `static uint32_t
  _RNv...helper(uint32_t)` (FnAbi and `#pragma weak main` correct); Rust v0
  mangled names are C-safe as-is (no `__asm__` labels); checked arithmetic
  lowers to preamble helpers (`__rustc_add_overflow_usize`), and the
  preamble typedefs `__rustc_usize` as 32-bit whenever `UINTPTR_MAX != 64`
  - open item 3 (preamble replacement) is confirmed mandatory for 16-bit
  pointers, and the RSX preamble must provide the overflow helpers (or the
  build must avoid checked arithmetic).

Backend selection mechanism (verified in source): bootstrap bakes
`CFG_DEFAULT_CODEGEN_BACKEND` into the rustc binary from the enabled
backends, so a `codegen-backends = ["c"]` build defaults to the C backend;
`-Zcodegen-backend=c` also selects it explicitly
(`compiler/rustc_interface/src/util.rs: get_codegen_backend`).

C export route (verified in `src/write.rs`): at link time the backend
emits `csources/<module>.c` per module (redirect with `RUSTC_CSOURCES_DIR`),
`native_stubs.c`, and a generated `Makefile`.  The generated Makefile is
host-oriented (hardcodes `-lpthread -ldl -lm`); the RSX path must bypass it
and feed the `.c` files to `rsxcc.py` directly.

## Phase C / R1 findings (2026-12-27)

*Target spec - no Arch enum patch needed.*  The draft `target.json` claimed
the fork "must add a `pdp11` Arch variant before this spec loads".  False
against the pinned source: `target_spec_enum!` gives every spec enum an
`Other(StaticCow<str>)` escape-hatch variant with **infallible** `FromStr`
(`compiler/rustc_target/src/lib.rs`), so `"arch": "pdp11"` parses as
`Arch::Other("pdp11")`; the `target_arch` cfg works through
`Arch::desc_symbol()` (`Other(name)` interns the name), and rustc_abi
explicitly supports 16-bit pointers (`TargetDataLayout::obj_size_bound` has
a `16 => 1 << 15` arm).  `target.json` was rewritten against the real
`TargetSpecJson` schema (serde kebab-case, `deny_unknown_fields`): required
fields are `llvm-target`, `target-pointer-width`, `data-layout`, `arch`;
`target-endian`/`target-c-int-width`/`c-enum-min-bits`/`os`/`vendor`/
`relocation-model`/`dynamic-linking`/`executables` are the real optional
names.  rustc accepts the spec (first probe run got past target loading).

*Fork patch #1 - PDP-11 C-ABI lowering (required).*  Monomorphization ICEs
with `no lowering implemented for pdp11` at `rustc_target/src/callconv/mod.rs`
(`Arch::Other(_)` panics in the C-ABI dispatch).  Added
`callconv/pdp11.rs` (modeled on m68k, the simplest stack-argument ABI):
scalars/pointers keep the `ArgAbi::new` Direct default, aggregates pass
indirectly, unsized left alone.  This is sound for the C backend because
the backend emits plain C and delegates the actual machine ABI to xgcc
(`Builder::call` uses FnAbi only for sret stripping and bool casts;
`type_of::fn_abi_to_c_type` for C type rendering).  Register/stack
placement, sub-word widening (i8/u8) and struct return conventions are
follow-up work - handoff 4 restricts R1 FFI to 16-bit scalars and pointers
anyway.  `adjust_for_rust_abi` already has a safe `_ => {}` fallback.

*Backend RSX changes (local commit `5f5e684`).*  `module.rs`: `HOST_PREAMBLE` /
`RSX_PREAMBLE` consts + `preamble_for_arch(arch_desc)`, selected in
`CodegenCx::new` and `codegen_allocator` by `tcx.sess.target.arch.desc()`.
`write.rs`: the csources export moved *before* the host compile, and for
`target_arch == "pdp11"` the host `cc` invocation is skipped entirely
(`object: None`) - the C export is the artifact.  `lib.rs::link`: for pdp11,
skips the Makefile/`native_stubs.c`/unwind-exports/`link_binary` with a
note on stderr (exit 0).  (This also fixes the `csources/` glob pollution
`hello/build.sh` would otherwise hit.)

*xgcc measurements (GCC 16.2.0, `-m45 -mint16`, 2026-12-27).*  Sizes: char
1, short/int 2, long 4, long long 8, pointer 2.  Alignments: char 1;
short/int/long/long long/pointer/float all 2 (word) - hence the corrected
data-layout `e-p:16:16-i8:8-i16:16-i32:16-i64:16-a:16` (the draft's
32-bit i32/i64 alignments were wrong).  Word order: `0x12345678` stores as
words `0x1234` then `0x5678` (**high word first**), confirmed for 64-bit
too (GCC `-mdec-asm` prints `.word` values in octal).  Rust sees plain
"little" endian: single-word values (<= 16 bits) agree; multi-word scalars
in Rust *memory* would be low-word-first vs GCC high-word-first.  R1 keeps
values in native C scalars (no rustc byte interpretation); the memory
representation contract stays an R3 gate (open item 6).

*no_core lang items (probe).*  A `#![no_core]` crate must declare what rustc
implicitly requires.  Working set, all following the compiler's own
minicore (`tests/auxiliary/minicore.rs` in the rustc test suite): the sized chain
`pointee_sized`/`meta_sized`/`sized` (current rustc splits Sized into three
lang items; `PointeeSized` bounds are stripped during lowering, but the
lang item must exist because bounds lowering requires it); operator traits
`add`/`sub`/`mul` in the exact minicore shape (`E0718`: one generic
argument `Rhs = Self` + `type Output`) with **dummy impls** - primitive
arithmetic lowers to MIR binops and never calls through the trait, so the
impl bodies (`loop {}`) are dead code; and `copy` with explicit impls for
the scalars used (current rustc's builtin copy rules deliberately exclude
integers - "Implementations provided in libcore").  The fork is
stable-channel, so `#![feature(no_core, lang_items)]` needs
`RUSTC_BOOTSTRAP=1` (build.sh sets it).  build-std is cargo-only and the
sysroot has no core rlib for this target yet - R2 builds one for hello.

*Probe build loop lesson.*  `sh build.sh 2>&1 | tail` reports tail's exit
status, not the build's - always redirect to a log and check `$?`
(`> /tmp/probe_build.log 2>&1; echo EXIT=$?`).

*R1 gate result (2026-12-27).*  `probe/build.sh` runs the whole chain and
`run rspb2` on The target printed `RUST R1 PROBE ........` - 8/8 checks.
Generated-C qualification (the R1 artifact review): RSX preamble present
(`__RSX_PREAMBLE`, `__rustc_usize` = `uint16_t`, overflow helpers aliased
to the i16/u16 forms); signatures `int16_t rpaddw(int16_t, int16_t)`,
`int32_t rpaddl(int32_t, int32_t)`, `__rustc_usize rptop(void *)`; bodies
are plain C (`_arg0 + _arg1`, `*(int16_t *)_arg0`, `(__rustc_usize)_arg0`);
zero v0-mangled names reach the C (blanket generic operator impls are never
monomorphized).  The link map resolves START + RSPRB.OBJ + R1MAIN.OBJ +
G$WTQ + SYSLIB with no undefined symbols.

*The target share copy quirk (empirical).*  Files copied into the SMB share
(`~/net/target.lb` = the target's disk) must get an explicit **lowercase**
destination name: `cp build/RSPRB.TSK ~/net/target.lb/scratch/rspb.tsk`.
The first attempt kept the source's uppercase basename and the file landed
on the target visible to `dir *.tsk` scans but *not* name-lookupable (`dir
rspb.tsk` -> "No such file(s)", `pip`/`run` same); a re-copy as
`rspb2.tsk` was name-lookupable immediately.  The task's internal name
comes from the TKB (`TASK=RSPRB`), not the disk filename, so the disk name
is free.  Contiguity: SMB-copied .TSK files lack the `C` flag - run
`pip /co=<name>` first (creates the `;2` contiguous version), then `run`.

## Phase C / R2 findings (2026-12-27)

*R2 gate result.*  All four images ran on The target (PDP-11/70, RSX-11M-Plus):
`run rshlo` / `run rshloi` -> `RUST HELLO` (one `$QIO$WC` write to TI:),
`run cprobe` / `run cprobei` -> `RUST CPROBE ........` (8/8 - the R1
scalar/pointer set re-expressed as a genuine `#![no_std]` crate).  The R1
probe was rebuilt against the patched toolchain and re-ran clean
(`RUST R1 PROBE ........`) - no regression from the rmeta/dependency-format
patches or the rsxcc mapper change.

*Metadata/code split (handoff section 3).*  "Retain crate metadata
separate from RSX object production" now has both halves: rustc consumes
each dependency's `.rmeta` for type-checking while the code lives in the
exported C that rsxcc -> macro11 -> link11 links into the task image.
Two patches made this work for a `#![no_std]` graph: the backend writes
the rmeta (see "Local backend patches"), and the fork's
`dependency_format::calculate` stops demanding rlib artifacts for pdp11
(bin crates otherwise hit RlibRequired: Executable -> Linkage::Static
when `!prefer_dynamic`, and the C backend never produces rlibs).

*Core subset (`rust/core`).*  Compiled `--crate-name core` under
`#![no_core]` + `RUSTC_BOOTSTRAP=1` (unstable features on the
stable-channel toolchain), so downstream crates are genuine `#![no_std]` -
no gates, no bootstrap - resolving `core::` against the subset's rmeta.
The minicore pattern (`tests/auxiliary/minicore.rs`) scaled to what R2
uses; the subset owns every lang item (a downstream redefinition is
E0152): the sized chain (`pointee_sized`/`meta_sized`/`sized`),
`legacy_receiver` (+ impls for `&T`/`&mut T`, required for `&self` trait
methods like `PartialEq::eq`), `copy` (explicit integer impls - builtin
copy rules exclude integers - plus the array impl, which is *not*
builtin), `sync` (an `unsafe auto trait`; `auto_traits` is unstable in
this rustc), an empty `drop_in_place` (required once any drop glue is
generated), `eq` (PartialEq's lang name is `eq`, not `partial_eq`),
`add`/`sub`/`mul` (Exact(1), `Rhs = Self` + `type Output`) and
`not`/`neg` (Exact(0)), the `panic_info` struct (exactly one lifetime
parameter - the shape `#[panic_handler]` signatures are checked
against), and the prelude.  The operator traits keep R1's blanket-generic
dummy-impl shape: concrete impls are codegen'd even when never called,
blanket generics never reach the C.  Full library/core qualification
(i128, fmt, atomics) is R3 territory.

*compiler_builtins placeholder (`rust/builtins`).*  `creader.rs` injects
a `compiler_builtins` dependency into every `#![no_std]` non-`no_core`
crate graph; a missing crate is a hard E0463 and the sysroot carries none
for this target.  An empty crate carrying `#![compiler_builtins]`
(permanently unstable - feature gate + bootstrap to build) satisfies the
injection; the flag is encoded in the rmeta root.  rustc pulls no symbols
from it: the C-level `memcpy`/`memset`/`memmove`/`memcmp`/`abort` come
from the RSX preamble's externs and GCC.OLB.

*Edition-keyed prelude.*  `#![no_std]` injects `use
core::prelude::<edition>::*` - the module name is `rust_2015`/`rust_2018`/
`rust_2021`/`rust_2024`/`rust_future`, not `v1`
(standard_library_imports).  The subset provides `v1` plus every edition
alias globbing it; the R2 crates use no prelude items, so all are
deliberately empty.

*hello: entry, QIO, link_name.*  `#[no_mangle] pub extern "C" fn main() ->
i16` is the task entry directly - START.OBJ does `JSR PC,MAIN` and ignores
the return status (EMT 377 after atexit/ctors) - so the i16 return in R0
follows the GCC PDP-11 C ABI convention, verified by execution (open item
5's R2 check).  The TI: write mirrors `tests/gcc/hello.c`: a `$QIO$WC`
function word (`0o400`), LUN 1, EF 1, null-DPB sentinel, IOSB + 6-word
parameter block, all through `#[link_name = "G$WTQ"]`.  **Open item 4
resolved:** propagation verified end-to-end - rustc emits `void G_WTQ(...)
__asm__("G$WTQ")`, the object carries `G$WTQ`, and RSHLO.MAP resolves it
against SYSLIB.  The `#[panic_handler]` writes `RUST PANIC` through the
same putline path and then spins (`loop {}`); a clean RSX exit is R4's
rsx11m-rt work (G$EXT/C$EXIT is a different run-time profile).  hello and
cprobe build with `-Cpanic=abort -Coverflow-checks=off`: no unwinding
tables, no checked-arithmetic helpers (R3 territory).

*Symbol mapper (rsxcc.py).*  Rust v0 mangled names (`_R[NI]...`, RFC 2603)
exceed the six-character RAD50 global space and would collide under
`dec_name` truncation (`.RNVC...` prefixes share their first six
characters), so they get the same treatment as C++ mangled names: `Z` +
five base-36 digits of the hash (handoff 4.1), collisions hard-fail via
the back-map, and every `.mac` carries the reverse-map comments
(`; Z3SSXB = _RNvCs6lCm1F7LG6C_4main7putline`).  Unlike the C++ forms they
are scanned unconditionally - no C identifier in this pipeline starts with
`_RN`/`_RI`.  GCC `.constprop.0` clones keep their raw dotted local labels
(the regex stops at `.`), same as the existing C++ path; macro11/link11
accept them.  Four hashes verified in RSHLO.MAC.

*Split I/D.*  Each build links twice: flat (`.tkb`) and ID (`.tki` derived
by sed - `NAMEI.TSK,NAMEI.MAP=` + `TASK=NAME[:5]I` - then `link11 --id`,
the `tests/gcc` convention).  The ID maps confirm the expected placement:
code in `$CODEI`, data/statics in `$READW`/`$READO` (readable D-space -
hello's LINE strings landed in `$READW`).  Both variants ran on target.

*Map budget note.*  RSHLO pulls the SYSLIB STRING module (~632 words:
MEMSET etc.) because `iosb: [i16; 2] = [0; 2]` lowers to a `memset` call
in the generated C.  Harmless at this size, but a real-image budget item
for R3+ (zero-init idioms, or a preamble memset that does not drag STRING
in).  CPROBE pulls no STRING.

*No host libc/unwind/TLS imports (R2 proof).*  Grepping the generated C
for libc/unwind/TLS symbols finds only preamble-comment mentions of
setjmp/longjmp (the preamble does not call them); both link maps resolve
with no undefined symbols and no host-runtime references; the panic path
is a pure spin loop with no unwind tables (`-Cpanic=abort`).

## Phase C / R3 findings (2026-12-27)

R3 qualified the generated C for core semantics: checked and wrapping
arithmetic (the `__rustc_{add,sub,mul}_overflow_*` preamble helpers),
casts, wide integers (i32/i64 via the `long` pair), constants, the
endian contract, aggregate layout (`struct _S8` Option niches), slices,
enums, generic instantiation, and FFI.  The probe (`r3probe`) exercises
17 checks; `run r3pb` / `run r3pbi` printed `RUST R3PROBE
.................` (17/17) - flat and split I/D.

*The `-Os` checked-multiply miscompile.*  Check 4 (`checked_mul`:
`(0x100,0x100) -> None`, `(0x100,0xFF) -> Some(0xFF00)`) failed at the
default `-Os`: the generated C called the preamble's
`__rustc_mul_overflow_u16`, which GCC's `match_arith_overflow` turned
into a `.MUL_OVERFLOW` internal function.  On pdp11 that expands (no
`umul_highpart`, `mulhisi3` disabled) into a byte-split: `movb`
extracts the low bytes into QI registers, `zero_extend:HI` re-extends
them, and a `mul:HI` forms the partial product.  The ext-dce pass then
replaced each `zero_extend:HI (reg:QI)` with a `(subreg:HI (reg:QI) 0)`
container view - but on pdp11 a QI register is a 16-bit container whose
upper byte is arbitrary (MOV B leaves it dirty), so the fused multiply
read garbage into the product's high byte and the overflow estimate came
out wrong: a checked multiply returned `None` for in-range operands.

*Root cause: ext-dce liveness through a negative ASHIFT count.*  The
strip was gated on "the extension's upper bits are dead."  That held
only because the liveness backpropagation lost the high byte: the
overflow check reads `(alo*blo) >> 8`, and pdp11 encodes a right shift
as a negative-count ASHIFT (`x >> 8` is `x << -8`, via the ASH/ASCL
instructions).  `carry_backpropagate` handled only non-negative ASHIFT
counts; for a negative count it fell through to a low-bit mask, marking
the LOW bits of the source live when the HIGH bits were the ones read.
The upper byte then looked dead, the zero-extend was stripped, and the
dirty container leaked into a live multiply.

*Fix.*  `gcc-pdp11-exdce-ashift.patch` (one hunk in the generic
`gcc/ext-dce.cc`): a negative ASHIFT count now backpropagates as for
ASHIFTRT by the negated count - source bits shifted up by the count,
plus the sign bit when they reach past the top - instead of falling
through to the low-bit mask.  The bug is latent upstream and only fires
where RTL encodes right shifts as negative-count ASHIFT (pdp11 does),
which is why it is a generic-file patch motivated by the pdp11 backend.
With the fix the `-Os` combine dump keeps the zero-extends (no
`(subreg:HI (reg:QI` views), and the differential test `dif3` - the same
`ckmul` shape compiled at `-O1` and `-Os` into two task images - prints
identical, correct results on target (`ck(256,255) f1=FF00`,
`ck(255,255) f1=FE01`, ...).  Check 4 passes; the full probe is 17/17 on
both images.

## Phase C / R4 findings (2026-12-27)

R4 (handoff §7): raw bindings and a safe minimal RSX API in one crate -
`r4probe`.  Two layers, mirroring the handoff's rsx11m-sys/rsx11m split:
a raw layer of `extern "C"` adapters through `#[link_name]` (G$TIM
GETTIM, G$ASN ASNLUN, G$WTQ, G$QIO, G$MRK MARK, G$CMT CANMT, G$CLR
CLREF, G$WFL WFLORS, G$RDE READEF, G$WFR WAITFR) and a safe layer
(clock read, terminal open/put/post/arm/wait/close, read cancellation,
C-callback boundary) returning i16 error codes - the subset has no
`Result`.  A 16-check C harness (`r4main.c`) drives the raw service
sequence check by check, then the safe self-test (`r4stest`: open,
write, post, arm, tick-wait, cancel, close, callback) and the mixed
boundary (`r4call` over a two-argument C callback plus the None path).
Flat and split I/D images (R4PB.TSK / R4PBI.TSK).

*Core subset lang-item gaps (found and fixed).*  rustc 1.94 needs more
than the R2/R3 subset once a crate carries a `#[panic_handler]` and
does any memory operation:

- `mem_size_const` / `mem_align_const` lang items.  Layout resolution
  goes through the `SizedTypeProperties` trait (the shape real core
  carries at `library/core/src/mem/mod.rs`, and the codegen-gcc
  minicore example), not through the intrinsic-declared `size_of` /
  `align_of` fns.  Without them, fifteen "requires ... lang_item"
  errors fire on spans scattered across statics and struct literals -
  isolated by bisection to *any* memory op in a panic-handler crate.
  The subset gained `align_of` plus the trait and a blanket impl;
  nothing is codegen'd from it.
- `panic_bounds_check`, `panic_misaligned_pointer_dereference`,
  `panic_null_pointer_dereference`.  With a `#[panic_handler]` present,
  rustc's CheckAlignment/CheckNull MIR passes instrument raw
  dereferences and demand these lang items (real core `panicking.rs`;
  `track_caller`, and `#[rustc_nounwind]` on the pointer-panic pair,
  matching the MIR pass requirements).  Diverging `loop {}` bodies.

The new lang-item bodies live in the core's exported C, so R4 tasks
link the core C into the image (`r4core.obj` via RUSTC_CSOURCES_DIR on
the core build) - the R3 treatment, now required by any
panic-handler crate.  Regression: hello/cprobe/r3probe rebuild clean
against the extended subset.

*ASNLUN takes the LUN as a request, not an output.*  Measured with a
throwaway probe task: `ASNLUN(lun, dev, unit, sts)` with lun=4 ->
sts=0001, lun=4; lun=7 -> sts=0001, lun=7; lun=0 or lun=-1 ->
sts=FFA0, lun unchanged.  The argument is the LUN the task *requests*;
rsxtty's `static short lun = 4` is a request for LUN 4, not an
output slot.  The safe layer's `lun_assign()` leases the first
available LUN in 4..=7 (TI: device code, unit 0).  The first R4 run
failed checks 2 (raw ASNLUN) and 7 (safe open) on this; the fix is in
`rustprobe.rs`.

*dec_name collisions are a live hazard for Rust exports.*  rsxcc maps
exported names through `name.upper().replace("_", ".")[:6]` - the
initial `r4_raw_*` export set all collapsed to `R4.RAW`.  Every export
is now unique in its first six mapped characters (`r4clock`, `r4asn`,
`r4put`, `r4ctl`, `r4kill`, `r4mark`, `r4wait`, `r4stest`, `r4call`,
`r4swait`); v0-mangled names keep the backend's Z+5-hash treatment.
General rule for the path: pick export names unique in six mapped
characters, or stay mangled.

*Word-order contract: chosen and enforced (open item 6 resolved at
MVP level).*  Handoff §3.1 requires one contract, enforced - "unsupported
safe constructs must fail with a diagnostic, not miscompile".  The R4
experiment (seven variants compiled against the subset, generated C
inspected) measured what the backend actually does:

- A layout-identical transmute - `u32 <-> [u8; 4]`, `u32 <-> i32` -
  materializes as a **native xgcc scalar store** into the byte storage
  (`*(uint32_t *)buf = val`): the byte view is the native mixed order
  (high word first, LE within word), *not* Rust's declared LE image.
  A byte-array allocation/constant, by contrast, carries the rustc LE
  image (the const codegen emits alloc bytes in order).  The two byte
  views disagree for multi-word values - silently.
- The structural transmutes the probes rely on - pointer <-> integer
  (the qualified-pointer pattern) and the fat-pointer decomposition
  (`&[u8]` -> `(*const u8, usize)`, R3 check 13) - do **not** observe
  scalar byte layout, and were expected not to trip the
  `unnecessary-transmutes` lint; confirmed 2026-12-29 under the real
  builtin name: a fat-pointer decomposition control compiles clean
  with deny on (the lint has no arm for pointer <-> integer or
  ref <-> tuple - see the enforcement note below).
- Byte-conversion methods (`to_le_bytes` &c.) are absent from the
  subset: E0599 "no method named `to_le_bytes` found" - a clean
  diagnostic.  Array/slice indexing is absent: E0608.

The contract: **runtime scalar storage and transmutes use the native
xgcc representation** (measured at R3 check 10: `0x12345678` stored
as `34 12 78 56`, passing on target); byte-array images are the rustc
LE image and are for FFI byte buffers the C side reads natively, or
single-word data where both views agree.  Enforcement: every probe
build passes `-D unnecessary-transmutes` (the real builtin name - the
underscore-singular form used at R4 is unknown to this rustc, E0602;
`rustc -W help` lists the builtin as `unnecessary-transmutes`), so
the flag was inert from 2026-12-28 until the rename on 2026-12-29.
Re-validated 2026-12-29 with deny on: the lint fires on exactly the
representation-observing class (a `transmute::<[u8; 4], u32>` control
is denied, rc=1, with the expected "unnecessary transmute" diagnostic
suggesting `u32::from_ne_bytes`) and stays clean on the proven
structural patterns (a fat-pointer-decomposition control compiles
clean, rc=0); all seven probes plus the stackrs build compile clean.
The lint's arm table covers the contract: from/to_ne_bytes on
`[u8;N]` <-> Uint/Float/Int, char <-> u32/i32, uNN <-> iNN cast
arms, float bit-pattern arms (to_bits/from_bits), `bool -> Int/Uint`;
there is no arm for pointer <-> integer or ref <-> tuple, so the
structural patterns cannot trip it.  See the "stackrs" section.  The
approach-2 half landed 2026-12-29 (backend local commit `1e679f0`):
codegen_static re-encodes a static's alloc image to the native
scalar layout - byte array, reloc-path padding and trailing bytes
alike - via a type-driven, element-granular walk (only 4+ byte
scalar images get their 16-bit words reversed; u16/u8 data,
pointers and single-word values are positional already).  Two
gates: pdp11 targets only - this backend compiles host code too
(the bootstrap tools go through it), and on a little-endian host
the native and rustc views agree, so re-encoding there would
corrupt every multi-word static; and plain-item HIR nodes only -
macro/query-synthesized statics carry Node::Synthetic, which
rustc's type_of rejects with a bug!() (found by compiling bstr's
ALIGNED tables).  Known-answer check: rust/wordorder/check.sh
(14/14 - ten pdp11 native-image checks incl. the reloc-padding
path, four host arch-gate checks; host C-inspection, no The target).
Documented gaps (images stay rustc LE): enum payloads, unions
(overlapping fields would be reversed twice), floats (word order
unmeasured), and nested allocs materialized without a type
(const_data_from_alloc - the byte-string class).  Both halves of
open item 6 have now landed: approach-2 (backend `1e679f0`) and the
lint re-validation (2026-12-29).

*FTP is a dead end for task images; PIP deletion is `pip name;* /de`.*
The RSX-side FTP task stores files with an RMS header
block - a 30-block image lands as 31 blocks - and RUN rejects the
header ("INS -- File not task image"); the round trip is
byte-identical (md5), the storage structure is the problem.  SMB
staging is the path: the server writes raw blocks (a 23-byte file
lands as one block, no header) and a staged task image runs.  Also
measured (2026-12-27/28): `/de` is a PIP *switch* that demands an
explicit version or `*` - the working form is `pip name.tsk;* /de`,
and it accepts a device/directory-qualified filespec too
(`pip du:[001001]x.tsk;* /de`); the `pip /de=name` form the earlier
drivers used is a command-syntax error that fails *silently* when the
output goes unchecked (which is why old versions kept surviving
cleanup).  An SMB write onto an existing name overwrites it in place
(version kept; the directory timestamp may not update for a
contiguous file), so stage onto a purged name: after
`pip name.tsk;* /de` + `dir name.tsk` says "No such file", the copy
lands as ;1.  `pip /co=name` creates a *new* version (the contiguous
copy of ;1 lands as ;2), and the image that runs is the highest
version in the session default directory - purge before staging and
confirm the version/block count before trusting a run (a stale
version once made a "fixed" run reproduce the old image's behavior).

*The target access facts (2026-12-27/28).*  target.example resolves to
192.0.2.193 - the homelab doc's 192.0.2.126 is stale.  The host
reboots on its own schedule, and the reboot that interrupted the R4
run wiped the SMB server config (`LB:[1,2]SMBSERVER.DAT`, read live
per logon): the SCRATCH share is gone; the shares are IPC$ and LB.
**LB is the staging path** - its root is the whole DU0: volume, so
`<mount>/scratch` is DU0:[SCRATCH] (the telnet session's default
directory) and `<mount>/testme` is DU0:[TESTME].  Mount with
`mount_smbfs //user:pass@192.0.2.193/LB ~/net/target.lb`
(URL-quote the password; re-check the mount after every reboot - a
dead mount leaves the mount point as a plain local directory, which
is how the 20:04 stale-image incident started).  Long SMB file names
fail ("File name too long" past ~8 characters); short ones land.

## stackrs (R5: the hybrid VT100 baseline, then native rules, 2026-12-28)

The first application vehicle for the Rustic path: an incremental port
of the stackpp powertoy (the "Stacklight" falling-block game).  The
crate lives at `~/Source/rsx11m-powertoys/src/stackrs/` (Cargo.toml is
metadata only - the core subset arrives via the build script's
`--extern`, not Cargo): `main.rs` (entry; terminal restored on every
exit path), `sys.rs` (raw G$ adapter externs + blocking `putline`,
lifted from r4probe), `ptr.rs` (the logic tier's `poff` - M3 moved it
out of `sys.rs` so game/keys/scene compile on the host), `tty.rs`
(safe terminal layer: LUN lease, QIO/MARK/WFLORS "wait for key OR
tick", clock seed), `game.rs`/`keys.rs` (M3: native ports of the
powertoys C `game.c`/`keys.c`; M1 had them as `#[repr(C)]` FFI),
`display.rs`/`input.rs` (traits mirroring stackpp's
display.hpp/input.hpp), `vt100.rs` (ANSI writer: board, labels,
next-piece, values), `scene.rs` (dirty-diff redraw), `play.rs` (game
loop), `options.rs` (defaults).  M1's `check.rs` + `check.c` (the
`SR-LAY` layout-qualification pair) went away in M3 with the FFI -
the mirror had served its purpose the day the boundary was qualified.

Harness (rsx11m-powertoys): `tests/stackrs/build.sh` (core subset -> gcc.olb ->
`tools/rsxrustc.py` for the crate leg -> the supplementary unit (core
C; M1 also compiled game.c/keys.c/check.c here) -> macro11 + link11
via `STACKRS.TKB`, then `--id` for `STACKRSI.TSK`),
`tests/stackrs/stackrs.build.json` + `run.sh` (the gcct
`stackpp_vt100` acceptance shape; M1's `SR-LAY` expect/failIf
alternation is gone with the check).  The host differential lives in
powertoys `tests/stackrs/` (`vectors.txt`, `oracle.c`,
`logic_host.rs`, `run.sh` - see the M3 paragraph below).

**M2: the build driver (`tools/rsxrustc.py`, handoff 4.2).**  The
crate leg - Cargo.toml in, qualified-profile rustc C export, rsxcc C
units, manifest out - is the driver: `--core-dir` reuses a prebuilt
rmeta pair (standalone, it builds the core subset itself), `--name`
sets the object stem (build.sh passes SRSTACK, the M1 name), `--keep`
retains the work dir (C export, .mac, .lst), `--emit-c` copies the
generated C out, and any error deletes the run's partial products.
The manifest (`rsxrustc.json`) records the rustc command line, the
tool paths, the dependency rmetas, and each unit's symbol map - every
defined global as rustc name -> RSX object name, normalized jointly
with rsxcc (its dec_name/cxx_name/rsxnames.def tables; a collision is
a hard failure, handoff 4.1: never silently alias).  Qualification:
the driver-built SRSTACK.OBJ is byte-identical to the M1 script's
srstack.obj, and the switched build.sh reproduces STACKRS.TSK +
STACKRSI.TSK byte-identically - the M2 gate's run-compare is the M1
images' 2/2, same bytes.  The mkcross Rust node (handoff line 102)
remains the later increment.

**Gate result (The target, 2026-12-28):** `stackrs_vt100` +
`stackrs_vt100_id` **2/2** - `SR-LAY ok` proves the repr(C) mirror
(including 2-byte-aligned `long`: `offsetof(piece)` = 222), the VT100
frames draw STACKLIGHT/SCORE/LEVEL/ROWS/INCOMING, `q` exits cleanly,
no traps.  The probe suite re-ran the same day: 8/8 (the core
`Result<T,E>` addition is inert for the probes).

**M3: native rules + the host differential (2026-12-28).**  `game.rs`
and `keys.rs` became line-for-line native Rust ports of powertoys
`src/tetris` `game.c`/`keys.c` (subset discipline throughout: while
loops, if/else chains for the C switches, pointer arithmetic for the
board/bag/shapes tables, u32 wrapping via operators with overflow
checks off - the LCG and the score/lines clamps behave exactly as C's
unsigned long).  `poff` moved to `ptr.rs` so the logic tier (game/
keys/scene) compiles on the host with no RSX dependency.  The
differential harness lives in powertoys `tests/stackrs/`:
`vectors.txt` (the shared directives - seed/dump/shapes/set/setfield/
act/key - covering bag determinism across seed shapes, wall
collision, rotation kicks, pause/tick/soft/drop/restart, the
portable.c two-line-clear fixture (lines 11, score 302, level 2,
period 750, board cleared) and top-out fixture, and the fragmented
key packets), `oracle.c` (clang `-std=c89 -pedantic -Werror` with
ASan/UBSan over the C modules, per stacklight-build.md's host-check
shape), `logic_host.rs` (the crate's logic sources in via `#[path]`,
same trace, plus a recording-Display scene smoke - the C oracle has
no scene counterpart), `run.sh` (build both, diff stdout).  Result:
**byte-identical 2380-line traces**, scene smoke PASS.  The
differential earned its keep immediately: the first run caught a real
port bug - spawn's `over = !fits(...)` had lost its negation (the C
oracle said over=0 on seed 0, the Rust port said over=1) - fixed
before any image was built.  With the FFI gone, the image links
crate + core only (`STACKRS.TKB`: START + SRSTACK + SRSCORE +
GCC.OLB + SYSLIB; build.sh stage 4 lost game.c/keys.c/check.c), the
model lost its `SR-LAY` expect/failIf entries, and `STACK=2048`
stayed: the M3 listing measures MAIN's frame at the same 1824 bytes
(`add #-3440,sp`) with the native rules as separate small frames
(max 44 bytes), so the stack budget is the M1-proven shape.  On
The target: **2/2** re-passed with the native rules; the probe suite
re-ran 8/8.

**Lesson: TKB `STACK` vs monomorphized frames.**  rustc_codegen_c
inlines the whole display/scene/play layer into `main`: the generated
`MAIN` prologue is `add #-3440,sp` - a 1824-byte frame (Scene ~413 B,
Vt100Display ~165 B, init temporaries, inlined loop bodies).  The
first The target run used the stackpp precedent's `STACK=512` (1024 bytes)
and trapped immediately: the frame writes landed below the stack
region and corrupted adjacent memory (crash dump: R5 destroyed vs SP,
PC inside MAIN).  Fix: `STACK=2048` (4096 bytes; ~2 KB headroom over
worst-case nesting).  Rule for future crates: read the largest
`add #-N,sp` in the generated `.lst` (section offsets; the map gives
final addresses) and size `STACK` (words) for frame + callees + trap
overhead, with headroom.

**The lint flag was inert until 2026-12-29; now live (re-validated).**
Every probe build and the stackrs build passed
`-D unnecessary_transmute`, but this rustc reports the name as
unknown (E0602; the builtin is `unnecessary-transmutes`) - the flag
was inert since R4, so the "fires on exactly the
representation-observing class" claim in the R4 findings and open
item 6 was never exercised (both corrected in place).  The rename to
the real builtin landed 2026-12-29 in the five probe build.sh files
and `tools/rsxrustc.py` (the stackrs driver); with deny on, all seven
probes and the stackrs build compile clean, and paired controls
prove the lint fires on the representation-observing class
(scalar <-> byte-array: denied) and not on the structural patterns
(fat-pointer decomposition: clean) - see the R4 findings for the arm
table.  The word-order contract itself is unaffected: it is a
measured property (R3 check 10, the R4 transmute experiment), not
something the lint creates.

## rsx11m-rt + the cguprobe gate (2026-12-29)

The run-time tier (handoff section 5) existed as four hand copies -
hello, abiprobe, r4probe and stackrs each carried the 7-argument
`G$WTQ` extern, a `putline` near-clone, and the `#[panic_handler]`.
`rust/rsx11m-rt/` factors it as a lib crate (the extern, `putline`, the
handler; the deferred RSX-exit half - the EMT-377 .mac shim - landed
the same day, see below).  Existing
probes keep their copies: the gates stay byte-stable, migration is a
per-probe follow-up.  `rust/cguprobe/` is the factoring's
qualification - the tree's first real dependency (rsx11m-rt through the
driver's `--rustflag` extern bridge, the handoff's "multiple crates"
test) and the `-Ccodegen-units` experiment (stackrs was an 11-module
crate but emitted `units: 1`, so `rsxrustc.py`'s numeric-suffix branch,
the manifest's multi-entry `units[]`, and cross-unit linking had never
run).

*The extern bridge works, with one catch.*  `--extern
rsx11m_rt=<outdir>/librsx11m_rt.rmeta` consumes the tier (edition 2021
`use rsx11m_rt::putline;`), but rustc's `--extern` applies only to
DIRECT deps: rsx11m_rt's own deps on core/compiler_builtins are
SVH-hash-carrying, and the locator skips `--extern` for those
(`rustc_metadata/src/locator.rs`: "SVH being specified means this is a
transitive dependency, so `--extern` options do not apply") - they
resolve through the search paths instead (the first failure was E0463
on the dependency, not the extern itself; the crate loaded fine, its
dep resolution went to the host sysroot and was rejected).  The bridge
needs `-L dependency=<core dir>` alongside - cargo's mechanism for
transitive deps.  `cguprobe/build.sh` carries it as a third
`--rustflag`; driver-internalization rides with R7's Cargo dep
manifests.  (The driver's manifest `deps` still records only
core/compiler_builtins - the extern is a bridge, not a manifest entry,
until then.)

*The extern-lib panic handler compiles.*  cguprobe defines no
`#[panic_handler]`; the lang item resolves from rsx11m-rt's metadata -
`PanicImpl` is a weak lang item (`rustc_hir/src/weak_lang_items.rs`,
link_name `rust_begin_unwind`) and the check spans the crate graph
(`rustc_passes/src/weak_lang_items.rs` iterates `tcx.crates(())`).
Every crate with a handler exports the same canonical symbol
(`_RNvCscJxHLbHI1Bm_7___rustc17rust_begin_unwind` - hello's, abiprobe's
and rt's are identical), so rt's object satisfies any consumer at link
time.  The gates never call it (no panic site routes through
`panic_impl`; core's `panic_const_*` helpers spin directly), so the
handler is compile-time-resolved and linked-but-dead - the same
runtime posture the hand-copied handlers always had.

*`-Ccodegen-units=2` survives the backend.*  The flag passes through
the driver's `--rustflag` and the pdp11 export path produces TWO C
units (`main_<hash>-cgu_0.c`, `main_<hash>-cgu_1.c`): main + its
statics in one, the six module functions in the other.  Each global is
defined in exactly one unit (the handoff-95 no-COMDAT rule holds), the
cross-unit calls (main -> alpha/beta) resolve at link11, and the
split-I/D image links.  The single-output-file guard
(`rustc_session/src/config.rs` `should_override_cgus_and_disable_thin
lto`) resets codegen units only when `-o` is present; the driver passes
`--out-dir`, so N>1 stands.

*The title collision is real but cosmetic.*  `rsxrustc.py` derives the
MACRO title from the C filename's first six characters - every CGU of
one crate shares the prefix, so both units titled `MAIN_4` (the .mac
files carry it; the MAP shows both modules as `MAIN`).  macro11 and
link11 don't object: duplicate module titles are cosmetic in a plain
link (the mkpkg universal-library 6-char uniqueness rule is a different
mechanism).  The driver fix (title from the object stem) is surfaced,
not pre-fixed.

*The `unit_names` suffix branch ran for the first time.*  Two units
from the package name `cguprobe`: stems `CGUPROB1`/`CGUPROB2` (the
numeric suffix keeps the total within the 8-character filer limit),
and the manifest's `units[]` carries two entries with per-unit symbol
maps.  (The maps record every v0 name in the unit - definitions and
references alike - so shared functions appear in both units' maps;
that is description, not duplicate definition.)

*The argparse `=`-form.*  `--rustflag "--extern=..."` fails ("expected
one argument" - argparse reads the next token as an option); the
`--rustflag=--extern=...` form works.  build.sh uses the `=`-form for
every flag whose value starts with `-`.

*Image stability note.*  Rebuilding hello on 2026-12-29 changed its
TSK bytes against the 2026-12-27 build - not the Rust leg (the .mac and
.lst are identical, rebuild-to-rebuild byte-stable) but link11: the
binary moved V0.495 -> V0.655 between the two builds and
stamps the version into the image.  All probe images were rebuilt on
the current toolchain before the suite re-ran.

*Gate result (The target, 2026-12-29).*  `tests/rust/run.sh rust.cgu
rust.cgui` -> both PASSED (`RUST CGUPROBE ......`, 6/6 known-answer
checks, flat and split I/D); the full suite re-ran 12/12 PASSED on the
same toolchain.  The task name is `CGU`/`CGUI` (the TKB's output stem):
link11 writes the image under the TKB name's case, and the stager keys
on the test's `run <name>` token, so the probe's images are `cgu.tsk` /
`cgui.tsk` like every other gate.

*The exit half landed (2026-12-29).*  The panic handler's spin is
replaced by a clean executive exit.  The mechanism is a new adapter
kind in `tools/mkadapt.py` - `"conv": "emt"`: push the service's
directive block, `EMT 377`, the sequence `start.mac` runs after MAIN
returns and `ci/sample/hello.mac` uses to exit.  The table entry
(`tools/rsxadapt.json`: `G$XIT`, EXIT$, block `51.,1.` in the
module's own D-space psect) rides the universal `adapt/G*.mac` ->
`adapt/G*.obj` -> gcc.olb stream every consumer build already assembles,
so consumers link nothing per-crate: link11 pulls `GXIT` from
GCC.OLB on rt's handler reference, exactly as it pulls `GWTQ` for
`G$WTQ` (the map shows `G$XIT` V1.0 at 8 bytes of code + the 2-byte
`XITDPB` in D space).  rt's side is a `#[link_name = "G$XIT"] fn
rsxexit() -> !` extern; the handler prints the diagnosis line, then
`unsafe { rsxexit() }`.  (The G$EXT/C$EXIT alternative stays
unproven and unused: G$EXT is the DEC C run-time profile's wrapper -
`rsxdec.json` - and no DEC C run-time is in the link, so C$EXIT would
not resolve; hello's "do not mix profiles without adapter proof"
caveat stands.)

*On-target proof (The target, 2026-12-29).*  The gates never reach the
handler - and no subset panic path could: the core subset's panic
helpers (`panic_const_*`, `panic_bounds_check`, the pointer-panic
items) all diverge with `loop {}` directly, and the subset carries no
`panic_fmt`, so nothing routes through `rust_begin_unwind` yet.  The
shim was therefore proven with a throwaway probe (the discovery-crate
discipline): it consumed rt, printed `RUST EXITPROBE`, then called
`G$XIT` directly - the handler's own call shape.  rsxtest PASSED
(`run xitp` completed well inside the 60 s timeout: the task exited
cleanly instead of spinning; a spin would have tripped the timeout).
The suite re-ran 14/14 PASSED on the same toolchain - cguprobe and
dynprobe link the pulled shim, and the non-rt probes are unaffected
(their gcc.olb carries the unreferenced module, never pulled).  The
handler itself becomes live when the subset grows a `panic_fmt`
route; until then the exit half is staged, link-proven and
EMT-proven, and the regression protection is the link itself (a
broken emt stream or a dropped reference fails the cguprobe/dynprobe
builds).

## R7a / the dyn probe (2026-12-29)

The trait/vtable qualification (handoff section 7, R7; the R6 backend-
dispatch decision rests on it).  `rust/dynprobe/` mirrors cguprobe's
shape - a bin crate consuming rsx11m-rt through the driver's extern
bridge, six known-answer checks - but is the first crate to emit a
vtable, and the first to exercise `&dyn Trait` end to end.  One CGU
(no `-Ccodegen-units`): R7a qualifies the vtable + fat-pointer
machinery, not partitioning (that was cguprobe), so the vtable struct
and its dispatch stay in one unit - the cleanest qualification.

*The core lang items are the enabler, and the compiler is the
specification.*  `&dyn Trait` coercion routes through three lang items
the subset did not carry: `unsize`, `coerce_unsized`, and
`dispatch_from_dyn`.  The first failure was E0038 on every `&self`
method ("self parameter cannot be dispatched on"): `dyn_compatibility.rs`
(`receiver_is_dispatchable`) requires BOTH `unsize_trait()` AND
`dispatch_from_dyn_trait()` to exist, so a missing `dispatch_from_dyn`
rejects the receiver before any impl is consulted.  Added to
`rust/core/src/lib.rs` (the minicore discipline - private blanket impls,
the fork routes through `require_lang_item`):

```rust
#[lang = "unsize"]          trait Unsize<T: PointeeSized>: PointeeSized {}
#[lang = "coerce_unsized"] trait CoerceUnsized<T: PointeeSized> {}
impl<'a, 'b: 'a, T: PointeeSized + Unsize<U>, U: PointeeSized>
    CoerceUnsized<&'a U> for &'b T {}
impl<'a, T: PointeeSized + Unsize<U>, U: PointeeSized>
    CoerceUnsized<&'a mut U> for &'a mut T {}
#[lang = "dispatch_from_dyn"] trait DispatchFromDyn<T> {}
impl<'a, T: PointeeSized + Unsize<U>, U: PointeeSized>
    DispatchFromDyn<&'a U> for &'a T {}
impl<'a, T: PointeeSized + Unsize<U>, U: PointeeSized>
    DispatchFromDyn<&'a mut T> for &'a mut T {}
```

The `&mut` coercion needs its own `CoerceUnsized` impl (the first probe
hit E0308 on `&mut Square -> &mut dyn Shape` without it); the `Unsize`
impls for concrete-to-trait-object are compiler-built-in, so the lang
item only has to exist for the machinery to route through it.

*The vtable is a local static, not a global - the predicted naming
hazard does not manifest.*  The prior analysis predicted v0 vtable/const/
type globals under `_RV`/`_RC`/`_RT` prefixes that would fall through
`rsxcc.RUST_MANGLED` to the 6-char `dec_name` truncation (the R4
collision hazard).  Empirically (the discovery crate, then the probe):
the backend emits each vtable as a module-local

```c
static const struct { unsigned char f0[6]; void *f1; void *f2; } _bytes1 = {
    .f0 = { 0x00, 0x00, 0x04, 0x00, 0x02, 0x00 },   /* drop(2B NULL) size(2B LE) align(2B LE) */
    .f1 = (void*)...SquareNtB2_5Shape4area,          /* method 0 */
    .f2 = (void*)...SquareNtB2_6rename };            /* method 1 */
```

`f0[6]` is the drop-glue/size/align header (NULL glue, size 4, align 2
for a `struct { u32 }`), then one function pointer per trait method in
declaration order.  These are `static` - never `.globl` - so they never
enter `rsxrustc.py::symbol_map`; the backend C carries no `.globl`
directives at all (`main` and the panic symbol use `#pragma weak`).  The
trait-method shims (`_RNvX...`, `_RNvXs_...`) DO match the existing
`RUST_MANGLED` regex (`_R[NI][A-Za-z0-9_]*`) and get Z+5 hashes in the
manifest's symbol map, but they are static/local in a single-CGU crate,
so no cross-unit name collision arises.  **Decision: no mapper change.**
The Z+5 hash stays the one mechanism; the readable-vtable-prefix option
is not needed because vtables are not global in this shape.  Surface,
don't pre-fix: if a multi-CGU or `pub`-lib build ever emits a global
vtable symbol, that is the finding to record then.

*The fat pointer is two 16-bit words; dispatch is a vtable-relative
load.*  `&dyn Shape` is (data pointer, vtable pointer) = two words = 4
bytes; thin `&Square` is one word = 2 bytes.  The probe qualifies this
with `const THIN/FAT: usize = core::mem::size_of::<...>()` (check 6:
`FAT == THIN*2 == 4`).  Dispatch: `call_area(void* data, void* vtable)`
loads the method pointer at `vtable + 6*sizeof(int8_t)` (the `&self`
slot, after the 6-byte header); `call_rename(void* data, void* vtable,
u32)` loads at `vtable + 8` (the `&mut self` slot).  Call sites pass
`(_data, &_bytesN)` as two arguments.  All six known-answer checks pass
on The target (flat and split I/D): area/rename resolve through the vtable
on two impls, the `&mut` path writes through the fat pointer's data
word, and the width check holds.

*Vtables land in D-space.*  The MAP places the vtable statics (and the
byte-string statics) from DYNPROBE.OBJ in `$READO` (RO, D-space, GBL) -
data in D-space, code in `$CODEI` (I-space) - on both the flat image and
the split-I/D image (`Task attributes: ID`, 1504 words I / 416 words D).
This is the handoff line-85 requirement ("Put data/vtables in correct
D-space") satisfied; the ODL/overlay placement question (R7b) stays
deferred (no reproducible overlay baseline yet).

*Subset constraints the probe hit (recorded so the next crate does not
rediscover them).*  `core::mem::size_of::<T>()` as a runtime call ICEs
("Nullary intrinsic size_of must be called in a const block",
`rustc_codegen_ssa/src/mir/intrinsic.rs`); use a `const`.  The subset
has no integer inherent methods (no `wrapping_add`, E0599); use `+`/`*`
with `-Coverflow-checks=off` (the driver's qualified profile).  No local
panic handler: rsx11m-rt provides one (the cguprobe pattern).

*Gate result (The target, 2026-12-29).*  `tests/rust/run.sh rust.dynp
rust.dynpi` -> both PASSED (`RUST DYNPROBE ......`, 6/6 known-answer
checks, flat and split I/D); the full suite re-ran 14/14 PASSED on the
same toolchain.  The task name is `DYNP`/`DYNPI` (the TKB's output
stem): link11 writes the image under the TKB name's case, and the
stager keys on the test's `run <name>` token, so the probe's images are
`dynp.tsk` / `dynpi.tsk`.

*R6 dispatch recommendation this supports.*  Trait objects (`&dyn
Display`) are qualified on target - two-word fat pointers, vtable
dispatch in D-space, `&mut` paths work.  The handoff's preferred shape
(C++ interfaces mapped to Rust traits) is viable for stackrs's second
backend.  The enum-dispatch fallback is not needed for correctness, only
if a future measurement shows the dynamic dispatch cost matters (it did
not here: the probe's dispatch is a single indirect call per method).

## Alloc qualification (R8 pre-work, 2026-12-29)

The plan to push the alloc layer forward (safe-std containers over an RSX
heap) was gated on a qualification probe first - the tree's R1->R7a
discipline: qualify a backend path before building on it.  The probe was
not run; reading the backend and library sources surfaced two independent
blockers, so alloc stays deferred (handoff R8) and the finding is recorded
here for the follow-on effort.  Phase 2 (the platform split + rt switch +
mkcross multi-crate) does not depend on alloc and proceeds regardless.

*Blocker 1: the backend's allocator codegen is hosted-only.*
`rustc_codegen_c`'s `codegen_allocator` (`src/allocator.rs`) emits, for
every target and with no pdp11 branch: (a) `__rustc_aligned_alloc` /
`__rustc_aligned_free` wrappers built on `posix_memalign` / `free`
(`src/c/aligned_alloc.c`) - RSX-11M provides neither; (b) a
`_Thread_local struct __rustc_unwind_context *__rustc_unwind_chain`
definition plus `_Unwind_RaiseException` / `__rust_try` references - the
RSX preamble (`src/c/rsx_preamble.c`) documents "no TLS, no weak symbols,
no setjmp/longjmp, no unwind" and defines none of them.  The only
arch-keyed part of `codegen_allocator` is the preamble selection
(`preamble_for_arch`; open item 3 below); the allocator *body* is
unconditional.  So the first RSX crate to use `#[global_allocator]`,
`Vec`, `String`, or `Box` would receive C that cannot compile.  Supporting
alloc needs an RSX-11M rewrite of `codegen_allocator`: route allocation to
the RSX heap services (bqt / decc / stat - the C++ runtime's
`heap{bqt,decc,stat}.cpp` backends), emit no TLS/unwind, and honour the
16-bit ABI.  That is a change to the pinned `rustc_codegen_c` fork (clean
at the `rsx11-pdp11` branch head): a local commit, a pin-table bump, and a full stage-2
toolchain rebuild (`tools/build-rustic-rsx.sh`).

*Blocker 2: the real `alloc` crate cannot be built against the core
subset.*  It is 75 source files gated behind ~80 unstable features
(`allocator_internals`, `const_*`, `fmt_internals`, `ptr_internals`,
`slice_internals`, `str_internals`, ...) and depends on a large slice of
core the subset deliberately lacks: fmt, `Iterator`/`IntoIterator`/
`Extend`, `Ord`/`PartialOrd`/`Reverse`, `Borrow`, `UnsafeCell`, `Pin`,
`NonNull`/`Unique`, `Hash`, `Error`, atomics, and the str/slice internals.
The earlier assumption that "alloc depends only on core" does not hold;
even a `Vec`/`String`/`Box` subset is a hand-rolled minicore-alloc effort
(the subset's `core` would have to grow the container-support surface
first).

*What a minimal `#[global_allocator]` probe would still need.*
`GlobalAlloc` is a plain `pub unsafe trait` in core
(`library/core/src/alloc/global.rs`; `alloc`/`dealloc` required,
`alloc_zeroed`/`realloc` defaulted) - not a lang item - so the core
subset would need the trait plus `alloc::Layout` before any
`#[global_allocator]` static type-checks.  But blocker 1 stands regardless:
the trait surface only gets a probe to codegen, where the hosted
allocator body breaks the build.

*Follow-on shape (when alloc is revisited).*  (1) Rewrite
`codegen_allocator` for pdp11 in the rustic fork (local commit + pin bump
+ stage-2 rebuild); (2) grow the core subset's `GlobalAlloc` + `Layout`
surface; (3) hand-roll the alloc subset (minicore `Box`/`Vec`/`String`
over `GlobalAlloc`); (4) a known-answer probe (static arena -> RSX heap
service) on The target flat + split I/D before any app depends on it.  Until
then the platform tier (rsx11m-rt + the sys/services split) carries apps
with no heap - the handoff's "initially no heap" (section 5) and "no
mandatory heap" posture holds.

## Services tier: the probe + the command line (Phase 4, 2026-12-29)

The last two platform capabilities an app needs before it can choose its
own display: the terminal characteristics probe (SF_GMC) and the MCR
command-line retrieval (GMCR$).  Both mirror the C++ runtime's rsxlib half
(terminal.cpp's probe, args.cpp's commandLine) and land as safe services in
rsx11m-tty - the app consumes `probe` / `command_line` / `TerminalInfo` and
never sees the raw function codes, characteristic codes, or G$ extern.

*The probe is a read-style QIO, not a write.*  SF_GMC (0o2560) asks the
terminal driver to fill a {code, value} pair table; the request is a
synchronous WTQIO whose parameter list is (pairs address, nbytes), reached
by the same word-address idiom term_io passes for a write.  Success is judged
differently, though: term_io's byte-count check (`== 1`) is write-specific,
whereas the probe's success is the IOSB low byte being positive
(1..=0o177) - a synchronous SF_GMC is never "pending" (low byte 0), and a
negative low byte (>= 0o200) is a driver refusal.  So `gmc()` is a small
dedicated synchronous helper rather than a term_io reuse.  The pair table is
bytes (terminal.cpp's `unsigned char pairs[8]`): four {code, value} pairs
{TC_TTP, TC_WID, TC_LPP, TC_RGS}, values start zero and SF_GMC fills each in
place.

*TerminalInfo carries the two facts the startup choice needs.*  `probe`
fills `ansi` (the TC_TTP type code is VT100-family or later -> escape
sequences understood; VT52/unknown -> not), `regis` (pairs[7] != 0),
`cols`/`rows` (from TC_WID/TC_LPP when nonzero, else 80/24), and `class`
(the raw TC_TTP value, kept for a future name()).  On service failure probe
returns -1 and the caller should use `TerminalInfo::unknown()` - an unknown
terminal is neither ANSI nor ReGIS at the default geometry.  The subset has
no match on scalars, so the type-code class switch is an if/else chain.

*The command line is two args by reference.*  G$GMC (GMCR$, rsxadapt.json)
is `void GETMCR(char *buf, short *sts)`: the task's MCR line into buf, the
status by reference; `*sts < 0` means the task was started without a command
line.  `command_line()` pads the buffer with blanks (the directive writes 80
bytes), calls getmcr, and on status < 0 returns 0; else it scans to the
first CR/LF/NUL within 80 bytes, right-trims trailing blanks, NUL-terminates,
and returns the length - args.cpp's commandLine exactly.  The app owns the
buffer; the safe tier only wraps the raw call and the trim.

*Verification.*  The probe needs a live terminal, so it is target-verified
rather than host-differential-tested: stackrs's startup runs both new code
paths (the command line at launch, the probe before the backend choice), and
the /VT The target regression exercises them with the VT100 profile.  The /REGIS
profile is acceptance-tested against RSXTERM (the powertoys gate).

*The RSXTERM TI: path needs an open-time characteristics call - rsxlib's,
not rsxtty's.*  The lifted safe tier had dropped the tail of rsxtty.c's
ttopen entirely.  Without it, under RSXTERM the MARK timer EFN never fired
and the posted read's completion never reached the task: stackrs drew,
answered keys, but gravity was dead and the play loop's first wakeup waited
for a key (gate 21/25, 2026-12-29; the C oracle gate passed 25/25 on the
same session, which is what pointed at the sequence rather than the
environment).  A pseudo-terminal driver is free to gate its task-facing
paths on the characteristics call - the open sequence is part of the
contract, not incidental setup.

*The first restoration mirrored rsxtty.c exactly - and that was the wrong
oracle.*  SF_GMC {TC_RGS, 0, TC_FDX, 0} with the RGS pair refused at open
(restoring the gate to 25/25) is tetris's contract: a ReGIS-only app
refusing a terminal that cannot draw.  The tier's consumer is stackrs, whose
architecture is stackpp's - open, probe, choose - where capability belongs
to the probe and choose() (a plain line plays /VT; /REGIS is refused with a
named reason), and the app's probe-failure fallback for terminals that do
not expose characteristics is dead code if open refuses them first.  The
xtest telnet console (no ReGIS) proved it: refused at open, "Terminal setup
failed", both VT100 tests down (2026-12-29).  Open now follows rsxlib's
TerminalInput::open: read TC.FDX (SF_GMC), set it (SF_SMC) when the terminal
reports it lacks full duplex, remembering the old mode - and a driver that
does not expose characteristics at all leaves the read failed, which is not
fatal.  Close follows ttclos/TerminalInput::close and puts the old duplex
mode back before detaching (the changed_duplex/TerminalModeGuard restore
the tier had been missing).  Verified: the gate returns to 25/25 on both
profiles, the xtest VT100 pair passes on the telnet console, and /REGIS on
a plain line now reaches choose() and refuses with the terminal's name.

## The 16-byte struct return miscompiles (Phase 4, 2026-12-30)

stackrs's startup options parse hit a struct-return codegen fault and
worked around it with an out-parameter.  Open item 2 below lists struct
returns among the deeper ABI questions still open beyond R1; this is the
first concrete data point, and the only qualification so far is a
workaround, not a root cause.

*The symptom.*  `parse_options(line) -> Options` (Options = an i16 plus
a pointer plus a 12-byte array, 16 bytes, returned by value) computed
the right backend inside the function, but its caller received
`backend = 0`: `stackrs /regis` on a non-ReGIS terminal started the
VT100 game instead of refusing (the The target refusal test, 2026-12-29).
The same source behaved correctly when the play path was made
unreachable (an early return after the choice; the dead-code-eliminated
build) - the misbehavior depended on the liveness of unrelated code in
the same compilation unit, which points at the optimizer's decisions
(gcc-pdp11 -Os inlining, register allocation, stack layout) rather than
at a fixed ABI rule.

*The diagnosis chain (all target traces).*  The command line as received
by GMCR$ was correct; the `SW_REGIS` static was correct at runtime; a
direct `matches("regis", SW_REGIS, 5, 1)` call from main succeeded; a
re-parse inside the same module still returned backend 0.  A trace
inside `parse_options` showed the REGIS match succeeding and `b = 1`,
and a readback immediately after `o.backend = b` showed 1.  So the
struct was correct inside the function and wrong across the return
boundary; the i16-returning helpers in the same build were fine.

*The emitted C is correct.*  rustc_codegen_c emits an opaque
`struct _S29 { int8_t f0[16]; }` with the fields at bad@0..12,
backend@12, error@14; the assignment is `*(int16_t *)(base + 12) = b`
and the return path is `memcpy(&_retbuf, base, 16); return _retbuf;`.
Every step was verified by hand against the export.  The loss therefore
happens downstream of the C - in the gcc-pdp11 (-S -Os -ffreestanding)
-> macro11 -> link11 chain, or between them - and was not pinned to a
specific pass before the workaround landed.

*The workaround (verified).*  An out-parameter:
`parse_options(line, out: *mut Options)` returns void and the caller
passes `&mut Options`.  A void return has no struct-ABI surface at all.
Verified on target: the refusal test (the /regis refusal message on a
non-ReGIS line), the VT100 pair, the split-image regression, and the
RSXTERM gate at 25/25 on both profiles.

*Guidance.*  Until the root cause is found, prefer out-parameters over
returning multi-word structs by value across this boundary.  The
triggering surface is a 16-byte struct return in a compilation unit
with enough surrounding code to move gcc's optimization decisions;
i16 scalar returns were exercised clean in the same diagnostic builds.
A host differential could not have caught this class: the bug is in the
target codegen, not in the logic (and options.rs is not host-compiled
at all - see the powertoys test tree).

## Layout

| path | what |
|---|---|
| `target.json` | custom target spec for `pdp11-dec-rsx11m` (16-bit pointers), validated against the pinned rustc's `TargetSpecJson` schema and accepted by rustc.  `arch: pdp11` rides the `Arch::Other` escape hatch - no enum patch; see "R1 findings". |
| `preamble/rsx_preamble.c` | freestanding preamble replacement for rustc_codegen_c's `src/c/preamble.c` (no `__int128`, no 64-bit pointer aliases, no TLS/unwind).  Installed in the backend as `src/c/rsx_preamble.c`, selected by `preamble_for_arch()`; keep both copies in sync (the backend copy is what ships). |
| `core/` | the target core subset: `src/lib.rs` (minicore-pattern lang items + panic_info + prelude, compiled `--crate-name core` under `RUSTC_BOOTSTRAP=1`), `build.sh` (produces `libcore.rmeta` + `libcompiler_builtins.rmeta` into an outdir).  Downstream crates pass `--extern core=<rmeta>`; see "R2 findings". |
| `builtins/` | the empty `#![compiler_builtins]` placeholder that satisfies creader's injection into every `#![no_std]` graph (built by `core/build.sh`; no symbols - the preamble externs + GCC.OLB provide the real ones). |
| `hello/` | the R2 hello: smallest genuine `#![no_std]` program producing runnable task images (RSHLO.TSK flat + RSHLOI.TSK split I/D). |
| `hello/src/main.rs` | one `$QIO$WC` write of `RUST HELLO` to TI:1 via `#[link_name = "G$WTQ"]`, mirroring `tests/gcc/hello.c`; `main() -> i16` is the task entry, the panic handler prints `RUST PANIC` and spins. |
| `hello/rshlo.tkb` | TKB for link11 (START.OBJ + RSHLO.OBJ + GCC.OLB + SYSLIB.OLB), mirrors `tests/gcc/hello.tkb`; build.sh seds it into `rshlo.tki` for the split I/D link. |
| `hello/build.sh` | the pipeline: core subset rmeta -> rustc C export -> adapters + lib -> gcc.olb -> rsxcc -> .OBJ -> link11 flat + `--id`. |
| `cprobe/` | the R2 cprobe: `src/rustprobe.rs` (the R1 probe's eight checks as a genuine `#![no_std]` lib), `src/cpmain.c` (freestanding C caller + TI:1 output), `cprobe.tkb`, `build.sh` (hello's shape; CPROBE.TSK + CPROBEI.TSK). |
| `r3probe/` | the R3 gate: `src/rustprobe.rs` (core/semantic qualification: checked/wrapping arithmetic, casts, wide integers, constants, endian, aggregate layout, slices, enums, generics, FFI breadth), `src/r3main.c` (17-check harness), `r3probe.tkb`, `build.sh` (R3PB.TSK + R3PBI.TSK; the first probe to link the core's exported C - R4CORE.OBJ's predecessor). |
| `r4probe/` | the R4 gate: `src/rustprobe.rs` (raw adapter bindings + safe minimal RSX API: clock, terminal, cancellation, callback boundary; i16 error codes), `src/r4main.c` (16-check harness + diagnostics), `r4probe.tkb`, `build.sh` (R4PB.TSK + R4PBI.TSK; links the core C for the pointer-panic lang items). |
| `abiprobe/` | the M4 ABI gate: `src/rustprobe.rs` (the qualified 32-bit scalar surface - wrapping mul/add/sub, the stackrs LCG, div/mod, shifts, i16<->u32 sign extension/truncation, mixed-width and many-argument calls), `src/abimain.c` (10-check known-answer harness + ABIDBG diagnostics), `abiprobe.tkb`, `build.sh` (ABI.TSK + ABII.TSK; r4probe's pipeline shape, `-Coverflow-checks=off`). |
| `rsx11m-rt/` | the run-time tier (handoff section 5): `src/lib.rs` (the `G$WTQ` extern + `putline` + the `#[panic_handler]`), `build.sh` (lib crate -> `librsx11m_rt.rmeta` + the exported C; `RSX_CORE_DIR` reuses a prebuilt core pair, else builds one).  Consumers pass `--extern rsx11m_rt=<rmeta>` and link the crate's C beside the core C (the ABICORE.OBJ pattern). |
| `cguprobe/` | the unit-partitioning probe: `src/main.rs` + `src/alpha.rs`/`src/beta.rs` (six known-answer checks across module boundaries), `cguprobe.tkb`, `build.sh` (the first build.sh to run the crate leg through `tools/rsxrustc.py`; the rsx11m-rt extern + `-Ccodegen-units=2` + `-L dependency=`; CGU.TSK + CGUI.TSK). |
| `dynprobe/` | the trait/vtable probe (R7a): `src/main.rs` (a `&dyn Trait` known-answer harness - two impls, `&self` + `&mut self` dispatch, const `size_of` fat-pointer width), `dynprobe.tkb`, `build.sh` (cguprobe's shape without `-Ccodegen-units` - one CGU, the cleanest vtable qualification; DYNP.TSK + DYNPI.TSK).  The first crate to emit a vtable; see "R7a / the dyn probe". |
| `probe/` | the R1 gate: `src/rustprobe.rs` (no_core scalar/pointer probe), `src/r1main.c` (freestanding C caller + TI:1 output), `rsprb.tkb`, `build.sh` (same four stages; `RUSTC_BOOTSTRAP=1` for the no_core features).  Superseded by `cprobe/` for R2; kept as the R1 gate record. |

## Building

    # 0. the two public clones (the script applies rustic-patches/ to the rust one)
    mkdir -p ~/Source/rustic && cd ~/Source/rustic
    git clone -b rustic-1.94.1 https://github.com/rustic-compiler/rust.git
    git clone -b rsx11-pdp11 https://github.com/jbrezak/rustc_codegen_c.git
    cd -
    # 1. build the pinned Rustic toolchain (handoff 4.2; verifies the pin
    #    table above, lays out the build tree, builds stage 2, links the
    #    `rustic` toolchain).  No target compiler binaries are checked in.
    tools/build-rustic-rsx.sh [-d ~/Source/rustic]
    # 2. build the probes (each build.sh: core subset rmeta -> rustc C
    #    export -> adapters + lib -> gcc.olb -> rsxcc -> link11 flat + --id)
    sh rust/hello/build.sh
    sh rust/cprobe/build.sh
    sh rust/r3probe/build.sh
    sh rust/r4probe/build.sh
    sh rust/abiprobe/build.sh
    sh rust/cguprobe/build.sh        # also builds rust/rsx11m-rt (stage 1b)
    sh rust/dynprobe/build.sh        # the trait/vtable probe (R7a)
    # the rsx11m-rt tier standalone (inspection; cguprobe's build.sh
    # builds it as part of its pipeline)
    sh rust/rsx11m-rt/build.sh
    # 3. (R5) the stackrs application: crate at
    #    $POWERTOYS/src/stackrs; its harness lives under tests/stackrs
    sh tests/stackrs/build.sh
    # the M2 driver also runs standalone (the handoff 4.2 example
    # shape): Cargo.toml in, objects + manifest out
    python3 tools/rsxrustc.py "$POWERTOYS/src/stackrs/Cargo.toml" \
        --emit-obj /tmp/stackrs-objs --keep

The generated C is preserved under `rust/<crate>/build/csources/` for
inspection (one `.c` per CGU, RSX preamble inlined); that is the artifact
R1/R2 qualification reads (type widths, FnAbi, preamble, absence of
libc/unwind/TLS references).

## Open items / blockers (from the handoff, verified against source)

1. **Rustic toolchain: built, linked, reproducible (R4).**  The stage-2
   build succeeds (CI-LLVM workaround + the local backend patches above)
   and `rustup toolchain link rustic ~/Source/rustic/rust/build/host/stage2`
   is done; the Phase B gate passed (findings above).  **Closed at R4:**
   `tools/build-rustic-rsx.sh` (handoff 4.2) verifies the pin table,
   lays out the build tree (codegen_c symlink + bootstrap.toml), builds
   stage 2 through the backend's `y` wrapper, and re-links the toolchain;
   validated end-to-end against the pinned checkouts (incremental run:
   pin ok, 6s build, `rustc 1.94.1-dev`).
2. **`target.json` validated; the fork needed a callconv patch, not an Arch
   patch.**  The spec loads and rustc accepts it (schema checked against
   `rustc_target/src/spec/json.rs`; see R1 findings).  The handoff's
   predicted fork patches (Arch enum, `target_arch` cfg, rustc_abi layout)
   turned out unnecessary - `Arch::Other` + 16-bit rustc_abi cover them -
   but `rustc_target/src/callconv` panicked on `Arch::Other`; the local
   `pdp11.rs` lowering fixes that.  Deeper ABI questions (sub-word
   widening, struct returns, varargs) remain open beyond R1 - struct
   returns now have one concrete data point: a 16-byte struct return
   miscompiles in a busy compilation unit, worked around with an
   out-parameter (see "The 16-byte struct return miscompiles").
3. **Preamble replacement: implemented (local backend patch).**
   `preamble/rsx_preamble.c` is installed as the backend's
   `src/c/rsx_preamble.c` and selected by `preamble_for_arch()` when
   `target.arch.desc() == "pdp11"`; the host preamble is untouched.  Both
   copies must stay in sync.  xgcc syntax-checks the preamble with the
   rsxcc flags; host clang only warns (unused statics).
4. **`link_name` propagation: verified at R2.**  rustc emits
   `__asm__("G$WTQ")` for the `#[link_name = "G$WTQ"]` QIO word, the object
   carries `G$WTQ`, and RSHLO.MAP resolves it against SYSLIB - no shim or
   `rsxnames.def` entry needed (R2 findings).
5. **Pointer width and FnAbi: verified on target (R1).**  `type_of.rs`
   maps usize/isize to pointer-width types; the generated C renders
   `__rustc_usize` = `uint16_t`, and `rptop`/`rpaddu` passed on The target
   (16-bit pointer-to-integer and pointer arithmetic).  `main() -> i16`
   returning in R0 per the GCC PDP-11 C ABI (not DEC C's) verified at R2 -
   hello ran; START.OBJ does `JSR PC,MAIN` and ignores the status.
6. **Word-order contract (handoff 3.1): chosen and measured at MVP
   level (R4); approach-2 landed (2026-12-29); the enforcement lint
   re-validated under its real name (2026-12-29).**  The
   contract: runtime scalar storage and transmutes use the native xgcc
   representation (high word first, LE within word - measured at R3
   check 10 and by the R4 transmute experiment, which showed
   layout-identical transmutes materialize as native scalar stores);
   byte-array allocations carry the rustc LE image and are for FFI
   byte buffers or single-word data.  Enforcement: `-D
   unnecessary-transmutes` (the real builtin name; the
   underscore-singular form used at R4 was unknown to this rustc,
   E0602, and inert from 2026-12-28 until the rename on 2026-12-29)
   fires on exactly the representation-observing class (scalar <->
   byte-array, same-size scalar reinterpretation - proven by a
   denied control) and not on the proven structural patterns
   (pointer <-> integer, fat-pointer decomposition - no lint arm;
   proven by a clean control), with all seven probes and the stackrs
   build compiling clean under deny (see the "stackrs" section and
   the R4 findings for the arm table).  Byte-conversion methods and
   indexing are absent from the subset (E0599/E0608 - diagnostics,
   not miscompiles).  The approach-2 half landed 2026-12-29 (backend
   `1e679f0`): static alloc images are re-encoded to the native
   scalar layout in codegen_static (pdp11 + plain-item gated;
   documented gaps: enum payloads, unions, floats, untyped nested
   allocs), known-answer-checked by rust/wordorder/check.sh (14/14).
   Both halves done; remaining documented gaps are the non-MVP
   image classes above.  See "R4 findings".

## Testing on The target

The repeatable path - the rsxtest model (handoff 4.2, the
`tests/gcc/rsx11m.build.json` pattern; the build stays in `rust/`,
the test definition in `tests/rust/`):

    # the builds first: rust/*/build must carry the gate images
    sh rust/hello/build.sh && sh rust/cprobe/build.sh \
      && sh rust/r3probe/build.sh && sh rust/r4probe/build.sh \
      && sh rust/abiprobe/build.sh && sh rust/cguprobe/build.sh \
      && sh rust/dynprobe/build.sh
    # the word-order known-answer check is host-only (C inspection,
    # no images, no The target): rust/wordorder/check.sh
    sh rust/wordorder/check.sh
    # then mount the share TARGET_FILES points at (LB; see
    # "The target access facts"), and run the suite - patterns select
    # tests:  tests/rust/run.sh rust.r4pb rust.r4pbi
    tests/rust/run.sh
    # the stackrs application suite (R5 first half) is its own
    # model + harness; patterns work the same way
    tests/stackrs/run.sh

`tests/rust/run.sh` assembles `tests/rust/tree/rust/` (generated, not in git) from the probe
build dirs (lowercase names - the share-copy quirk), refuses to run
when an image is missing or `TARGET_FILES` names a dead mount (a
dead mount is a plain directory - rsxtest's MountTransport fails the
same way rather than staging into it), then drives
`tools/rsxtest.py` against `tests/rust/rsx11m.build.json`: the
stager copies through the mount into `LB:[TESTME]` (= DU0:[TESTME]),
makes each image contiguous, runs it, and empties the directory
afterwards.  Full suite on The target 2026-12-29: **14/14** (hello, cprobe,
r3probe, r4probe, abiprobe, cguprobe, dynprobe - flat and split I/D).
The stackrs suite
(`tests/stackrs/run.sh` of rsx11m-powertoys, model `stackrs.build.json`) ran **2/2** the
same day (`stackrs_vt100`, `stackrs_vt100_id`) - see the "stackrs"
section.  The environment wins over
`target.env` (rsxtest's `load_env_file` uses setdefault), so a mount
that lives somewhere other than the `TARGET_FILES` path is an
override: `TARGET_FILES=file://<temp path> tests/rust/run.sh`.
`TARGET_HOST` may name the flapping mDNS host too; export
`TARGET_HOST=192.0.2.193` when resolution fails.

For interactive debugging the manual flow (what the throwaway `/tmp`
drivers did) is still useful - it shows each command's raw output:

1. Mount the share: `mount_smbfs //user:pass@192.0.2.193/LB
   ~/net/target.lb` (URL-quote the password; `<mount>/scratch` is
   DU0:[SCRATCH], the telnet session's default directory).
2. Purge old versions FIRST: `pip name.tsk;* /de`, then confirm
   `dir name.tsk` says "No such file" - an SMB write onto an existing
   name overwrites in place, and the directory entry (version,
   timestamp) may not reveal that it happened.
3. Copy the image to `<mount>/scratch/` with a LOWERCASE destination
   name; it lands as `;1`, raw blocks (no RMS header - the image runs).
4. Telnet (credentials from `target.env` via `tools/rsxtelnet.py`),
   `set def [scratch]`, then per image: `pip /co=name.tsk` (30s; the
   extension is required - it creates the contiguous next version,
   which is what `run` picks), `run name` (25-30s; a TestTimeout
   exception carries the captured output for a spinning task),
   `pip name.tsk;* /de`.
5. Judge the status line; a failing run prints a diagnostic line
   (`R3DBG`/`R4DBG`) with the observed values in hex.