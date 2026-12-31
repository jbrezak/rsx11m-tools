#!/bin/sh
# build.sh - the RSX-11M/PDP-11 target core subset provisioning (handoff R2).
#
# Builds the two placeholder crates that make genuine #![no_std] crates
# compilable for this target:
#
#   libcore.rmeta              - the core subset (src/lib.rs, compiled with
#                                --crate-name core): minicore-pattern lang
#                                items + panic_info + prelude.  Downstream
#                                crates pass --extern core=<this rmeta>.
#   libcompiler_builtins.rmeta - the empty placeholder (../builtins/src/lib.rs):
#                                rustc injects compiler_builtins into every
#                                #![no_std] crate graph and a missing crate
#                                is a hard error (creader.rs
#                                inject_compiler_builtins); the sysroot
#                                carries none for this target.
#
# The C backend exports a C file per crate.  For R2 the subset's C was
# preamble-only (static inline helpers, no external symbols) and every
# downstream task image just linked its own copy of the preamble.  R3
# changes that: with -Coverflow-checks=on downstream, the panic branches
# call the subset's panic_const_* lang items, whose spin-loop bodies are
# codegen'd into the core's exported C - downstream builds that need
# them set RUSTC_CSOURCES_DIR for this script and link core_*.c beside
# their own (rust/r3probe/build.sh does exactly that).  The rmeta files
# remain the actual products: host-side type-checking metadata, retained
# separate from RSX object production (handoff section 3).
#
# Both crates are #![no_core] and use unstable attributes, so they
# compile with RUSTC_BOOTSTRAP=1 on the stable-channel toolchain.
# Downstream crates (hello, cprobe) need no bootstrap: plain stable
# #![no_std] + #[panic_handler] + extern "C".
#
# Usage: core/build.sh [outdir]   (default: rust/core/build)
set -e
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-$here/build}
mkdir -p "$out"

RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}
target="$here/../target.json"

# -Coverflow-checks=off: the subset's operator dummies are never called;
# keeping them panic-free means the subset never drags in the overflow
# helper machinery (R3 territory).
RUSTC_BOOTSTRAP=1 $RUSTC_RSX \
    --target "$target" \
    --crate-name core \
    --crate-type lib \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=off \
    --edition 2021 \
    "$here/src/lib.rs"

RUSTC_BOOTSTRAP=1 $RUSTC_RSX \
    --target "$target" \
    --crate-name compiler_builtins \
    --crate-type lib \
    --out-dir "$out" \
    -Cpanic=abort \
    --edition 2021 \
    "$here/../builtins/src/lib.rs"

test -f "$out/libcore.rmeta"
test -f "$out/libcompiler_builtins.rmeta"
echo "core/build.sh: built $out/libcore.rmeta + $out/libcompiler_builtins.rmeta"