#!/bin/sh
# build.sh - the R3 probe (handoff R3): core and semantic qualification
# for pdp11-dec-rsx11m - checked/wrapping arithmetic, casts, wide
# integers, constants, the endian contract, aggregate layout, slices,
# enums/niches, generic instantiation and FFI breadth - built into RSX
# task images (R3PB.TSK flat and R3PBI.TSK split I/D) that run the Rust
# functions on The target and write one status line to TI:.
#
# Differences from the R2 cprobe pipeline:
#   -Coverflow-checks=on (R2's off): every plain arithmetic op lowers
#     to the RSX preamble's __rustc_*_overflow helpers, and the panic
#     branches call the core subset's panic_const_* lang items.  Those
#     live in the core's exported C, so this build exports and links
#     the core C too (r3core.obj); the probe's checks all stay in
#     range, so the spin-loop bodies never run on target.
#   The core subset's panic_const_* fns carry #[track_caller] (as
#     upstream core does) so the emitted C declarations take the
#     caller-location argument rustc_codegen_ssa's Assert lowering
#     always passes.
#
# Stages:
#   1. target core subset (../core/build.sh, with its C exported for
#      the panic_const definitions) -> libcore.rmeta +
#      libcompiler_builtins.rmeta + core_*.c; then the probe
#      (#![no_std], --crate-type lib, functions exported for the C
#      caller) -> csources/*.c
#   2. SYSLIB adapters + freestanding C library -> gcc.olb (tests/gcc recipe)
#   3. generated C + core C + r3main.c -> rsxcc (xgcc -mdec-asm) ->
#      macro11 -> .OBJs
#   4. link11: START.OBJ + R3PB.OBJ + R3CORE.OBJ + R3MAIN.OBJ + GCC.OLB
#      + SYSLIB -> R3PB.TSK, then the same objects as an ID task
#      (link11 --id) -> R3PBI.TSK
#
# Needs: RSXCC_GCC (dir with xgcc; defaults to $RSX_ROOT/tools/gcc-pdp11/obj/gcc),
# RSX_ROOT (default $HOME/Source/build-root), and the Rustic toolchain
# (rustup-linked `rustic`; override with RUSTC_RSX).
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=${RSX_ROOT:-$HOME/Source/build-root}
tools=$root/tools/rsx11m-tools/tools
bin=$root/tools/bin
lib=$tools/rsxlib
out=${1:-$here/build}
mkdir -p "$out"

# --- Stage 1a: target core subset (+ its C export) ---
# RUSTC_CSOURCES_DIR is inherited by core/build.sh's rustc invocations:
# the core's C (preamble + the panic_const_* spin-loop definitions the
# probe's checked-arithmetic panic branches call) lands in core_cs/.
mkdir -p "$out/core_cs"
RUSTC_CSOURCES_DIR="$out/core_cs" sh "$here/../core/build.sh" "$out/core"

# --- Stage 1b: Rust -> C export ---
# A genuine #![no_std] crate: no feature gates, no RUSTC_BOOTSTRAP - the
# core subset arrives as --extern metadata and the code is exported as C.
# --crate-type lib: the probe exports functions; there is no main (the
# C caller r3main.c provides the task entry).
# -Coverflow-checks=on: the R3 profile - checked arithmetic and its
# preamble helpers are exactly what this gate qualifies.
RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}
export RUSTC_CSOURCES_DIR="$out/csources"
rm -rf "$RUSTC_CSOURCES_DIR"
mkdir -p "$RUSTC_CSOURCES_DIR"
# -D unnecessary-transmutes: word-order contract enforcement (handoff
# 3.1; R4 findings in rust/README.md) - representation-observing
# transmutes fail with a diagnostic, not a miscompile.  Re-validated
# 2026-12-29 under the real builtin name (the underscore-singular form
# was inert, E0602).
$RUSTC_RSX \
    --target "$here/../target.json" \
    --extern core="$out/core/libcore.rmeta" \
    --extern compiler_builtins="$out/core/libcompiler_builtins.rmeta" \
    --crate-type lib \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=on \
    --edition 2021 \
    -D unnecessary-transmutes \
    "$here/src/rustprobe.rs"
stage1_nc=$(ls "$RUSTC_CSOURCES_DIR"/*.c 2>/dev/null | wc -l | tr -d ' ')
if [ "$stage1_nc" -ne 1 ]; then
    echo "build.sh: stage 1 exported $stage1_nc C files (expected 1)." >&2
    exit 1
fi

# --- Stage 2: adapters + C library (same recipe as tests/gcc/build.sh) ---
export MACRO11=$bin/macro11
export RSXCC_GCC=${RSXCC_GCC:-$root/tools/gcc-pdp11/obj/gcc}
cd "$out"
python3 "$tools/mkadapt.py" --out adapt >/dev/null
for f in adapt/G*.mac; do "$bin/macro11" -yus -o "${f%.mac}.obj" "$f"; done
for f in stdio string libgcc; do
    python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
        "$lib/$f.c" -o "$(printf '%s' "l$f" | cut -c1-9).obj"
done
python3 "$bin/lbr.py" create-olb gcc.olb \
    adapt/G*.obj lstdio.obj lstring.obj llibgcc.obj

# --- Stage 3: generated C + core C + C caller -> .OBJs ---
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/csources/*.c -o r3pb.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/core_cs/core_*.c -o r3core.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$here/src/r3main.c" -o r3main.obj

# --- Stage 4: startup + link (flat, then split I/D) ---
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/r3probe.tkb" .
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --tkb r3probe.tkb

# ID task: NAME + "I" (tests/gcc convention: TASK=NAME[:5]I), same
# objects, link11 --id.
sed -e 's/^R3PB\.TSK,R3PB\.MAP=/R3PBI.TSK,R3PBI.MAP=/' \
    -e 's/^TASK=R3PB$/TASK=R3PBI/' r3probe.tkb > r3probe.tki
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --id --tkb r3probe.tki

echo "build.sh: built $out/R3PB.TSK and $out/R3PBI.TSK"