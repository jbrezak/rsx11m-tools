//! rsx11m-sys - the RSX-11M/PDP-11 Rust raw service tier (handoff
//! section 5's `rsx11m-sys`): the SYSLIB adapter extern block with
//! `#[link_name]` on the GCC `G$` names (the rust/hello R1-proven
//! pattern - rsxcc's dec_name passes the six RAD50-safe characters
//! through unchanged), the QIO function/event-flag codes rsxtty.c
//! established, and the subset's pointer helper.
//!
//! This is the raw (PAC-shaped) tier: unsafe, thin, 1:1 with the RSX
//! services.  The safe service surface (terminal/clock) lives one tier
//! up in rsx11m-tty; an app never touches this crate directly.
//!
//! Extracted from stackrs's sys.rs - M1 carried the raw layer inside
//! the one crate; the platform split moves it here so every Rust app
//! shares one proven raw tier (the handoff's rsx11m-rt note: the raw
//! adapters existed as hand copies before the factor).  `putline` and
//! its dedicated TI:1 write path are NOT here - rsx11m-rt owns those
//! (the consumer's panic/diagnosis path).  The `wtqio` adapter IS kept:
//! rsx11m-tty's posted terminal write needs it (rt's own `wtqio` is
//! private to its putline; the two declarations of G$WTQ are link-time
//! declarations the linker dedupes).
//!
//! Subset constraints observed throughout (R3/R4 findings): no
//! inherent methods on primitives (E0390) - pointer offsets go through
//! poff; no Index-trait element access - arrays are reached by pointer
//! arithmetic; while loops only (the subset has no Iterator); errors
//! are i16 codes (0 = success, negative = failure class), not Result.

#![no_std]

// --- QIO function and event-flag codes from RSXMAC QIOSY$ (octal, as
// on the target; the same constants rsxtty.c carries) ---

pub const IO_ATT: i16 = 0o1400;
pub const IO_DET: i16 = 0o2000;
pub const IO_KIL: i16 = 0o12;
pub const IO_RAL: i16 = 0o1010;
pub const IO_WAL: i16 = 0o410;
pub const TF_RNE: i16 = 0o20;

// SF.GMC / SF.SMC: the terminal-characteristics get/set function codes
// (RSXMAC TTSYM$, the same function-code space as the $IO.$ codes above;
// rsxlib qio.h io::SF_GMC = 02560, io::SF_SMC = 02440).  SF_GMC reads a
// {code, value, ...} pair list into a buffer; SF_SMC writes one.
pub const SF_GMC: i16 = 0o2560;
pub const SF_SMC: i16 = 0o2440;

// Terminal-characteristics codes (RSXMAC TTSYM$; rsxlib terminal.cpp's
// TC_WID/TC_LPP/TC_TTP/TC_RGS), the keys of the SF_GMC pair list.  The
// probe asks for these four; the values come back interleaved
// (pairs[1] = the TC_TTP value, pairs[7] = the TC_RGS value, ...).
pub const TC_WID: i16 = 1; // columns (TC.WID)
pub const TC_LPP: i16 = 2; // lines per page / rows (TC.LPP)
pub const TC_TTP: i16 = 0o10; // terminal type (TC.TTP)
pub const TC_RGS: i16 = 0o126; // ReGIS graphics enabled (TC.RGS)
pub const TC_FDX: i16 = 52; // full duplex (TC.FDX), rsxtty.c's value

// Event flags, rsxtty's numbering: 1 = read completion, 2 = timer,
// 3 = write completion.  The read and the clock stay separate flags
// in one 16-flag group, so one WFLORS waits for either (RAII guide
// 10.3); cancellation gets the read's own service path (IO.KIL +
// WAITFR) and never a flag a completion could be confused with.
pub const EFN_READ: i16 = 1;
pub const EFN_TIMER: i16 = 2;
pub const EFN_WRITE: i16 = 3;

// READEF result: 2 = set (rsxtty's TTY_KEY/TTY_TICK test).
pub const EF_SET: i16 = 2;

// --- raw layer: SYSLIB adapters (G$ names via link_name) ---

extern "C" {
    #[link_name = "G$TIM"]
    pub fn gettim(buf: *mut i16, sts: *mut i16);
    #[link_name = "G$ASN"]
    pub fn asnlun(lun: *mut i16, dev: *mut i16, unit: *mut i16, sts: *mut i16);
    #[link_name = "G$WTQ"]
    pub fn wtqio(
        fnc: *mut i16,
        lun: *mut i16,
        efn: *mut i16,
        dpb: *mut i16,
        iosb: *mut i16,
        prm: *mut i16,
        sts: *mut i16,
    );
    #[link_name = "G$QIO"]
    pub fn qio(
        fnc: *mut i16,
        lun: *mut i16,
        efn: *mut i16,
        dpb: *mut i16,
        iosb: *mut i16,
        prm: *mut i16,
        sts: *mut i16,
    );
    #[link_name = "G$MRK"]
    pub fn mark(efn: *mut i16, dur: *mut i16, units: *mut i16, sts: *mut i16);
    #[link_name = "G$CMT"]
    pub fn canmt(efn: *mut i16, sts: *mut i16);
    #[link_name = "G$CLR"]
    pub fn clref(efn: *mut i16, sts: *mut i16);
    #[link_name = "G$WFL"]
    pub fn wflors(sts: *mut i16, efn1: *mut i16, efn2: *mut i16);
    #[link_name = "G$RDE"]
    pub fn reedef(efn: *mut i16, sts: *mut i16);
    #[link_name = "G$WFR"]
    pub fn waitfr(efn: *mut i16, sts: *mut i16);
    // G$GMC (GETMCR): the MCR command-line directive.  `buf` receives
    // up to 80 bytes of the task's command line ("STACKPP /REGIS");
    // `sts` is negative when the task was started without one (a RUN
    // from DCL).  The generated GGMC.mac adapter bridges the GCC stack
    // call to GETMCR's FORTRAN linkage (rsxadapt.json's G$GMC entry);
    // the safe tier (rsx11m-tty::command_line) wraps the trim.
    #[link_name = "G$GMC"]
    pub fn getmcr(buf: *mut u8, sts: *mut i16);
}

/// Pointer + n elements via usize arithmetic (no inherent pointer
/// methods on this subset, E0390; no Index-trait element access -
/// arrays are reached by pointer).  The service tier (rsx11m-tty) uses
/// this; the app's logic tier keeps its own copy in stackrs's ptr.rs,
/// which must stay host-compilable for the differential tests.
pub unsafe fn poff<T>(p: *mut T, n: usize) -> *mut T {
    (p as usize + n * (const { core::mem::size_of::<T>() })) as *mut T
}