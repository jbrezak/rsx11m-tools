//! rsx11m-rt - the RSX-11M/PDP-11 Rust run-time tier (handoff section 5).
//!
//! The tier every `#![no_std]` task crate needs and none should carry
//! twice (it existed as four hand copies - hello, abiprobe, r4probe,
//! stackrs - before this factor):
//!
//!   - the `G$WTQ` SYSLIB adapter extern (the 7-argument WTQIO shape,
//!     hello/src/main.rs's R1-proven `#[link_name]` pattern);
//!   - `putline`: one blocking `$QIO$WC` write of `n` bytes at word
//!     address `s` to TI:1 (hello's sequence, tests/gcc/hello.c's shape);
//!   - the `#[panic_handler]`: the `RUST PANIC` diagnosis line through
//!     `putline`, then a clean executive exit - the `G$XIT` adapter
//!     (mkadapt's emt stream: push the EXIT$ directive block, EMT 377,
//!     the sequence start.mac runs after MAIN returns).  The exit half
//!     landed 2026-12-29 (the deferred follow-up this tier was factored
//!     with): a trapped task now terminates with its diagnostic instead
//!     of spinning the terminal.  G$XIT rides GCC.OLB like G$WTQ does -
//!     the adapter stream assembles it in every consumer build, and
//!     link11 pulls it on the handler's reference, so consumers link
//!     nothing per-crate for it.  (The G$EXT/C$EXIT alternative stays
//!     unproven: it is the DEC C run-time profile, and no DEC C run-time
//!     is in the link - hello's "do not mix profiles without adapter
//!     proof" caveat stands.)
//!
//! Consumption (the rust/cguprobe/build.sh shape): the consumer build
//! passes `--extern rsx11m_rt=<this crate's outdir>/librsx11m_rt.rmeta`
//! to rustc and links the crate's exported C (`rsx11m_rt.c`, via
//! RUSTC_CSOURCES_DIR at this build) as an object beside the core C -
//! the ABICORE.OBJ pattern.  The consumer defines no `#[panic_handler]`
//! of its own: the lang item resolves from this crate's metadata (the
//! panic-halt pattern; core's lang items prove cross-crate resolution).
//!
//! Not in rt (deliberate): the mem/arith surface - the preamble declares
//! the externs, tools/rsxlib/string.c defines them, rust/core carries
//! the arithmetic lang items.  The wider raw-adapter duplication (r4probe
//! <-> stackrs sys.rs) is a later increment; rt references/validates
//! that split, it does not re-host it.

#![no_std]

use core::panic::PanicInfo;

// SYSLIB adapter, reached through the GCC G$ name (tools/rsxnames.def and
// mkadapt.py generate the adapter objects; the C side declares them with
// __asm__("G$WTQ") - the Rust side forces the same object name through
// rustc's link_name mechanism).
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

    // The executive exit adapter (mkadapt's emt stream: EXIT$ directive
    // block on the stack, EMT 377).  $EXIT does not return; the adapter
    // ends in HALT as the never-reached fallback.
    #[link_name = "G$XIT"]
    fn rsxexit() -> !;
}

/// One $QIO$WC write of `n` bytes at word address `s` to TI:1, the same
/// sequence as tests/gcc/hello.c.  WTQIO blocks until the write
/// finishes, so no explicit EFN wait is needed.
pub fn putline(s: *const u8, n: i16) {
    let mut fnc: i16 = 0o400; // $IO.$WAL (write)
    let mut lun: i16 = 1; // TI:
    let mut efn: i16 = 1;
    let mut nul: i16 = -1; // no DPB
    let mut iosb: [i16; 2] = [0; 2];
    let mut sts: i16 = 0;
    // QIO parameter list: [buffer word address, byte count, 0, 0, 0, 0].
    // On a 16-bit pointer target the buffer address is already the word
    // address; the usize -> i16 cast is a no-op when pointer width is 16.
    let mut prm: [i16; 6] = [s as usize as i16, n, 0, 0, 0, 0];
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
}

// panic = abort, no unwinding (handoff section 5): the fixed diagnosis
// string to TI:, then the executive exit.  Nothing in a well-formed gate
// crate can panic (no indexing, no division by a variable) and build.sh
// passes -Coverflow-checks=off, so neither half is reachable in the
// gates; the handler exists so a trap leaves a diagnostic and terminates
// cleanly instead of spinning.
#[panic_handler]
fn panic(_info: &PanicInfo) -> ! {
    static LINE: [u8; 12] = *b"RUST PANIC\r\n";
    putline(&LINE as *const [u8; 12] as *const u8, 12);
    unsafe { rsxexit() }
}