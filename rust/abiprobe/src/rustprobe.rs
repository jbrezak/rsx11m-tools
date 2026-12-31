// rustprobe.rs - the ABI probe (M4 / handoff line 81: "test known-answer
// vectors on target").  The native stackrs rules (M3) consume a 32-bit
// scalar surface across the C boundary - u32 by value both directions,
// wrapping arithmetic, division/remainder, shifts, and the i16 boundary
// (sign extension and truncation) - and R3 qualified wide integers only
// with the wide-intermediate pattern, never 32-bit known-answer.  This
// probe is that qualification: every function below is exported for the
// C caller (abimain.c), which compares the result against a hardcoded
// host-computed expected value AND computes the same operation in
// `unsigned long` (the target's 4-byte type, what the backend maps u32
// to) and compares that too - so a shared bug in the lowered helpers
// cannot pass by agreeing with itself.
//
// The backend lowers u32 arithmetic through the wide (64-bit) type with
// explicit truncation (stackrs generated C: `uint32_t` temps, ULL
// constants, masks); on pdp11 xgcc that lands on the 32-bit helpers
// (G$MLL/G$DVL/G$MDL via the rsxnames.def mapping) - the vectors below
// are what proves it on target rather than inferring it from the link
// map.
//
// Subset rules as everywhere in the probes: #![no_std], no closures, no
// inherent methods on primitives, while loops only; wrapping u32
// arithmetic via the operators with -Coverflow-checks=off.  The div and
// mod functions keep the natural `/` and `%`: the divide-by-zero guard
// rustc emits for a variable divisor is part of the qualified surface,
// and the vectors all carry nonzero divisors.

#![no_std]

// --- the qualified surface (signatures map to the backend's C
// emission: u32 <-> uint32_t, i16 <-> int16_t) ---

// Wrapping multiply: the operands cross as uint32_t, the product is
// computed wide and truncated - both the helper resolution and the
// truncation are under test.
#[no_mangle]
pub extern "C" fn abi_mul(a: u32, b: u32) -> u32 {
    a * b
}

// Wrapping add and sub: the carry/borrow path through the wide type.
#[no_mangle]
pub extern "C" fn abi_add(a: u32, b: u32) -> u32 {
    a + b
}

#[no_mangle]
pub extern "C" fn abi_sub(a: u32, b: u32) -> u32 {
    a - b
}

// The stackrs LCG (game.rs): a while loop over a u32 seed with an i16
// step count - mixed-width arguments in one signature, and a loop-
// carried wide product truncated every iteration.
#[no_mangle]
pub extern "C" fn abi_lcg(seed: u32, steps: i16) -> u32 {
    let mut r = seed;
    let mut n = steps;
    while n > 0 {
        r = r * 1664525 + 1013904223;
        n -= 1;
    }
    r
}

// Division and remainder with a variable divisor: the zero-divisor
// guard plus the 32-bit helper lowering (G$UDL/G$UML territory).
#[no_mangle]
pub extern "C" fn abi_div(a: u32, b: u32) -> u32 {
    a / b
}

#[no_mangle]
pub extern "C" fn abi_mod(a: u32, b: u32) -> u32 {
    a % b
}

// Shift right by a variable i16 count: the count crosses as int16_t,
// the value as uint32_t.  The subset's core carries only the same-type
// shift impls, so the count converts explicitly (the vectors' counts
// are all non-negative; the conversion itself is the sign-extension
// surface abi_sext qualifies separately).
#[no_mangle]
pub extern "C" fn abi_shr(n: u32, s: i16) -> u32 {
    n >> (s as u32)
}

// Sign extension at the boundary: i16 in, u32 out.  The stackrs score
// (gmlvl's u32) and the key decoder's i16 action codes live on either
// side of this.
#[no_mangle]
pub extern "C" fn abi_sext(v: i16) -> u32 {
    v as u32
}

// Truncation at the boundary: u32 in, i16 out (the reverse cast).
#[no_mangle]
pub extern "C" fn abi_trunc(v: u32) -> i16 {
    v as i16
}

// Three arguments and a fused multiply-add shape: the many-argument
// call convention plus two wide products in one expression.
#[no_mangle]
pub extern "C" fn abi_mix3(a: u32, b: u32, c: u32) -> u32 {
    a * b + c
}

// panic = abort, no unwinding (handoff section 5): one diagnostic line
// to TI: through the WTQ adapter, then the spin.  Unreachable in the
// gate - overflow checks are off and every divisor in the vectors is
// nonzero - but the div/mod guards above make the handler necessary.
// The write shape is the proven TI: path (stdio.c's wr and the C
// harness's putline): $IO.$WAL (0400) to LUN 1, no DPB.
extern "C" {
    #[link_name = "G$WTQ"]
    fn wtqio(
        fnc: *mut i16,
        lun: *mut i16,
        efn: *mut i16,
        dpb: *mut i16,
        iosb: *mut i16,
        prm: *mut i16,
        sts: *mut i16,
    );
}

#[panic_handler]
fn panic(_info: &core::panic::PanicInfo) -> ! {
    static LINE: [u8; 12] = *b"RUST PANIC\r\n";
    let s = &LINE as *const [u8; 12] as *const u8;
    let mut fnc: i16 = 0o400;
    let mut lun: i16 = 1;
    let mut efn: i16 = 1;
    let mut nul: i16 = -1; // no DPB
    let mut iosb: [i16; 2] = [0; 2];
    let mut sts: i16 = 0;
    // QIO parameter list: [buffer word address, byte count, 0, 0, 0, 0].
    // On a 16-bit pointer target the usize -> i16 cast is a no-op.
    let mut prm: [i16; 6] = [s as usize as i16, 12, 0, 0, 0, 0];
    unsafe {
        wtqio(
            &mut fnc as *mut i16,
            &mut lun as *mut i16,
            &mut efn as *mut i16,
            &mut nul as *mut i16,
            &mut iosb as *mut [i16; 2] as *mut i16,
            &mut prm as *mut [i16; 6] as *mut i16,
            &mut sts as *mut i16,
        );
    }
    loop {}
}