//! rsx11m-tty - the RSX-11M/PDP-11 Rust safe terminal/clock service
//! tier (the handoff section 5 `rsx11m` service shape, terminal half):
//! the R4 probe's terminal/clock services over the rsx11m-sys raw tier.
//!
//! This is the safe (HAL-shaped) tier: an app reaches the terminal
//! through these functions and never touches the raw externs.  The
//! discipline is rsxtty's (the powertoys C baseline the R4 probe
//! mirrored): lease a LUN from 4 up (LUN 1 is the task's own TI:
//! assignment), attach, one posted one-byte read on EFN_READ, the mark
//! timer on EFN_TIMER, one WFLORS waits for either, cancel and reap on
//! close.  The RAII guide 10.3 lease-form semantics without the C++
//! library: every exit path puts the terminal back, and the loop only
//! touches a leased LUN.
//!
//! Extracted from stackrs's tty.rs - M1 carried the service layer
//! inside the one crate; the platform split moves it here (and R6's
//! SF_GMC characteristics probe + the GMCR$ command-line retrieval land
//! here too: platform support, not app).
//!
//! Errors are i16 codes (0 = success, negative = failure class), the R4
//! shape; callers propagate them with explicit checks (the subset's
//! Result exists but carries no `?` yet - the Try lang items are
//! deferred).  Subset constraints (R3/R4): pointer offsets go through
//! rsx11m_sys::poff (no Index-trait element access, no inherent pointer
//! methods); while loops only (no Iterator).

#![no_std]

use rsx11m_sys::poff;

// --- clock ---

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
        rsx11m_sys::gettim(base, &mut sts);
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

/// The game seed, rsxlib ticks.h's timeSeed: clock hour/minute/
/// second/centisecond packed into 32 bits; 1 when the clock cannot
/// be read.
pub fn seed() -> u32 {
    let mut c = Clock { year: 0, hour: 0, min: 0, sec: 0, frac: 0, ticks: 0 };
    if clock_now(&mut c) != 0 {
        return 1;
    }
    let secs: u32 = (((c.hour as u32) * 60 + (c.min as u32)) * 60) + (c.sec as u32);
    (secs << 12) | (c.frac as u32)
}

// --- terminal characteristics probe (RSXTL Terminal::probe, the safe
// half) ---

/// What the terminal is, as reported by SF_GMC: the two facts the
/// startup choice needs (ansi = understands escape sequences, regis =
/// ReGIS graphics enabled) plus the geometry and the raw type code.
/// Mirrors rsx::Terminal's probe result (terminal.cpp); `class` is the
/// TC_TTP value - name() interprets it.
pub struct TerminalInfo {
    pub ansi: bool,
    pub regis: bool,
    pub cols: i16,
    pub rows: i16,
    pub class: i16,
}

// terminal.cpp's name() strings, NUL-terminated like options.rs's
// refusal reasons (the subset has no strlen/fmt; the caller walks by
// pointer).
static NAME_VT52: [u8; 5] = *b"VT52\0";
static NAME_VT100: [u8; 6] = *b"VT100\0";
static NAME_VT125: [u8; 6] = *b"VT125\0";
static NAME_VT131: [u8; 6] = *b"VT131\0";
static NAME_VT132: [u8; 6] = *b"VT132\0";
static NAME_VT2XX: [u8; 6] = *b"VT2XX\0";
static NAME_UNKNOWN: [u8; 8] = *b"UNKNOWN\0";

impl TerminalInfo {
    /// The probe-failure shape: an unknown terminal is neither ANSI nor
    /// ReGIS, at the default geometry (terminal.cpp's Unknown branch;
    /// the base Terminal ctor's cols_=80, rows_=24).
    pub fn unknown() -> TerminalInfo {
        TerminalInfo { ansi: false, regis: false, cols: 80, rows: 24, class: 0 }
    }

    /// The terminal's name (terminal.cpp's name(): "VT52", the VT1xx
    /// family, "VT2XX", or "UNKNOWN"), NUL-terminated - the caller
    /// walks it by pointer, as with options.rs's refusal reasons.
    /// The class codes are terminal.cpp's probe switch: 011 VT52;
    /// 015/024/025/026 the VT100 family (VT100, VT101, VT102, VT105);
    /// 027 VT125; 030 VT131; 031 VT132; 036/046/047/050 the VT2XX-
    /// and-later family (T.V2XX..T.V5XX); anything else (and the
    /// probe-failure shape) UNKNOWN.
    pub fn name(&self) -> *const u8 {
        if self.class == 0o11 {
            &NAME_VT52 as *const [u8; 5] as *const u8
        } else if self.class == 0o15 || self.class == 0o24 || self.class == 0o25
            || self.class == 0o26
        {
            &NAME_VT100 as *const [u8; 6] as *const u8
        } else if self.class == 0o27 {
            &NAME_VT125 as *const [u8; 6] as *const u8
        } else if self.class == 0o30 {
            &NAME_VT131 as *const [u8; 6] as *const u8
        } else if self.class == 0o31 {
            &NAME_VT132 as *const [u8; 6] as *const u8
        } else if self.class == 0o36 || self.class == 0o46 || self.class == 0o47
            || self.class == 0o50
        {
            &NAME_VT2XX as *const [u8; 6] as *const u8
        } else {
            &NAME_UNKNOWN as *const [u8; 8] as *const u8
        }
    }
}

/// One synchronous SF_GMC: read `nbytes` of {code, value} pairs at
/// `pairs` into the terminal's characteristic table.  Mirrors rsxlib's
/// QioSync::run discipline (a synchronous WTQIO; success is the I/O
/// status word, not the write-specific byte-count term_io checks): the
/// pairs buffer is bytes (terminal.cpp's `unsigned char pairs[8]`),
/// reached by the same word-address idiom term_io passes for a write.
/// 0 on success, -1 when the service refused (the caller then treats
/// the terminal as unknown).
fn gmc(pairs: *mut u8, nbytes: i16) -> i16 {
    let mut fnc = rsx11m_sys::SF_GMC;
    let mut lun = unsafe { LUN };
    let mut efn = rsx11m_sys::EFN_WRITE; // synchronous: the ctl EFN, as rsxlib's io_ uses
    let mut nul: i16 = -1;
    let mut iosb: [i16; 2] = [0; 2];
    let mut sts: i16 = 0;
    let mut prm: [i16; 6] = [0; 6];
    unsafe {
        let base: *mut i16 = &mut prm as *mut [i16; 6] as *mut i16;
        *base = pairs as usize as i16; // buffer word address (term_io's idiom)
        *poff(base, 1) = nbytes;
        rsx11m_sys::wtqio(
            &mut fnc as *mut i16,
            &mut lun as *mut i16,
            &mut efn as *mut i16,
            &mut nul as *mut i16,
            &mut iosb as *mut [i16; 2] as *mut i16,
            &mut prm as *mut [i16; 6] as *mut i16,
            &mut sts,
        );
        if sts < 0 {
            return -1;
        }
        // fromIosb: the IOSB low byte positive (1..=0o177) is success -
        // a synchronous SF_GMC is never "pending" (low byte 0); a
        // negative low byte (>= 0o200) is a driver refusal.  The array
        // is reached by pointer (no Index-trait element access).
        let ib: *const i16 = &iosb as *const [i16; 2] as *const i16;
        let lo = *ib & 0o377;
        if lo == 0 || lo >= 0o200 {
            return -1;
        }
        0
    }
}

/// Probe the attached terminal's characteristics (SF_GMC over
/// {TC_TTP, TC_WID, TC_LPP, TC_RGS}), terminal.cpp's probe: the type
/// code (pairs[1]) picks the class and with it `ansi` (VT100 and later
/// understand escape sequences; VT52 and unknown do not), the geometry
/// comes from pairs[3]/pairs[5] when nonzero, and `regis` is
/// pairs[7] != 0.  Fills `info`; 0 on success, -1 when the service
/// refused (the caller should use TerminalInfo::unknown).  The terminal
/// must be open (tty_open first).
pub fn probe(info: *mut TerminalInfo) -> i16 {
    if unsafe { !ATTACHED } {
        return -1; // probing before open must not touch the executive
    }
    // the pair list: code, value, code, value, ... (values start zero;
    // SF_GMC fills each value in place).  terminal.cpp's pairs[8].
    let mut pairs: [u8; 8] = [
        rsx11m_sys::TC_TTP as u8, 0,
        rsx11m_sys::TC_WID as u8, 0,
        rsx11m_sys::TC_LPP as u8, 0,
        rsx11m_sys::TC_RGS as u8, 0,
    ];
    if gmc(&mut pairs as *mut [u8; 8] as *mut u8, 8) != 0 {
        return -1;
    }
    let p: *mut u8 = &mut pairs as *mut [u8; 8] as *mut u8;
    unsafe {
        let ttp = *((p as usize + 1) as *const u8) as i16; // pairs[1]: the TC_TTP value
        // terminal.cpp's class switch, as an if/else chain (the subset
        // has no match on scalars); ansi is true for the VT100 family
        // and VT200 and later, false for VT52 and unknown.
        let mut ansi = false;
        if ttp == 0o15 || ttp == 0o24 || ttp == 0o25 || ttp == 0o26 || ttp == 0o27
            || ttp == 0o30 || ttp == 0o31 || ttp == 0o36 || ttp == 0o46 || ttp == 0o47
            || ttp == 0o50
        {
            ansi = true;
        }
        let wid = *((p as usize + 3) as *const u8) as i16; // pairs[3]: TC_WID value
        let lpp = *((p as usize + 5) as *const u8) as i16; // pairs[5]: TC_LPP value
        let cols = if wid != 0 { wid } else { 80 };
        let rows = if lpp != 0 { lpp } else { 24 };
        let regis = *((p as usize + 7) as *const u8) != 0; // pairs[7]: TC_RGS value
        let out = info as *mut TerminalInfo;
        *out = TerminalInfo { ansi: ansi, regis: regis, cols: cols, rows: rows, class: ttp };
        0
    }
}

// --- the MCR command line (RSXTL commandLine, the safe half) ---

/// The task's MCR command line ("STACKRS /REGIS"), through GMCR$
/// (G$GMC): args.cpp's commandLine.  Fills `buf` (at least `maxlen`
/// bytes, the C side writes up to 80), NUL-terminates the scanned line,
/// and returns its length; 0 when the task was started without one
/// (status < 0) or the line is empty.  Blanks pad the buffer first (the
/// directive writes 80 bytes), then the scan stops at the first CR/LF/
/// NUL within 80 bytes and right-trims trailing blanks.
pub fn command_line(buf: *mut u8, maxlen: i16) -> i16 {
    let mut sts: i16 = 0;
    unsafe {
        // pad with blanks (args.cpp fills 82; GMCR$ writes 80)
        let mut n: i16 = 0;
        let pad = if maxlen < 82 { maxlen } else { 82 };
        while n < pad {
            *poff(buf, n as usize) = b' ';
            n += 1;
        }
        rsx11m_sys::getmcr(buf, &mut sts);
        if sts < 0 {
            *buf = 0;
            return 0;
        }
        // scan to the first CR/LF/NUL within 80 bytes
        let mut i: i16 = 0;
        while i < 80 {
            let c = *poff(buf, i as usize);
            if c == b'\r' || c == b'\n' || c == 0 {
                break;
            }
            i += 1;
        }
        // right-trim trailing blanks
        while i > 0 && *poff(buf, (i - 1) as usize) == b' ' {
            i -= 1;
        }
        *poff(buf, i as usize) = 0;
        i
    }
}

// --- terminal state (rsxtty's statics; LUN -1 = not allocated) ---

static mut LUN: i16 = -1;
static mut ATTACHED: bool = false;
static mut READING: bool = false;
// True when open() set TC.FDX (the terminal reported it lacked full
// duplex); tty_close() puts the old mode back - rsxlib's
// TerminalModeGuard discipline, rsxtty's changed_duplex.
static mut DUPLEX_SET: bool = false;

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
    let mut efn = rsx11m_sys::EFN_WRITE;
    let mut nul: i16 = -1;
    let mut iosb: [i16; 2] = [0; 2];
    let mut sts: i16 = 0;
    unsafe {
        rsx11m_sys::wtqio(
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
        rsx11m_sys::qio(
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

/// Request a LUN for TI: (ASNLUN).  Measured at R4 (asntst): ASNLUN's
/// LUN argument is the LUN the task REQUESTS, not an output-only slot -
/// the service rejects 0 and -1 (status FFA0) and confirms the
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
            rsx11m_sys::asnlun(&mut n, &mut dev, &mut unit, &mut sts);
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
/// tty_arm-equivalents (rsxtty's ttopen steps).
///
/// The open-time characteristics sequence is rsxlib's
/// TerminalInput::open, not rsxtty's ttopen: read TC.FDX (SF_GMC) and
/// set it (SF_SMC) when the terminal reports it lacks full duplex,
/// remembering the old mode so tty_close() puts it back (rsxlib's
/// TerminalModeGuard, rsxtty's changed_duplex).  A driver that does
/// not expose characteristics at all (a plain telnet line) leaves the
/// read failed and that is not fatal - the app's probe fails the same
/// way and falls back - but the RSXTERM TI: path was only ever proven
/// against a sequence that includes the call (the timer EFN stayed
/// silent without it - gate gravity, 2026-12-29).  There is no RGS
/// gate here: a terminal's capabilities belong to probe and choose -
/// stackpp refuses /REGIS on a non-ReGIS terminal with a named reason
/// and a plain line still plays /VT - and the open-time RGS refusal
/// (tetris, a ReGIS-only app) refused both.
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
    if term_io(rsx11m_sys::IO_ATT, &mut prm) != 0 {
        unsafe { LUN = -1 }
        return -2;
    }
    unsafe { ATTACHED = true }
    let mut pair: [u8; 2] = [rsx11m_sys::TC_FDX as u8, 0];
    unsafe {
        let pb: *mut u8 = &mut pair as *mut [u8; 2] as *mut u8;
        if gmc(pb, 2) == 0 {
            // pairs[1]: the TC_FDX value, as probe reads TC_TTP's
            let fdx = *((pb as usize + 1) as *const u8) as i16;
            if fdx != 1 {
                // not full duplex: set it and remember the old mode
                // (rsxtty's changed_duplex path)
                *((pb as usize + 1) as *mut u8) = 1;
                let mut prm: [i16; 6] = [0; 6];
                let pp: *mut i16 = &mut prm as *mut [i16; 6] as *mut i16;
                *pp = pb as usize as i16;
                *poff(pp, 1) = 2;
                if term_io(rsx11m_sys::SF_SMC, &mut prm) != 0 {
                    if term_io(rsx11m_sys::IO_DET, &mut prm) == 0 {
                        ATTACHED = false;
                    }
                    LUN = -1;
                    return -1;
                }
                DUPLEX_SET = true;
            }
        }
    }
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
    term_io(rsx11m_sys::IO_WAL, &mut prm)
}

/// Post an asynchronous one-byte read (QIO $IO.$RAL|$TF_RNE); 0, -1.
pub fn tty_post() -> i16 {
    if unsafe { !ATTACHED } {
        return -1;
    }
    let function = rsx11m_sys::IO_RAL | rsx11m_sys::TF_RNE;
    unsafe {
        let rs: *mut i16 = &mut READ_STATUS as *mut [i16; 2] as *mut i16;
        *rs = 0;
        *poff(rs, 1) = 0;
        let rp: *mut i16 = &mut READ_PRM as *mut [i16; 6] as *mut i16;
        *rp = &mut INPUT_BYTE as *mut u8 as usize as i16;
        *poff(rp, 1) = 1;
        if term_qio(function, rsx11m_sys::EFN_READ, &mut READ_STATUS, &mut READ_PRM) != 0 {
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
/// The scale multiplies in u32 (the R4 probe's i16 product could
/// overflow past ~546 ms at 60 cps; gmper arms up to 800 ms).
pub fn tty_arm(ms: i16) -> i16 {
    let mut dur: i16;
    let mut units: i16 = 1;
    let mut sts: i16 = 0;
    let mut efn = rsx11m_sys::EFN_TIMER;
    let scaled: u32 = ((ms as u32) * (unsafe { TICKS } as u32) + 999) / 1000;
    unsafe {
        if scaled < 1 {
            dur = 1;
        } else if scaled > 32767 {
            dur = 32767;
        } else {
            dur = scaled as i16;
        }
        rsx11m_sys::mark(&mut efn, &mut dur, &mut units, &mut sts);
        if sts < 0 {
            return -1;
        }
        0
    }
}

/// Cancel and clear the timer EFN (CANMT + CLREF); 0, -1.
pub fn tty_stop() -> i16 {
    let mut sts: i16 = 0;
    let mut efn = rsx11m_sys::EFN_TIMER;
    unsafe {
        rsx11m_sys::canmt(&mut efn, &mut sts);
        if sts < 0 {
            return -1;
        }
        rsx11m_sys::clref(&mut efn, &mut sts);
        if sts < 0 {
            return -1;
        }
        0
    }
}

/// Wait for the read or timer EFN, then reap both (WFLORS + READEF);
/// bit 0 = key pending, bit 1 = tick (rsxtty's ttwait), -1 on
/// failure.
pub fn tty_wait() -> i16 {
    if unsafe { !ATTACHED } {
        return -1; // waiting before open must not touch the executive
    }
    let mut sts: i16 = 0;
    let mut events: i16 = 0;
    let mut ef1 = rsx11m_sys::EFN_READ;
    let mut ef2 = rsx11m_sys::EFN_TIMER;
    unsafe {
        rsx11m_sys::wflors(&mut sts, &mut ef1, &mut ef2);
        if sts < 0 {
            return -1;
        }
        rsx11m_sys::reedef(&mut ef1, &mut sts);
        if sts < 0 {
            return -1;
        }
        if sts == rsx11m_sys::EF_SET {
            events |= 1;
        }
        rsx11m_sys::reedef(&mut ef2, &mut sts);
        if sts < 0 {
            return -1;
        }
        if sts == rsx11m_sys::EF_SET {
            events |= 2;
        }
        events
    }
}

/// Cancel a pending read (IO_KIL + WAITFR), stop the timer, put the
/// old duplex mode back when open() set it, and detach (IO_DET);
/// rsxtty's ttclos and rsxlib's TerminalInput::close discipline.
/// 0 when detached.
pub fn tty_close() -> i16 {
    if unsafe { !ATTACHED } {
        return 0;
    }
    let mut prm: [i16; 6] = [0; 6];
    unsafe {
        let _ = tty_stop();
        if READING && term_io(rsx11m_sys::IO_KIL, &mut prm) == 0 {
            let mut sts: i16 = 0;
            let mut efn = rsx11m_sys::EFN_READ;
            rsx11m_sys::waitfr(&mut efn, &mut sts);
        }
        if DUPLEX_SET {
            // the old mode was half duplex (open set TC.FDX only when
            // the terminal reported it lacked it); put it back - the
            // restore that rsxtty's changed_duplex and rsxlib's
            // TerminalModeGuard both perform, and the tier had been
            // missing
            let mut pair: [u8; 2] = [rsx11m_sys::TC_FDX as u8, 0];
            let pb: *mut u8 = &mut pair as *mut [u8; 2] as *mut u8;
            let mut prm2: [i16; 6] = [0; 6];
            let pp: *mut i16 = &mut prm2 as *mut [i16; 6] as *mut i16;
            *pp = pb as usize as i16;
            *poff(pp, 1) = 2;
            let _ = term_io(rsx11m_sys::SF_SMC, &mut prm2);
            DUPLEX_SET = false;
        }
        let r = term_io(rsx11m_sys::IO_DET, &mut prm);
        if r == 0 {
            ATTACHED = false;
            READING = false;
            LUN = -1;
        }
        r
    }
}