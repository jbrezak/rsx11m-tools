// dynprobe - the trait/vtable qualification probe (R7a): the first
// crate to emit a vtable.  A bin crate that consumes rsx11m-rt through
// the driver's --extern bridge (the cguprobe pattern) and exercises the
// `&dyn Trait` machinery the R6 backend dispatch decision rests on.
//
// What this probe exists to qualify (doc/rust11-toolchain-design.md
// §7, R7; doc/rust11-toolchain-design.md §8):
//   - `&dyn Trait` is a fat pointer: two 16-bit words (data + vtable),
//     checked here via const size_of (FAT == THIN*2 == 4).
//   - The vtable global the backend emits (a `static _bytesN` per the
//     R7a discovery; NOT the predicted `_RV`/`_RC`/`_RT` symbols) and
//     its placement in D-space.
//   - Dynamic dispatch through a trait object: method calls resolved
//     through the vtable at runtime (area/rename on two impls).
//   - The `&mut self` path (rename) - the `&mut` CoerceUnsized impl.
//
// Evidence: six known-answer checks in the cguprobe discipline -
// expected values hardcoded here, computed values compared, first
// failure diagnosed (the failing check's number).  The run-time tier
// (putline, the panic handler) is rsx11m-rt's; this crate defines no
// #[panic_handler] - the lang item resolves from the extern crate.
//
// Subset rules as everywhere in the probes: #![no_std], no closures,
// no inherent methods on primitives or slices, while loops only;
// wrapping u32 arithmetic via the operators with -Coverflow-checks=off.
// R7a discovery constraints (recorded so the next crate does not
// rediscover them):
//   - `core::mem::size_of::<T>()` as a runtime call ICEs ("Nullary
//     intrinsic size_of must be called in a const block"); use `const`.
//   - the subset has no integer inherent methods (no `wrapping_add`);
//     use `+`/`*` with overflow-checks off.

#![no_std]
#![no_main]

use rsx11m_rt::putline;

// --- output helpers (the subset has no fmt: every line is a static
// byte string through rt::putline; a digit is a one-byte write) ---

fn putstr(s: *const u8, n: i16) {
    putline(s, n);
}

fn putdigit(d: u8) {
    putline(&d as *const u8 as *const u8, 1);
}

// The trait under qualification: one `&self` method, one `&mut self`.
// Two impls so dynamic dispatch has something to resolve.
pub trait Shape {
    fn area(&self) -> u32;
    fn rename(&mut self, seed: u32) -> u32;
}

// A VT100-ish sink stand-in: area scales x, rename xors it.
struct Square(u32);
impl Shape for Square {
    fn area(&self) -> u32 {
        self.0 * self.0
    }
    fn rename(&mut self, seed: u32) -> u32 {
        self.0 ^= seed;
        self.0
    }
}

// The trivial recorder stand-in: area triples, rename adds.
struct Circle(u32);
impl Shape for Circle {
    fn area(&self) -> u32 {
        self.0 * self.0 * 3
    }
    fn rename(&mut self, seed: u32) -> u32 {
        self.0 += seed;
        self.0
    }
}

// Dispatch through a trait object (the `&self` path).
fn call_area(s: &dyn Shape) -> u32 {
    s.area()
}

// Dispatch through a trait object (the `&mut self` path - the
// `&mut` CoerceUnsized impl).
fn call_rename(s: &mut dyn Shape, seed: u32) -> u32 {
    s.rename(seed)
}

// Fat-pointer width qualification, via const size_of (the runtime-call
// form ICEs on this toolchain).  THIN = &Square = 2 bytes (one 16-bit
// word); FAT = &dyn Shape must be two words = 4 bytes.
const THIN: usize = core::mem::size_of::<&Square>();
const FAT: usize = core::mem::size_of::<&dyn Shape>();

// "RUST DYNPROBE " header, then one character per check: '.' pass, or
// the failing check's number ("F3") so the first failure is diagnosed
// by position; then the verdict line.  The suite expects
// RUST DYNPROBE \.{6} and fails on FAIL.
#[no_mangle]
pub extern "C" fn main() -> i16 {
    putstr(b"RUST DYNPROBE " as *const u8, 14);
    let mut bad: i16 = 0;

    // 1: area(Square 5) == 25, through &dyn (the `&self` dispatch).
    let sq = Square(5);
    if call_area(&sq) != 25 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'1');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 2: area(Circle 4) == 48, through &dyn (different impl, same trait).
    let ci = Circle(4);
    if call_area(&ci) != 48 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'2');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 3: rename(Square 7, seed 5) == 2 (7^5), through &mut dyn.
    let mut sq2 = Square(7);
    if call_rename(&mut sq2, 5) != 2 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'3');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 4: rename(Circle 8, seed 3) == 11 (8+3), through &mut dyn.
    let mut ci2 = Circle(8);
    if call_rename(&mut ci2, 3) != 11 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'4');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 5: the mutation landed in the concrete object (the &mut dyn path
    //    wrote through the fat pointer's data word).
    if sq2.0 != 2 || ci2.0 != 11 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'5');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 6: fat pointer is two 16-bit words: FAT == THIN*2 == 4.
    if FAT != THIN * 2 || THIN != 2 || FAT != 4 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'6');
    } else {
        putstr(b"." as *const u8, 1);
    }

    putstr(b"\r\n" as *const u8, 2);
    if bad == 0 {
        putstr(b"OK\r\n" as *const u8, 4);
    } else {
        putstr(b"FAIL " as *const u8, 5);
        putdigit(b'0' + bad as u8);
        putstr(b"\r\n" as *const u8, 2);
    }
    0
}