#!/bin/sh
# build.sh - the R2 cprobe (handoff R2): the R1 gate probe re-expressed
# as a genuine #![no_std] crate against the target core subset, plus its
# C caller, built into RSX task images (CPROBE.TSK flat and CPROBEI.TSK
# split I/D) that run the Rust scalar and pointer functions on The target and
# write one status line to TI:.
#
# Stages:
#   1. target core subset (../core/build.sh) -> libcore.rmeta +
#      libcompiler_builtins.rmeta; then the probe (#![no_std],
#      --crate-type lib, functions exported for the C caller) ->
#      csources/*.c
#   2. SYSLIB adapters + freestanding C library -> gcc.olb (tests/gcc recipe)
#   3. generated C + cpmain.c -> rsxcc (xgcc -mdec-asm) -> macro11 -> .OBJs
#   4. link11: START.OBJ + RSCPB.OBJ + CPMAIN.OBJ + GCC.OLB + SYSLIB
#      -> CPROBE.TSK, then the same objects as an ID task (link11 --id)
#      -> CPROBEI.TSK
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
# core subset arrives as --extern metadata and the code is exported as C.
# --crate-type lib: the probe exports functions; there is no main (the
# C caller cpmain.c provides the task entry).
# -Coverflow-checks=off: every probe function stays panic-free (checked
# arithmetic and its preamble helpers are R3 territory).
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
    "$out"/csources/*.c -o rscpb.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$here/src/cpmain.c" -o cpmain.obj

# --- Stage 4: startup + link (flat, then split I/D) ---
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/cprobe.tkb" .
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --tkb cprobe.tkb

# ID task: NAME + "I" (tests/gcc convention: TASK=NAME[:5]I), same
# objects, link11 --id.
sed -e 's/^CPROBE\.TSK,CPROBE\.MAP=/CPROBEI.TSK,CPROBEI.MAP=/' \
    -e 's/^TASK=CPROBE$/TASK=CPROBI/' cprobe.tkb > cprobe.tki
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --id --tkb cprobe.tki

echo "build.sh: built $out/CPROBE.TSK and $out/CPROBEI.TSK"