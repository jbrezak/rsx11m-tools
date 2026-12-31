// rshlo - the genuine #![no_std] hello for RSX-11M-Plus (handoff R2).
//
// Mirrors tests/gcc/hello.c: one $QIO$WC write of a fixed string to TI:,
// no year formatting, no arithmetic beyond the QIO parameter list.  The
// task proves the R2 profile end to end: real no_std against the target
// core subset (rust/core), panic=abort with a diagnosing panic handler,
// START.OBJ -> MAIN startup, the rsx11m-tools symbol mapper (this crate
// emits v0-mangled names: the panic shim and putline), and a flat plus
// split-I/D task image.
//
// link_name propagation through rustc_codegen_c is verified here (R1
// open item 4): the generated C declares the adapter as G_WTQ with
// __asm__("G$WTQ"), so the object symbol is G$WTQ and rsxcc's dec_name
// passes it through unchanged (G$WTQ is already six RAD50-safe chars).
//
// The core subset deliberately lacks slice/array inherent methods, so
// buffer addresses go through pointer casts (&[T; N] -> *const [T; N]
// -> *const T -> usize), which are builtin and need no library support.

#![no_std]
#![no_main]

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
}

/// One $QIO$WC write of `n` bytes at word address `s` to TI:1, the same
/// sequence as tests/gcc/hello.c.  WTQIO blocks until the write
/// finishes, so no explicit EFN wait is needed.
fn putline(s: *const u8, n: i16) {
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

// panic = abort, no unwinding (handoff section 5: "one panic handler
// recording minimal diagnosis followed by an RSX exit/abort").  The
// diagnosis half is here: a fixed string to TI: through the same adapter.
// The exit half deliberately spins: a clean executive exit from the
// panic path needs either the DEC C run-time's C$EXIT (G$EXT adapter -
// a different run-time profile, handoff section 5: "do not mix profiles
// without adapter proof") or a small .mac EMT shim; that belongs to
// rsx11m-rt (R4).  Nothing in this crate can panic - no indexing, no
// division, no Option/Result, and build.sh passes -Coverflow-checks=off
// - so the spin is unreachable in the R2 gate.
#[panic_handler]
fn panic(_info: &PanicInfo) -> ! {
    static LINE: [u8; 12] = *b"RUST PANIC\r\n";
    putline(&LINE as *const [u8; 12] as *const u8, 12);
    loop {}
}

// START.OBJ does `JSR PC,MAIN`; rsxcc uppercases `main` to MAIN.
// The GCC PDP-11 C ABI returns short in R0; START ignores the status
// (it always finishes with EMT 377), the printed line is the gate.
#[no_mangle]
pub extern "C" fn main() -> i16 {
    static LINE: [u8; 12] = *b"RUST HELLO\r\n";
    putline(&LINE as *const [u8; 12] as *const u8, 12);
    0
}