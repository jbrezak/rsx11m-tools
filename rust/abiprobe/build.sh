#!/bin/sh
# build.sh - the ABI probe (M4 / handoff line 81: "test known-answer
# vectors on target"): the 32-bit scalar surface the native stackrs
# rules consume - u32 by value both directions, wrapping arithmetic,
# division/remainder/shift, and the i16 boundary (sign extension and
# truncation) - built into RSX task images (ABI.TSK flat and ABII.TSK
# split I/D) that run on The target and print one status line to TI:.
#
# Pipeline shape: rust/r4probe/build.sh (the R4 probe).
#
# Profile: -Coverflow-checks=off (the R2/stackrs profile) - the probe's
# vectors deliberately wrap (0x80000000 * 2 -> 0), so checked
# arithmetic would panic instead of qualifying the wrapping lowering.
# The core subset joins the task (ABICORE.OBJ) as at R4: the div/mod
# guards emit panic branches for the variable divisors, and the panic
# handler needs the core machinery.
#
# Stages:
#   1. target core subset (../core/build.sh, with its C exported) ->
#      libcore.rmeta + libcompiler_builtins.rmeta + core_*.c; then the
#      probe (#![no_std], --crate-type lib, functions exported for the
#      C caller) -> csources/*.c
#   2. SYSLIB adapters + freestanding C library -> gcc.olb
#      (tests/gcc recipe)
#   3. generated C + core C + abimain.c -> rsxcc (xgcc -mdec-asm) ->
#      macro11 -> .OBJs
#   4. link11: START.OBJ + ABI.OBJ + ABICORE.OBJ + ABIMAIN.OBJ +
#      GCC.OLB + SYSLIB -> ABI.TSK, then the same objects as an ID
#      task (link11 --id) -> ABII.TSK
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
# RUSTC_CSOURCES_DIR is inherited by core/build.sh's rustc
# invocations: the core's C (preamble + the panic lang-item bodies the
# probe's div/mod guards call) lands in core_cs/.
mkdir -p "$out/core_cs"
RUSTC_CSOURCES_DIR="$out/core_cs" sh "$here/../core/build.sh" "$out/core"

# --- Stage 1b: Rust -> C export ---
# A genuine #![no_std] crate: no feature gates, no RUSTC_BOOTSTRAP - the
# core subset arrives as --extern metadata and the code is exported as C.
# --crate-type lib: the probe exports functions; there is no main (the
# C caller abimain.c provides the task entry).
RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}
export RUSTC_CSOURCES_DIR="$out/csources"
rm -rf "$RUSTC_CSOURCES_DIR"
mkdir -p "$RUSTC_CSOURCES_DIR"
# -D unnecessary-transmutes: word-order contract enforcement (handoff
# 3.1; R4 findings in rust/README.md).  The probe uses no transmutes at
# all; the lint stays on for consistency with every other probe build.
# Re-validated 2026-12-29 under the real builtin name (the
# underscore-singular form was inert, E0602).
$RUSTC_RSX \
    --target "$here/../target.json" \
    --extern core="$out/core/libcore.rmeta" \
    --extern compiler_builtins="$out/core/libcompiler_builtins.rmeta" \
    --crate-type lib \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=off \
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

# --- Stage 3: generated C + C caller -> .OBJs ---
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/csources/*.c -o abi.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/core_cs/core_*.c -o abicore.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$here/src/abimain.c" -o abimain.obj

# --- Stage 4: startup + link (flat, then split I/D) ---
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/abiprobe.tkb" .
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --tkb abiprobe.tkb

# ID task: NAME + "I" (tests/gcc convention: TASK=NAME[:5]I), same
# objects, link11 --id.
sed -e 's/^ABI\.TSK,ABI\.MAP=/ABII.TSK,ABII.MAP=/' \
    -e 's/^TASK=ABI$/TASK=ABII/' abiprobe.tkb > abiprobe.tki
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --id --tkb abiprobe.tki

echo "build.sh: built $out/ABI.TSK and $out/ABII.TSK"