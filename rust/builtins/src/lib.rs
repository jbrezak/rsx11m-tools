//! The RSX-11M/PDP-11 target compiler_builtins placeholder (handoff R2).
//!
//! rustc injects `compiler_builtins` into the crate graph of every
//! `#![no_std]` crate that is not itself `#![no_core]` or
//! `#![compiler_builtins]` (rustc_metadata/src/creader.rs
//! inject_compiler_builtins), and the injection is a hard error when the
//! crate cannot be located.  The sysroot carries no compiler_builtins
//! for this target, so a placeholder satisfies the graph requirement.
//!
//! The placeholder is deliberately empty: the C backend never pulls
//! symbols from the compiler_builtins crate.  rustc only requires that
//! the crate exists and carries the `#![compiler_builtins]` attribute
//! (encoded as a root-metadata flag).  The actual runtime symbols -
//! memcpy/memmove/memset/memcmp and the arithmetic overflow helpers -
//! are declared extern by the RSX preamble (rust/preamble/rsx_preamble.c)
//! and resolved from GCC.OLB (rsx11m-tools rsxlib string objects) at
//! link11 time, exactly as for the C baseline.
//!
//! `#![compiler_builtins]` is permanently unstable, so this crate is
//! compiled with RUSTC_BOOTSTRAP=1 like the core subset
//! (rust/core/src/lib.rs).

#![compiler_builtins]
#![no_core]
#![feature(no_core, compiler_builtins)]
#![allow(internal_features)]