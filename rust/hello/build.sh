#!/bin/sh
# build.sh - the R2 genuine no_std hello (handoff R2): rustc (C backend)
# against the target core subset -> generated C -> RSX task images
# (RSHLO.TSK flat and RSHLOI.TSK split I/D) that run on The target and write
# one status line to TI:.
#
# Stages:
#   1. target core subset (../core/build.sh) -> libcore.rmeta +
#      libcompiler_builtins.rmeta; then hello (#![no_std], --crate-type
#      bin) -> csources/*.c
#   2. SYSLIB adapters + freestanding C library -> gcc.olb (tests/gcc recipe)
#   3. generated C -> rsxcc (xgcc -mdec-asm, Rust v0 names hashed) -> macro11 -> .OBJ
#   4. link11: START.OBJ + RSHLO.OBJ + GCC.OLB + SYSLIB -> RSHLO.TSK,
#      then the same objects as an ID task (link11 --id) -> RSHLOI.TSK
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

# --- Stage 1a: target core subset ---
sh "$here/../core/build.sh" "$out/core"

# --- Stage 1b: Rust -> C export ---
# A genuine #![no_std] crate: no feature gates, no RUSTC_BOOTSTRAP - the
# core subset arrives as --extern metadata (host-side type-checking) and
# the code is exported as C (target-side), per handoff section 3.
# --crate-type bin: the task image is the executable; rustc's own link
# phase is skipped by the backend for pdp11 (the dependency-format query
# is answered empty by the paired fork's rustc_metadata patch).
# -Coverflow-checks=off: hello has no arithmetic to check; checked
# arithmetic and its helpers are R3 territory.
RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}
export RUSTC_CSOURCES_DIR="$out/csources"
rm -rf "$RUSTC_CSOURCES_DIR"
mkdir -p "$RUSTC_CSOURCES_DIR"
# -D unnecessary-transmutes: word-order contract enforcement (handoff
# 3.1; R4 findings in rust/README.md).  Re-validated 2026-12-29 under
# the real builtin name - the underscore-singular form this build used
# to carry was inert (E0602; the flag never fired).  The lint fires on
# the representation-observing class the contract rejects
# (scalar<->byte-array, uNN<->iNN, char<->u32, float bit patterns;
# positive control: transmute::<[u8; 4], u32> denied, rc=1) and not on
# the proven structural patterns (pointer<->integer, fat-pointer
# decomposition have no lint arm; negative control compiles clean).
$RUSTC_RSX \
    --target "$here/../target.json" \
    --extern core="$out/core/libcore.rmeta" \
    --extern compiler_builtins="$out/core/libcompiler_builtins.rmeta" \
    --crate-type bin \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=off \
    --edition 2021 \
    -D unnecessary-transmutes \
    "$here/src/main.rs"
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

# --- Stage 3: generated C -> .OBJ ---
# rsxcc hashes the Rust v0-mangled names (panic shim, putline) through
# the Z+5 base-36 scheme and passes G$WTQ / MAIN through unchanged.
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/csources/*.c -o rshlo.obj

# --- Stage 4: startup + link (flat, then split I/D) ---
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/rshlo.tkb" .
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --tkb rshlo.tkb

# ID task: NAME + "I" (tests/gcc convention), same objects, link11 --id.
sed -e 's/^RSHLO\.TSK,RSHLO\.MAP=/RSHLOI.TSK,RSHLOI.MAP=/' \
    -e 's/^TASK=RSHLO$/TASK=RSHLOI/' rshlo.tkb > rshlo.tki
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --id --tkb rshlo.tki

echo "build.sh: built $out/RSHLO.TSK and $out/RSHLOI.TSK"