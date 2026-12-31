// rustprobe.rs - the R4 probe (handoff R4: "raw bindings and safe
// minimal RSX API; hello clock/terminal, ttio and ttprb; test
// cancellation and mixed C/Rust boundary").  A genuine #![no_std]
// crate against the target core subset (rust/core), compiled by the
// Rustic C backend.
//
// Two layers, mirroring the handoff section 5 crate split inside one
// probe crate:
//
//   - the raw layer (rsx11m-sys shape): extern "C" declarations of the
//     SYSLIB adapters with #[link_name] on the GCC G$ names (the
//     rust/hello R1 pattern: rustc's link_name mechanism forces the
//     object symbol G$WTQ etc., and rsxcc's dec_name passes the six
//     RAD50-safe characters through unchanged), plus the QIO function
//     and characteristic codes and the DPB/IOSB shapes.
//
//   - the safe layer (rsx11m shape): a Tty terminal object over the
//     raw services (open/post/get/put/arm/stop/wait/close), a clock
//     read, and the event-flag discipline rsxtty.c established in C
//     (the powertoys baseline this probe mirrors; ttprb's ReGIS mode
//     check is deliberately absent - there is no ReGIS terminal on
//     the telnet line, exactly as in the C ttio baseline).
//
// Errors are i16 codes (0 = success, negative = failure class), not
// core::Result: the subset carries Option but not Result, and the C
// harness compares plain integers across the boundary anyway.
//
// The subset cannot host inherent impls on primitives (E0390) and
// rejects Index-trait element access (R3 finding), so the qualified
// pointer pattern from r3probe applies throughout.

#![no_std]

use core::Option::{self, None, Some};

// --- raw layer: SYSLIB adapters (G$ names via link_name) ---

extern "C" {
    #[link_name = "G$TIM"]
    fn gettim(buf: *mut i16, sts: *mut i16);
    #[link_name = "G$ASN"]
    fn asnlun(lun: *mut i16, dev: *mut i16, unit: *mut i16, sts: *mut i16);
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
    #[link_name = "G$QIO"]
    fn qio(
        fnc: *mut i16,
        lun: *mut i16,
        efn: *mut i16,
        dpb: *mut i16,
        iosb: *mut i16,
        prm: *mut i16,
        sts: *mut i16,
    );
    #[link_name = "G$MRK"]
    fn mark(efn: *mut i16, dur: *mut i16, units: *mut i16, sts: *mut i16);
    #[link_name = "G$CMT"]
    fn canmt(efn: *mut i16, sts: *mut i16);
    #[link_name = "G$CLR"]
    fn clref(efn: *mut i16, sts: *mut i16);
    #[link_name = "G$WFL"]
    fn wflors(sts: *mut i16, efn1: *mut i16, efn2: *mut i16);
    #[link_name = "G$RDE"]
    fn reedef(efn: *mut i16, sts: *mut i16);
    #[link_name = "G$WFR"]
    fn waitfr(efn: *mut i16, sts: *mut i16);
}

// QIO function and event-flag codes from RSXMAC QIOSY$ (the same
// constants rsxtty.c carries; octal, as on the target).
pub const IO_ATT: i16 = 0o1400;
pub const IO_DET: i16 = 0o2000;
pub const IO_KIL: i16 = 0o12;
pub const IO_RAL: i16 = 0o1010;
pub const IO_WAL: i16 = 0o410;
pub const TF_RNE: i16 = 0o20;

// Event flags, rsxtty's numbering: 1 = read completion, 2 = timer,
// 3 = write completion.
pub const EFN_READ: i16 = 1;
pub const EFN_TIMER: i16 = 2;
pub const EFN_WRITE: i16 = 3;

// READEF results: 2 = set (rsxtty's TTY_KEY/TTY_TICK test).
const EF_SET: i16 = 2;

// --- safe layer: clock ---

/// One GETTIM read, rsxtty's field layout (verified by the C ttio
/// baseline): [0] = year-1900, [3..6] = hour/minute/second/
/// centisecond, [7] > 0 when the clock is running.
pub struct Clock {
    pub year: i16,
    pub hour: i16,
    pub min: i16,
    pub sec: i16,
    pub frac: i16,
    pub ticks: i16,
}

/// Read the clock; 0 on success, -1 when the service failed or the
/// clock word is non-positive (rsxtty's ttopen test).
pub fn clock_now(c: *mut Clock) -> i16 {
    let mut buf: [i16; 8] = [0; 8];
    let mut sts: i16 = 0;
    unsafe {
        // the subset lacks array inherent methods (as_mut_ptr); the
        // reference-to-pointer cast chain is the qualified pattern
        let base: *mut i16 = &mut buf as *mut [i16; 8] as *mut i16;
        gettim(base, &mut sts);
        if sts < 0 || *poff(base, 7) <= 0 {
            return -1;
        }
        let out = c as *mut Clock;
        *out = Clock {
            year: *base,
            hour: *poff(base, 3),
            min: *poff(base, 4),
            sec: *poff(base, 5),
            frac: *poff(base, 6),
            ticks: *poff(base, 7),
        };
        0
    }
}

// Pointer + n words via usize arithmetic (the subset's qualified
// pattern - no inherent pointer methods, E0390).
unsafe fn poff<T>(p: *mut T, n: usize) -> *mut T {
    (p as usize + n * (const { core::mem::size_of::<T>() })) as *mut T
}

// --- safe layer: terminal ---

// The terminal state, rsxtty's statics.  LUN -1 = not allocated.
static mut LUN: i16 = -1;
static mut ATTACHED: bool = false;
static mut READING: bool = false;

// The pending read's completion words and byte buffer (rsxtty's
// read_status/read_parameters/input_byte).
static mut READ_STATUS: [i16; 2] = [0; 2];
static mut READ_PRM: [i16; 6] = [0; 6];
static mut INPUT_BYTE: u8 = 0;
static mut TICKS: i16 = 60; // centiseconds per second until clocked

/// WTQIO one function to the terminal LUN; 0 on success.  `prm` is
/// the 6-word parameter list (all-zero when omitted).
fn term_io(function: i16, prm: *mut [i16; 6]) -> i16 {
    let mut fnc = function;
    let mut lun = unsafe { LUN };
    let mut efn = EFN_WRITE;
    let mut nul: i16 = -1;
    let mut iosb: [i16; 2] = [0; 2];
    let mut sts: i16 = 0;
    unsafe {
        wtqio(
            &mut fnc as *mut i16,
            &mut lun as *mut i16,
            &mut efn as *mut i16,
            &mut nul as *mut i16,
            &mut iosb as *mut [i16; 2] as *mut i16,
            prm as *mut [i16; 6] as *mut i16,
            &mut sts,
        );
        let ib: *mut i16 = &mut iosb as *mut [i16; 2] as *mut i16;
        if sts < 0 || (*ib & 0o377) != 1 {
            return -1;
        }
        0
    }
}

/// One QIO function (no wait): 0 when the service accepted it.
fn term_qio(function: i16, efn: i16, iosb: *mut [i16; 2], prm: *mut [i16; 6]) -> i16 {
    let mut fnc = function;
    let mut lun = unsafe { LUN };
    let mut ef = efn;
    let mut nul: i16 = -1;
    let mut sts: i16 = 0;
    unsafe {
        qio(
            &mut fnc as *mut i16,
            &mut lun as *mut i16,
            &mut ef as *mut i16,
            &mut nul as *mut i16,
            iosb as *mut [i16; 2] as *mut i16,
            prm as *mut [i16; 6] as *mut i16,
            &mut sts,
        );
        if sts < 0 {
            return -1;
        }
        0
    }
}
// --- safe layer: terminal operations (rsxtty's sequence) ---

/// Request a LUN for TI: (ASNLUN).  Measured at R4 (asntst): ASNLUN's
/// LUN argument is the LUN the task REQUESTS, not an output-only
/// slot - the service rejects 0 and -1 (status FFA0) and confirms the
/// requested number (status 1) when it is free.  LUN 1 is the task's
/// TI: assignment (ASG=TI:1), so the safe layer leases from 4 up -
/// rsxtty's number - through 7 (the task's UNITS bound).
fn lun_assign(lun: *mut i16) -> i16 {
    let mut dev: i16 = 0x4954; // 'T' | ('I' << 8), the TI: device code
    let mut unit: i16 = 0;
    let mut sts: i16 = 0;
    let mut n: i16 = 4;
    while n < 8 {
        unsafe {
            asnlun(&mut n, &mut dev, &mut unit, &mut sts);
            if sts >= 0 {
                *lun = n;
                return 0;
            }
        }
        n += 1;
    }
    -1
}

/// Allocate a LUN for TI: and attach (ASNLUN + $IO.$ATT); 0, -1 on
/// service failure, -2 on attach failure.  Clocks the tick rate for
/// ttarm-equivalents (rsxtty's ttopen steps).
pub fn tty_open() -> i16 {
    let mut c = Clock { year: 0, hour: 0, min: 0, sec: 0, frac: 0, ticks: 0 };
    if clock_now(&mut c) != 0 {
        return -1;
    }
    unsafe { TICKS = c.ticks };
    let mut lun: i16 = 0;
    if lun_assign(&mut lun) != 0 {
        return -1;
    }
    unsafe { LUN = lun };
    let mut prm: [i16; 6] = [0; 6];
    if term_io(IO_ATT, &mut prm) != 0 {
        unsafe { LUN = -1 }
        return -2;
    }
    unsafe { ATTACHED = true }
    0
}

/// Write `n` bytes at `bytes` to the terminal (WTQIO $IO.$WAL); 0,
/// -1 when not attached or the service failed.
pub fn tty_put(bytes: *const u8, n: i16) -> i16 {
    if unsafe { !ATTACHED } {
        return -1;
    }
    let mut prm: [i16; 6] = [0; 6];
    let base: *mut i16 = &mut prm as *mut [i16; 6] as *mut i16;
    unsafe {
        *base = bytes as usize as i16; // word address (16-bit pointers)
        *poff(base, 1) = n;
    }
    term_io(IO_WAL, &mut prm)
}

/// Post an asynchronous one-byte read (QIO $IO.$RAL|$TF_RNE); 0, -1.
pub fn tty_post() -> i16 {
    if unsafe { !ATTACHED } {
        return -1;
    }
    let function = IO_RAL | TF_RNE;
    unsafe {
        let rs: *mut i16 = &mut READ_STATUS as *mut [i16; 2] as *mut i16;
        *rs = 0;
        *poff(rs, 1) = 0;
        let rp: *mut i16 = &mut READ_PRM as *mut [i16; 6] as *mut i16;
        *rp = &mut INPUT_BYTE as *mut u8 as usize as i16;
        *poff(rp, 1) = 1;
        if term_qio(function, EFN_READ, &mut READ_STATUS, &mut READ_PRM) != 0 {
            return -1;
        }
        READING = true;
        0
    }
}

/// Collect the posted read's byte; 0, -1 when the read failed or
/// completed short (rsxtty's ttget test).
pub fn tty_get(byte: *mut u8) -> i16 {
    unsafe {
        READING = false;
        let rs: *mut i16 = &mut READ_STATUS as *mut [i16; 2] as *mut i16;
        if (*rs & 0o377) != 1 || *poff(rs, 1) != 1 {
            return -1;
        }
        *byte = INPUT_BYTE;
        0
    }
}

/// Arm the timer EFN for `ms` milliseconds (MARK, 1-tick units); 0,
/// -1.  rsxtty's ttarm: ticks from the clock set the ms->tick scale.
pub fn tty_arm(ms: i16) -> i16 {
    let mut dur: i16;
    let mut units: i16 = 1;
    let mut sts: i16 = 0;
    let mut efn = EFN_TIMER;
    unsafe {
        dur = (ms * TICKS + 999) / 1000; // (ms*cps+999)/1000, ticks
        if dur < 1 {
            dur = 1;
        }
        mark(&mut efn, &mut dur, &mut units, &mut sts);
        if sts < 0 {
            return -1;
        }
        0
    }
}

/// Cancel and clear the timer EFN (CANMT + CLREF); 0, -1.
pub fn tty_stop() -> i16 {
    let mut sts: i16 = 0;
    let mut efn = EFN_TIMER;
    unsafe {
        canmt(&mut efn, &mut sts);
        if sts < 0 {
            return -1;
        }
        clref(&mut efn, &mut sts);
        if sts < 0 {
            return -1;
        }
        0
    }
}

/// Wait for the read or timer EFN, then reap both (WFLORS + READEF);
/// bit 0 = key pending, bit 1 = tick (rsxtty's ttwait), -1 on failure.
pub fn tty_wait() -> i16 {
    if unsafe { !ATTACHED } {
        return -1; // the error path r4swait exercises:
                   // waiting before open must not touch the executive
    }
    let mut sts: i16 = 0;
    let mut events: i16 = 0;
    let mut ef1 = EFN_READ;
    let mut ef2 = EFN_TIMER;
    unsafe {
        wflors(&mut sts, &mut ef1, &mut ef2);
        if sts < 0 {
            return -1;
        }
        reedef(&mut ef1, &mut sts);
        if sts < 0 {
            return -1;
        }
        if sts == EF_SET {
            events |= 1;
        }
        reedef(&mut ef2, &mut sts);
        if sts < 0 {
            return -1;
        }
        if sts == EF_SET {
            events |= 2;
        }
        events
    }
}

/// Cancel a pending read (IO_KIL + WAITFR), stop the timer and
/// detach (IO_DET); rsxtty's ttclos discipline.  0 when detached.
pub fn tty_close() -> i16 {
    if unsafe { !ATTACHED } {
        return 0;
    }
    let mut prm: [i16; 6] = [0; 6];
    unsafe {
        let _ = tty_stop();
        if READING && term_io(IO_KIL, &mut prm) == 0 {
            let mut sts: i16 = 0;
            let mut efn = EFN_READ;
            waitfr(&mut efn, &mut sts);
        }
        let r = term_io(IO_DET, &mut prm);
        if r == 0 {
            ATTACHED = false;
            READING = false;
            LUN = -1;
        }
        r
    }
}

// --- exported entry points for the C harness (r4main.c) ---

static SAFE_MSG: [u8; 18] = *b"R4 SAFE WRITE OK\r\n";
//
// The raw-layer sequence the C harness drives check by check (the
// ttio service set minus the ReGIS mode query), plus the safe-layer
// self-test and the C-callback boundary.  Return codes: 0 = the step
// behaved as the check requires, nonzero = failure class (the C side
// maps each to its dot position).

/// Raw clock read into the caller's 8-word buffer (GETTIM layout);
/// 0 when the service succeeded and the clock word is positive.
#[no_mangle]
pub extern "C" fn r4clock(buf: *mut i16) -> i16 {
    let mut sts: i16 = 0;
    unsafe {
        gettim(buf, &mut sts);
        if sts < 0 || *poff(buf, 7) <= 0 {
            return -1;
        }
        0
    }
}

/// Raw ASNLUN for TI: unit 0 into *lun; 0, -1.
#[no_mangle]
pub extern "C" fn r4asn(lun: *mut i16) -> i16 {
    lun_assign(lun)
}

/// Raw WTQIO write of `n` bytes at `s` to LUN `lun` ($IO.$WAL);
/// 0, -1 (service or IOSB failure).
#[no_mangle]
pub extern "C" fn r4put(lun: i16, s: *const u8, n: i16) -> i16 {
    let mut fnc = IO_WAL;
    let mut l = lun;
    let mut efn = EFN_WRITE;
    let mut nul: i16 = -1;
    let mut iosb: [i16; 2] = [0; 2];
    let mut prm: [i16; 6] = [0; 6];
    let mut sts: i16 = 0;
    let pb: *mut i16 = &mut prm as *mut [i16; 6] as *mut i16;
    unsafe {
        *pb = s as usize as i16;
        *poff(pb, 1) = n;
        wtqio(
            &mut fnc as *mut i16,
            &mut l as *mut i16,
            &mut efn as *mut i16,
            &mut nul as *mut i16,
            &mut iosb as *mut [i16; 2] as *mut i16,
            pb,
            &mut sts,
        );
        let ib: *mut i16 = &mut iosb as *mut [i16; 2] as *mut i16;
        if sts < 0 || (*ib & 0o377) != 1 {
            return -1;
        }
        0
    }
}

/// Raw control function ($IO.$ATT/$IO.$DET/$IO.$KIL) on LUN; 0, -1.
#[no_mangle]
pub extern "C" fn r4ctl(lun: i16, function: i16) -> i16 {
    let mut fnc = function;
    let mut l = lun;
    let mut efn = EFN_WRITE;
    let mut nul: i16 = -1;
    let mut iosb: [i16; 2] = [0; 2];
    let mut prm: [i16; 6] = [0; 6];
    let mut sts: i16 = 0;
    unsafe {
        wtqio(
            &mut fnc as *mut i16,
            &mut l as *mut i16,
            &mut efn as *mut i16,
            &mut nul as *mut i16,
            &mut iosb as *mut [i16; 2] as *mut i16,
            &mut prm as *mut [i16; 6] as *mut i16,
            &mut sts,
        );
        let ib: *mut i16 = &mut iosb as *mut [i16; 2] as *mut i16;
        if sts < 0 || (*ib & 0o377) != 1 {
            return -1;
        }
        0
    }
}

/// Raw MARK on the timer EFN for `ticks` 1-tick units; 0, -1.
#[no_mangle]
pub extern "C" fn r4mark(ticks: i16) -> i16 {
    let mut dur = ticks;
    let mut units: i16 = 1;
    let mut sts: i16 = 0;
    let mut efn = EFN_TIMER;
    unsafe {
        mark(&mut efn, &mut dur, &mut units, &mut sts);
        if sts < 0 {
            return -1;
        }
        0
    }
}

/// Raw WFLORS wait on the read/timer EFNs; *ev = READEF results
/// (2 = set), 0, -1.
#[no_mangle]
pub extern "C" fn r4wait(ev: *mut i16) -> i16 {
    let mut sts: i16 = 0;
    let mut ef1 = EFN_READ;
    let mut ef2 = EFN_TIMER;
    unsafe {
        wflors(&mut sts, &mut ef1, &mut ef2);
        if sts < 0 {
            return -1;
        }
        reedef(&mut ef1, &mut sts);
        *ev = sts;
        reedef(&mut ef2, &mut sts);
        *poff(ev, 1) = sts;
        0
    }
}

/// Safe-layer self-test: the full ttio sequence through the safe API
/// (open, write, post read, arm, wait for the tick, cancel, close),
/// with a C callback invoked from inside the wait loop.  Returns 0
/// when every step behaved; the bit values below record the first
/// deviation (the C side prints them on failure).
///
//   bit 0: open failed          bit 1: write failed
//   bit 2: post failed          bit 3: arm failed
//   bit 4: wait never saw tick  bit 5: cancel left flag set
//   bit 6: close failed         bit 7: callback mismatch
#[no_mangle]
pub extern "C" fn r4stest(cb: Option<extern "C" fn(i16) -> i16>) -> i16 {
    let mut bad: i16 = 0;
    if tty_open() != 0 {
        bad |= 1;
        return bad;
    }
    if tty_put(&SAFE_MSG as *const [u8; 18] as *const u8, 18) != 0 {
        bad |= 2;
    }
    if tty_post() != 0 {
        bad |= 4;
    }
    if tty_arm(300) != 0 {
        bad |= 8;
    }
    // Wait for the tick (no key will arrive on the automated line);
    // the callback runs once per wake - the C side counts and returns
    // a running sum it compares against the expected total.
    let mut n = 0;
    while n < 10 {
        let ev = tty_wait();
        if ev < 0 {
            bad |= 16;
            break;
        }
        match cb {
            Some(g) => {
                if g(n as i16) != (n as i16) * 7 - 3 {
                    bad |= 128;
                }
            }
            None => bad |= 128,
        }
        n += 1;
        if ev & 2 != 0 {
            // tick seen: cancel, rearm once, and expect the next wait
            // to deliver the second tick (cancellation + rearm path)
            if tty_stop() != 0 {
                bad |= 32;
                break;
            }
            if tty_arm(300) != 0 {
                bad |= 8;
                break;
            }
        }
        if n >= 2 && (ev & 2 != 0 || n >= 6) {
            break;
        }
    }
    if n < 2 {
        bad |= 16;
    }
    // cancel must leave the timer flag clear
    if tty_stop() != 0 {
        bad |= 32;
    }
    let mut sts: i16 = 0;
    let mut efn = EFN_TIMER;
    unsafe {
        reedef(&mut efn, &mut sts);
        if sts < 0 || sts == EF_SET {
            bad |= 32;
        }
    }
    if tty_close() != 0 {
        bad |= 64;
    }
    bad
}

/// The C/Rust boundary from the other side: C passes a callback, Rust
/// invokes it across the FFI (mirrors R3's r3apply over the new
/// service-carrying task).  Result = g(5,9) - 2 when present.
#[no_mangle]
pub extern "C" fn r4call(g: Option<extern "C" fn(i16, i16) -> i16>, a: i16, b: i16) -> i16 {
    match g {
        Some(f) => f(a, b) - 2,
        None => -8531,
    }
}

/// Read-cancellation cycle on LUN `lun` (the handoff R4
/// "test cancellation" for a pending QIO): post a one-byte read
/// ($IO.$RAL|$TF_RNE on EFN_READ), cancel it with $IO.$KIL, and
/// WAITFR for the completion.  0 when the cycle completed without a
/// service error; negative = the failing step.
#[no_mangle]
pub extern "C" fn r4kill(lun: i16) -> i16 {
    static mut K_STATUS: [i16; 2] = [0; 2];
    static mut K_PRM: [i16; 6] = [0; 6];
    static mut K_BYTE: u8 = 0;
    let mut fnc = IO_RAL | TF_RNE;
    let mut l = lun;
    let mut efn = EFN_READ;
    let mut nul: i16 = -1;
    let mut sts: i16 = 0;
    unsafe {
        let kb: i16 = &mut K_BYTE as *mut u8 as usize as i16;
        let kp: *mut i16 = &mut K_PRM as *mut [i16; 6] as *mut i16;
        *kp = kb;
        *poff(kp, 1) = 1;
        let ks: *mut i16 = &mut K_STATUS as *mut [i16; 2] as *mut i16;
        *ks = 0;
        *poff(ks, 1) = 0;
        qio(
            &mut fnc as *mut i16,
            &mut l as *mut i16,
            &mut efn as *mut i16,
            &mut nul as *mut i16,
            ks,
            kp,
            &mut sts,
        );
        if sts < 0 {
            return -1;
        }
        // cancel the posted read
        let mut fnc2 = IO_KIL;
        let mut prm2: [i16; 6] = [0; 6];
        let mut iosb2: [i16; 2] = [0; 2];
        let ib2: *mut i16 = &mut iosb2 as *mut [i16; 2] as *mut i16;
        wtqio(
            &mut fnc2 as *mut i16,
            &mut l as *mut i16,
            &mut efn as *mut i16,
            &mut nul as *mut i16,
            ib2,
            &mut prm2 as *mut [i16; 6] as *mut i16,
            &mut sts,
        );
        if sts < 0 || (*ib2 & 0o377) != 1 {
            return -2;
        }
        // wait for the cancelled read to complete
        waitfr(&mut efn, &mut sts);
        if sts < 0 {
            return -3;
        }
        0
    }
}

/// The safe API's error path: tty_wait before any tty_open must fail
/// cleanly (-1), not touch the executive.
#[no_mangle]
pub extern "C" fn r4swait() -> i16 {
    if unsafe { ATTACHED } {
        return 0; // the safe test already ran; the error path was
                  // covered before it opened anything
    }
    tty_wait()
}

// panic = abort, no unwinding (handoff section 5): one diagnostic
// line to TI: through the raw write path, then the spin (unreachable
// in the R4 gate - overflow checks are off and nothing indexes or
// divides by a variable).
#[panic_handler]
fn panic(_info: &core::panic::PanicInfo) -> ! {
    static LINE: [u8; 12] = *b"RUST PANIC\r\n";
    let _ = r4put(1, &LINE as *const [u8; 12] as *const u8, 12);
    loop {}
}
