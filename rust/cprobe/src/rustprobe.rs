// rustprobe.rs - the R2 cprobe: basic scalar and pointer functions for
// pdp11-dec-rsx11m, compiled by the Rustic C backend as a genuine
// #![no_std] crate against the target core subset (rust/core) and called
// from C (cpmain.c) inside an RSX task on The target.
//
// This is the R1 gate probe (rust/probe, kept as the recorded gate)
// re-expressed in the R2 profile: #![no_core] with self-declared lang
// items becomes #![no_std] with the lang items owned by the core subset
// (minicore pattern, scaled to the target).  The function set, the C
// caller's checks and the ABI questions are unchanged, so the R1 and R2
// results are directly comparable.
//
// Every function is panic-free by construction - no indexing, no
// division, no Option/Result - and build.sh passes -Coverflow-checks=off
// so `+`/`*` do not lower to overflow-checked panic paths.  Checked
// arithmetic and its preamble helpers are R3 territory.
//
// Names follow the rsx11m-tools object-name convention (rsxcc.py
// dec_name: upper-case, underscores to dots, truncated to 6
// RAD50-safe characters): rpaddw -> RPADDW, rptop -> RPTOP, etc.
// Keep every name unique in its first six characters.
//
// R2 verification items (rust/README.md):
//   - genuine no_std: the operator traits, Copy and the sized chain come
//     from the core subset's rmeta, not from this crate.
//   - pointer width: rptop must yield a 16-bit value (the generated C
//     renders usize as __rustc_usize; the RSX preamble typedefs it
//     uint16_t).
//   - FnAbi: i16/i32 arguments and returns per the GCC PDP-11 C ABI
//     (handoff section 4); cpmain.c checks known values and the
//     word-address round trip.
//   - no host libc/runtime imports: the task links against GCC.OLB and
//     SYSLIB only.

#![no_std]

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
/// target.  cpmain.c compares the result against the word address it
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