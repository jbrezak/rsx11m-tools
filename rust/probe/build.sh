#!/bin/sh
# build.sh - the R1 gate probe: a no_core Rust probe plus its C caller,
# built into an RSX task image (RSPRB.TSK) that runs the Rust scalar and
# pointer functions on The target and writes one status line to TI:.
#
# Stages:
#   1. Rustic rustc (C backend) -> csources/*.c (no_core probe, lib crate)
#   2. SYSLIB adapters + freestanding C library -> gcc.olb (tests/gcc recipe)
#   3. generated C + r1main.c -> rsxcc (xgcc -mdec-asm) -> macro11 -> .OBJs
#   4. link11: START.OBJ + RSPRB.OBJ + R1MAIN.OBJ + GCC.OLB + SYSLIB -> RSPRB.TSK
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

# --- Stage 1: Rust -> C export ---
# RUSTC_BOOTSTRAP=1: the toolchain is stable-channel and the probe uses
# #![feature(no_core)] (handoff R1: "no_core tiny controlled probes if
# needed"; the sysroot carries no core rlib for this target until R2).
# --crate-type lib: the probe exports functions; there is no main.
# -Coverflow-checks=off: every probe function stays panic-free (checked
# arithmetic and its preamble helpers are R3 territory).
# The backend skips the host compile/link for arch "pdp11" and exits 0
# after exporting the C (rustc_codegen_c write.rs/lib.rs RSX gates).
RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}
export RUSTC_CSOURCES_DIR="$out/csources"
rm -rf "$RUSTC_CSOURCES_DIR"
mkdir -p "$RUSTC_CSOURCES_DIR"
RUSTC_BOOTSTRAP=1 $RUSTC_RSX \
    --target "$here/../target.json" \
    --crate-type lib \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=off \
    --edition 2021 \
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
    "$out"/csources/*.c -o rsprb.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$here/src/r1main.c" -o r1main.obj

# --- Stage 4: startup + link ---
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/rsprb.tkb" .
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --tkb rsprb.tkb

echo "build.sh: built $out/RSPRB.TSK"