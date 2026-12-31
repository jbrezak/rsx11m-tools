// rustprobe.rs - the R3 probe: core and semantic qualification for
// pdp11-dec-rsx11m (handoff R3: "math including checked/wrapping/
// overflow, casts, wide integers, constants and native/explicit endian,
// aggregate layout, slices, enums/niches, generic instantiation and
// FFI").  A genuine #![no_std] crate against the target core subset
// (rust/core), compiled by the Rustic C backend with
// **-Coverflow-checks=on** - the R2 profile's checks=off is lifted now
// that the subset carries the panic_const_* / panic_location lang items
// the checked-arithmetic Assert branches need (their bodies diverge;
// every checked operation here stays in range, so none runs on target).
//
// Element access to buffers goes through the transmute pattern, not the
// Index trait: rustc 1.94's indexing machinery (const-trait Index +
// SliceIndex double projection) rejects the subset's minimal impls -
// slice indexing ICEs trait selection, array indexing demands the
// panic_location machinery - see rust/README.md "R3 findings".  Raw
// pointer inherent methods (add/offset) do not exist in the subset
// (E0390 blocks inherent impls on primitives/fundamentals anywhere),
// so the qualified pattern is: transmute the pointer to usize, add,
// cast back, dereference.
//
// Names follow the rsx11m-tools object-name convention (rsxcc.py
// dec_name: upper-case, underscores to dots, first 6 RAD50-safe
// characters); keep every name unique in its first six characters.

#![no_std]

use core::mem::size_of;
use core::Option::{self, None, Some};

// --- wrapping/checked helpers (the subset cannot host inherent impls
//     on primitives - E0390 applies inside the --crate-name core crate
//     too - so the narrow profile expresses them as free functions;
//     the wide-intermediate pattern keeps every plain op in range
//     under -Coverflow-checks=on) ---

/// Wrapping u8 addition: wide (i16) sum, truncate.  Sum <= 510, no
/// u16/i16 overflow.
pub fn wrapping_add_u8(a: u8, b: u8) -> u8 {
    (a as i16 + b as i16) as u8
}

/// Wrapping u8 subtraction: wide (i16) difference, truncate.
/// Difference in [-255, 255], no overflow.
pub fn wrapping_sub_u8(a: u8, b: u8) -> u8 {
    (a as i16 - b as i16) as u8
}

/// Checked u16 addition: the comparison pattern (never evaluates the
/// sum on the overflow path, so checks=on cannot fire).
pub fn checked_add_u16(a: u16, b: u16) -> core::Option<u16> {
    if b > !0u16 - a {
        core::Option::None
    } else {
        core::Option::Some(a + b)
    }
}

/// Checked u16 multiplication: compare against the quotient bound.
/// `!0 / b` is safe (b != 0 on this path); the product never overflows
/// when `a <= !0 / b`.
pub fn checked_mul_u16(a: u16, b: u16) -> core::Option<u16> {
    if b != 0 && a > !0u16 / b {
        core::Option::None
    } else {
        core::Option::Some(a * b)
    }
}

/// Pointer + n elements via usize arithmetic: the subset has no
/// inherent pointer methods (E0390 blocks inherent impls on
/// primitives/fundamentals in any crate), so every pointer advance in
/// this probe goes through the qualified pattern.
unsafe fn poff<T>(p: *mut T, n: usize) -> *mut T {
    (p as usize + n * (const { size_of::<T>() })) as *mut T
}

// --- 0: u16/i16 scalar arithmetic (checks=on lowers each plain op to
//     the RSX preamble's __rustc_*_overflow helpers; values stay in
//     range so the panic branch never runs) ---

#[no_mangle]
pub extern "C" fn r3addw(a: i16, b: i16) -> i16 {
    a + b
}

#[no_mangle]
pub extern "C" fn r3subw(a: i16, b: i16) -> i16 {
    a - b
}

#[no_mangle]
pub extern "C" fn r3mulw(a: i16, b: i16) -> i16 {
    a * b
}

#[no_mangle]
pub extern "C" fn r3addu(a: u16, b: u16) -> u16 {
    a + b
}

/// u16 boundary add: 0xFFFF + 0 must not trip the (in-range) check.
#[no_mangle]
pub extern "C" fn r3bndw(a: u16, b: u16) -> u16 {
    a + b
}

// --- 1: exhaustive u8 arithmetic via the wrapping helpers ---

/// Exhaustive u8 add/sub/xor over all 256x256 pairs, folded into one
/// checksum (the C side compares against the host-computed value).
#[no_mangle]
pub extern "C" fn r3u8ex() -> u16 {
    let mut sum: u32 = 0;
    let mut a: u16 = 0;
    while a < 256 {
        let mut b: u16 = 0;
        while b < 256 {
            let x = a as u8;
            let y = b as u8;
            sum += wrapping_add_u8(x, y) as u32;
            sum += wrapping_sub_u8(x, y) as u32;
            sum += (x ^ y) as u32;
            b += 1;
        }
        a += 1;
    }
    (sum & 0xFFFF) as u16
}

// --- 2: checked/wrapping semantics ---

/// checked_add_u16(0xFFFF, 1) must be None; (0xFFFE, 1) must be Some(0xFFFF).
/// Returns 0 when both hold (and stores 0xFFFF in *f), 1 when the
/// overflow case wrongly yielded a value, 2 when the in-range case
/// wrongly yielded None.
#[no_mangle]
pub extern "C" fn r3ckad(f: *mut u16) -> u16 {
    let bad = match checked_add_u16(0xFFFF, 1) {
        core::Option::Some(_) => 1,
        core::Option::None => 0,
    };
    match checked_add_u16(0xFFFE, 1) {
        core::Option::Some(v) => {
            unsafe { *f = v };
            bad
        }
        core::Option::None => 2,
    }
}

/// checked_mul_u16(0x100, 0x100) must be None (256*256 > 0xFFFF);
/// (0x100, 0xFF) must be Some(0xFF00).  Return codes as r3ckad.
#[no_mangle]
pub extern "C" fn r3ckmu(f: *mut u16) -> u16 {
    let bad = match checked_mul_u16(0x100, 0x100) {
        core::Option::Some(_) => 1,
        core::Option::None => 0,
    };
    match checked_mul_u16(0x100, 0xFF) {
        core::Option::Some(v) => {
            unsafe { *f = v };
            bad
        }
        core::Option::None => 2,
    }
}

/// Wrapping via the helpers: 200+100 = 44, 10-20 = 246 (mod 256).
#[no_mangle]
pub extern "C" fn r3wrap(f: *mut u16) -> u16 {
    unsafe {
        *f = (wrapping_add_u8(200, 100) as u16) | ((wrapping_sub_u8(10, 20) as u16) << 8);
    }
    0
}

// --- 3: casts (truncation and sign/zero extension across widths) ---

#[no_mangle]
pub extern "C" fn r3cast(f: *mut u16) -> u16 {
    unsafe {
        // i16 -> i32 sign extension, u16 -> i32 zero extension
        let a: i32 = (-2i16) as i32;
        let b: i32 = (0xFFFFu16) as i32;
        // i32 -> i16 truncation, u32 -> u16 truncation
        let c: i16 = (0x0001_2345i32) as i16;
        let d: u16 = (0x0001_2345u32) as u16;
        // u8 -> i16 zero extension, i8 -> i16 sign extension
        let e: i16 = (0xABu8) as i16;
        let g: i16 = (-1i8) as i16;
        *f = (a as u16) ^ (b as u16) ^ (c as u16) ^ d ^ (e as u16) ^ (g as u16);
        // second word: the full wide values, for exact comparison
        // (returned separately via r3extnd below)
    }
    0
}

#[no_mangle]
pub extern "C" fn r3extnd() -> i32 {
    // i32 <- i16 sign extension and u16 <- u16 zero extension, exact
    let a: i32 = (-2i16) as i32;
    let b: i32 = (0xFFFFu16) as i32;
    (a << 16) | b
}

// --- 4: wide integers (i64/u64 software arithmetic; i32 boundaries) ---

#[no_mangle]
pub extern "C" fn r3wide(f: *mut i32) -> u16 {
    unsafe {
        let a: i64 = 0x0000_0001_0000_0002i64;
        let b: i64 = 0x0000_0000_FFFF_FFFFi64;
        *f = ((a + b) & 0xFFFF_FFFF) as i32; // 0x0001_0001 ... low word
        let s: i64 = 100000i64 * 100000i64; // product fits i64 (no overflow, checks=on)
        if s != 10_000_000_000i64 {
            return 1;
        }
        // i32 boundaries through the ABI
        let m: i32 = i32_min();
        let n: i32 = i32_max();
        *poff(f, 1) = m;
        *poff(f, 2) = n;
        0
    }
}

fn i32_min() -> i32 {
    // 0x8000_0000 as i32: the literal does not fit i32 directly;
    // build it from the unsigned pattern.
    (0x8000_0000u32) as i32
}

fn i32_max() -> i32 {
    0x7FFF_FFFFi32
}

// --- 5: constants (min/max through the ABI, shift edges) ---

#[no_mangle]
pub extern "C" fn r3const(f: *mut i32) -> u16 {
    unsafe {
        *f = const_u16_max() as i32;
        *poff(f, 1) = const_i16_min() as i32;
        *poff(f, 2) = const_i16_max() as i32;
        // shift edges: << 0, << (width-1), >> (width-1)
        let s1: u16 = 1u16 << 0;
        let s2: u16 = 1u16 << 15;
        let s3: u16 = 0x8000u16 >> 15;
        let s4: u32 = 1u32 << 31;
        if s1 != 1 || s2 != 0x8000 || s3 != 1 || s4 != 0x8000_0000u32 {
            return 1;
        }
        *poff(f, 3) = s4 as i32;
        0
    }
}

pub const fn const_u16_max() -> u16 {
    !0u16
}

pub const fn const_i16_min() -> i16 {
    // i16::MIN pattern: 0x8000 as i16 (the literal form needs the cast)
    (0x8000u16) as i16
}

pub const fn const_i16_max() -> i16 {
    0x7FFF
}

// --- 6: endian (the memory-representation contract, open item 6:
//     xgcc -m45 -mint16 stores multi-word scalars HIGH word first;
//     rustc's declared layout is little-endian.  The probe stores a
//     known u32 into the caller's buffer; the C harness reads the four
//     bytes back itself and compares against the measured contract.
//     The read-back must happen on the C side, across the call
//     boundary: when the generated C both stores the constant and
//     reads its bytes, xgcc's constant folder assumes a little-endian
//     image for the whole 32-bit value and mis-folds the byte loads
//     (R3 finding - the store it emits is high-word-first, but the
//     folded loads use the low word's bytes).) ---

/// Store 0x12345678 as a u32 into the caller's 4-byte buffer; the
/// C driver observes the stored byte order through a char view.
#[no_mangle]
pub extern "C" fn r3endian(f: *mut u8) -> u16 {
    unsafe {
        *(f as *mut u32) = 0x1234_5678u32;
    }
    0
}

/// Size/alignment facts the C harness cross-checks with sizeof.
#[no_mangle]
pub extern "C" fn r3sizes(f: *mut i32) -> u16 {
    unsafe {
        *f = (const { size_of::<u8>() }) as i32;
        *poff(f, 1) = (const { size_of::<u16>() }) as i32;
        *poff(f, 2) = (const { size_of::<u32>() }) as i32;
        *poff(f, 3) = (const { size_of::<i64>() }) as i32;
        0
    }
}

// --- 7: aggregate layout (#[repr(C)] struct field offsets and the
//     packed-field-bytes question from the test matrix) ---

#[repr(C)]
pub struct Pair {
    pub a: u16,
    pub b: u8,
}

#[repr(C)]
pub struct Packed {
    pub x: u8,
    pub y: u16,
}

/// Field offsets of Pair/Packed, in words: a, b, x, y.  repr(C) on
/// this target means word alignment for every field (xgcc -m45
/// alignment 2), so Packed is x@0, pad@1, y@2 - size 4.
#[no_mangle]
pub extern "C" fn r3layout(f: *mut i32) -> u16 {
    unsafe {
        let p = Pair { a: 0x1111, b: 0x22 };
        let base = &p as *const Pair as usize;
        *f = ((&p.a as *const u16 as usize - base) / 2) as i32;
        *poff(f, 1) = ((&p.b as *const u8 as usize - base)) as i32;
        let q = Packed { x: 0x33, y: 0x4444 };
        let qbase = &q as *const Packed as usize;
        *poff(f, 2) = ((&q.x as *const u8 as usize - qbase)) as i32;
        *poff(f, 3) = ((&q.y as *const u16 as usize - qbase) / 2) as i32;
        0
    }
}

// --- 8: slices (the qualified transmute pattern + the fat-pointer
//     FFI shape) ---

/// Sum of a C-passed byte buffer (plain pointer + length - the
/// C-friendly slice shape; slice_from_raw_parts does not exist in the
/// subset, and building a fat pointer from parts has no qualified
/// pattern yet, see README).
#[no_mangle]
pub extern "C" fn r3slicesum(p: *const u8, n: usize) -> u16 {
    let mut sum: u32 = 0;
    let mut i: usize = 0;
    while i < n {
        sum += unsafe { *((p as usize + i) as *const u8) } as u32;
        i += 1;
    }
    (sum & 0xFFFF) as u16
}

/// Fat-pointer FFI: takes a slice reference directly.  The backend
/// renders &[u8] as a two-word struct (data pointer + usize length);
/// the C side builds that struct by hand.
#[allow(improper_ctypes_definitions)]
#[no_mangle]
pub extern "C" fn r3slfat(s: &[u8]) -> u16 {
    let (data, len): (*const u8, usize) = unsafe { core::mem::transmute(s) };
    let mut sum: u32 = 0;
    let mut i: usize = 0;
    while i < len {
        sum += unsafe { *((data as usize + i) as *const u8) } as u32;
        i += 1;
    }
    (sum & 0xFFFF) as u16
}

// --- 9: enums/niches + generic instantiation ---

pub enum Shape {
    None,
    Point(u16, u16),
    PairU(u16, u16),
}

#[no_mangle]
pub extern "C" fn r3enum(f: *mut u16) -> u16 {
    unsafe {
        let a = Shape::None;
        let b = Shape::Point(0x1111, 0x2222);
        // record the size rustc chose (the exact layout is a measured
        // artifact - the generated C and this value document it; the
        // check below is match semantics, not a layout assumption)
        *f = (const { size_of::<Shape>() }) as u16;
        match a {
            Shape::None => {}
            _ => return 1,
        }
        match b {
            Shape::Point(x, y) => {
                if x != 0x1111 || y != 0x2222 {
                    return 2;
                }
                0
            }
            _ => 3,
        }
    }
}

/// Generic instantiation: monomorphized at two types; the v0 mangled
/// names exercise the rsxcc symbol mapper on the generic path.
fn swap<T>(a: T, b: T) -> (T, T) {
    (b, a)
}

#[no_mangle]
pub extern "C" fn r3generic(f: *mut u16) -> u16 {
    let (x, y) = swap(0x1111u16, 0x2222u16);
    let (p, q) = swap(-3i16, 5i16);
    unsafe {
        *f = x ^ y ^ (p as u16) ^ (q as u16);
    }
    if x != 0x2222 || y != 0x1111 || p != 5 || q != -3 {
        return 1;
    }
    0
}

// --- 10: FFI breadth (function pointer, callbacks, many args) ---

#[no_mangle]
pub extern "C" fn r3apply(f: Option<extern "C" fn(i16, i16) -> i16>, a: i16, b: i16) -> i16 {
    match f {
        Some(g) => g(a, b),
        None => 0xDEADu16 as i16,
    }
}

/// The callback the C side passes to r3apply.
#[no_mangle]
pub extern "C" fn r3cb(a: i16, b: i16) -> i16 {
    a * 3 - b
}

/// Many-argument call: 7 mixed-width args through the C ABI.
#[allow(clippy::too_many_arguments)]
#[no_mangle]
pub extern "C" fn r3many(
    a: i16,
    b: u16,
    c: i32,
    d: u32,
    e: u8,
    f2: i8,
    g: *const u8,
) -> u16 {
    let base = g as usize;
    (a as u16) ^ b ^ (c as u16) ^ (d as u16) ^ (e as u16) ^ (f2 as u16) ^ (base as u16)
}