// cguprobe - the unit-partitioning probe (the rsx11m-rt factoring's
// second consumer): a bin crate that (a) consumes rsx11m-rt through the
// driver's --extern bridge - the handoff's "multiple crates" test, the
// first real dependency in the tree - and (b) forces multiple codegen
// units via -Ccodegen-units=2, qualifying the partitioning, naming,
// and linking machinery R7's node bookkeeping builds on.
//
// The experiment (rust/README.md, "cguprobe" findings): whether the
// flag survives the backend's pdp11 export path or the single-output-
// file guard (rustc_session config.rs should_override_cgus...) resets
// it to 1.  Both outcomes qualify: N CGUs -> the partitioning machinery
// runs; 1 CGU -> "multi-CGU export is inert with this backend" is a
// finding R7 needs.
//
// Evidence: six known-answer checks in the abiprobe discipline in
// miniature - expected values hardcoded here, computed values compared,
// first failure diagnosed (the failing check's number on its own line).
// The checks cross module boundaries on purpose: main -> alpha (mix,
// fold), main -> beta (score, score2), and the back direction
// main -> beta -> alpha (round2, truncate16) - so a split partition
// must link cross-unit calls to run at all.  The run-time tier (putline,
// the panic handler) is rsx11m-rt's; this crate defines no
// #[panic_handler] - the lang item resolves from the extern crate.
//
// Subset rules as everywhere in the probes: #![no_std], no closures, no
// inherent methods on primitives or slices, while loops only; wrapping
// u32 arithmetic via the operators with -Coverflow-checks=off.

#![no_std]
#![no_main]

use rsx11m_rt::putline;

mod alpha;
mod beta;

// --- output helpers (the subset has no fmt: every line is a static
// byte string through rt::putline; a digit is a one-byte write) ---

fn putstr(s: *const u8, n: i16) {
    putline(s, n);
}

fn putdigit(d: u8) {
    putline(&d as *const u8 as *const u8, 1);
}

// "RUST CGUPROBE " header, then one character per check: '.' pass, or
// the failing check's number ("F3") so the first failure is diagnosed
// by position; then the verdict line.  The suite expects
// RUST CGUPROBE \.{6} and fails on FAIL.
#[no_mangle]
pub extern "C" fn main() -> i16 {
    putstr(b"RUST CGUPROBE " as *const u8, 14);
    let mut bad: i16 = 0;

    // 1: main -> alpha, the mix chain (wrapping u32 mul/xor/shr).
    if alpha::mix(0x1234ABCD) != 0xD45A1EEB {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'1');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 2: main -> alpha, the byte fold (pointer walk, u8 -> u32 extend).
    static BYTES: [u8; 8] = [0x53, 0x54, 0x4B, 0x4C, 0x01, 0x02, 0xFF, 0xFE];
    if alpha::fold(&BYTES as *const [u8; 8] as *const u8, 8) != 0x4141413E {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'2');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 3: main -> beta, the fused multiply-add score.
    if beta::score(0x1234, 0xFFFF, 7, 0xA5A5A5A5) != 0xB7964876 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'3');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 4: main -> beta, the signed-argument score (i16 -> u32 extend).
    if beta::score2(-3, 0x100, 1) != 0xFFFFFCFF {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'4');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 5: main -> beta -> alpha, the back direction (beta calls
    // alpha::mix twice; a split partition links this cross-unit).
    if beta::round2(0x1234ABCD) != 0x1B1CF3E8 {
        bad += 1;
        putstr(b"F" as *const u8, 1);
        putdigit(b'5');
    } else {
        putstr(b"." as *const u8, 1);
    }

    // 6: main -> beta -> alpha, the i16 truncation boundary (beta
    // truncates alpha's mix result's high word).
    if beta::truncate16(0x1234ABCD) != -11174 {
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