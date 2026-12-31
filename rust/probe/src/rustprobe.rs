// rustprobe.rs - the R1 gate probe: basic scalar and pointer functions
// for pdp11-dec-rsx11m, compiled by the Rustic C backend and called from
// C (r1main.c) inside an RSX task on The target.
//
// #![no_core] is deliberate (handoff R1: "no_core tiny controlled probes
// if needed"): the Rustic toolchain is stable-channel and the sysroot
// carries no core rlib for this target yet (R2 builds one for hello).
// Every function here is panic-free by construction - no indexing, no
// division, no Option/Result - and build.sh passes -Coverflow-checks=off
// so `+`/`*` do not lower to overflow-checked panic paths.  Checked
// arithmetic and its preamble helpers are R3 territory.
//
// Names follow the rsx11m-tools object-name convention (rsxcc.py
// dec_name: upper-case, underscores to dots, truncated to 6
// RAD50-safe characters): rpaddw -> RPADDW, rptop -> RPTOP, etc.
// Keep every name unique in its first six characters.
//
// R1 verification items (rust/README.md):
//   - pointer width: rptop must yield a 16-bit value (the generated C
//     renders usize as __rustc_usize; the RSX preamble typedefs it
//     uint16_t).
//   - FnAbi: i16/i32 arguments and returns per the GCC PDP-11 C ABI
//     (handoff section 4); r1main.c checks known values and the
//     word-address round trip.
//   - no host libc/runtime imports: the task links against GCC.OLB and
//     SYSLIB only.

#![no_core]
#![feature(no_core, lang_items)]

// rustc implicitly requires the sized lang items for every type used in a
// signature, even in a #![no_core] crate.  Current rustc splits the Sized
// hierarchy into three lang items (core/src/marker.rs); declare the whole
// chain, empty - the probe never needs an actual Sized implementation.
#[lang = "pointee_sized"]
trait PointeeSized {}

#[lang = "meta_sized"]
trait MetaSized: PointeeSized {}

#[lang = "sized"]
trait Sized: MetaSized {}

// typeck resolves `+`/`-`/`*` through these operator lang items
// (rustc_hir_typeck/src/op.rs); primitive arithmetic lowers to MIR
// binops and never calls through the trait.  The impls are blanket
// generics on purpose: concrete impls (minicore's per-type form) get
// codegen'd by rustc_codegen_c even when never called - it emits every
// concrete function in the crate - and their v0-mangled names collide
// under rsxcc's 6-character dec_name mapping (.RNVXS...).  Generic
// instances are only monomorphized when used, and these never are, so
// nothing reaches the C output.
#[lang = "add"]
trait Add<Rhs = Self> {
    type Output;

    fn add(self, rhs: Rhs) -> Self::Output;
}

#[lang = "sub"]
trait Sub<Rhs = Self> {
    type Output;

    fn sub(self, rhs: Rhs) -> Self::Output;
}

#[lang = "mul"]
trait Mul<Rhs = Self> {
    type Output;

    fn mul(self, rhs: Rhs) -> Self::Output;
}

impl<T> Add<T> for T {
    type Output = T;

    fn add(self, _rhs: T) -> T {
        loop {}
    }
}

impl<T> Sub<T> for T {
    type Output = T;

    fn sub(self, _rhs: T) -> T {
        loop {}
    }
}

impl<T> Mul<T> for T {
    type Output = T;

    fn mul(self, _rhs: T) -> T {
        loop {}
    }
}

// The move/copy checks require the Copy lang item (rustc_trait_selection
// asks for it with DUMMY_SP), and in current rustc the builtin copy
// rules deliberately exclude integers ("Implementations provided in
// libcore" - candidate_assembly.rs) - hence the explicit impls, exactly
// as minicore does.
#[lang = "copy"]
trait Copy: Sized {}

impl Copy for i16 {}
impl Copy for i32 {}
impl Copy for usize {}

/// i16 addition (native word arithmetic under -mint16).
#[no_mangle]
pub extern "C" fn rpaddw(a: i16, b: i16) -> i16 {
    a + b
}

/// i16 subtraction.
#[no_mangle]
pub extern "C" fn rpsubw(a: i16, b: i16) -> i16 {
    a - b
}

/// i16 multiplication.  Test values stay inside the i16 range: C's int
/// is 16-bit under -mint16, and signed overflow in the generated C is
/// UB that rsxcc does not paper over with -fwrapv (handoff 3.2).
#[no_mangle]
pub extern "C" fn rpmulw(a: i16, b: i16) -> i16 {
    a * b
}

/// i32 addition (`long` arithmetic on this target; software, but exact).
#[no_mangle]
pub extern "C" fn rpaddl(a: i32, b: i32) -> i32 {
    a + b
}

/// Load a 16-bit word through a pointer (word address == value).
#[no_mangle]
pub unsafe extern "C" fn rpldw(p: *const i16) -> i16 {
    *p
}

/// Store a 16-bit word through a pointer.
#[no_mangle]
pub unsafe extern "C" fn rpstw(p: *mut i16, v: i16) {
    *p = v;
}

/// Pointer -> usize: proves pointer-width integers are 16-bit on this
/// target.  r1main.c compares the result against the word address it
/// passed in.
#[no_mangle]
pub extern "C" fn rptop(p: *const i16) -> usize {
    p as usize
}

/// usize (pointer-width) addition.
#[no_mangle]
pub extern "C" fn rpaddu(a: usize, b: usize) -> usize {
    a + b
}